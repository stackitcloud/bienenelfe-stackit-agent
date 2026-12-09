"""Bounded local extraction; spreadsheets keep their coordinates and cached values."""

from datetime import date, datetime, time
import json
from pathlib import Path
import sys
import zipfile

MAX_BYTES = 20 * 1024 * 1024
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_TEXT = 180000
MAX_CELLS = 100000
MAX_SHEETS = 64


def validate_file(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("File exceeds the 20 MiB extraction limit")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 10000 or sum(e.file_size for e in entries) > MAX_EXPANDED_BYTES:
                raise ValueError("Document archive exceeds the expanded size limit")


def cell_value(cell):
    value = cell.value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return value


def workbook_documents(path, filename):
    from openpyxl import load_workbook

    # No formulas, macros or external links are executed or refreshed.
    values = load_workbook(path, data_only=True, read_only=True, keep_links=False)
    formulas = load_workbook(path, data_only=False, read_only=True, keep_links=False)
    try:
        if len(values.sheetnames) > MAX_SHEETS:
            raise ValueError("Workbook has too many worksheets")
        documents = []
        size = 0
        cells = 0
        for sheet, formula_sheet in zip(values.worksheets, formulas.worksheets):
            lines = [
                f"Worksheet: {json.dumps(sheet.title, ensure_ascii=False)} (state: {sheet.sheet_state})",
                "Rows below map exact cell coordinates to values. Empty cells are omitted.",
                "Formula results are saved workbook values, not recalculated or verified prices.",
            ]
            # Bound even sparse/formatted ranges before iteration; never silently truncate.
            if sheet.max_row and sheet.max_column and sheet.max_row * sheet.max_column > MAX_CELLS:
                raise ValueError(
                    "Worksheet range exceeds the cell limit; narrow the exported range"
                )
            for row, formula_row in zip(sheet.iter_rows(), formula_sheet.iter_rows()):
                cells += len(row)
                if cells > MAX_CELLS:
                    raise ValueError("Workbook exceeds the total cell limit")
                record = {}
                for cell, formula in zip(row, formula_row):
                    if formula.data_type == "f":
                        record[formula.coordinate] = {
                            "formula": formula.value,
                            "cached_value": cell_value(cell),
                            "value_status": "saved"
                            if cell.value is not None
                            else "missing_cached_value",
                        }
                    elif cell.value is not None:
                        record[cell.coordinate] = cell_value(cell)
                if record:
                    line = json.dumps(record, ensure_ascii=False, default=str)
                    size += len(line) + 1
                    if size > MAX_TEXT:
                        raise ValueError(
                            "Extracted document is too large; split it into smaller files"
                        )
                    lines.append(line)
            documents.append(
                {
                    "page_content": "\n".join(lines),
                    "metadata": {
                        "source": filename,
                        "sheet_name": sheet.title,
                        "sheet_state": sheet.sheet_state,
                    },
                }
            )
        return documents
    finally:
        values.close()
        formulas.close()


def extract(path, filename, content_type):
    validate_file(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        documents = workbook_documents(path, filename)
    else:
        # Import parser adapters only, never WebUI server/config/database startup.
        from open_webui.retrieval.loaders.local import (
            DocxLoader,
            HTMLLoader,
            TextLoader,
            UnstructuredLoader,
        )

        suffix = path.suffix.lower()
        if suffix == ".pdf":
            from pypdf import PdfReader

            with path.open("rb") as file:
                reader = PdfReader(file)
                documents = [
                    {
                        "page_content": page.extract_text() or "",
                        "metadata": {"source": filename, "page": index + 1},
                    }
                    for index, page in enumerate(reader.pages)
                ]
        else:
            if suffix == ".docx":
                loader = DocxLoader(path)
            elif suffix in (".doc", ".ppt", ".pptx", ".xls", ".odt", ".epub"):
                loader = UnstructuredLoader(path, suffix.lstrip("."))
            else:
                from charset_normalizer import from_bytes

                detected = from_bytes(path.read_bytes()).best()
                if detected is None:
                    raise ValueError("Unknown text encoding")
                loader = (HTMLLoader if suffix in (".html", ".htm") else TextLoader)(
                    path, encoding=detected.encoding
                )
            documents = [
                {"page_content": d.page_content, "metadata": {"source": filename}}
                for d in loader.load()
            ]
    if sum(len(d["page_content"]) for d in documents) > MAX_TEXT:
        raise ValueError("Extracted document is too large; split it into smaller files")
    if not any(d["page_content"].strip() for d in documents):
        raise ValueError("No readable text found; scanned documents need OCR")
    return documents


if __name__ == "__main__":
    try:
        result = extract(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    except Exception:
        # Parser diagnostics must not echo private file contents or embedded URLs.
        raise SystemExit(
            "Document extraction failed: invalid, unsupported, empty or oversized file"
        )
    Path(sys.argv[4]).write_text(json.dumps(result, ensure_ascii=False))
