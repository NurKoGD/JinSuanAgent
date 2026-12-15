import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from langsmith import tracing_context

from .agent import build_graph, new_turn
from .config import Settings
from .data import Catalog
from .datasets import DatasetStore, timestamp
from .model import DeepSeekModel
from .proposal_revisions import ProposalDocuments


PUBLIC_FIELDS = (
    "run_id", "mode", "model_id", "requirement", "requirement_revision",
    "intent", "missing", "notes", "dialogue", "evidence", "matches", "costs",
    "proposal", "trace", "tool_count", "active_seconds", "status", "answer", "error", "usage",
    "data_version_id", "source_kind",
    "pricing_date",
)


class ConsultationBusy(ValueError):
    pass


class ConsultationService:
    def __init__(self, graph, model, data_dir: Path, datasets: DatasetStore):
        self.graph = graph
        self.model = model
        self.datasets = datasets
        self.registry = data_dir / "consultations.db"
        self.locks: dict[str, asyncio.Lock] = {}
        with sqlite3.connect(self.registry) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS consultations("
                "thread_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, "
                "created_at TEXT NOT NULL, title TEXT NOT NULL)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS proposals("
                       "thread_id TEXT NOT NULL, run_id TEXT NOT NULL, created_at TEXT NOT NULL, "
                       "proposal TEXT NOT NULL, PRIMARY KEY(thread_id,run_id))")
        self.documents = ProposalDocuments(self.registry)

    def _record(self, thread_id):
        with sqlite3.connect(self.registry) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM consultations WHERE thread_id = ?", (thread_id,)
            ).fetchone()
        if row is None:
            raise KeyError("consultation not found")
        return dict(row)

    def create(self, dataset_id="demo-v1"):
        self.datasets.active(dataset_id)
        record = {
            "thread_id": uuid4().hex, "dataset_id": dataset_id,
            "created_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "title": "新咨询",
        }
        with sqlite3.connect(self.registry) as db:
            db.execute(
                "INSERT INTO consultations VALUES (:thread_id, :dataset_id, :created_at, :title)", record
            )
        return record

    def list(self):
        with sqlite3.connect(self.registry) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row) for row in db.execute(
                    "SELECT * FROM consultations ORDER BY created_at DESC LIMIT 100"
                )
            ]

    def config(self, thread_id):
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 50}

    async def public_state(self, thread_id):
        record = self._record(thread_id)
        snapshot = await self.graph.aget_state(self.config(thread_id))
        state = snapshot.values
        result = {name: state[name] for name in PUBLIC_FIELDS if name in state}
        pending = [
            item.value for task in snapshot.tasks for item in getattr(task, "interrupts", ())
        ]
        version_id = state.get("data_version_id") or ("legacy-demo-v1" if state else self.datasets.active(record["dataset_id"])["version_id"])
        data_version = self.datasets.summary(self.datasets.version(version_id))
        return {
            **record, "status": "new", **result, "pending_questions": pending,
            "data_version_id": version_id, "data_version": data_version,
            "source_kind": data_version["source_kind"],
            "busy": self.locks.get(thread_id, asyncio.Lock()).locked(),
            "mode": getattr(self.model, "mode", "unconfigured"),
        }

    def proposals(self, thread_id):
        self._record(thread_id)
        with sqlite3.connect(self.registry) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM proposals WHERE thread_id=? ORDER BY created_at DESC", (thread_id,))
            return [{**dict(row), "proposal": json.loads(row["proposal"])} for row in rows]

    async def send(self, thread_id: str, text: str):
        record = self._record(thread_id)
        if self.model is None:
            raise RuntimeError("model_not_configured")
        lock = self.locks.setdefault(thread_id, asyncio.Lock())
        if lock.locked():
            raise ConsultationBusy("consultation is running")
        async with lock:
            snapshot = await self.graph.aget_state(self.config(thread_id))
            pending = any(
                getattr(task, "interrupts", ()) for task in snapshot.tasks
            )
            with sqlite3.connect(self.registry) as db:
                db.execute(
                    "UPDATE consultations SET title = ? WHERE thread_id = ? AND title = ?",
                    (text[:36], thread_id, "新咨询"),
                )
            if pending:
                migration = {}
                if not snapshot.values.get("data_version_id"):
                    migration.update(data_version_id="legacy-demo-v1", source_kind="synthetic")
                if not snapshot.values.get("pricing_date"):
                    saved_at = datetime.fromisoformat(snapshot.created_at or record["created_at"])
                    migration["pricing_date"] = saved_at.astimezone(timezone(timedelta(hours=8))).date().isoformat()
                if migration:
                    await self.graph.aupdate_state(self.config(thread_id), migration)
                payload = Command(resume=text)
            else:
                version = self.datasets.active(record["dataset_id"])
                payload = {**new_turn(text, record["dataset_id"]),
                           "data_version_id": version["version_id"], "source_kind": version["source_kind"]}
            with tracing_context(enabled=False):
                result = await self.graph.ainvoke(payload, self.config(thread_id))
            if result.get("proposal"):
                with sqlite3.connect(self.registry) as db:
                    db.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?,?)", (
                        thread_id, result["run_id"], timestamp(), json.dumps(result["proposal"], ensure_ascii=False)))
            response = await self.public_state(thread_id)
        return {**response, "busy": False}


@asynccontextmanager
async def open_service(data_dir: Path | None = None, model=None):
    if data_dir is None:
        try:
            settings = Settings.load()
            data_dir = settings.data_dir
            model = model or DeepSeekModel(settings)
        except ValueError:
            from .config import ROOT

            data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    datasets = DatasetStore(data_dir)
    async with AsyncSqliteSaver.from_conn_string(str(data_dir / "checkpoints.db")) as saver:
        graph = build_graph(model, datasets, saver)
        yield ConsultationService(graph, model, data_dir, datasets)
