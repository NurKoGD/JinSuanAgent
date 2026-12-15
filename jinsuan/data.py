import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import Evidence, Offering, Price, Requirement
from .ingestion import normalized


ROOT = Path(__file__).resolve().parents[1]
SYNONYMS = (
    ("算力", "GPU", "推理", "资源", "租用"),
    ("价格", "费用", "预算", "计费", "小时"),
    ("适配", "兼容", "部署", "显存", "性能"),
    ("库存", "现货", "交付"),
    ("训练", "集群", "网络"),
    ("数据", "模拟", "真实", "导入"),
    ("主营", "业务", "行业应用", "Token", "公有云"),
    ("合作", "渠道", "租赁"),
    ("工期", "燚昇", "进展", "施工", "建设"),
)


def _region_key(value: str) -> str:
    """Compare shorthand labels without changing the stored source label."""
    text = re.sub(r"\s+", "", value).casefold()
    for prefix in ("演示区域", "区域", "region"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


class Catalog:
    def __init__(self, db_path: Path, source_dir: Path = ROOT / "demo"):
        raw = json.loads((source_dir / "catalog.json").read_text(encoding="utf-8"))
        raw["evidence"] = json.loads((source_dir / "knowledge.json").read_text(encoding="utf-8"))
        self._initialize(db_path, raw)

    @classmethod
    def from_records(cls, db_path: Path, raw: dict):
        instance = cls.__new__(cls)
        instance._initialize(db_path, raw)
        return instance

    def _initialize(self, db_path, raw):
        self.offerings = [Offering.model_validate(item) for item in raw["offerings"]]
        self.prices = [Price.model_validate(item) for item in raw["prices"]]
        self.evidence = [Evidence.model_validate(item) for item in raw["evidence"]]
        ids = [(item.dataset_id, item.offering_id) for item in self.offerings]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate offering")
        for price in self.prices:
            if (price.dataset_id, price.offering_id) not in ids:
                raise ValueError("price has no associated offering")
            if date.fromisoformat(price.effective_from) > date.fromisoformat(price.effective_to):
                raise ValueError("invalid price effective range")
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as db:
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge USING fts5("
                "evidence_id UNINDEXED, dataset_id UNINDEXED, text, tokenize='trigram')"
            )
            db.execute("DELETE FROM knowledge")
            db.executemany(
                "INSERT INTO knowledge VALUES (?, ?, ?)",
                [(item.evidence_id, item.dataset_id, normalized(item.text)) for item in self.evidence],
            )

    @classmethod
    def demo(cls, db_path: Path) -> "Catalog":
        return cls(db_path)

    def search(self, query: str, dataset_id: str) -> list[dict]:
        query = normalized(query)
        terms = set(re.findall(r"[a-zA-Z0-9_-]+|[\u4e00-\u9fff]+", query))
        for group in SYNONYMS:
            if any(term.lower() in query.lower() for term in group):
                terms.update(group)
        if not terms:
            return []
        long_terms = [term for term in terms if len(term) >= 3]
        found: set[str] = set()
        with sqlite3.connect(self.db_path) as db:
            if long_terms:
                expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in long_terms)
                rows = db.execute(
                    "SELECT evidence_id FROM knowledge WHERE knowledge MATCH ? AND dataset_id = ?",
                    (expression, dataset_id),
                )
                found.update(row[0] for row in rows)
            # FTS5 trigram cannot match two-character terms such as 算力.
            short_terms = [term for term in terms if len(term) < 3]
            for term in short_terms:
                rows = db.execute(
                    "SELECT evidence_id FROM knowledge WHERE dataset_id = ? AND instr(lower(text), lower(?)) > 0",
                    (dataset_id, term),
                )
                found.update(row[0] for row in rows)
        matches = [
            item for item in self.evidence
            if item.dataset_id == dataset_id and item.evidence_id in found
        ]
        matches.sort(
            key=lambda item: sum(term.lower() in normalized(item.text).lower() for term in terms),
            reverse=True,
        )
        selected = matches[:5]
        groups = {item.conflict_group for item in selected if item.conflict_group}
        related = [item for item in self.evidence if item.dataset_id == dataset_id
                   and item.conflict_group in groups and item not in selected]
        # Known conflicts must travel together rather than leaving a misleading single excerpt.
        selected.extend(related)
        return [item.model_dump() for item in selected]

    def find_offerings(self, req: Requirement, dataset_id: str) -> dict:
        candidates, excluded = [], []
        for offering in self.offerings:
            if offering.dataset_id != dataset_id or not offering.active:
                continue
            reasons = []
            if req.min_vram_gib and offering.vram_gib < req.min_vram_gib:
                reasons.append("single_card_memory_below_minimum")
            if req.gpu_count and offering.max_gpu_count < req.gpu_count:
                reasons.append("insufficient_gpu_count")
            if req.region and _region_key(req.region) != _region_key(offering.region):
                reasons.append("region_mismatch")
            item = offering.model_dump(mode="json")
            if reasons:
                excluded.append({**item, "reasons": reasons})
            else:
                candidates.append({**item, "pending": ["compatibility_unverified", "stock_unverified"]})
        return {"candidates": candidates, "excluded": excluded}

    def price_for(self, offering_id: str, dataset_id: str, as_of: str | None = None) -> Price:
        today = as_of or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        matches = [
            item for item in self.prices
            if item.dataset_id == dataset_id and item.offering_id == offering_id
            and item.effective_from <= today <= item.effective_to
        ]
        if len(matches) != 1:
            raise ValueError("a unique current price is required")
        return matches[0]
