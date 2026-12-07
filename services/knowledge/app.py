"""Public STACKIT source index and grounded OpenAI-compatible inference gateway."""

import asyncio, concurrent.futures, hashlib, io, json, logging, os, re, socket, sqlite3, subprocess, threading, time
from pathlib import Path
from urllib.parse import urlparse, urljoin
import ipaddress
from functools import lru_cache
from datetime import datetime, timezone
import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from pypdf import PdfReader
from context_budget import fit_context
import sys
import runtime_config as config
from ranking import rank as rank_candidates
from passages import excerpt as select_excerpt
from orchestrator import complete as bounded_complete
from research import run as primary_research

DATA = Path("/data")
DATA.mkdir(exist_ok=True)
TOKEN = os.environ["SERVICE_TOKEN"]
DB = DATA / "knowledge.db"
app = FastAPI(title="STACKIT public knowledge", version="1.0.0")
log = logging.getLogger("uvicorn.error")
REPOS = config.Repositories()
lock = threading.Lock()


def db():
    c = sqlite3.connect(DB, timeout=60)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


with db() as c:
    c.executescript(
        'CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, source TEXT,url TEXT,title TEXT,revision TEXT, fetched REAL,body TEXT); CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(id UNINDEXED,source UNINDEXED,url UNINDEXED,title,body, tokenize="unicode61 remove_diacritics 2"); CREATE TABLE IF NOT EXISTS sync (source TEXT PRIMARY KEY,status TEXT,updated REAL,detail TEXT); CREATE TABLE IF NOT EXISTS skus(language TEXT,id TEXT,record TEXT,PRIMARY KEY(language,id));'
    )


def authorized(authorization):
    if authorization != "Bearer " + TOKEN:
        raise HTTPException(401, "Authentication required")


def status(source, state, detail=""):
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO sync VALUES (?,?,?,?)",
            (source, state, time.time(), str(detail)[:1500]),
        )


def put(source, url, title, body, revision="published"):
    body = body.strip()
    if len(body) < 100:
        return
    canonical = re.sub(r"(/blob/)[0-9a-f]{40}/", r"\1REF/", url)
    ident = hashlib.sha256(canonical.encode()).hexdigest()
    with lock, db() as c:
        owner = c.execute("SELECT source FROM documents WHERE id=?", (ident,)).fetchone()
        if owner and owner[0] != source:
            ident = hashlib.sha256((source + "\0" + canonical).encode()).hexdigest()
        old = c.execute("SELECT revision,body FROM documents WHERE id=?", (ident,)).fetchone()
        if old and old == (revision, body):
            return
        c.execute(
            "INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?)",
            (ident, source, url, title, revision, time.time(), body),
        )
        if old:
            c.execute("DELETE FROM chunks WHERE id=?", (ident,))
        for start in range(0, len(body), 2200):
            c.execute(
                "INSERT INTO chunks VALUES (?,?,?,?,?)",
                (ident, source, url, title, body[start : start + 2800]),
            )


def public_url(url):
    p = urlparse(url)
    if p.scheme not in ("http", "https") or p.username or p.password:
        raise ValueError("Public HTTP(S) URLs only")
    for item in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80)):
        if not ipaddress.ip_address(item[4][0]).is_global:
            raise ValueError("Private destinations forbidden")
    return url


def fetch(url):
    for _ in range(5):
        public_url(url)
        with httpx.Client(
            timeout=35,
            follow_redirects=False,
            headers={"User-Agent": "Bienenelfe-STACKIT-Knowledge/1.0"},
        ) as h:
            r = h.get(url)
        if r.is_redirect:
            url = urljoin(url, r.headers["location"])
            continue
        r.raise_for_status()
        if len(r.content) > 25_000_000:
            raise ValueError("Document too large")
        return r
    raise ValueError("Too many redirects")


def extract(r):
    if "application/pdf" in r.headers.get("content-type", "") or str(r.url).lower().endswith(
        ".pdf"
    ):
        pdf = PdfReader(io.BytesIO(r.content))
        return str(r.url).rsplit("/", 1)[-1], "\n".join(
            f"Page {i + 1}\n{p.extract_text()}" for i, p in enumerate(pdf.pages)
        )
    s = BeautifulSoup(r.text, "html.parser")
    title = s.title.get_text(" ", strip=True) if s.title else str(r.url)
    for n in s.select("script,style,nav,header,footer,aside"):
        n.decompose()
    main = s.select_one("main") or s.select_one("article") or s
    return title, main.get_text("\n", strip=True)


def index_page(source, url):
    try:
        r = fetch(url)
        if "application/pdf" in r.headers.get("content-type", "") or str(r.url).lower().endswith(
            ".pdf"
        ):
            for i, page in enumerate(PdfReader(io.BytesIO(r.content)).pages):
                put(
                    source,
                    str(r.url) + "#page=" + str(i + 1),
                    str(r.url).rsplit("/", 1)[-1] + " Seite " + str(i + 1),
                    page.extract_text() or "",
                    hashlib.sha256(r.content).hexdigest(),
                )
        else:
            title, body = extract(r)
            put(source, str(r.url), title, body, hashlib.sha256(r.content).hexdigest())
        return True
    except Exception as e:
        log.warning("Fetch failed %s: %s", url, e)
        return False


def pim(source):
    for lang in source.languages:
        for kind in ["skus", "products", "categories"]:
            cursor = None
            seen = set()
            records = []
            while True:
                params = {"pageSize": 100, "language": lang}
                if cursor:
                    params["cursor"] = cursor
                r = httpx.get(source.url + "/v2/" + kind, params=params, timeout=60)
                r.raise_for_status()
                d = r.json()
                rows = d.get("data", [])
                if not rows:
                    break
                records.extend(rows)
                nxt = d.get("meta", {}).get("nextCursor")
                if not nxt:
                    break
                if nxt in seen:
                    raise ValueError("Repeated non-empty PIM cursor")
                seen.add(nxt)
                cursor = nxt
            (DATA / f"pim-{kind}-{lang}.json").write_text(json.dumps(records, ensure_ascii=False))
            if kind == "skus":
                with db() as c:
                    c.execute("DELETE FROM skus WHERE language=?", (lang,))
                    c.executemany(
                        "INSERT INTO skus VALUES (?,?,?)",
                        [(lang, str(x["id"]), json.dumps(x, ensure_ascii=False)) for x in records],
                    )
                for row in records:
                    put(
                        source.id,
                        source.url + "/v2/skus/" + str(row["id"]) + "?language=" + lang,
                        str(row.get("title") or row.get("name")),
                        json.dumps(row, ensure_ascii=False, indent=2),
                        str(row.get("version", "v2")),
                    )
    status(source.id, "ready", "Configured language catalog; raw price and unit fields preserved")


def repository(source):
    key = source.id
    repo = source.repository
    path = DATA / "repos" / repo
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        subprocess.run(
            ["git", "clone", "--depth", "1", source.repository_url + ".git", str(path)],
            check=True,
            capture_output=True,
            timeout=300,
        )
    subprocess.run(
        ["git", "-C", str(path), "remote", "set-url", "origin", source.repository_url + ".git"],
        check=True,
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        ["git", "-C", str(path), "fetch", "--depth", "1", "origin", source.ref],
        check=True,
        capture_output=True,
        timeout=300,
    )
    subprocess.run(
        ["git", "-C", str(path), "reset", "--hard", "FETCH_HEAD"],
        check=True,
        capture_output=True,
        timeout=60,
    )
    rev = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    count = 0
    for f in path.rglob("*"):
        if not f.is_file() or ".git" in f.parts or f.stat().st_size > 500000:
            continue
        rel = f.relative_to(path).as_posix()
        # Documentation, usage examples and Terraform module source. Complete clone supports exact code retrieval.
        if f.suffix.lower() not in source.extensions:
            continue
        url = f"{source.repository_url}/blob/{rev}/{rel}"
        if not source.accepts(url):
            continue
        body = f.read_text(errors="replace")
        put(key, url, rel, body, "development commit " + rev)
        count += 1
    status(key, "ready", f"{count} documents; development commit {rev}")


def sitemap(url):
    r = fetch(url)
    s = BeautifulSoup(r.content, "xml")
    locs = [n.text for n in s.find_all("loc")]
    if s.find("sitemapindex"):
        result = []
        for loc in locs:
            result += sitemap(loc)
        return result
    return locs


def website(source):
    key = source.id
    root = source.url.rstrip("/")
    urls = []
    for name in ["/sitemap-index.xml", "/sitemap.xml", "/sitemap_index.xml"]:
        try:
            urls = sitemap(root + name)
            break
        except Exception:
            continue
    if not urls:
        raise ValueError("No sitemap discovered")
    urls = [u for u in urls if source.accepts(u)]
    ok = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for done in pool.map(lambda u: index_page(key, u), urls):
            ok += int(done)
    # Contracts and certificates include linked PDFs, also on Contentstack.
    if source.contract_paths:
        links = set()
        for seed in [root + path for path in source.contract_paths]:
            r = fetch(seed)
            s = BeautifulSoup(r.text, "html.parser")
            index_page(key, seed)
            for a in s.select("a[href]"):
                u = urljoin(seed, a["href"])
                if ".pdf" in u.lower() and urlparse(u).hostname in source.pdf_hosts:
                    links.add(u)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda u: index_page(key, u), links))
        ok += len(links)
    status(
        key,
        "ready" if ok >= len(urls) else "partial",
        f"{ok}/{len(urls)} sitemap documents processed (plus linked contracts when applicable)",
    )


def sync_one(key, fun):
    status(key, "syncing")
    try:
        fun()
    except Exception as e:
        status(key, "error", e)
        log.exception("Sync %s", key)


def sync_source(snapshot, source):
    with config.bind(snapshot, ""):
        if source.kind == "pim":
            pim(source)
        elif source.kind == "git":
            repository(source)
        elif source.kind == "sitemap":
            website(source)
        elif source.kind == "urls":
            count = sum(index_page(source.id, url) for url in source.urls if source.accepts(url))
            status(
                source.id,
                "ready" if count == len(source.urls) else "partial",
                f"{count}/{len(source.urls)} configured public URLs processed",
            )


def sync_loop():
    signatures_path = DATA / "source-config-signatures.json"
    signatures = json.loads(signatures_path.read_text()) if signatures_path.exists() else None
    while True:
        try:
            snapshot = config.registry.current()
            sources = snapshot.sources()
            now = time.time()
            with db() as c:
                previous = {
                    r[0]: (r[1], r[2]) for r in c.execute("SELECT source,status,updated FROM sync")
                }
            current_signatures = {
                key: hashlib.sha256(
                    source.model_dump_json(exclude={"description", "entrypoints"}).encode()
                ).hexdigest()
                for key, source in sources.items()
            }
            if signatures is None:
                signatures = {
                    key: value for key, value in current_signatures.items() if key in previous
                }
            due = [
                source
                for key, source in sources.items()
                if signatures.get(key) != current_signatures[key]
                or key not in previous
                or now - previous[key][1] >= source.refresh_seconds
                or (
                    previous[key][0] in ("error", "partial")
                    and now - previous[key][1] >= snapshot.settings.runtime.source_retry_seconds
                )
            ]
            signatures.update(current_signatures)
            temporary = signatures_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(signatures))
            temporary.replace(signatures_path)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(
                    pool.map(
                        lambda source: sync_one(source.id, lambda: sync_source(snapshot, source)),
                        due,
                    )
                )
            delay = snapshot.settings.runtime.source_poll_seconds
        except Exception:
            log.exception("Source synchronization configuration")
            delay = 30
        time.sleep(delay)


@app.on_event("startup")
def startup():
    config.registry.current()
    with db() as c:
        for ident, url, source in c.execute("SELECT id,url,source FROM documents").fetchall():
            canonical = re.sub(r"(/blob/)[0-9a-f]{40}/", r"\1REF/", url)
            if ident not in {
                hashlib.sha256(canonical.encode()).hexdigest(),
                hashlib.sha256((source + "\0" + canonical).encode()).hexdigest(),
            }:
                c.execute("DELETE FROM chunks WHERE id=?", (ident,))
                c.execute("DELETE FROM documents WHERE id=?", (ident,))
    if os.environ.get("DISABLE_SOURCE_SYNC") != "1":
        threading.Thread(target=sync_loop, daemon=True).start()


def query_terms(query):
    terms = [
        t
        for t in re.findall(r"[\w-]+", query.lower())
        if t not in config.current().settings.retrieval.stop_words and len(t) > 2
    ]
    for expansion in config.current().settings.retrieval.query_expansions:
        pattern, words = expansion.pattern, expansion.terms
        if re.search(pattern, query, re.I):
            terms.extend(words)
    return list(dict.fromkeys(terms))[:30]


def lexical_search(query, source=None, limit=8):
    active = config.sources()
    if not active or (source and source not in active):
        return []
    exact = re.search(r"\b(?:[a-z]\d+\.\d+[a-z]?\.[a-z]\d+|ST-\d+)\b", query, re.I)
    if source == "pim" and exact:
        with db() as c:
            rows = c.execute(
                "SELECT id,record,language FROM skus WHERE record LIKE ? ORDER BY language=? DESC LIMIT ?",
                ("%" + exact.group() + "%", "en", limit),
            ).fetchall()
        if rows:
            return [
                {
                    "id": x[0],
                    "source": "pim",
                    "url": "https://pim.api.stackit.cloud/v2/skus/" + x[0] + "?language=" + x[2],
                    "title": json.loads(x[1]).get("title") or json.loads(x[1]).get("name"),
                    "text": x[1],
                    "revision": str(json.loads(x[1]).get("version", "v2")),
                }
                for x in rows
            ]
    if source == "framework" and re.search(r"contribut|beitrag|beitragen|mitmachen", query, re.I):
        with db() as c:
            rows = c.execute(
                "SELECT id,source,url,title,body,revision,fetched FROM documents WHERE source='framework' AND (url LIKE '%getting-started-contributor/' OR url LIKE '%howto-contributor-setup/' OR url LIKE '%howto-asset-integration/') ORDER BY url LIMIT ?",
                (limit,),
            ).fetchall()
        if rows:
            return [
                {
                    "id": x[0],
                    "source": x[1],
                    "url": x[2],
                    "title": x[3],
                    "text": x[4][:7500],
                    "revision": "published contributor guide",
                    "retrieved_at": datetime.fromtimestamp(x[6], timezone.utc).isoformat(),
                }
                for x in rows
            ]
    terms = query_terms(query)
    if not terms:
        return []
    expr = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
    with db() as c:
        clause = " AND source IN (" + ",".join("?" for _ in active) + ")"
        args = [expr, *active]
        if source:
            clause += " AND source=?"
            args.append(source)
        args.append(limit * 3)
        rows = c.execute(
            "SELECT id,source,url,title,body,bm25(chunks,0,0,0,5,1) rank FROM chunks WHERE chunks MATCH ?"
            + clause
            + " ORDER BY rank * CASE WHEN lower(title) LIKE '%changelog%' OR lower(title) LIKE '%testdata%' THEN 0.1 WHEN title LIKE 'docs/%' THEN 2 WHEN lower(title) LIKE '%readme%' THEN 1.5 ELSE 1 END LIMIT ?",
            args,
        ).fetchall()
    result = []
    seen = set()
    for row in rows:
        if row[0] in seen:
            continue
        seen.add(row[0])
        item = dict(zip(["id", "source", "url", "title", "text", "score"], row))
        if not active[item["source"]].accepts(item["url"]):
            continue
        with db() as c:
            meta = c.execute(
                "SELECT revision,fetched FROM documents WHERE id=?", (row[0],)
            ).fetchone()
        if meta:
            item.update(
                revision=(
                    "published web document" if re.fullmatch(r"[0-9a-f]{64}", meta[0]) else meta[0]
                ),
                content_sha256=(meta[0] if re.fullmatch(r"[0-9a-f]{64}", meta[0]) else None),
                retrieved_at=datetime.fromtimestamp(meta[1], timezone.utc).isoformat(),
            )
        result.append(item)
        if len(result) >= limit:
            break
    return result


def search_variants(query):
    return cached_search_variants(query, config.current().version)


@lru_cache(maxsize=512)
def cached_search_variants(query, version):
    if len(query.split()) < 6:
        return (query,)
    try:
        r = httpx.post(
            "http://kolibri:8000/v1/chat/completions",
            json={
                "model": config.current().settings.backend_model,
                "messages": [
                    {"role": "system", "content": config.current().texts["search_queries"]},
                    {"role": "user", "content": query[:4000]},
                ],
                "reasoning_effort": "none",
                "temperature": 0,
                "max_tokens": config.current().settings.limits.rewrite_tokens,
                "response_format": {"type": "json_object"},
            },
            timeout=45,
        )
        r.raise_for_status()
        data = json.loads(r.json()["choices"][0]["message"]["content"])
        variants = [
            x.strip()[:220] for x in data.get("queries", []) if isinstance(x, str) and x.strip()
        ]
        concept_query = " ".join(
            x.terms[0]
            for x in config.current().settings.retrieval.query_expansions
            if re.search(x.pattern, query, re.I)
        )
        return tuple(
            dict.fromkeys(
                [
                    query,
                    *([concept_query] if len(concept_query.split()) >= 2 else []),
                    *variants[:3],
                ]
            )
        )
    except Exception as e:
        log.info("Query rewriting unavailable: %s", type(e).__name__)
        return (query,)


def referenced_assets(results, limit):
    """Resolve document titles cited in retrieved framework overviews to their original assets."""
    framework = [x for x in results if x["source"] == "framework"]
    if not framework:
        return results[:limit]
    with db() as c:
        texts = [
            c.execute("SELECT body FROM documents WHERE id=?", (x["id"],))
            .fetchone()[0][:16000]
            .lower()
            for x in framework
        ]
        candidates = c.execute(
            "SELECT id,url,title,body,revision,fetched FROM documents WHERE source='framework' AND url LIKE '%/assetcontainer/%'"
        ).fetchall()
    found = []
    seen = {x["id"] for x in results}
    for ident, url, title, body, revision, fetched in candidates:
        name = title.split(" | ")[0].strip().lower()
        if "framework" not in config.sources() or not config.sources()["framework"].accepts(url):
            continue
        if ident in seen or not 14 <= len(name) <= 110 or len(name.split()) < 2:
            continue
        mentions = sum(name in text for text in texts)
        if mentions:
            found.append(
                (
                    mentions,
                    ("/de/" in url),
                    {
                        "id": ident,
                        "source": "framework",
                        "url": url,
                        "title": title,
                        "text": body[:5000],
                        "revision": "published framework asset",
                        "retrieved_at": datetime.fromtimestamp(fetched, timezone.utc).isoformat(),
                        "retrieval_method": "referenced_primary_asset",
                    },
                )
            )
    found.sort(key=lambda x: (x[0], x[1]), reverse=True)
    selected = []
    urls = set()
    for _, _, item in found:
        canonical = item["url"].replace("framework.stackit.cloud/de/", "framework.stackit.cloud/")
        if canonical in urls:
            continue
        urls.add(canonical)
        selected.append(item)
        if len(selected) >= min(3, max(1, limit // 2)):
            break
    for item in results:
        canonical = item["url"].replace("framework.stackit.cloud/de/", "framework.stackit.cloud/")
        if canonical not in urls:
            selected.append(item)
            urls.add(canonical)
        if len(selected) >= limit:
            break
    return selected[:limit]


def search(query, source=None, limit=8, variants_override=None, rerank_override=None):
    if source and source not in config.sources():
        return []
    retrieval = config.current().settings.retrieval
    # Preserve exact structured identifiers and explicit onboarding lookups.
    if source == "pim" or (
        source == "framework" and re.search(r"contribut|beitragen|mitmachen", query, re.I)
    ):
        return lexical_search(query, source, limit)
    variants = variants_override or search_variants(query)
    fused = {}
    lex_by_id = {}
    sem_by_id = {}
    for number, variant in enumerate(variants):
        weight = 0.5 if number == 0 and len(variants) > 1 else 1.0
        lexical = lexical_search(variant, source, max(limit * 4, 24))
        semantic = []
        try:
            r = httpx.get(
                "http://semantic:8091/search",
                params={
                    "q": variant,
                    "limit": retrieval.semantic_candidates,
                    "source_ids": ",".join(config.sources()),
                    **({"source": source} if source else {}),
                },
                headers={"Authorization": "Bearer " + TOKEN},
                timeout=20,
            )
            r.raise_for_status()
            semantic = r.json()
        except Exception as e:
            log.info("Semantic retrieval unavailable: %s", type(e).__name__)
        for rank, item in enumerate(lexical):
            fused[item["id"]] = fused.get(item["id"], 0) + weight / (retrieval.fusion_k + rank)
            lex_by_id.setdefault(item["id"], item)
        for rank, item in enumerate(semantic):
            if (
                item.get("source") in config.sources()
                and item["score"] >= retrieval.semantic_min_score
            ):
                fused[item["id"]] = fused.get(
                    item["id"], 0
                ) + retrieval.semantic_weight * weight / (retrieval.fusion_k + rank)
                if item["score"] > sem_by_id.get(item["id"], {}).get("score", -1):
                    sem_by_id[item["id"]] = item
    german = bool(re.search(r"\b(?:ich|mit|welche|welchen|kann|ohne|wie|auf|muss)\b", query, re.I))
    candidates = []
    with db() as c:
        for ident, score in fused.items():
            row = c.execute(
                "SELECT source,url,title,revision,fetched,body FROM documents WHERE id=?", (ident,)
            ).fetchone()
            if not row:
                continue
            src, url, title, revision, fetched, body = row
            if src not in config.sources() or not config.sources()[src].accepts(url):
                continue
            candidate = sem_by_id.get(ident)
            fragment = candidate["text"].split("\n", 1)[-1] if candidate else None
            text, span = select_excerpt(
                body,
                title,
                query_terms(query),
                fragment,
                limit=retrieval.excerpt_chars,
                document_limit=retrieval.document_chars,
            )
            candidates.append(
                {
                    "id": ident,
                    "source": src,
                    "url": url,
                    "title": title,
                    "text": text,
                    "score": score * (1.12 if "/assetcontainer/" in url else 1)
                    + (0.002 if german and "/de/" in url else 0),
                    "revision": (
                        "published web document"
                        if re.fullmatch(r"[0-9a-f]{64}", revision)
                        else revision
                    ),
                    "retrieved_at": datetime.fromtimestamp(fetched, timezone.utc).isoformat(),
                    "retrieval": "multilingual_dense_bm25_rrf",
                    "query_variants": list(variants),
                    "passage": span,
                }
            )
    candidates.sort(key=lambda x: x["score"], reverse=True)
    candidates, audit = rank_candidates(
        query, candidates, retrieval.reranker, TOKEN, rerank_override
    )
    result = []
    seen = set()
    for item in candidates:
        canonical = (
            item["url"]
            .replace("framework.stackit.cloud/de/", "framework.stackit.cloud/")
            .replace("docs.stackit.cloud/de/", "docs.stackit.cloud/")
        )
        if canonical in seen:
            continue
        seen.add(canonical)
        result.append(item)
        if len(result) >= limit:
            break
    result = referenced_assets(result, limit)
    for item in result:
        item["ranking"] = audit
    return result


@app.get("/health")
def health():
    with db() as c:
        return {
            "status": "ok",
            "documents": c.execute("SELECT count(*) FROM documents").fetchone()[0],
        }


@app.get("/status")
def stats(authorization: str = Header(default="")):
    authorized(authorization)
    with db() as c:
        return {
            "sources": [
                dict(zip(["source", "status", "updated", "detail"], r))
                for r in c.execute("SELECT * FROM sync")
            ],
            "documents_by_source": dict(
                c.execute("SELECT source,count(*) FROM documents GROUP BY source")
            ),
            "skus": dict(c.execute("SELECT language,count(*) FROM skus GROUP BY language")),
        }


@app.get("/search")
def search_api(
    q: str,
    source: str | None = None,
    rerank: bool | None = None,
    rewrite: bool = True,
    authorization: str = Header(default=""),
):
    authorized(authorization)
    result = search(q, source, variants_override=None if rewrite else [q], rerank_override=rerank)
    if source and re.search(r"migrier|migrat|relocat|umzieh", q, re.I):
        extra = (
            search(
                q, "framework", variants_override=None if rewrite else [q], rerank_override=rerank
            )
            if source != "framework"
            else []
        )
        seen = {x["url"] for x in result}
        result = ([*extra, *[x for x in result if x["url"] not in {e["url"] for e in extra}]])[:8]
    return result


def cpu_filter(query):
    match = re.search(r"\b(\d+)\s*(?:v?cpus?|v?cores?|kerne?)\b", query, re.I)
    return int(match.group(1)) if match else None


def require_pim():
    if not any(s.kind == "pim" for s in config.sources().values()):
        raise HTTPException(403, "PIM plugin is disabled")


def flavor_catalog(vcpus, region=None):
    require_pim()
    with db() as c:
        rows = c.execute("SELECT record FROM skus WHERE language='en'").fetchall()
    groups = {}
    for (raw,) in rows:
        row = json.loads(raw)
        a = row.get("productSpecificAttributes") or {}
        if row.get("productName") not in ("Server", "GPU Server", "Confidential Server"):
            continue
        if str(a.get("vCPU")) != str(vcpus) or not a.get("flavor"):
            continue
        if str(row.get("deprecated", "")).lower() in ("yes", "true"):
            continue
        if region and row.get("region") != region:
            continue
        key = (a["flavor"], a.get("ram"), a.get("hardware"))
        item = groups.setdefault(
            key,
            {
                "flavor": a["flavor"],
                "server_type": (row.get("title") or row.get("name", "")).split("-" + a["flavor"])[
                    0
                ],
                "vcpus": vcpus,
                "ram_gib": a.get("ram"),
                "hardware": a.get("hardware"),
                "regions": [],
                "sku_ids": [],
                "source": "https://pim.api.stackit.cloud/v2/skus/" + row["id"] + "?language=en",
            },
        )
        if row.get("region") not in item["regions"]:
            item["regions"].append(row.get("region"))
        item["sku_ids"].append(row["id"])
    return {
        "filter": {"vcpus": vcpus, "region": region, "deprecated": False},
        "count": len(groups),
        "flavors": sorted(groups.values(), key=lambda x: (x["ram_gib"] or 0, x["flavor"])),
        "availability": "Published catalogue only; no live capacity guarantee",
    }


@app.get("/pim/flavors")
def flavors(vcpus: int, region: str | None = None, authorization: str = Header(default="")):
    authorized(authorization)
    if not 1 <= vcpus <= 1024:
        raise HTTPException(400, "Invalid vCPU count")
    return flavor_catalog(vcpus, region)


@app.get("/pim/skus")
def skus(
    q: str = "", language: str = "en", limit: int = 20, authorization: str = Header(default="")
):
    authorized(authorization)
    require_pim()
    cpu = cpu_filter(q)
    if cpu:
        return flavor_catalog(cpu)
    terms = [x for x in re.findall(r"[\w.-]+", q) if len(x) > 1][:8]
    with db() as c:
        rows = c.execute(
            "SELECT record FROM skus WHERE language=?"
            + "".join(" AND record LIKE ?" for _ in terms)
            + " LIMIT ?",
            [language, *["%" + x + "%" for x in terms], min(max(limit, 1), 100)],
        ).fetchall()
    return [json.loads(x[0]) for x in rows]


@app.get("/pim/skus/{sku_id}")
def sku(sku_id: str, language: str = "en", authorization: str = Header(default="")):
    authorized(authorization)
    require_pim()
    with db() as c:
        r = c.execute(
            "SELECT record FROM skus WHERE language=? AND id=?", (language, sku_id)
        ).fetchone()
    if not r:
        raise HTTPException(404, "SKU not found")
    return json.loads(r[0])


@app.get("/pim/compare")
def compare(ids: str, language: str = "en", authorization: str = Header(default="")):
    authorized(authorization)
    return [sku(x.strip(), language, authorization) for x in ids.split(",")[:10]]


@app.get("/repository/{key}/search")
def repo_search(key: str, q: str, authorization: str = Header(default="")):
    authorized(authorization)
    if key not in REPOS:
        raise HTTPException(404)
    root = DATA / "repos" / REPOS[key]
    if not (root / ".git").exists():
        raise HTTPException(503, "Repository is syncing")
    if not q or len(q) > 200:
        raise HTTPException(400, "Query required, max 200 characters")
    rev = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    from repository_search import discover

    prefix = config.sources()[key].repository_url + "/blob/" + rev + "/"
    found = discover(root, q, lambda path: config.sources()[key].accepts(prefix + path))
    return [
        {**item, "revision": rev, "url": prefix + item["path"] + "#L" + str(item["line"])}
        for item in found
    ]


@app.get("/repository/{key}/file")
def repo_file(
    key: str,
    path: str,
    start_line: int = 1,
    end_line: int = 160,
    authorization: str = Header(default=""),
):
    authorized(authorization)
    if key not in REPOS:
        raise HTTPException(404)
    root = (DATA / "repos" / REPOS[key]).resolve()
    f = (root / path).resolve()
    if (
        not f.is_relative_to(root)
        or ".git" in f.parts
        or not f.is_file()
        or f.stat().st_size > 500000
    ):
        raise HTTPException(400, "Invalid file")
    rev = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    if not config.sources()[key].accepts(
        f"{config.sources()[key].repository_url}/blob/{rev}/{path}"
    ):
        raise HTTPException(403, "Repository path excluded by configuration")
    lines = f.read_text(errors="replace").splitlines()
    start = max(1, start_line)
    end = min(end_line if end_line >= start else start + 159, start + 299, len(lines))
    return {
        "url": f"{config.sources()[key].repository_url}/blob/{rev}/{path}",
        "revision": rev,
        "start_line": start,
        "end_line": end,
        "total_lines": len(lines),
        "end_of_file": end >= len(lines),
        "content": "\n".join(lines[start - 1 : end]),
    }


@app.get("/fetch")
def page(url: str, authorization: str = Header(default="")):
    authorized(authorization)
    if not config.capability("web_research"):
        raise HTTPException(403, "Web research plugin is disabled")
    try:
        r = fetch(url)
        title, body = extract(r)
        return {"url": str(r.url), "title": title, "text": body[:20000]}
    except Exception as e:
        raise HTTPException(400, str(e))


def websearch(q, include_public_fallback=True):
    variants = search_variants(q)
    queries = list(variants[1:3] if len(variants) > 1 else variants)
    if re.search(r"\bstackit\b", q, re.I):
        queries = [x if "stackit" in x.lower() else x + " STACKIT" for x in queries]
        queries.append("site:framework.stackit.cloud " + queries[0])

    def one(query):
        r = httpx.get(
            "http://search:8080/search", params={"q": query, "format": "json"}, timeout=45
        )
        r.raise_for_status()
        return r.json().get("results", [])

    by_url = {}
    scores = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for future in [pool.submit(one, x) for x in queries[:3]]:
            try:
                for rank, x in enumerate(future.result()[:12]):
                    url = x["url"]
                    by_url[url] = {"title": x["title"], "url": url, "text": x.get("content", "")}
                    scores[url] = scores.get(url, 0) + 1 / (20 + rank)
            except Exception as e:
                log.warning("Public search variant failed: %s", type(e).__name__)
    if include_public_fallback and re.search(r"\bstackit\b", q, re.I):
        for url, item in by_url.items():
            if "stackit" not in (item["title"] + " " + url + " " + item["text"]).lower():
                scores[url] *= 0.15
        # Search-engine coverage is incomplete. Discover known PUBLIC sources locally,
        # then fetch them live and explicitly distinguish this route from engine results.
        try:
            public = search(q, None, 6)
            candidates = [x for x in public if x["source"] not in ("pim",)][:2]

            def live(item):
                r = fetch(item["url"])
                title, text = extract(r)
                return {
                    "title": title,
                    "url": str(r.url),
                    "text": text[:3500],
                    "discovery": "public_source_index_then_live_fetch",
                    "accessed_at": datetime.now(timezone.utc).isoformat(),
                }

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                for item in pool.map(live, candidates):
                    by_url[item["url"]] = item
                    scores[item["url"]] = max(scores.values(), default=0) + 0.1
        except Exception as e:
            log.warning("Live public-source fallback: %s", type(e).__name__)
    return [by_url[u] for u in sorted(scores, key=scores.get, reverse=True)[:6]]


@app.get("/web/search")
def web(q: str, authorization: str = Header(default="")):
    authorized(authorization)
    if not config.capability("web_research"):
        raise HTTPException(403, "Web research plugin is disabled")
    return websearch(q)


@app.get("/assistant/config")
def assistant_configuration(authorization: str = Header(default="")):
    authorized(authorization)
    snapshot = config.registry.current()
    return {**snapshot.public(), "last_reload_error": config.registry.error}


@app.post("/assistant/config/reload")
def reload_assistant_configuration(authorization: str = Header(default="")):
    authorized(authorization)
    snapshot = config.registry.current()
    if config.registry.error:
        raise HTTPException(422, config.registry.error)
    return snapshot.public()


@app.get("/v1/models")
def models(authorization: str = Header(default="")):
    authorized(authorization)
    return {
        "object": "list",
        "data": [
            {"id": p.id, "object": "model", "owned_by": "local"}
            for p in config.current().profiles.values()
        ],
    }


@app.post("/v1/chat/completions")
async def completion(payload: dict, authorization: str = Header(default="")):
    authorized(authorization)
    snapshot = config.registry.current()
    profile = snapshot.resolve_profile(payload.get("model"))
    if profile is None:
        raise HTTPException(404, "Assistant profile is unknown or disabled")
    payload = {**payload, "model": profile.id}
    if profile.mode == "grounded":
        return await bounded_complete(payload, sys.modules[__name__], snapshot)
    from attachments import message_images

    if any(message_images(m) for m in payload.get("messages", [])):
        raise HTTPException(
            422, "This text-only profile cannot process images. Select STACKIT Assistant."
        )
    body = {
        k: v for k, v in payload.items() if k not in ("metadata", "features", "background_tasks")
    }
    body["model"] = snapshot.settings.backend_model
    for key, value in profile.parameters.model_dump().items():
        body.setdefault(key, value)
    client = httpx.AsyncClient(timeout=snapshot.settings.runtime.direct_timeout_seconds)
    try:
        with config.bind(snapshot, profile.id):
            await fit_context(body, client)
        request = client.build_request("POST", "http://kolibri:8000/v1/chat/completions", json=body)
        response = await client.send(request, stream=True)
        response.raise_for_status()
    except Exception:
        await client.aclose()
        raise

    async def generate():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(
        generate(), media_type="text/event-stream" if body.get("stream") else "application/json"
    )
