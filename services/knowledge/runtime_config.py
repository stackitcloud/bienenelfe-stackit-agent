"""Declarative assistant bundles. No executable code is loaded from plugins.

A request uses one validated snapshot. Invalid edits retain the last good one.
Deployments publish complete immutable bundles through an atomic `current` link.
"""

import argparse, contextvars, hashlib, json, logging, os, re, threading
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

log = logging.getLogger("uvicorn.error")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Runtime(Strict):
    context_tokens: int = Field(16384, ge=4096, le=131072)
    safety_tokens: int = Field(256, ge=128, le=2048)
    deadline_seconds: int = Field(180, ge=10, le=300)
    upstream_timeout_seconds: int = Field(75, ge=5, le=180)
    direct_timeout_seconds: int = Field(600, ge=30, le=3600)
    media_deadline_seconds: int = Field(1200, ge=60, le=3600)
    source_poll_seconds: int = Field(30, ge=5, le=3600)
    source_retry_seconds: int = Field(3600, ge=60, le=86400)


class Limits(Strict):
    queries: int = Field(2, ge=1, le=4)
    knowledge_results: int = Field(6, ge=1, le=12)
    final_sources: int = Field(12, ge=1, le=16)
    generation_calls: int = Field(2, ge=1, le=2)
    history_turns: int = Field(4, ge=1, le=12)
    planning_tokens: int = Field(1800, ge=256, le=4096)
    knowledge_tokens: int = Field(3000, ge=256, le=8192)
    followup_queries: int = Field(2, ge=0, le=4)
    repository_reads: int = Field(6, ge=0, le=10)
    evidence_review: bool = True
    rewrite_tokens: int = Field(180, ge=50, le=1000)


class QueryExpansion(Strict):
    pattern: str
    terms: list[str] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid_pattern(self):
        re.compile(self.pattern)
        return self


class Reranking(Strict):
    enabled: bool = False
    candidates: int = Field(24, ge=8, le=40)
    excerpt_chars: int = Field(2400, ge=500, le=6000)
    timeout_seconds: int = Field(12, ge=2, le=30)


class Retrieval(Strict):
    stop_words: list[str] = Field(default_factory=list)
    query_expansions: list[QueryExpansion] = Field(default_factory=list)
    semantic_min_score: float = Field(0.30, ge=0, le=1)
    semantic_weight: float = Field(2, gt=0, le=10)
    fusion_k: int = Field(20, ge=1, le=100)
    semantic_candidates: int = Field(40, ge=4, le=100)
    reranker: Reranking = Field(default_factory=Reranking)
    excerpt_chars: int = Field(4500, ge=1000, le=6000)
    document_chars: int = Field(64000, ge=4000, le=128000)


class Prompts(Strict):
    planner: str
    answer: str
    repair: str
    request: str
    edit: str
    history: str
    history_ack: str
    search_queries: str
    quotation: str | None = None
    research_plan: str | None = None
    research: str | None = None
    media_prepare: str | None = None
    reference_edit: str | None = None
    image_plan: str | None = None


class Parameters(Strict):
    temperature: float = Field(0.1, ge=0, le=2)
    reasoning_effort: Literal["none", "low", "medium", "high"] = "low"
    max_tokens: int = Field(6500, ge=128, le=8192)


class Profile(Strict):
    aliases: list[str] = Field(default_factory=list, max_length=16)
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    mode: Literal["grounded", "direct"]
    enabled: bool = True
    plugins: list[str] = Field(default_factory=list)
    parameters: Parameters = Field(default_factory=Parameters)


class Source(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    kind: Literal["pim", "git", "sitemap", "urls"]
    enabled: bool = True
    url: str = ""
    urls: list[str] = Field(default_factory=list)
    languages: list[Literal["en", "de"]] = Field(default_factory=lambda: ["en", "de"])
    refresh_seconds: int = Field(3600, ge=60, le=604800)
    description: str = Field(default="", max_length=600)
    entrypoints: list[str] = Field(default_factory=list, max_length=3)
    ref: str = "HEAD"
    include_paths: list[str] = Field(default_factory=list)
    exclude_paths: list[str] = Field(default_factory=list)
    extensions: list[str] = Field(
        default_factory=lambda: [".md", ".mdx", ".rst", ".tf", ".tfvars", ".hcl"]
    )
    contract_paths: list[str] = Field(default_factory=list)
    pdf_hosts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_source(self):
        for path in self.entrypoints:
            if Path(path).is_absolute() or ".." in Path(path).parts or ".git" in Path(path).parts:
                raise ValueError("Unsafe repository entrypoint")
        urls = self.urls if self.kind == "urls" else [self.url]
        if not urls:
            raise ValueError("A source needs at least one URL")
        for url in urls:
            p = urlparse(url)
            if p.scheme != "https" or not p.hostname or p.username or p.password or p.fragment:
                raise ValueError(
                    "Source URLs must be public HTTPS URLs without credentials or fragments"
                )
        if self.kind == "git" and not re.fullmatch(
            r"https://github.com/[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", self.url
        ):
            raise ValueError("Git adapter supports public GitHub owner/repository URLs")
        if self.kind == "git" and (
            self.repository in (".", "..", "")
            or self.ref.startswith("-")
            or not re.fullmatch(r"[\w./-]+", self.ref)
        ):
            raise ValueError("Invalid git repository or ref")
        if self.kind == "pim" and (self.id != "pim" or self.url != "https://pim.api.stackit.cloud"):
            raise ValueError("PIM adapter expects the public STACKIT PIM API")
        if not self.languages or (self.kind == "pim" and "en" not in self.languages):
            raise ValueError("The PIM flavor adapter requires English catalog records")
        return self

    @property
    def repository(self):
        return self.url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")

    @property
    def repository_url(self):
        return self.url.rstrip("/").removesuffix(".git")

    def accepts(self, url):
        parsed = urlparse(url)
        path = parsed.path
        if parsed.hostname in self.pdf_hosts and path.lower().endswith(".pdf"):
            return True
        if self.kind == "git":
            if not url.startswith(self.repository_url + "/blob/"):
                return False
            path = "/" + "/".join(path.strip("/").split("/")[4:])
        else:
            roots = self.urls if self.kind == "urls" else [self.url]
            if not any(
                parsed.hostname == urlparse(root).hostname and path.startswith(urlparse(root).path)
                for root in roots
            ):
                return False
        return (
            not self.include_paths or any(path.startswith(p) for p in self.include_paths)
        ) and not any(path.startswith(p) for p in self.exclude_paths)


class Terraform(Strict):
    repository_source: str = "terraform"
    provider_version: Literal["0.123.0"] = "0.123.0"
    resources: int = Field(7, ge=1, le=7)
    data_sources: int = Field(3, ge=0, le=3)
    read_lines: int = Field(300, ge=20, le=300)
    excerpt_chars: int = Field(7000, ge=1000, le=16000)
    schema_description_chars: int = Field(220, ge=40, le=500)
    docs_excerpt_chars: int = Field(3500, ge=500, le=8000)
    repository_excerpt_chars: int = Field(1200, ge=500, le=8000)
    tokens: int = Field(6500, ge=512, le=8192)


class WebResearch(Strict):
    queries: int = Field(2, ge=1, le=4)
    hits_per_query: int = Field(6, ge=1, le=12)
    search_timeout_seconds: int = Field(18, ge=3, le=45)
    discovery_documents: int = Field(3, ge=0, le=3)
    external_documents: int = Field(5, ge=1, le=5)
    cache_seconds: int = Field(900, ge=0, le=86400)


class MediaGeneration(Strict):
    # Optional descriptive metadata; the media worker profile owns model selection.
    model: str | None = Field(None, min_length=1, max_length=200)
    reference_model: str | None = Field(None, max_length=200)


class VideoComposition(Strict):
    max_seconds: int = Field(60, ge=11, le=60)
    max_scenes: int = Field(8, ge=2, le=8)
    clip_seconds: int = Field(10, ge=1, le=10)
    fade_seconds: float = Field(0.5, gt=0, le=1)

    @model_validator(mode="after")
    def valid_timing(self):
        if self.fade_seconds >= self.clip_seconds:
            raise ValueError("A fade must be shorter than a clip")
        return self


class Plugin(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    kind: Literal[
        "knowledge",
        "instructions",
        "terraform",
        "web_research",
        "image_generation",
        "video_generation",
        "video_composition",
        "speech_generation",
        "music_generation",
        "image_analysis",
    ]
    enabled: bool = True
    requires: list[str] = Field(default_factory=list)
    description: str = Field(default="", max_length=1000)
    planning_prompt: str | None = None
    prompt: str | None = None
    sources: list[Source] = Field(default_factory=list)
    options: dict = Field(default_factory=dict)


class Progress(Strict):
    enabled: bool = True
    heartbeat_seconds: int = Field(15, ge=5, le=60)
    messages: dict[str, str] = Field(
        default_factory=lambda: {
            "accepted": "I have received your request and am starting work.",
            "planning": "I am clarifying the task and selecting tools where needed.",
            "retrieval": "I am reading the specialist sources selected for this task.",
            "web": "I am researching the web and reading original sources.",
            "evidence": "I am preparing {count} sources for the answer.",
            "generating": "I am writing the answer and checking the prerequisites.",
            "validating": "I am validating the generated Terraform code with OpenTofu.",
            "repairing": "Validation reported issues; I am attempting a bounded correction.",
            "waiting": "Still working: {phase} Elapsed: {seconds} seconds.",
            "completed": "Processing is complete.",
            "draft": "Processing is complete; the code is marked as a draft.",
            "failed": "Processing could not be completed.",
            "media": "{state}",
        }
    )

    @model_validator(mode="after")
    def valid_messages(self):
        import string

        allowed = {
            "accepted": set(),
            "planning": set(),
            "retrieval": set(),
            "web": set(),
            "evidence": {"count"},
            "media": {"state"},
            "generating": set(),
            "validating": set(),
            "repairing": set(),
            "waiting": {"phase", "seconds"},
            "completed": set(),
            "draft": set(),
            "failed": set(),
        }
        # Preserve compatibility with existing schema-v2 bundles during code upgrades.
        self.messages.setdefault("media", "{state}")
        if set(self.messages) != set(allowed):
            raise ValueError("Progress messages must define all supported phases")
        for stage, message in self.messages.items():
            if not 1 <= len(message) <= 500:
                raise ValueError("Progress message length must be 1..500")
            for _, field, spec, conversion in string.Formatter().parse(message):
                if field is not None and (field not in allowed[stage] or spec or conversion):
                    raise ValueError("Unsupported progress message placeholder")
        return self


class Settings(Strict):
    schema_version: Literal[2]
    default_profile: str
    backend_model: str = Field(min_length=1, max_length=100)
    runtime: Runtime = Field(default_factory=Runtime)
    limits: Limits = Field(default_factory=Limits)
    retrieval: Retrieval = Field(default_factory=Retrieval)
    progress: Progress = Field(default_factory=Progress)
    prompts: Prompts


@dataclass(frozen=True)
class Snapshot:
    version: str
    root: Path
    settings: Settings
    profiles: dict
    plugins: dict
    texts: dict
    plugin_texts: dict
    options: dict

    def resolve_profile(self, model):
        if not isinstance(model, str):
            return None
        return self.profiles.get(model) or next(
            (p for p in self.profiles.values() if model in p.aliases), None
        )

    def active_plugins(self, profile=None):
        p = self.profiles[profile or self.settings.default_profile]
        return {
            k: v
            for k, v in self.plugins.items()
            if v.enabled and ("*" in p.plugins or k in p.plugins)
        }

    def capability(self, kind, profile=None):
        return next((p for p in self.active_plugins(profile).values() if p.kind == kind), None)

    def sources(self, profile=None):
        plugins = (
            self.active_plugins(profile).values()
            if profile
            else [
                p
                for p in self.plugins.values()
                if p.enabled and any(p.id in self.active_plugins(key) for key in self.profiles)
            ]
        )
        return {s.id: s for p in plugins for s in p.sources if s.enabled}

    def public(self):
        return {
            "schema_version": self.settings.schema_version,
            "version": self.version,
            "default_profile": self.settings.default_profile,
            "backend_model": self.settings.backend_model,
            "profiles": [p.model_dump() for p in self.profiles.values()],
            "plugins": [
                {
                    **p.model_dump(),
                    "active_profiles": [k for k in self.profiles if p.id in self.active_plugins(k)],
                }
                for p in self.plugins.values()
            ],
            "sources": list(self.sources()),
            "limits": self.settings.limits.model_dump(),
            "runtime": self.settings.runtime.model_dump(),
            "progress": self.settings.progress.model_dump(),
            "retrieval": self.settings.retrieval.model_dump(),
        }


def render(template, **values):
    return re.sub(
        r"\{\{([a-z_]+)\}\}", lambda m: str(values[m[1]]) if m[1] in values else m[0], template
    )


def load_bundle(path):
    root = Path(path).resolve()
    files = sorted(
        [
            *root.glob("*.yaml"),
            *root.glob("profiles/*.yaml"),
            *root.glob("prompts/*.md"),
            *root.glob("plugins/**/*.yaml"),
            *root.glob("plugins/**/*.md"),
        ]
    )
    total = 0
    raw = {}
    digest = hashlib.sha256()
    for file in files:
        if not file.resolve().is_relative_to(root) or file.is_symlink():
            raise ValueError("Configuration files cannot escape the bundle")
        data = file.read_bytes()
        total += len(data)
        if len(data) > 128000 or total > 2000000:
            raise ValueError("Configuration bundle is too large")
        relative = file.relative_to(root).as_posix()
        raw[relative] = data
        digest.update(relative.encode() + b"\0" + data + b"\0")

    class UniqueLoader(yaml.SafeLoader):
        pass

    def unique_mapping(loader, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in mapping:
                raise ValueError("Duplicate YAML key: " + str(key))
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)

    def document(name):
        if name not in raw:
            raise ValueError("Missing configuration file: " + name)
        return yaml.load(raw[name], Loader=UniqueLoader)

    def text(name):
        if name not in raw:
            raise ValueError("Missing prompt file: " + name)
        value = raw[name].decode().strip()
        if not value:
            raise ValueError("Prompt cannot be empty: " + name)
        return value

    settings = Settings.model_validate(document("assistant.yaml"))
    profiles = {}
    plugins = {}
    plugin_texts = {}
    options = {}
    profile_ids = set()
    for name in raw:
        if name.startswith("profiles/") and name.endswith(".yaml"):
            p = Profile.model_validate(document(name))
            if p.id in profile_ids:
                raise ValueError("Duplicate profile: " + p.id)
            profile_ids.add(p.id)
            if p.enabled:
                profiles[p.id] = p
        if name.startswith("plugins/") and name.endswith("/plugin.yaml"):
            p = Plugin.model_validate(document(name))
            if p.id in plugins:
                raise ValueError("Duplicate plugin: " + p.id)
            if name != f"plugins/{p.id}/plugin.yaml":
                raise ValueError("Plugin directory must match its id: " + p.id)
            if p.kind != "knowledge" and p.sources:
                raise ValueError("Only knowledge plugins can declare sources")
            if p.kind in ("knowledge", "instructions") and p.options:
                raise ValueError("Unknown options for plugin: " + p.id)
            plugins[p.id] = p
            if p.prompt:
                plugin_texts[p.id] = text((Path(name).parent / p.prompt).as_posix())
            if p.planning_prompt:
                plugin_texts[p.id + ":planning"] = text(
                    (Path(name).parent / p.planning_prompt).as_posix()
                )
            if p.kind == "instructions" and not p.prompt:
                raise ValueError("Instruction plugin needs a prompt")
            if p.kind == "terraform":
                options[p.id] = Terraform.model_validate(p.options)
            if p.kind == "video_composition":
                if not p.planning_prompt or not settings.prompts.media_prepare:
                    raise ValueError(
                        "Video composition requires scene and media preparation prompts"
                    )
                options[p.id] = VideoComposition.model_validate(p.options)
            if p.kind == "web_research":
                options[p.id] = WebResearch.model_validate(p.options)
            if p.kind in (
                "image_generation",
                "video_generation",
                "image_analysis",
                "speech_generation",
                "music_generation",
            ):
                options[p.id] = MediaGeneration.model_validate(p.options)
    identifiers = set(profile_ids)
    for profile in profiles.values():
        for alias in profile.aliases:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", alias):
                raise ValueError("Invalid profile alias: " + alias)
            if alias in identifiers:
                raise ValueError("Duplicate profile alias: " + alias)
            identifiers.add(alias)
    if settings.default_profile not in profiles:
        raise ValueError("Default profile does not exist or is disabled")
    sources = [s for p in plugins.values() for s in p.sources]
    if len({s.id for s in sources}) != len(sources):
        raise ValueError("Source ids must be unique")
    repos = [s.repository for s in sources if s.kind == "git"]
    if len(set(repos)) != len(repos):
        raise ValueError("Git repository directory names must be unique")
    texts = {k: text(v) for k, v in settings.prompts.model_dump().items() if v}
    allowed = {
        "planner": {"resource_limit", "data_limit", "query_limit", "source_ids"},
        "answer": {"assistant_name"},
        "repair": {"diagnostics"},
        "request": {"question", "edit_context"},
        "edit": {"previous_code"},
        "history": {"history"},
        "history_ack": set(),
        "search_queries": set(),
        "research": {"query_limit", "read_limit"},
        "research_plan": {"query_limit"},
        "quotation": set(),
        "media_prepare": set(),
        "reference_edit": set(),
        "image_plan": set(),
    }
    for name, value in texts.items():
        unknown = set(re.findall(r"\{\{([A-Za-z_]\w*)\}\}", value)) - allowed[name]
        if unknown:
            raise ValueError(
                "Unknown prompt placeholder in " + name + ": " + ", ".join(sorted(unknown))
            )
    for key, value in plugin_texts.items():
        plugin = plugins[key.split(":")[0]]
        variables = (
            {"resource_limit", "data_limit", "query_limit", "source_ids"}
            if key.endswith(":planning")
            else {"assistant_name"}
            | ({"provider_version"} if plugin.kind == "terraform" else set())
        )
        if set(re.findall(r"\{\{([A-Za-z_]\w*)\}\}", value)) - variables:
            raise ValueError("Unknown plugin prompt placeholder: " + key)
    snap = Snapshot(
        digest.hexdigest(), root, settings, profiles, plugins, texts, plugin_texts, options
    )
    for profile in profiles.values():
        if profile.mode == "direct" and profile.plugins:
            raise ValueError("Direct model profiles cannot activate plugins")
        if any(x != "*" and x not in plugins for x in profile.plugins):
            raise ValueError("Profile references an unknown plugin: " + profile.id)
        active = snap.active_plugins(profile.id)
        for p in active.values():
            if any(dep not in active for dep in p.requires):
                raise ValueError("Unsatisfied plugin dependency: " + p.id)
        for kind in (
            "terraform",
            "web_research",
            "image_generation",
            "video_generation",
            "video_composition",
            "speech_generation",
            "music_generation",
            "image_analysis",
        ):
            if sum(p.kind == kind for p in active.values()) > 1:
                raise ValueError("Only one " + kind + " adapter is allowed per profile")
        tf = snap.capability("terraform", profile.id)
        if tf and (
            options[tf.id].repository_source not in snap.sources(profile.id)
            or snap.sources(profile.id)[options[tf.id].repository_source].kind != "git"
        ):
            raise ValueError("Terraform plugin requires an enabled repository source")
        if (
            profile.parameters.max_tokens + settings.runtime.safety_tokens
            >= settings.runtime.context_tokens
        ):
            raise ValueError("Profile answer budget must leave room for its input")
    return snap


_scope = contextvars.ContextVar("assistant_config_scope", default=None)


class Registry:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()
        self.good = None
        self.error = None
        self.signature = None

    def current(self):
        with self.lock:
            try:
                pointer = self.root / "current"
                root = (
                    pointer if pointer.exists() or pointer.is_symlink() else self.root
                ).resolve()
                if not root.is_relative_to(self.root.resolve()):
                    raise ValueError("Configuration pointer escapes the configuration directory")
                files = sorted(
                    [
                        *root.glob("*.yaml"),
                        *root.glob("profiles/*.yaml"),
                        *root.glob("prompts/*.md"),
                        *root.glob("plugins/**/*.yaml"),
                        *root.glob("plugins/**/*.md"),
                    ]
                )
                signature = (
                    str(root),
                    tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files),
                )
                if self.good and signature == self.signature:
                    return self.good
                self.signature = signature
                candidate = load_bundle(root)
                if not self.good or candidate.version != self.good.version:
                    self.good = candidate
                    log.info("Assistant configuration activated: %s", candidate.version)
                self.error = None
            except Exception as exc:
                self.error = (
                    json.dumps(
                        exc.errors(include_input=False, include_context=False, include_url=False),
                        ensure_ascii=False,
                    )
                    if isinstance(exc, ValidationError)
                    else str(exc)
                )[:2000]
                if self.good is None:
                    raise ValueError("No valid assistant configuration: " + self.error) from exc
                log.warning(
                    "Rejected assistant configuration; using %s: %s", self.good.version, self.error
                )
            return self.good


registry = Registry(os.environ.get("ASSISTANT_CONFIG_DIR", "/config"))


def current():
    return _scope.get()[0] if _scope.get() else registry.current()


def profile_id():
    return (
        (_scope.get()[1] or current().settings.default_profile)
        if _scope.get()
        else current().settings.default_profile
    )


def profile():
    return current().profiles[profile_id()]


_selection = contextvars.ContextVar("assistant_tool_selection", default=None)


def active_plugins():
    available = current().active_plugins(profile_id())
    chosen = _selection.get()
    return available if chosen is None else {k: p for k, p in available.items() if k in chosen[0]}


def sources():
    available = current().sources(profile_id() if _scope.get() and _scope.get()[1] else None)
    chosen = _selection.get()
    return available if chosen is None else {k: s for k, s in available.items() if k in chosen[1]}


def capability(kind):
    return next((p for p in active_plugins().values() if p.kind == kind), None)


@contextmanager
def select(plugins, source_ids):
    # Intersect with the current scope: nested calls cannot regain permissions.
    chosen = set(plugins) & set(active_plugins())
    allowed = {
        s.id for p in active_plugins().values() if p.id in chosen for s in p.sources if s.enabled
    }
    token = _selection.set((frozenset(chosen), frozenset(source_ids) & set(sources()) & allowed))
    try:
        yield
    finally:
        _selection.reset(token)


def options(kind):
    p = capability(kind)
    return current().options[p.id] if p else None


@contextmanager
def bind(snapshot, profile=None):
    token = _scope.set(
        (snapshot, profile if profile is not None else snapshot.settings.default_profile)
    )
    selection = _selection.set(None)
    try:
        yield snapshot
    finally:
        _selection.reset(selection)
        _scope.reset(token)


class Repositories(Mapping):
    def _items(self):
        return {key: s.repository for key, s in sources().items() if s.kind == "git"}

    def __getitem__(self, key):
        return self._items()[key]

    def __iter__(self):
        return iter(self._items())

    def __len__(self):
        return len(self._items())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check"])
    parser.add_argument("path")
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    try:
        snapshot = load_bundle(args.path)
        if args.online:
            import urllib.request

            with urllib.request.urlopen("http://kolibri:8000/v1/models", timeout=10) as response:
                models = json.load(response)
            if snapshot.settings.backend_model not in {row["id"] for row in models["data"]}:
                raise ValueError("Configured base model is not loaded by the inference server")
            with urllib.request.urlopen("http://kolibri:8000/slots", timeout=10) as response:
                slots = json.load(response)
            if not slots or snapshot.settings.runtime.context_tokens > min(
                row["n_ctx"] for row in slots
            ):
                raise ValueError(
                    "Configured context exceeds the running inference server capacity; update the server first"
                )
        print(json.dumps(snapshot.public(), ensure_ascii=False, indent=2))
    except ValidationError as exc:
        raise SystemExit(
            json.dumps(
                exc.errors(include_input=False, include_context=False, include_url=False),
                ensure_ascii=False,
            )
        )
