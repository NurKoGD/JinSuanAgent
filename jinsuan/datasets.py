"""Whole-batch validation, immutable snapshots, and transactional active pointers."""
import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from .data import Catalog, ROOT
from .ingestion import Upload, normalized, read_document, read_table
from .models import Evidence, Offering, Price


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def timestamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


class DatasetStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "datasets.db"
        self._catalogs = {}
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS versions(
                    version_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL,
                    source_kind TEXT NOT NULL, label TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS active(dataset_id TEXT PRIMARY KEY, version_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS previews(preview_id TEXT PRIMARY KEY, report TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sources(
                    file_sha256 TEXT PRIMARY KEY, metadata TEXT NOT NULL, content BLOB NOT NULL);
            """)
            if not db.execute("SELECT 1 FROM active WHERE dataset_id='demo-v1'").fetchone():
                raw = json.loads((ROOT / "demo/catalog.json").read_text(encoding="utf-8"))
                raw["evidence"] = json.loads((ROOT / "demo/knowledge.json").read_text(encoding="utf-8"))
                db.execute("INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?,?)", (
                    "legacy-demo-v1", "demo-v1", "synthetic", "原型演示 v1", timestamp(), json.dumps(raw)))
                db.execute("INSERT INTO active VALUES(?,?)", ("demo-v1", "legacy-demo-v1"))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def version(self, version_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM versions WHERE version_id=?", (version_id,)).fetchone()
        if row is None:
            raise KeyError("data version not found")
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        return result

    def active_or_none(self, dataset_id):
        with self.connect() as db:
            row = db.execute("SELECT version_id FROM active WHERE dataset_id=?", (dataset_id,)).fetchone()
        return self.summary(self.version(row[0])) if row else None

    def active(self, dataset_id):
        return self.active_or_none(dataset_id) or self._missing()

    @staticmethod
    def _missing():
        raise KeyError("dataset not found")

    @staticmethod
    def summary(record):
        return {**{key: value for key, value in record.items() if key != "payload"},
                "counts": {key: len(value) for key, value in record["payload"].items()}}

    def list(self):
        with self.connect() as db:
            ids = [row[0] for row in db.execute("SELECT dataset_id FROM active ORDER BY dataset_id")]
        return [self.active(item) for item in ids]

    def versions(self, dataset_id):
        with self.connect() as db:
            ids = [row[0] for row in db.execute(
                "SELECT version_id FROM versions WHERE dataset_id=? ORDER BY created_at DESC", (dataset_id,))]
        return [self.summary(self.version(item)) for item in ids]

    def catalog(self, version_id):
        if version_id not in self._catalogs:
            record = self.version(version_id)
            self._catalogs[version_id] = Catalog.from_records(
                self.data_dir / "indexes" / f"{version_id}.db", record["payload"])
        return self._catalogs[version_id]

    def validate(self, dataset_id, source_kind, raw):
        errors, warnings, clean = [], [], {}
        parsed_sources = {}
        required_conflicts, included_conflicts = {}, {}
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", dataset_id):
            errors.append({"table": "dataset", "row": 0, "message": "invalid dataset_id"})
        if source_kind not in {"synthetic", "company_provided"}:
            errors.append({"table": "dataset", "row": 0, "message": "invalid source_kind"})
        existing = self.active_or_none(dataset_id)
        if existing and existing["source_kind"] != source_kind:
            errors.append({"table": "dataset", "row": 0, "message": "dataset source_kind cannot be relabeled"})
        for table, model, key in [("offerings", Offering, "offering_id"), ("prices", Price, "price_id"),
                                  ("evidence", Evidence, "evidence_id")]:
            clean[table], ids = [], set()
            records = raw.get(table, [])
            if not isinstance(records, list) or len(records) > 5000:
                errors.append({"table": table, "row": 0, "message": "expected at most 5000 records"})
                continue
            for number, item in enumerate(records, 2):
                try:
                    record = model.model_validate(item)
                    if record.dataset_id != dataset_id:
                        raise ValueError("record belongs to another dataset")
                    if getattr(record, key) in ids:
                        raise ValueError("duplicate record identifier")
                    ids.add(getattr(record, key))
                    if record.source_kind != source_kind:
                        if not (table == "evidence" and record.source_kind == "company_provided"
                                and record.category == "background" and record.file_sha256):
                            raise ValueError("record source_kind conflicts with dataset")
                    if table == "prices":
                        start, end = date.fromisoformat(record.effective_from), date.fromisoformat(record.effective_to)
                        if start.isoformat() != record.effective_from or end.isoformat() != record.effective_to:
                            raise ValueError("price dates must use YYYY-MM-DD")
                        if start > end or end < today():
                            raise ValueError("invalid or expired price effective range")
                    if table == "evidence" and (record.file_sha256 or record.page is not None):
                        digest = record.file_sha256
                        source_key = (digest, record.source_file)
                        if source_key not in parsed_sources:
                            with self.connect() as db:
                                archived = db.execute("SELECT metadata,content FROM sources WHERE file_sha256=?", (digest,)).fetchone()
                            if archived is None:
                                raise ValueError("page/hash citation requires an archived source file")
                            metadata = json.loads(archived[0])
                            aliases = {metadata["name"], *metadata.get("aliases", [])}
                            if metadata["source_kind"] != record.source_kind or record.source_file not in aliases:
                                raise ValueError("citation source name or origin does not match archived file")
                            chunks, _ = read_document(Upload(record.source_file, bytes(archived[1])),
                                                      dataset_id, record.version, metadata["source_kind"])
                            parsed_sources[source_key] = metadata, chunks
                        metadata, chunks = parsed_sources[source_key]
                        if metadata["source_kind"] != record.source_kind:
                            raise ValueError("citation source name or origin does not match archived file")
                        comparable = lambda text: re.sub(r"\s+", "", normalized(text))
                        matches = [item for item in chunks
                                   if item["page"] == record.page and item["section"] == record.section
                                   and comparable(record.text) in comparable(item["text"])]
                        if not matches:
                            raise ValueError("citation page/section/text does not match archived source")
                        if record.source_kind == "company_provided" and record.category != "background":
                            raise ValueError("company source documents are background, not availability or pricing evidence")
                        record.conflict_group = matches[0]["conflict_group"]
                        if record.conflict_group:
                            conflict_key = (digest, record.conflict_group)
                            required_conflicts[conflict_key] = {
                                item["evidence_id"] for item in chunks
                                if item["conflict_group"] == record.conflict_group}
                            included_conflicts.setdefault(conflict_key, set()).update(
                                item["evidence_id"] for item in matches
                                if comparable(record.text) == comparable(item["text"]))
                    clean[table].append(record.model_dump(mode="json"))
                except (ValueError, ValidationError, TypeError) as exc:
                    message = str(exc)[:600]
                    errors.append({"table": table, "row": number, "message": message})
        for conflict_key, required in required_conflicts.items():
            if not required.issubset(included_conflicts[conflict_key]):
                errors.append({"table": "evidence", "row": 0,
                               "message": f"known conflict group {conflict_key[1]} requires all complete source chunks"})
        offerings = {item["offering_id"] for item in clean["offerings"]}
        by_offering = {}
        for number, price in enumerate(clean["prices"], 2):
            if price["offering_id"] not in offerings:
                errors.append({"table": "prices", "row": number, "message": "price has no associated offering"})
            previous = by_offering.setdefault(price["offering_id"], [])
            if any(price["effective_from"] <= old["effective_to"] and old["effective_from"] <= price["effective_to"]
                   for old in previous):
                errors.append({"table": "prices", "row": number, "message": "overlapping price effective dates"})
            previous.append(price)
        if not clean["offerings"]:
            warnings.append("没有服务目录：本版本仅支持资料问答。")
        current = {item["offering_id"] for item in clean["prices"]
                   if item["effective_from"] <= today().isoformat() <= item["effective_to"]}
        missing = offerings - current
        if missing:
            warnings.append("以下服务缺少当前有效价格，费用待补充：" + ", ".join(sorted(missing)))
        if not clean["evidence"]:
            warnings.append("没有知识资料：方案依据不足时不会生成完整方案。")
        return clean, errors, warnings

    def preview_records(self, dataset_id, source_kind, raw, label="导入版本", extra_errors=None):
        clean, errors, warnings = self.validate(dataset_id, source_kind, raw)
        errors = [*(extra_errors or []), *errors]
        report = {
            "preview_id": uuid4().hex, "dataset_id": dataset_id, "source_kind": source_kind,
            "label": label[:100], "created_at": timestamp(), "valid": not errors,
            "errors": errors, "warnings": warnings, "counts": {key: len(value) for key, value in clean.items()},
            "payload": clean,
        }
        with self.connect() as db:
            db.execute("INSERT INTO previews VALUES (?,?)", (report["preview_id"], json.dumps(report, ensure_ascii=False)))
        return report

    def preview_uploads(self, dataset_id, source_kind, label, tables: dict[str, Upload], mappings, documents):
        raw, errors = {"offerings": [], "prices": [], "evidence": []}, []
        for table, upload in tables.items():
            target = "evidence" if table == "knowledge" else table
            if target not in raw:
                errors.append({"table": table, "row": 0, "message": "unknown table"})
                continue
            try:
                rows = read_table(upload, mappings.get(table, {}))
                for row in rows:
                    row.setdefault("dataset_id", dataset_id)
                    row.setdefault("version", label)
                    row.setdefault("source_kind", source_kind)
                    for key in ("max_gpu_count", "page"):
                        if isinstance(row.get(key), str) and re.fullmatch(r"\d+", row[key]):
                            row[key] = int(row[key])
                    if isinstance(row.get("active"), str):
                        if row["active"].lower() not in {"true", "false"}:
                            raise ValueError("active must be true or false")
                        row["active"] = row["active"].lower() == "true"
                raw[target] = rows
            except Exception as exc:
                errors.append({"table": table, "row": 0,
                               "message": str(exc)[:600] if isinstance(exc, ValueError) else "table parse failed; check file format"})
        for upload in documents:
            try:
                records, metadata = read_document(upload, dataset_id, label)
                raw["evidence"].extend(records)
                self.archive_source(metadata, upload.content)
            except Exception as exc:
                errors.append({"table": upload.name, "row": 0,
                               "message": str(exc)[:600] if isinstance(exc, ValueError) else "document parse failed"})
        return self.preview_records(dataset_id, source_kind, raw, label, errors)

    def preview(self, preview_id):
        with self.connect() as db:
            row = db.execute("SELECT report FROM previews WHERE preview_id=?", (preview_id,)).fetchone()
        if row is None:
            raise KeyError("preview not found")
        return json.loads(row[0])

    def activate(self, preview_id):
        report = self.preview(preview_id)
        if not report["valid"]:
            raise ValueError("invalid batch cannot be activated")
        version_id = uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clean, errors, _ = self.validate(report["dataset_id"], report["source_kind"], report["payload"])
            if errors:
                raise ValueError("batch no longer valid: " + errors[0]["message"])
            db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?)", (
                version_id, report["dataset_id"], report["source_kind"], report["label"],
                timestamp(), json.dumps(clean, ensure_ascii=False)))
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?)", (report["dataset_id"], version_id))
        return self.summary(self.version(version_id))

    def restore(self, dataset_id, version_id):
        record = self.version(version_id)
        if record["dataset_id"] != dataset_id:
            raise ValueError("version belongs to another dataset")
        clean, errors, _ = self.validate(dataset_id, record["source_kind"], record["payload"])
        if errors:
            raise ValueError("historical version cannot be enabled: " + errors[0]["message"])
        if any(before.get("conflict_group") != after["conflict_group"]
               for before, after in zip(record["payload"]["evidence"], clean["evidence"])):
            raise ValueError("historical conflict metadata has changed; reimport to create a new version")
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?)", (dataset_id, version_id))
        return self.active(dataset_id)

    def archive_source(self, metadata, content):
        from hashlib import sha256

        if sha256(content).hexdigest() != metadata["file_sha256"]:
            raise ValueError("source digest mismatch")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT metadata FROM sources WHERE file_sha256=?",
                                  (metadata["file_sha256"],)).fetchone()
            if existing is None:
                stored = {**metadata, "aliases": [metadata["name"]]}
                db.execute("INSERT INTO sources VALUES(?,?,?)", (
                    metadata["file_sha256"], json.dumps(stored, ensure_ascii=False), content))
            else:
                stored = json.loads(existing[0])
                if stored["source_kind"] != metadata["source_kind"]:
                    raise ValueError("source origin cannot be relabeled")
                stored["aliases"] = sorted({stored["name"], *stored.get("aliases", []), metadata["name"]})
                db.execute("UPDATE sources SET metadata=? WHERE file_sha256=?",
                           (json.dumps(stored, ensure_ascii=False), metadata["file_sha256"]))

    def source(self, version_id, digest):
        record = self.version(version_id)
        referenced = next((item for item in record["payload"]["evidence"]
                           if item.get("file_sha256") == digest), None)
        if referenced is None:
            raise KeyError("source is not part of this version")
        with self.connect() as db:
            row = db.execute("SELECT metadata,content FROM sources WHERE file_sha256=?", (digest,)).fetchone()
        if row is None:
            raise KeyError("source file is unavailable")
        return {**json.loads(row[0]), "name": referenced["source_file"]}, bytes(row[1])
