"""Human annotations stored separately from immutable generated proposals."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RevisionConflict(ValueError):
    pass


class EditableFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(default="算力服务初步方案", min_length=1, max_length=160)
    customer_name: str = Field(default="", max_length=160)
    author: str = Field(default="", max_length=100)
    summary: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=8000)
    selected_offering_id: str = Field(default="", max_length=80)

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must not be blank")
        return value

    @field_validator("*")
    @classmethod
    def word_xml_text(cls, value: str) -> str:
        for character in value:
            codepoint = ord(character)
            if not (codepoint in (9, 10, 13) or 0x20 <= codepoint <= 0xD7FF
                    or 0xE000 <= codepoint <= 0xFFFD or 0x10000 <= codepoint <= 0x10FFFF):
                raise ValueError("text contains a character invalid for Word XML")
        return value


class ProposalDocuments:
    def __init__(self, registry: Path):
        self.registry = registry
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS proposal_revisions(
                    revision_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    revision_number INTEGER NOT NULL CHECK(revision_number > 0),
                    base_revision_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    fields TEXT NOT NULL,
                    UNIQUE(thread_id, run_id, revision_number))
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.registry, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def document(self, thread_id, run_id, revision_id="generated"):
        with self._connect() as db:
            # Keep the selected revision and latest/history metadata in one read snapshot.
            db.execute("BEGIN")
            return self._document(db, thread_id, run_id, revision_id)

    @staticmethod
    def _document(db, thread_id, run_id, revision_id):
        proposal = db.execute(
            "SELECT p.created_at, p.proposal FROM proposals AS p "
            "JOIN consultations AS c ON c.thread_id=p.thread_id "
            "WHERE p.thread_id=? AND p.run_id=?", (thread_id, run_id),
        ).fetchone()
        if proposal is None:
            raise KeyError("proposal not found for this consultation and run")
        rows = db.execute(
            "SELECT revision_id, revision_number, created_at, fields FROM proposal_revisions "
            "WHERE thread_id=? AND run_id=? ORDER BY revision_number", (thread_id, run_id),
        ).fetchall()
        original = {"revision_id": "generated", "revision_number": 0, "created_at": proposal["created_at"]}
        revisions = [original, *[
            {key: row[key] for key in ("revision_id", "revision_number", "created_at")}
            for row in rows]]
        if revision_id == "generated":
            selected, fields = original, EditableFields().model_dump()
        else:
            selected = next((row for row in rows if row["revision_id"] == revision_id), None)
            if selected is None:
                raise KeyError("revision not found for this consultation and run")
            fields = json.loads(selected["fields"])
        return {
            "thread_id": thread_id, "run_id": run_id, "base_created_at": proposal["created_at"],
            "proposal": json.loads(proposal["proposal"]), "fields": fields,
            "revision_id": selected["revision_id"], "revision_number": selected["revision_number"],
            "created_at": selected["created_at"], "latest_revision_id": revisions[-1]["revision_id"],
            "revisions": revisions,
        }

    def save(self, thread_id, run_id, base_revision_id, fields: dict):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            base = self._document(db, thread_id, run_id, base_revision_id)
            if base["latest_revision_id"] != base_revision_id:
                raise RevisionConflict("proposal has a newer revision; reload before saving")
            if not isinstance(fields, dict):
                raise ValueError("fields must be a dictionary")
            clean = EditableFields.model_validate(fields).model_dump()
            selection = clean["selected_offering_id"]
            if selection and selection not in {
                    item["offering_id"] for item in base["proposal"].get("candidates", [])}:
                raise ValueError("selected offering must match a snapshot candidate")
            revision_id = uuid4().hex
            created_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
            db.execute(
                "INSERT INTO proposal_revisions "
                "(revision_id, thread_id, run_id, revision_number, base_revision_id, created_at, fields) "
                "VALUES(?,?,?,?,?,?,?)",
                (revision_id, thread_id, run_id, base["revision_number"] + 1,
                 base_revision_id, created_at, json.dumps(clean, ensure_ascii=False)),
            )
            return self._document(db, thread_id, run_id, revision_id)
