"""Task-local tool discovery and bounded evidence acquisition.

The model chooses from declarative descriptions; Python enforces availability,
source isolation, finite work and real repository paths. No topic answer templates.
"""

import asyncio, json, re, subprocess
from itertools import zip_longest
from fastapi import HTTPException
from urllib.parse import urlparse, unquote
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from typing import Literal
from attachments import text_content
import runtime_config as config


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    query: str = Field(min_length=1, max_length=500)


SpeechLanguage = Literal[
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
]
SpeechVoice = Literal[
    "Ryan", "Aiden", "Vivian", "Serena", "Dylan", "Eric", "Ono_Anna", "Sohee", "Uncle_Fu"
]


class MediaRequest(BaseModel):
    _image_plan: object = PrivateAttr(default=None)
    model_config = ConfigDict(extra="forbid")
    kind: Literal["image", "video", "analysis", "speech", "music"]
    sequence: bool = Field(
        False,
        description="Create one edited film from multiple clips. True for videos longer than ten seconds or explicitly requested multiple scenes; false for soundtrack-only reuse.",
    )
    scene_count: int = Field(
        0,
        ge=0,
        le=100,
        description="Explicitly requested number of scenes, or zero to plan automatically. Never reduce a requested count to fit limits.",
    )
    transition: Literal["cut", "fade"] = "cut"
    continuity: Literal["scenes", "continue"] = Field(
        "scenes",
        description="scenes uses a shared original image when supplied; continue uses the preceding clip final frame to continue the shot, without guaranteeing identity or motion continuity.",
    )
    scenes: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Prepared scene descriptions; leave empty during initial routing.",
    )
    use_image: bool = Field(
        False,
        description="Use the most recent uploaded or generated image as input. Required for analysis, editing and image-to-video. False for new independent generation.",
    )
    use_video: bool = Field(
        False,
        description="Reuse the latest generated video for a soundtrack follow-up. Do not regenerate the visuals. Only for kind=video; mutually exclusive with use_image.",
    )
    speech_text: str = Field(
        "",
        max_length=1500,
        description="Exact words to speak, in the requested language, never translated into an English visual prompt. For video narration keep it short enough for the duration. Empty when speech is not requested.",
    )
    speech_language: SpeechLanguage = "Auto"
    speech_voice: SpeechVoice = "Ryan"
    speech_style: str = Field("", max_length=300)
    music_prompt: str = Field(
        "",
        max_length=1000,
        description="English description of requested music: instruments, mood and style. Empty when music is not requested.",
    )
    music_lyrics: str = Field(
        "",
        max_length=2000,
        description="Lyrics in the requested language for sung music. Empty means instrumental. Narration belongs in speech_text, not lyrics.",
    )
    prompt: str = Field(
        min_length=3,
        max_length=2500,
        description="For analysis: the image question and requested answer language. For generation or editing: a faithful English description of the scene, changes, motion or sound. Spoken words belong in speech_text.",
    )
    aspect: Literal["square", "landscape", "portrait", "source"] = "square"
    preserve_appearance: bool = Field(
        False,
        description="For reference-video requests that explicitly ask to keep people, faces or subjects unchanged. This requests best-effort preservation, never a guarantee. False when the user requests transformation.",
    )
    seconds: int = Field(
        3,
        ge=1,
        le=86400,
        description="Requested video or music duration in seconds, copied faithfully even when unsupported. Do not shorten it to fit limits. Default three for video, thirty for standalone music. Speech duration follows its text.",
    )


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=6000)
    task: Literal["general", "research", "terraform", "media", "quotation"] = Field(
        description="Use general only when no external specific facts are needed. Exact provider commands require research, including conversions from previous code."
    )
    format: Literal["prose", "cli", "hcl", "code", "media"] = Field(
        description="Requested output: cli for lists or examples of CLI/shell commands; hcl for Terraform/OpenTofu code; code for other programming; prose for explanations or creative writing."
    )
    media: list[MediaRequest] = Field(
        default_factory=list,
        max_length=2,
        description="For task=media supply at least one analysis, editing or generation request, including kind and prompt. Empty for other tasks.",
    )
    quote: bool = Field(
        False,
        description="Create or revise a priced STACKIT VM infrastructure comparison/offer from supplied requirements or documents.",
    )
    quote_view: Literal["details", "summary"] = Field(
        "details",
        description="summary for category totals or a concise overview of a quote; details for itemized sizing or recalculation.",
    )
    language: Literal["de", "en"] = Field(
        "en",
        description="Response language from the latest actual user request, including requested language switches. German request means de; source documents and earlier English answers do not determine the language.",
    )
    uses_history: bool = False
    plugins: list[str] = Field(default_factory=list, max_length=20)
    sources: list[str] = Field(default_factory=list, max_length=20)
    requirements: list[str] = Field(default_factory=list, max_length=16)
    queries: list[Query] = Field(default_factory=list, max_length=12)
    web_queries: list[str] = Field(default_factory=list, max_length=6)
    reason: str = Field(default="", max_length=2000)


def catalog():
    return [
        {
            "id": p.id,
            "description": p.description or p.id,
            "kind": p.kind,
            "sources": [
                {"id": s.id, "description": s.description or s.id} for s in p.sources if s.enabled
            ],
        }
        for p in config.active_plugins().values()
    ]


def conversation(messages, turns):
    """Keep actual roles and recent assistant referents, never tool/system instructions."""
    out = []
    for m in messages:
        if m.get("role") not in ("user", "assistant"):
            continue
        value = text_content(m)
        if not isinstance(value, str) or not value.strip():
            continue
        value = (
            re.split(r"\n\n(?:Sources consulted|Gelesene Quellen):", value, maxsplit=1)[0]
            if m["role"] == "assistant"
            else value
        )
        out.append({"role": m["role"], "content": value})
    out = out[-turns * 2 :]
    for m in out[:-1]:
        # Uploaded evidence must survive follow-ups; six thousand characters can
        # cut an inventory mid-sheet. The upstream token budget still bounds input.
        report = (
            m["role"] == "assistant"
            and m["content"].startswith(("**STACKIT cost comparison", "**STACKIT-Kostenvergleich"))
            and "pim.api.stackit.cloud/v2/skus/" in m["content"]
        )
        cap = 180000 if report or (m["role"] == "user" and "<context>" in m["content"]) else 6000
        m["content"] = m["content"][:cap]
    return out


def planning_record(messages, reference_image_count):
    """Classify a request record instead of continuing earlier assistant replies.

    `messages` must already be sanitized and bounded by `conversation`.
    Preserve role labels as data, and give the current request its own field.
    """
    latest = next(
        (i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), None
    )

    def request_only(content):
        # Document evidence is passed to the selected workflow, not to the tool
        # classifier. Long spreadsheets otherwise obscure the actual request.
        content = re.sub(
            r"<context>.*?</context>", "[Attached document evidence]", content, flags=re.S
        )
        marker = "Current user request (answer in this request's language):"
        return content.rsplit(marker, 1)[-1].strip()[:6000]

    return {
        "HISTORY": [{**m, "content": request_only(m["content"])} for m in messages[:latest]]
        if latest is not None
        else [],
        "AVAILABLE_REFERENCE_IMAGES": reference_image_count,
        "ATTACHED_DOCUMENTS": any("<context>" in m["content"] for m in messages),
        "CURRENT_REQUEST": request_only(messages[latest]["content"]) if latest is not None else "",
    }


def planning_messages(messages, reference_image_count):
    snap = config.current()
    return [
        {
            "role": "system",
            "content": config.render(
                snap.texts["planner"], query_limit=snap.settings.limits.queries
            )
            + "\nAVAILABLE CAPABILITIES:\n"
            + json.dumps(catalog(), ensure_ascii=False),
        },
        {
            "role": "user",
            "content": json.dumps(
                planning_record(messages, reference_image_count), ensure_ascii=False
            ),
        },
    ]


class ReferenceEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_requested: bool
    prompt: str = Field(max_length=2500)
    aspect: Literal["source", "square", "landscape", "portrait"] = "source"


async def reference_edit(client, messages, image_count, trace):
    """Resolve edits before the broad planner can replace them with explanations."""
    prompt = config.current().texts.get("reference_edit")
    if not image_count or not prompt or not config.capability("image_generation"):
        return None
    from orchestrator import llm

    trace["counts"]["planning_calls"] += 1
    trace["limits"]["planning_calls"] += 1
    state = planning_record(messages, image_count)
    raw, _ = await llm(
        client,
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(state, ensure_ascii=False)},
        ],
        stage="planning",
        schema=ReferenceEdit.model_json_schema(),
    )
    intent = ReferenceEdit.model_validate_json(raw)
    trace["reference_edit_requested"] = intent.edit_requested
    if not intent.edit_requested:
        return None
    return Route(
        question=state["CURRENT_REQUEST"],
        task="media",
        format="media",
        uses_history=True,
        media=[
            {"kind": "image", "use_image": True, "aspect": intent.aspect, "prompt": intent.prompt}
        ],
        reason="The reference-image classifier selected an edit of the available image.",
    )


def selection(route):
    available = config.active_plugins()
    available_sources = config.sources()
    # A media label alone cannot execute anything. Preserve a text-only plan
    # when the model has not requested any media operation (e.g. prompt writing).
    if route.task == "media" and not route.media:
        route.task = "general"
        if route.format == "media":
            route.format = "prose"
    if route.task == "media":
        kinds = {
            "image_analysis" if item.kind == "analysis" else item.kind + "_generation"
            for item in route.media
        }
        if any(
            item.kind == "video"
            and not item.use_video
            and (item.sequence or item.seconds > 10 or item.scene_count > 1)
            for item in route.media
        ):
            kinds.add("video_composition")
        if any(item.speech_text for item in route.media):
            kinds.add("speech_generation")
        if any(item.music_prompt for item in route.media):
            kinds.add("music_generation")
        return sorted(p.id for p in available.values() if p.kind in kinds), [], []
    if route.task == "quotation" and "pim" in available_sources:
        route.sources = ["pim"]
    requested_sources = {q.source for q in route.queries if q.source in available_sources}
    web_plugin = next((p for p in available.values() if p.kind == "web_research"), None)
    requested_web = bool(route.web_queries) or bool(
        web_plugin and any(q.source == web_plugin.id for q in route.queries)
    )
    # Reconcile structured intent, not topic keywords: a requested read is research.
    if route.task == "general" and (requested_sources or requested_web):
        route.task = "research"
    if route.task == "general":
        return (
            sorted(
                k for k in route.plugins if k in available and available[k].kind == "instructions"
            ),
            [],
            [],
        )
    chosen = set(route.plugins) & set(available)
    # One canonical web capability; tolerate its ID in the shared query interface.
    web = next((p for p in available.values() if p.kind == "web_research"), None)
    if web:
        for q in route.queries:
            if q.source == web.id:
                route.web_queries.append(q.query)
        if route.web_queries:
            chosen.add(web.id)
    source_ids = (set(route.sources) | requested_sources) & set(available_sources)
    if route.task == "terraform":
        chosen.update(p.id for p in available.values() if p.kind == "terraform")
    # Source selection activates its owning plugin, but never all its sibling sources.
    chosen.update(p.id for p in available.values() if any(s.id in source_ids for s in p.sources))
    if route.task != "terraform":
        chosen = {k for k in chosen if available[k].kind != "terraform"}
    elif route.format != "hcl":
        raise ValueError("Terraform route must request HCL output")
    for p in available.values():
        if p.id in chosen and p.kind == "terraform":
            source_ids.add(config.current().options[p.id].repository_source)
    for _ in range(len(available)):
        added = {dep for k in chosen for dep in available[k].requires if dep in available}
        if added <= chosen:
            break
        chosen |= added
    rejected = sorted(
        (set(route.plugins) - set(available)) | (set(route.sources) - set(available_sources))
    )
    return sorted(chosen), sorted(source_ids), rejected


def reference_path(source, url):
    src = config.sources().get(source)
    if not src or src.kind != "git" or not src.accepts(url):
        return None
    prefix = src.repository_url + "/blob/"
    if not url.startswith(prefix):
        return None
    parts = urlparse(url).path.split("/blob/", 1)[-1].split("/", 1)
    return unquote(parts[1]) if len(parts) == 2 else None


class Evidence:
    def __init__(self, backend, trace):
        self.backend = backend
        self.trace = trace
        self.counts = trace["counts"]
        self.results = []
        self.candidates = {}
        self.seen = set()
        self.reads = set()
        self.batches = []
        self.read_results = []

    def refresh(self):
        balanced = [r for group in zip_longest(*self.batches) for r in group if r]
        unique = {}
        for row in [*self.read_results, *balanced]:
            unique.setdefault(row["url"], row)
        self.results = list(unique.values())

    def add(self, rows):
        self.batches.append(rows)
        for r in rows:
            source = r.get("source")
            path = reference_path(source, r.get("url", ""))
            if path:
                self.candidates[(source, path)] = {
                    "source": source,
                    "path": path,
                    "line": 1,
                    "text": r.get("title", ""),
                }
        self.refresh()

    async def bootstrap(self):
        for source, src in config.sources().items():
            if src.kind != "git":
                continue
            for path in src.entrypoints:
                self.candidates[(source, path)] = {
                    "source": source,
                    "path": path,
                    "line": 1,
                    "text": "Configured repository entrypoint",
                }
                await self.read([{"source": source, "path": path, "start_line": 1}])

    async def search(self, queries, limit, read_matches=False):
        for raw in queries[:limit]:
            q = Query.model_validate(raw) if isinstance(raw, dict) else raw
            key = (q.source, q.query.strip()[:200])
            if q.source not in config.sources() or key in self.seen:
                continue
            self.seen.add(key)
            self.counts["index_searches"] += 1
            found = await asyncio.to_thread(
                self.backend.search,
                key[1],
                q.source,
                config.current().settings.limits.knowledge_results,
                [key[1]],
            )
            self.add(found)
            if q.source in self.backend.REPOS:
                self.counts["repository_searches"] += 1
                try:
                    hits = await asyncio.to_thread(
                        self.backend.repo_search, q.source, key[1], "Bearer " + self.backend.TOKEN
                    )
                except (HTTPException, OSError, subprocess.SubprocessError) as exc:
                    self.trace.setdefault("tool_errors", []).append(
                        {
                            "operation": "repository_search",
                            "source": q.source,
                            "error": type(exc).__name__,
                        }
                    )
                    continue
                for hit in hits[:6]:
                    self.candidates[(q.source, hit["path"])] = {"source": q.source, **hit}
                if read_matches and hits:
                    await self.read(
                        [
                            {
                                "source": q.source,
                                "path": hits[0]["path"],
                                "start_line": max(1, int(hits[0]["line"]) - 30),
                            }
                        ]
                    )

    async def read(self, requests):
        limit = config.current().settings.limits.repository_reads
        for req in requests[:limit]:
            key = (req.get("source"), req.get("path"))
            start = req.get("start_line", 1)
            if not isinstance(start, int) or start < 1:
                continue
            if key not in self.candidates or (*key, start) in self.reads:
                continue
            if self.counts["repository_reads"] >= limit:
                break
            self.reads.add((*key, start))
            self.counts["repository_reads"] += 1
            try:
                item = await asyncio.to_thread(
                    self.backend.repo_file, *key, start, start + 299, "Bearer " + self.backend.TOKEN
                )
            except (HTTPException, OSError, subprocess.SubprocessError) as exc:
                self.trace.setdefault("tool_errors", []).append(
                    {
                        "operation": "repository_read",
                        "source": key[0],
                        "path": key[1],
                        "error": type(exc).__name__,
                    }
                )
                continue
            item.update(source=key[0], title=key[1], text=item.pop("content"))
            self.read_results.insert(0, item)
            self.refresh()

    def envelope(self):
        # Retain source identities and snippets separately from discovery hints.
        rows = list({r["url"]: r for r in self.results}.values())[:12]
        return {
            "sources": [
                {"url": r["url"], "title": r.get("title"), "text": r.get("text", "")[:2000]}
                for r in rows
            ],
            "repository_candidates": list(self.candidates.values())[-40:],
            "executed_queries": [{"source": s, "query": q} for s, q in sorted(self.seen)],
        }
