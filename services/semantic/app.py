"""Local multilingual passage retrieval. Reads public documents, never cloud credentials."""

import os, sqlite3, threading, time, hashlib, logging
from pathlib import Path
import numpy as np
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
import torch
from sentence_transformers import SentenceTransformer
from reranker import Reranker, Request as RerankRequest
import index_passages as passage_builder

reranker = Reranker()

app = FastAPI(title="STACKIT semantic retrieval")
TOKEN = os.environ["SERVICE_TOKEN"]
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REV = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
state = {"status": "loading", "passages": 0, "documents": 0, "model": MODEL, "revision": REV}
model = None
matrix = None
entries = []
encoder_lock = threading.Lock()
cache_lock = threading.Lock()
log = logging.getLogger("uvicorn.error")
Path("/vectors").mkdir(exist_ok=True)


def connection():
    c = sqlite3.connect("/vectors/embeddings.sqlite", timeout=60)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


with connection() as c:
    c.execute(
        "CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY,id TEXT,source TEXT,span TEXT,text TEXT,vector BLOB)"
    )


def auth(value):
    if value != "Bearer " + TOKEN:
        raise HTTPException(401)


def encode(texts):
    with encoder_lock:
        return model.encode(
            texts,
            batch_size=32,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )


def reload_matrix():
    global matrix, entries
    with connection() as c:
        rows = c.execute("SELECT id,source,text,vector FROM vectors").fetchall()
    if rows:
        vectors = np.stack([np.frombuffer(x[3], dtype=np.float32) for x in rows])
        with cache_lock:
            entries = [(r[0], r[1], r[2]) for r in rows]
            matrix = vectors
        state.update(passages=len(rows), documents=len({x[0] for x in rows}))


def refresh():
    # Read current source snapshots. Each passage has a content key, so updated docs replace old vectors.
    with sqlite3.connect("file:/data/knowledge.db?mode=ro", uri=True, timeout=60) as c:
        docs = c.execute(
            "SELECT id,source,title,body FROM documents WHERE source!='pim' AND lower(title) NOT LIKE '%changelog%'"
        ).fetchall()
    with connection() as c:
        known = {x[0] for x in c.execute("SELECT key FROM vectors")}
    pending = []
    active = set()
    index_cfg = passage_builder.load()
    state["index_config"] = index_cfg.model_dump()
    state["truncated_documents"] = sum(len(d[3]) > index_cfg.max_document_chars for d in docs)
    for ident, source, title, body in docs:
        for start, text in passage_builder.passages(title, body, index_cfg):
            key = hashlib.sha256((REV + ident + text).encode()).hexdigest()
            active.add(key)
            if key not in known:
                pending.append((key, ident, source, str(start), text))
    state["status"] = "indexing"
    # Framework first makes solution/contributor knowledge usable during initial backfill.
    pending.sort(key=lambda x: (x[2] != "framework", x[2]))
    for start in range(0, len(pending), 32):
        batch = pending[start : start + 32]
        vectors = encode([x[4] for x in batch])
        with connection() as c:
            c.executemany(
                "INSERT OR REPLACE INTO vectors VALUES (?,?,?,?,?,?)",
                [(*x, v.astype(np.float32).tobytes()) for x, v in zip(batch, vectors)],
            )
        if start % 320 == 0:
            reload_matrix()
            log.info("Semantic passages: %s/%s", start + len(batch), len(pending))
    with connection() as c:
        c.executemany("DELETE FROM vectors WHERE key=?", [(k,) for k in known - active])
    reload_matrix()
    state.update(status="ready", updated=time.time())


def worker():
    global model
    try:
        torch.set_num_threads(6)
        model = SentenceTransformer(
            MODEL,
            revision=REV,
            cache_folder="/vectors/models",
            device="cpu",
            trust_remote_code=False,
        )
        reload_matrix()
        while True:
            try:
                refresh()
            except Exception as e:
                state["last_error"] = str(e)
                log.exception("Semantic refresh")
            time.sleep(300)
    except Exception as e:
        state.update(status="error", last_error=str(e))
        log.exception("Semantic init")


@app.on_event("startup")
def startup():
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=reranker.load, daemon=True).start()


@app.get("/health")
def health():
    return {**state, "reranker": reranker.state}


@app.get("/search")
def search(
    q: str,
    source: str | None = None,
    limit: int = 30,
    source_ids: str | None = None,
    authorization: str = Header(default=""),
):
    auth(authorization)
    if model is None or matrix is None:
        raise HTTPException(503, "Semantic index is initializing")
    vector = encode([q])[0]
    with cache_lock:
        scores = matrix @ vector
        items = entries
    order = np.argsort(scores)[::-1]
    out = []
    seen = set()
    allowed = set(source_ids.split(",")) if source_ids is not None else None
    for i in order:
        ident, src, text = items[i]
        if source and src != source:
            continue
        if allowed is not None and src not in allowed:
            continue
        if ident in seen:
            continue
        seen.add(ident)
        out.append({"id": ident, "source": src, "text": text, "score": float(scores[i])})
        if len(out) >= min(limit, 100):
            break
    return out


@app.post("/rerank")
def rerank(request: RerankRequest, authorization: str = Header(default="")):
    auth(authorization)
    return reranker.predict(request)


@app.post("/rerank")
def rerank(request: RerankRequest, authorization: str = Header(default="")):
    auth(authorization)
    return reranker.predict(request)
