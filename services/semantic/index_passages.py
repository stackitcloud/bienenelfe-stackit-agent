"""Bounded passages across a document, with explicit offsets and title context."""

import re
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml


class IndexConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_document_chars: int = Field(64000, ge=4000, le=128000)
    passage_chars: int = Field(1000, ge=500, le=2000)
    overlap_chars: int = Field(200, ge=0, le=500)

    @model_validator(mode="after")
    def valid_overlap(self):
        if self.overlap_chars >= self.passage_chars:
            raise ValueError("Overlap must be less than passage length")
        return self


def passages(title, body, cfg):
    for start in range(
        0, min(len(body), cfg.max_document_chars), cfg.passage_chars - cfg.overlap_chars
    ):
        # Preserve the existing embedding text for early passages to reuse the cache.
        yield (
            start,
            title + "\n" + body[start : min(start + cfg.passage_chars, cfg.max_document_chars)],
        )


def load():
    return IndexConfig.model_validate(
        yaml.safe_load(Path(__file__).with_name("index.yaml").read_text())
    )
