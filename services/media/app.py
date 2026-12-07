"""Private job API and narrowly scoped signed artifact URLs for the chat UI."""

import signal
import hashlib, hmac, html, json, os, re, secrets, shutil, sqlite3, subprocess, sys, threading, time, uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit, parse_qs
import yaml
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from image_inputs import decode_image, MAX_ENCODED
from image_handoff import ImagePlan, envelope
from model_config import model_kind, artifacts_ready
from gpu_health import gpu_available, UNAVAILABLE
from typing import Annotated

DATA = Path(os.environ.get("MEDIA_DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
CONFIG = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
TOKEN = os.environ["SERVICE_TOKEN"]
SIGNING = os.environ["MEDIA_SIGNING_KEY"].encode()
BASE = os.environ["MEDIA_PUBLIC_BASE_URL"].rstrip("/")
LEGACY_BASE = os.environ.get("MEDIA_LEGACY_PUBLIC_BASE_URL", "").rstrip("/")
LOCK = threading.RLock()
STOP = threading.Event()
PROCESS = None


@contextmanager
def db():
    c = sqlite3.connect(DATA / "jobs.db", timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


with db() as c:
    c.execute(
        "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY,created REAL,updated REAL,status TEXT,request TEXT,error TEXT)"
    )


def authorized(value):
    if not hmac.compare_digest(value, "Bearer " + TOKEN):
        raise HTTPException(401, "Authentication required")


def sign(ident, expires):
    return hmac.new(SIGNING, f"{ident}:{expires}".encode(), hashlib.sha256).hexdigest()


def row(ident):
    if not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise HTTPException(404, "Not found")
    with db() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
    if not r:
        raise HTTPException(404, "Not found")
    return dict(r)


def reader(ident, expires, key):
    if (
        expires < int(time.time())
        or not re.fullmatch(r"[a-f0-9]{64}", key)
        or not hmac.compare_digest(sign(ident, expires), key)
    ):
        raise HTTPException(403, "Invalid or expired media link")
    r = row(ident)
    if expires != int(r["created"]) + CONFIG["retention_days"] * 86400:
        raise HTTPException(403, "Invalid media link")
    if json.loads(r["request"])["kind"] == "analysis":
        raise HTTPException(404, "Not found")
    return r


def extension_for(kind):
    return "png" if kind == "image" else "wav" if kind in ("speech", "music") else "mp4"


def artifact_origin_allowed(url):
    # Old signed artifacts remain editable after a public hostname migration.
    # The signature, expiry, job type and local file are still verified below.
    return any(
        (url.scheme, url.netloc) == (base.scheme, base.netloc)
        for value in (BASE, LEGACY_BASE)
        if value
        for base in (urlsplit(value),)
    )


def resolve_video(value):
    """Resolve an existing signed video locally; arbitrary URLs are never fetched."""
    try:
        url = urlsplit(value)
        match = re.fullmatch(r"/media/jobs/([a-f0-9]{32})/result\.mp4", url.path)
        if not artifact_origin_allowed(url) or not match or url.fragment:
            raise ValueError()
        query = parse_qs(url.query)
        if set(query) - {"expires", "key", "download"} or any(len(v) != 1 for v in query.values()):
            raise ValueError()
        record = reader(match[1], int(query["expires"][0]), query["key"][0])
    except (ValueError, KeyError):
        raise HTTPException(422, "Use a signed video generated in this application.")
    if record["status"] != "completed" or json.loads(record["request"])["kind"] != "video":
        raise HTTPException(422, "Reference video is not ready")
    directory = DATA / record["id"]
    meta = json.loads((directory / "result.json").read_text())
    if meta["duration_seconds"] > CONFIG.get("video_sequence", {}).get("max_seconds", 10) + 0.1:
        raise HTTPException(422, "Reference video exceeds this worker's supported duration")
    return directory / "result.mp4", meta


def links(r):
    if json.loads(r["request"])["kind"] == "analysis":
        return {}
    expires = int(r["created"]) + CONFIG["retention_days"] * 86400
    query = urlencode({"expires": expires, "key": sign(r["id"], expires)})
    prefix = f"{BASE}/media/jobs/{r['id']}"
    suffix = extension_for(json.loads(r["request"])["kind"])
    return {
        "status_url": prefix + "/status?" + query,
        "view_url": prefix + "/view?" + query,
        "file_url": prefix + "/result." + suffix + "?" + query,
        "download_url": prefix + "/result." + suffix + "?" + query + "&download=true",
        "expires": expires,
        **(
            {"plan_url": prefix + "/plan.json?" + query}
            if json.loads(r["request"]).get("image_plan")
            else {}
        ),
    }


def public(r):
    req = json.loads(r["request"])
    out = {k: r[k] for k in ("id", "created", "updated", "status", "error")}
    out.update(kind=req["kind"], **links(r))
    directory = DATA / r["id"]
    for name in ("progress", "result"):
        try:
            out[name] = json.loads((directory / (name + ".json")).read_text())
        except (FileNotFoundError, ValueError):
            pass
    return out


def resolve_artifact(value):
    """Resolve only our signed output images, locally; never fetch an arbitrary URL."""
    try:
        url = urlsplit(value)
    except ValueError:
        raise HTTPException(422, "Invalid image reference")
    match = re.fullmatch(r"/media/jobs/([a-f0-9]{32})/result\.png", url.path)
    if not artifact_origin_allowed(url) or not match or url.fragment:
        raise HTTPException(
            422, "Upload image data or use a signed image generated in this application."
        )
    query = parse_qs(url.query)
    try:
        if set(query) - {"expires", "key", "download"} or any(len(v) != 1 for v in query.values()):
            raise ValueError()
        record = reader(match[1], int(query["expires"][0]), query["key"][0])
    except (KeyError, ValueError):
        raise HTTPException(422, "Invalid image reference")
    if record["status"] != "completed" or json.loads(record["request"])["kind"] != "image":
        raise HTTPException(422, "Reference image is not ready")
    path = DATA / record["id"] / "result.png"
    if path.stat().st_size > 10 * 1024 * 1024:
        raise HTTPException(422, "Reference image exceeds 10 MiB")
    return path.read_bytes()


def update(ident, status, error=None):
    with db() as c:
        c.execute(
            "UPDATE jobs SET updated=?,status=?,error=? WHERE id=?",
            (time.time(), status, error, ident),
        )


def worker():
    global PROCESS
    with db() as c:
        c.execute(
            "UPDATE jobs SET status='failed',error='The media service restarted during generation.' WHERE status='running'"
        )
    last_cleanup = 0
    while not STOP.is_set():
        now = time.time()
        if now - last_cleanup > 3600:
            with LOCK, db() as c:
                old = c.execute(
                    "SELECT id FROM jobs WHERE created<? AND status NOT IN ('queued','running')",
                    (now - CONFIG["retention_days"] * 86400,),
                ).fetchall()
                for r in old:
                    shutil.rmtree(DATA / r["id"], ignore_errors=True)
                    c.execute("DELETE FROM jobs WHERE id=?", (r["id"],))
            last_cleanup = now
        with LOCK, db() as c:
            job = c.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1"
            ).fetchone()
            if job:
                c.execute("UPDATE jobs SET status='running',updated=? WHERE id=?", (now, job["id"]))
        if not job:
            STOP.wait(1)
            continue
        directory = DATA / job["id"]
        started = time.monotonic()
        request = json.loads(job["request"])
        timeout = (
            CONFIG.get("video_sequence", {}).get(
                "job_timeout_seconds", CONFIG["job_timeout_seconds"]
            )
            if request.get("sequence")
            else CONFIG["job_timeout_seconds"]
        )
        try:
            with (directory / "worker.log").open("w") as log:
                PROCESS = subprocess.Popen(
                    [sys.executable, "/app/pipeline.py", str(directory)],
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
                while PROCESS.poll() is None and not STOP.wait(1):
                    if (
                        time.monotonic() - started > timeout
                        or row(job["id"])["status"] == "cancelled"
                    ):
                        break
                if PROCESS.poll() is None:
                    os.killpg(PROCESS.pid, signal.SIGTERM)
                    try:
                        PROCESS.wait(10)
                    except subprocess.TimeoutExpired:
                        os.killpg(PROCESS.pid, signal.SIGKILL)
                        PROCESS.wait()
                    if row(job["id"])["status"] != "cancelled":
                        update(
                            job["id"], "failed", "Generation ended because of a timeout or restart."
                        )
                elif row(job["id"])["status"] == "cancelled":
                    pass
                elif PROCESS.returncode or not (directory / "result.json").exists():
                    update(
                        job["id"],
                        "failed",
                        (directory / "error.txt").read_text()
                        if (directory / "error.txt").is_file()
                        else "Generation failed. Chat remains available; details are in the server log for this job.",
                    )
                elif row(job["id"])["status"] != "cancelled":
                    update(job["id"], "completed")
        except Exception:
            update(job["id"], "failed", "The media job could not be completed.")
        finally:
            PROCESS = None


@asynccontextmanager
async def lifespan(app):
    STOP.clear()
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    yield
    STOP.set()
    thread.join(timeout=15)


app = FastAPI(
    title="Bienenelfe media jobs",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(
        status_code=422,
        content={"detail": [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]},
    )


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["image", "video", "analysis", "speech", "music"]
    images: list[Annotated[str, Field(max_length=MAX_ENCODED)]] = Field(
        default_factory=list, max_length=2
    )
    image_plan: ImagePlan | None = None
    prompt: str = Field(min_length=3, max_length=2500)
    aspect: Literal["square", "landscape", "portrait", "source"] = "square"
    preserve_appearance: bool = False
    seconds: int = Field(3, ge=1, le=120)
    sequence: bool = False
    scene_count: int = Field(0, ge=0, le=100)
    scenes: list[Annotated[str, Field(min_length=3, max_length=700)]] = Field(
        default_factory=list, max_length=8
    )
    transition: Literal["cut", "fade"] = "cut"
    continuity: Literal["scenes", "continue"] = "scenes"
    video_reference: str = Field("", max_length=2000)
    speech_text: str = Field("", max_length=1500)
    speech_language: Literal[
        "Auto",
        "German",
        "English",
        "Chinese",
        "Japanese",
        "Korean",
        "French",
        "Russian",
        "Portuguese",
        "Spanish",
        "Italian",
    ] = "Auto"
    speech_voice: Literal[
        "Ryan", "Aiden", "Vivian", "Serena", "Dylan", "Eric", "Ono_Anna", "Sohee", "Uncle_Fu"
    ] = "Ryan"
    speech_style: str = Field("", max_length=300)
    music_prompt: str = Field("", max_length=1000)
    music_lyrics: str = Field("", max_length=2000)
    seed: int | None = Field(None, ge=0, le=2147483647)


@app.get("/health")
def health():
    ready = {
        k: artifacts_ready(Path("/models"), CONFIG[k])
        for k in ("image", "video", "analysis", "video_image", "image_edit", "speech", "music")
        if k in CONFIG
    }
    gpu = gpu_available()
    return {
        "status": "gpu_unavailable"
        if not gpu
        else "ok"
        if all(ready.values())
        else "models_missing",
        "models": ready,
        "gpu_available": gpu,
    }


@app.post("/jobs", status_code=202)
def create(request: Generate, authorization: str = Header(default="")):
    authorized(authorization)
    if request.kind == "analysis" and not request.images:
        raise HTTPException(422, "Upload an image for analysis.")
    if request.kind == "video" and len(request.images) > 1:
        raise HTTPException(422, "Image-to-video takes one reference image. Upload a single image.")
    sound = bool(request.speech_text or request.music_prompt)
    if request.kind in ("image", "analysis") and (sound or request.video_reference):
        raise HTTPException(422, "Audio is supported for speech, music and video requests only")
    if request.kind == "speech" and not request.speech_text.strip():
        raise HTTPException(422, "Provide the text to speak")
    if request.kind == "music" and not request.music_prompt.strip():
        raise HTTPException(422, "Describe the music to generate")
    if request.kind in ("speech", "music") and request.images:
        raise HTTPException(422, "Audio requests do not accept image inputs")
    if request.music_lyrics and not request.music_prompt:
        raise HTTPException(422, "Lyrics require a music description")
    if request.video_reference and (request.kind != "video" or request.images or not sound):
        raise HTTPException(
            422, "An existing video requires a soundtrack request and no image input"
        )
    reference = resolve_video(request.video_reference) if request.video_reference else None
    for kind, requested in (("speech", request.speech_text), ("music", request.music_prompt)):
        if requested and not health()["models"].get(kind, False):
            raise HTTPException(503, "The requested audio model is unavailable on this worker")
    if request.sequence:
        settings = CONFIG.get("video_sequence")
        if not settings:
            raise HTTPException(503, "Video composition is unavailable on this worker")
        if request.kind != "video" or request.video_reference:
            raise HTTPException(
                422, "Composition creates a new video, not a soundtrack-only update"
            )
        if not 2 <= len(request.scenes) <= settings["max_scenes"] or request.scene_count != len(
            request.scenes
        ):
            raise HTTPException(422, "A prepared scene plan is required")
        if request.seconds > settings["max_seconds"]:
            raise HTTPException(
                422,
                f"Composed films support at most {settings['max_seconds']} seconds; no shortened film was generated",
            )
        from video_sequence import plan_frames

        video_spec = CONFIG[model_kind("video", bool(request.images), CONFIG)]
        try:
            plan_frames(
                request.seconds,
                len(request.scenes),
                video_spec["fps"],
                video_spec["max_seconds"],
                request.transition,
                settings["fade_seconds"],
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if request.continuity == "continue" and not health()["models"].get("video_image"):
            raise HTTPException(503, "Continuation requires the image-to-video model")
    elif request.scenes or request.scene_count > 1:
        raise HTTPException(422, "Multiple scenes require video composition")
    if request.image_plan:
        if request.kind != "image" or (request.image_plan.operation == "edit") != bool(
            request.images
        ):
            raise HTTPException(422, "Image plan operation does not match the image inputs")
        if request.image_plan.representation == "diagram" and len(request.images) > 1:
            raise HTTPException(422, "Diagram patches currently require one reference image")
    selected_kind = model_kind(request.kind, bool(request.images), CONFIG)
    if (
        request.kind == "video"
        and not request.sequence
        and not reference
        and request.seconds > CONFIG[selected_kind].get("max_seconds", 5)
    ):
        raise HTTPException(
            422,
            f"This video profile supports at most {CONFIG[selected_kind].get('max_seconds', 5)} seconds. The requested duration was not shortened.",
        )
    availability = health()
    if availability["status"] == "gpu_unavailable":
        raise HTTPException(503, UNAVAILABLE)
    if not availability["models"].get(selected_kind, False):
        raise HTTPException(503, "Model download is not ready")
    if (
        request.image_plan
        and CONFIG.get("diagram_review", False)
        and request.image_plan.representation == "diagram"
        and not availability["models"].get("analysis")
    ):
        raise HTTPException(503, "The diagram visual-review model is not ready")
    images = [decode_image(value, resolve_artifact) for value in request.images]
    with LOCK, db() as c:
        active = c.execute(
            "SELECT count(*) FROM jobs WHERE status IN ('queued','running')"
        ).fetchone()[0]
        if active >= CONFIG["queue_limit"]:
            raise HTTPException(429, "The media queue is full. Please try again later.")
        if shutil.disk_usage(DATA).free < 5 * 1024**3:
            raise HTTPException(507, "Not enough disk space for additional media jobs")
        ident = uuid.uuid4().hex
        now = time.time()
        req = request.model_dump(exclude={"images"})
        req["input_count"] = len(images)
        req["seed"] = req["seed"] if req["seed"] is not None else secrets.randbelow(2147483647)
        directory = DATA / ident
        directory.mkdir(mode=0o700)
        if reference:
            shutil.copyfile(reference[0], directory / "silent.mp4")
            (directory / "reference.json").write_text(json.dumps(reference[1]))
            req["seconds"] = round(reference[1]["duration_seconds"])
            # Keep scoped tokens out of stored request metadata.
            req["video_reference"] = True
        for i, image in enumerate(images):
            path = directory / f"input-{i}.png"
            image.save(path)
            path.chmod(0o600)
        if request.image_plan:
            refs = []
            for i, value in enumerate(request.images):
                item = {
                    "input_sha256": hashlib.sha256(
                        (directory / f"input-{i}.png").read_bytes()
                    ).hexdigest()
                }
                if value.startswith(("http://", "https://")):
                    parent_id = urlsplit(value).path.split("/")[3]
                    item["job_id"] = parent_id
                    parent = DATA / parent_id / "plan.json"
                    if parent.is_file():
                        item["plan_sha256"] = json.loads(parent.read_text())["sha256"]
                refs.append(item)
            (directory / "plan.json").write_text(
                json.dumps(envelope(request.image_plan, refs), ensure_ascii=False, indent=2)
            )
        (directory / "request.json").write_text(json.dumps(req))
        c.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
            (ident, now, now, "queued", json.dumps(req), None),
        )
    return public(row(ident))


@app.post("/jobs/{ident}/cancel")
def cancel(ident: str, authorization: str = Header(default="")):
    authorized(authorization)
    with LOCK:
        if row(ident)["status"] in ("queued", "running"):
            update(ident, "cancelled", "Cancelled by the user.")
    return public(row(ident))


@app.get("/jobs/{ident}")
def status_private(ident: str, authorization: str = Header(default="")):
    authorized(authorization)
    data = public(row(ident))
    if data["kind"] == "analysis" and data["status"] == "completed":
        data["answer"] = (DATA / ident / "answer.txt").read_text()
    return data


class PlanReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2000)


@app.post("/plans/reference")
def reference_plan(request: PlanReference, authorization: str = Header(default="")):
    authorized(authorization)
    resolve_artifact(request.url)
    ident = urlsplit(request.url).path.split("/")[3]
    path = DATA / ident / "plan.json"
    return {"plan": json.loads(path.read_text()) if path.is_file() else None}


@app.get("/jobs/{ident}/plan")
def job_plan(ident: str, authorization: str = Header(default="")):
    authorized(authorization)
    row(ident)
    path = DATA / ident / "plan.json"
    if not path.is_file():
        raise HTTPException(404, "This image has no structured plan")
    return json.loads(path.read_text())


@app.get("/media/jobs/{ident}/plan.json")
def download_plan(ident: str, expires: int, key: str):
    reader(ident, expires, key)
    path = DATA / ident / "plan.json"
    if not path.is_file():
        raise HTTPException(404, "This image has no structured plan")
    return FileResponse(
        path,
        media_type="application/json",
        filename="image-plan-" + ident[:8] + ".json",
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/media/jobs/{ident}/status")
def status_public(ident: str, expires: int, key: str):
    return JSONResponse(
        public(reader(ident, expires, key)),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.get("/media/jobs/{ident}/result.{extension}")
def result(
    ident: str,
    extension: Literal["png", "mp4", "wav"],
    expires: int,
    key: str,
    download: bool = False,
):
    r = reader(ident, expires, key)
    req = json.loads(r["request"])
    expected = extension_for(req["kind"])
    if extension != expected:
        raise HTTPException(404, "Not found")
    if r["status"] != "completed":
        raise HTTPException(409, "Media is not ready")
    return FileResponse(
        DATA / ident / ("result." + extension),
        media_type={"png": "image/png", "mp4": "video/mp4", "wav": "audio/wav"}[extension],
        filename="bienenelfe-" + ident[:8] + "." + extension,
        content_disposition_type="attachment" if download else "inline",
        headers={
            "Cache-Control": "private, max-age=3600",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/media/jobs/{ident}/view", response_class=HTMLResponse)
def view(ident: str, expires: int, key: str):
    r = reader(ident, expires, key)
    data = public(r)
    url = html.escape(data["file_url"], quote=True)
    if r["status"] == "completed":
        content = (
            f'<img src="{url}" alt="Generated image">'
            if data["kind"] == "image"
            else f'<audio controls preload="metadata" src="{url}"></audio>'
            if data["kind"] in ("speech", "music")
            else f'<video controls preload="metadata" src="{url}"></video>'
        )
        content += f'<p><a href="{html.escape(data["download_url"], quote=True)}">Download</a></p>'
    else:
        label = {
            "queued": "Waiting for a free generation slot",
            "running": "Generating",
            "failed": "Generation failed",
            "cancelled": "Job cancelled",
        }[r["status"]]
        step = data.get("progress", {})
        detail = (
            f"Step {step.get('step', 0)} of {step.get('total', 0)}" if step.get("total") else ""
        )
        if step.get("scene") and step.get("scenes"):
            detail = f"Scene {int(step['scene'])} of {int(step['scenes'])}. " + detail
        if step.get("stage") == "editing":
            detail += " Assembling scenes and transitions."
        content = f"<h2>{label}</h2><p>{detail}</p><p>{html.escape(r['error'] or '')}</p>"
        if r["status"] not in ("failed", "cancelled"):
            content += '<meta http-equiv="refresh" content="5">'
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Bienenelfe media job</title><style>body{font:16px system-ui;margin:24px;background:#101827;color:#eef2ff}img,video{max-width:100%;max-height:80vh;border-radius:12px}a{color:#93c5fd}</style><body>'
        + content
        + "</body></html>"
    )
    return HTMLResponse(
        page,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'",
        },
    )
