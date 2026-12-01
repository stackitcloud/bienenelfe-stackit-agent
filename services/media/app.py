"""Private job API and narrowly scoped signed artifact URLs for the chat UI."""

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
from model_config import model_kind, artifacts_ready
from typing import Annotated

DATA = Path(os.environ.get("MEDIA_DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
CONFIG = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
TOKEN = os.environ["SERVICE_TOKEN"]
SIGNING = os.environ["MEDIA_SIGNING_KEY"].encode()
BASE = os.environ["MEDIA_PUBLIC_BASE_URL"].rstrip("/")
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


def links(r):
    if json.loads(r["request"])["kind"] == "analysis":
        return {}
    expires = int(r["created"]) + CONFIG["retention_days"] * 86400
    query = urlencode({"expires": expires, "key": sign(r["id"], expires)})
    prefix = f"{BASE}/media/jobs/{r['id']}"
    suffix = "png" if json.loads(r["request"])["kind"] == "image" else "mp4"
    return {
        "status_url": prefix + "/status?" + query,
        "view_url": prefix + "/view?" + query,
        "file_url": prefix + "/result." + suffix + "?" + query,
        "download_url": prefix + "/result." + suffix + "?" + query + "&download=true",
        "expires": expires,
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
        base = urlsplit(BASE)
    except ValueError:
        raise HTTPException(422, "Invalid image reference")
    match = re.fullmatch(r"/media/jobs/([a-f0-9]{32})/result\.png", url.path)
    if (url.scheme, url.netloc) != (base.scheme, base.netloc) or not match or url.fragment:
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
        try:
            with (directory / "worker.log").open("w") as log:
                PROCESS = subprocess.Popen(
                    [sys.executable, "/app/worker.py", str(directory)], stdout=log, stderr=log
                )
                while PROCESS.poll() is None and not STOP.wait(1):
                    if (
                        time.monotonic() - started > CONFIG["job_timeout_seconds"]
                        or row(job["id"])["status"] == "cancelled"
                    ):
                        break
                if PROCESS.poll() is None:
                    PROCESS.terminate()
                    try:
                        PROCESS.wait(10)
                    except subprocess.TimeoutExpired:
                        PROCESS.kill()
                        PROCESS.wait()
                    if row(job["id"])["status"] != "cancelled":
                        update(
                            job["id"], "failed", "Generation ended because of a timeout or restart."
                        )
                elif PROCESS.returncode or not (directory / "result.json").exists():
                    update(
                        job["id"],
                        "failed",
                        "Generation failed. Chat remains available; details are in the server log for this job.",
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
    title="Kolibri media jobs", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(
        status_code=422,
        content={"detail": [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]},
    )


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["image", "video", "analysis"]
    images: list[Annotated[str, Field(max_length=MAX_ENCODED)]] = Field(
        default_factory=list, max_length=2
    )
    prompt: str = Field(min_length=3, max_length=2500)
    aspect: Literal["square", "landscape", "portrait", "source"] = "square"
    preserve_appearance: bool = False
    seconds: int = Field(3, ge=1, le=10)
    seed: int | None = Field(None, ge=0, le=2147483647)


@app.get("/health")
def health():
    ready = {
        k: artifacts_ready(Path("/models"), CONFIG[k])
        for k in ("image", "video", "analysis", "video_image", "image_edit")
        if k in CONFIG
    }
    return {"status": "ok" if all(ready.values()) else "models_missing", "models": ready}


@app.post("/jobs", status_code=202)
def create(request: Generate, authorization: str = Header(default="")):
    authorized(authorization)
    if request.kind == "analysis" and not request.images:
        raise HTTPException(422, "Upload an image for analysis.")
    if request.kind == "video" and len(request.images) > 1:
        raise HTTPException(422, "Image-to-video takes one reference image. Upload a single image.")
    selected_kind = model_kind(request.kind, bool(request.images), CONFIG)
    if request.kind == "video" and request.seconds > CONFIG[selected_kind].get("max_seconds", 5):
        raise HTTPException(
            422,
            f"This video profile supports at most {CONFIG[selected_kind].get('max_seconds', 5)} seconds. The requested duration was not shortened.",
        )
    if not health()["models"].get(selected_kind, False):
        raise HTTPException(503, "Model download is not ready")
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
        for i, image in enumerate(images):
            path = directory / f"input-{i}.png"
            image.save(path)
            path.chmod(0o600)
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


@app.get("/media/jobs/{ident}/status")
def status_public(ident: str, expires: int, key: str):
    return JSONResponse(
        public(reader(ident, expires, key)),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.get("/media/jobs/{ident}/result.{extension}")
def result(
    ident: str, extension: Literal["png", "mp4"], expires: int, key: str, download: bool = False
):
    r = reader(ident, expires, key)
    req = json.loads(r["request"])
    expected = "png" if req["kind"] == "image" else "mp4"
    if extension != expected:
        raise HTTPException(404, "Not found")
    if r["status"] != "completed":
        raise HTTPException(409, "Media is not ready")
    return FileResponse(
        DATA / ident / ("result." + extension),
        media_type="image/png" if extension == "png" else "video/mp4",
        filename="kolibri-" + ident[:8] + "." + extension,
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
        content = f"<h2>{label}</h2><p>{detail}</p><p>{html.escape(r['error'] or '')}</p>"
        if r["status"] not in ("failed", "cancelled"):
            content += '<meta http-equiv="refresh" content="5">'
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Kolibri media job</title><style>body{font:16px system-ui;margin:24px;background:#101827;color:#eef2ff}img,video{max-width:100%;max-height:80vh;border-radius:12px}a{color:#93c5fd}</style><body>'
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
