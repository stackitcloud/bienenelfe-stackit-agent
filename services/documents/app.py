"""Open WebUI external-document-loader API; internal network and bearer auth only."""

import asyncio
import hmac
import json
import os
import sys
from pathlib import Path
import tempfile
from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException, Request
from extract import MAX_BYTES

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
BUSY = asyncio.Lock()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.put("/process")
async def process(request: Request, authorization: str = Header(default="")):
    if not hmac.compare_digest(authorization, "Bearer " + os.environ["SERVICE_TOKEN"]):
        raise HTTPException(401, "Authentication required")
    if BUSY.locked():
        raise HTTPException(429, "Another document is being extracted; retry shortly")
    filename = Path(unquote(request.headers.get("x-filename", "document.txt"))).name
    suffix = Path(filename).suffix.lower()
    if suffix not in (
        ".xlsx",
        ".xlsm",
        ".xls",
        ".pdf",
        ".docx",
        ".doc",
        ".txt",
        ".md",
        ".csv",
        ".pptx",
        ".html",
        ".json",
        ".xml",
        ".htm",
        ".log",
        ".rst",
        ".yaml",
        ".yml",
        ".tf",
        ".tfvars",
        ".hcl",
        ".py",
        ".sh",
        ".sql",
        ".js",
        ".ts",
        ".go",
        ".java",
        ".css",
        ".jsonl",
        ".mdx",
        ".ppt",
        ".odt",
        ".epub",
    ):
        raise HTTPException(415, "Unsupported document format")
    async with BUSY:
        with tempfile.TemporaryDirectory() as temp:
            path, output = Path(temp) / ("input" + suffix), Path(temp) / "result.json"
            size = 0
            with path.open("wb") as file:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise HTTPException(413, "Document exceeds 20 MiB")
                    file.write(chunk)
            child = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).with_name("extract.py")),
                str(path),
                filename,
                request.headers.get("content-type", "application/octet-stream"),
                str(output),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(child.wait(), timeout=90)
                if child.returncode != 0 or not output.is_file():
                    raise HTTPException(
                        422,
                        "Cannot extract this document. It may be invalid, encrypted, empty or too large; export readable text or a smaller file.",
                    )
                return json.loads(output.read_text())
            except TimeoutError:
                raise HTTPException(422, "Document extraction timed out; use a smaller file")
            finally:
                if child.returncode is None:
                    child.kill()
                    await child.wait()
