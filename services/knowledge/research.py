"""Bounded, audited discovery of public primary references, with actual live reads."""

import base64, concurrent.futures, hashlib, json, logging, re, threading, time, uuid
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, quote
from bs4 import BeautifulSoup
import runtime_config as config

log = logging.getLogger("uvicorn.error")
_cache = {}
_lock = threading.Lock()


def required(question):
    return bool(
        re.search(
            r"migrier|migrat|vergleich|empfehl|geeignet|automatis|unterstütz|support|installer|recherch|internet|welch.*(?:tool|werkzeug|lösung|produkt)",
            question,
            re.I,
        )
    )


def references(response):
    soup = BeautifulSoup(response.text, "html.parser")
    main = soup.find("main") or soup.find("article") or soup
    for x in main.select("nav,header,footer,aside,dialog,script,style"):
        x.decompose()
    origin = urlparse(str(response.url)).hostname
    out = []
    seen = set()
    for a in main.select("a[href]"):
        url = urljoin(str(response.url), a["href"])
        p = urlparse(url)
        host = p.hostname or ""
        if p.scheme != "https" or host == origin or not host:
            continue
        if any(
            x in host
            for x in (
                "linkedin.",
                "twitter.",
                "facebook.",
                "instagram.",
                "youtube.",
                "scf-content.git.",
            )
        ):
            continue
        if host in ("stackit.com", "www.stackit.com") and any(
            x in p.path for x in ("datenschutz", "impressum", "privacy", "imprint")
        ):
            continue
        if url in seen:
            continue
        seen.add(url)
        label = a.get_text(" ", strip=True)
        if host == "github.com" and len(p.path.strip("/").split("/")) >= 2:
            score = 8
        elif any(
            x in p.path.lower()
            for x in ("/documentation/", "/docs/", "cloud-config", "init-config")
        ):
            score = 5
        else:
            score = 1
        out.append({"url": url, "label": label, "priority": score})
    return sorted(out, key=lambda x: x["priority"], reverse=True)


def read(url, fetch, extract):
    now = time.time()
    with _lock:
        cached = _cache.get(url)
    if (
        cached
        and now - cached[0] < (config.options("web_research") or config.WebResearch()).cache_seconds
    ):
        return {**cached[1], "access_mode": "recent_fetch_cache"}
    p = urlparse(url)
    parts = p.path.strip("/").split("/")
    if p.hostname == "github.com" and len(parts) >= 2:
        owner, repo = parts[:2]
        if not re.fullmatch(r"[\w.-]+", owner) or not re.fullmatch(r"[\w.-]+", repo):
            raise ValueError("Invalid public repository")
        ref = parts[3] if len(parts) > 3 and parts[2] in ("blob", "tree") else "HEAD"
        commit = fetch(
            "https://api.github.com/repos/" + owner + "/" + repo + "/commits/" + quote(ref, safe="")
        ).json()["sha"]
        if len(parts) > 4 and parts[2] == "blob":
            path = "/".join(parts[4:])
            r = fetch(
                "https://raw.githubusercontent.com/"
                + owner
                + "/"
                + repo
                + "/"
                + commit
                + "/"
                + path
            )
            body = r.text
        else:
            d = fetch(
                "https://api.github.com/repos/" + owner + "/" + repo + "/readme?ref=" + commit
            ).json()
            path = d["path"]
            body = base64.b64decode(d["content"]).decode(errors="replace")
        result = {
            "title": owner + "/" + repo + " — " + path,
            "url": "https://github.com/" + owner + "/" + repo + "/blob/" + commit + "/" + path,
            "text": body[:16000],
            "source": "live_repository",
            "research_kind": "repository_file",
            "revision": commit,
            "accessed_at": datetime.now(timezone.utc).isoformat(),
            "access_mode": "live_fetch",
            "http_status": 200,
        }
    else:
        r = fetch(url)
        title, body = extract(r)
        if len(body.strip()) < 120:
            raise ValueError("No substantive document text")
        result = {
            "title": title,
            "url": str(r.url),
            "text": body[:16000],
            "source": "live_primary",
            "research_kind": "primary_document",
            "revision": "live public document",
            "accessed_at": datetime.now(timezone.utc).isoformat(),
            "access_mode": "live_fetch",
            "http_status": r.status_code,
        }
    with _lock:
        _cache[url] = (now, result)
    return result


def run(question, initial, fetch, extract, search, websearch, force=False):
    settings = config.options("web_research")
    if settings is None or (not force and not required(question)):
        return initial, None
    runid = uuid.uuid4().hex
    trace = {
        "id": runid,
        "at": datetime.now(timezone.utc).isoformat(),
        "search_performed": False,
        "requests": [],
        "limitations": [],
    }
    base = initial or search(question, None, 6)
    hits = []
    # Real public search is separate from reading known references; snippets alone are not full-page evidence.
    try:
        hits = websearch(question, include_public_fallback=False)
        trace.update(search_performed=True, search_result_urls=[x["url"] for x in hits])
    except Exception as e:
        trace["limitations"].append("Public search: " + type(e).__name__)
        hits = []
    documents = [
        x
        for x in base
        if x.get("source") in config.sources()
        and config.sources()[x.get("source")].kind in ("sitemap", "urls")
    ][: settings.discovery_documents]
    links = []
    updated = {}
    for item in documents:
        try:
            r = fetch(item["url"])
            title, body = extract(r)
            updated[item["url"]] = {
                **item,
                "title": title,
                "text": body[:7000],
                "research_kind": "discovery_document",
                "access_mode": "live_fetch",
                "accessed_at": datetime.now(timezone.utc).isoformat(),
                "http_status": r.status_code,
            }
            trace["requests"].append(
                {
                    "url": str(r.url),
                    "http_status": r.status_code,
                    "kind": "discovery_document",
                    "access_mode": "live_fetch",
                }
            )
            refs = references(r)
            # Select one primary reference per discovered product/helper before secondary references.
            for rank, link in enumerate(refs[:3]):
                links.append({**link, "round": rank, "discovered_from": item["url"]})
        except Exception as e:
            trace["requests"].append(
                {"url": item["url"], "status": "failed", "error": str(e)[:200]}
            )
    links.sort(key=lambda x: (x["round"], -x["priority"]))
    selected = []
    groups = {}
    seen = set()
    for item in links:
        p = urlparse(item["url"])
        key = (
            "/".join(p.path.strip("/").split("/")[:2]) if p.hostname == "github.com" else p.hostname
        )
        if item["url"] in seen or groups.get(key, 0) >= (1 if p.hostname == "github.com" else 2):
            continue
        seen.add(item["url"])
        groups[key] = groups.get(key, 0) + 1
        selected.append(item)
        if len(selected) >= settings.external_documents:
            break
    # Search-engine discoveries can supply additional evidence when no linked reference exists.
    if len(selected) < min(3, settings.external_documents):
        for hit in hits:
            if hit["url"] in seen:
                continue
            selected.append({"url": hit["url"], "discovered_from": "public_web_search"})
            seen.add(hit["url"])
            if len(selected) >= min(3, settings.external_documents):
                break
    external = []

    def one(item):
        try:
            data = read(item["url"], fetch, extract)
            data["discovered_from"] = item["discovered_from"]
            if item["discovered_from"] == "public_web_search":
                data["research_kind"] = "public_web_document"
            return data, {
                "requested_url": item["url"],
                "url": data["url"],
                "http_status": 200,
                "kind": data["research_kind"],
                "access_mode": data["access_mode"],
                "accessed_at": data["accessed_at"],
                "revision": data["revision"],
            }
        except Exception as e:
            return None, {"url": item["url"], "status": "failed", "error": str(e)[:200]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for data, event in pool.map(one, selected):
            trace["requests"].append(event)
            if data:
                external.append(data)
    if not external:
        trace["limitations"].append(
            "No linked manufacturer or repository source could be read; do not claim external confirmation."
        )
    # Retain relevant product evidence and make room for actual manufacturer/repository reads.
    result = (
        [updated.get(x["url"], x) for x in base[:3]]
        + external
        + [x for x in base[3:] if x["url"] not in updated]
    )
    dedup = []
    seen = set()
    for item in result:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        dedup.append(item)
        if len(dedup) >= 9:
            break
    log.info("PRIMARY_RESEARCH %s", json.dumps(trace, ensure_ascii=False))
    try:
        with open("/data/research-audit.jsonl", "a") as f:
            f.write(json.dumps(trace, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("Cannot append research audit")
    return dedup, trace
