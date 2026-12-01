"""CPU CrossEncoder with pinned weights, bounded input and no inference queue."""

import logging, threading, time
from pathlib import Path
import numpy as np
import yaml
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger("uvicorn.error")


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(pattern=r"^[\w.-]+/[\w.-]+$")
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    max_length: int = Field(512, ge=128, le=512)
    batch_size: int = Field(8, ge=1, le=8)


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    texts: list[str] = Field(min_length=1, max_length=40)


class Reranker:
    def __init__(self):
        self.model = None
        self.lock = threading.Lock()
        self.state = {"status": "loading"}

    def load(self):
        try:
            from sentence_transformers import CrossEncoder

            cfg = ModelConfig.model_validate(
                yaml.safe_load(Path(__file__).with_name("reranker.yaml").read_text())
            )
            self.cfg = cfg
            model = CrossEncoder(
                cfg.model,
                revision=cfg.revision,
                device="cpu",
                max_length=cfg.max_length,
                trust_remote_code=False,
                cache_folder="/vectors/reranker",
                model_kwargs={"use_safetensors": True},
            )
            self.model = model
            self.state = {
                "status": "ready",
                "model": cfg.model,
                "revision": cfg.revision,
                "device": "cpu",
                "max_length": cfg.max_length,
            }
        except Exception as exc:
            self.state = {"status": "error", "error": type(exc).__name__}
            log.exception("Reranker initialization failed")

    def predict(self, request):
        if any(len(text) > 6000 for text in request.texts):
            raise HTTPException(422, "Reranker excerpt exceeds character budget")
        if self.model is None:
            raise HTTPException(503, "Reranker is not ready")
        if not self.lock.acquire(blocking=False):
            raise HTTPException(429, "Reranker is busy")
        started = time.monotonic()
        try:
            scores = np.asarray(
                self.model.predict(
                    [(request.query, text) for text in request.texts],
                    batch_size=self.cfg.batch_size,
                    show_progress_bar=False,
                )
            ).reshape(-1)
            if len(scores) != len(request.texts) or not np.isfinite(scores).all():
                raise HTTPException(502, "Invalid reranker output")
            return {
                "scores": [{"index": i, "score": float(score)} for i, score in enumerate(scores)],
                "model": self.state["model"],
                "revision": self.state["revision"],
                "seconds": round(time.monotonic() - started, 3),
            }
        finally:
            self.lock.release()
