"""Bounded file parsers. Uploaded contents are data, never executable instructions."""
import csv
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from pypdf import PdfReader


MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ROWS = 5000
MAX_TEXT = 2_000_000


@dataclass(frozen=True)
class Upload:
    name: str
    content: bytes

    def check(self):
        if not self.content or len(self.content) > MAX_FILE_BYTES:
            raise ValueError("file must contain 1 byte to 20 MiB")
        if len(self.name) > 180 or Path(self.name).name != self.name or "/" in self.name or "\\" in self.name:
            raise ValueError("file name must be a simple basename")


def normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def read_table(upload: Upload, mapping: dict[str, str] | None = None) -> list[dict]:
    upload.check()
    suffix = Path(upload.name).suffix.lower()
    if suffix == ".json":
        records = json.loads(upload.content.decode("utf-8-sig"))
        if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
            raise ValueError("JSON table must be an array of records")
        if len(records) > MAX_ROWS:
            raise ValueError("table exceeds 5000 rows")
        return records
    if suffix == ".csv":
        values = list(csv.reader(StringIO(upload.content.decode("utf-8-sig")), strict=True))
    elif suffix == ".xlsx":
        with ZipFile(BytesIO(upload.content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 64 * 1024 * 1024:
                raise ValueError("expanded XLSX exceeds 64 MiB")
        book = load_workbook(BytesIO(upload.content), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise ValueError("XLSX must have exactly one worksheet per table")
            # Worksheet dimensions are supplied by the file and can hide cells.
            book.active.reset_dimensions()
            values = []
            for row in book.active.iter_rows():
                if len(values) > MAX_ROWS or len(row) > 64:
                    raise ValueError("table exceeds supported row/column count")
                if any(cell.data_type == "f" for cell in row):
                    raise ValueError("formula cells are not accepted")
                values.append([cell.value.isoformat()[:10] if isinstance(cell.value, (date, datetime))
                               else cell.value for cell in row])
            width = max((len(row) for row in values), default=0)
            values = [row + [None] * (width - len(row)) for row in values]
        finally:
            book.close()
    else:
        raise ValueError("table must be CSV, XLSX or JSON")
    if not values:
        return []
    headers = [str(value).strip() if value is not None else "" for value in values[0]]
    if len(headers) > 64 or not all(headers) or len(headers) != len(set(headers)):
        raise ValueError("blank or duplicate table headers")
    mapping = mapping or {}
    if any(value not in headers for value in mapping.values()) or len(set(mapping.values())) != len(mapping):
        raise ValueError("mapped source columns must exist and be unique")
    reverse = {source: target for target, source in mapping.items()}
    headers = [reverse.get(header, header) for header in headers]
    if len(set(headers)) != len(headers):
        raise ValueError("duplicate mapped column")
    records = []
    for number, row in enumerate(values[1:], 2):
        if all(value is None or value == "" for value in row):
            continue
        if len(row) != len(headers):
            raise ValueError(f"row {number}: column count mismatch")
        records.append({header: value for header, value in zip(headers, row)
                        if value is not None and value != ""})
    if len(records) > MAX_ROWS:
        raise ValueError("table exceeds 5000 rows")
    return records


def _chunks(text: str, limit=1100):
    # Prefer paragraph boundaries, then bound long PDF text blocks without losing characters.
    current = ""
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        if current and len(current) + len(paragraph) + 2 > limit:
            yield current
            current = ""
        while len(paragraph) > limit:
            if current:
                yield current
                current = ""
            yield paragraph[:limit]
            paragraph = paragraph[limit:]
        current = f"{current}\n\n{paragraph}".strip()
    if current:
        yield current


def read_document(upload: Upload, dataset_id: str, version: str,
                  source_kind="company_provided") -> tuple[list[dict], dict]:
    upload.check()
    digest = sha256(upload.content).hexdigest()
    suffix = Path(upload.name).suffix.lower()
    sections = []
    page_count = None
    if suffix == ".pdf":
        reader = PdfReader(BytesIO(upload.content))
        if reader.is_encrypted:
            raise ValueError("encrypted PDF is not supported")
        page_count = len(reader.pages)
        if page_count > 200:
            raise ValueError("PDF exceeds 200 pages")
        total = 0
        for number, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if not text:
                raise ValueError(f"page {number}: no text; OCR or remove blank/image-only page before import")
            total += len(text)
            if total > MAX_TEXT:
                raise ValueError("document text exceeds supported size")
            sections.append((number, f"第{number}页（PDF物理页码）", text))
    elif suffix == ".md":
        text = upload.content.decode("utf-8-sig")
        if len(text) > MAX_TEXT:
            raise ValueError("document text exceeds supported size")
        title, lines = upload.name, []
        for line in text.splitlines():
            if re.match(r"^#{1,6}\s+", line):
                if "\n".join(lines).strip():
                    sections.append((None, title, "\n".join(lines).strip()))
                title, lines = re.sub(r"^#{1,6}\s+", "", line).strip(), []
            else:
                lines.append(line)
        if "\n".join(lines).strip():
            sections.append((None, title, "\n".join(lines).strip()))
    else:
        raise ValueError("knowledge documents must be text PDF or Markdown")
    if not sections:
        raise ValueError("no document text")
    annotation_file = Path(__file__).resolve().parents[1] / "demo/source_annotations.json"
    annotations = json.loads(annotation_file.read_text(encoding="utf-8")).get(digest, {}) if annotation_file.exists() else {}
    records = []
    for section_index, (page, section, text) in enumerate(sections, 1):
        for chunk_index, chunk in enumerate(_chunks(text), 1):
            records.append({
                "evidence_id": f"DOC-{digest[:16]}-P{section_index:03}-C{chunk_index:03}",
                "dataset_id": dataset_id, "version": version, "source_file": upload.name,
                "section": section, "text": chunk, "source_kind": source_kind,
                "page": page, "file_sha256": digest,
                "category": "background" if source_kind == "company_provided" else "guidance",
                "conflict_group": annotations.get("conflict_pages", {}).get(str(page)),
            })
    source = {"file_sha256": digest, "name": upload.name, "page_count": page_count,
              "source_kind": source_kind, "bytes": len(upload.content)}
    return records, source
