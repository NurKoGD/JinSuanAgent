import copy
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def package():
    raw = json.loads((ROOT / "demo/catalog.json").read_text(encoding="utf-8"))
    raw["evidence"] = json.loads((ROOT / "demo/knowledge.json").read_text(encoding="utf-8"))
    return raw


def test_preview_activation_and_restore_are_immutable(tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    old = store.active("demo-v1")
    raw = package()
    raw["prices"][1]["amount_cny"] = "7"
    preview = store.preview_records("demo-v1", "synthetic", raw, "replacement")
    assert preview["valid"]
    assert store.active("demo-v1")["version_id"] == old["version_id"]
    new = store.activate(preview["preview_id"])
    assert new["version_id"] != old["version_id"]
    assert store.catalog(old["version_id"]).price_for("DEMO-GPU-02", "demo-v1").amount_cny == 6
    assert store.catalog(new["version_id"]).price_for("DEMO-GPU-02", "demo-v1").amount_cny == 7
    store.restore("demo-v1", old["version_id"])
    assert DatasetStore(tmp_path).active("demo-v1")["version_id"] == old["version_id"]


@pytest.mark.parametrize("problem", ["unit", "expired", "orphan", "duplicate", "overlap", "origin", "date"])
def test_invalid_whole_batch_cannot_activate(tmp_path, problem):
    from jinsuan.datasets import DatasetStore

    raw = package()
    if problem == "unit":
        raw["prices"][0]["unit"] = "CNY/month"
    elif problem == "expired":
        raw["prices"][0]["effective_to"] = "2020-01-01"
    elif problem == "orphan":
        raw["prices"][0]["offering_id"] = "missing"
    elif problem == "duplicate":
        raw["offerings"].append(copy.deepcopy(raw["offerings"][0]))
    elif problem == "overlap":
        raw["prices"].append({**raw["prices"][0], "price_id": "another"})
    elif problem == "origin":
        raw["prices"][0]["source_kind"] = "company_provided"
    elif problem == "date":
        raw["prices"][0]["effective_from"] = "2026-99-99"
    store = DatasetStore(tmp_path)
    previous = store.active("demo-v1")
    preview = store.preview_records("demo-v1", "synthetic", raw)
    assert not preview["valid"]
    assert preview["errors"]
    with pytest.raises(ValueError):
        store.activate(preview["preview_id"])
    assert store.active("demo-v1") == previous


def test_enterprise_missing_price_never_borrows_demo(tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    raw = package()
    for records in raw.values():
        for record in records:
            record.update(dataset_id="enterprise", source_kind="company_provided")
    raw["prices"] = []
    preview = store.preview_records("enterprise", "company_provided", raw)
    assert preview["valid"]
    assert preview["warnings"]
    version = store.activate(preview["preview_id"])
    catalog = store.catalog(version["version_id"])
    with pytest.raises(ValueError, match="price"):
        catalog.price_for("DEMO-GPU-02", "enterprise")
    assert catalog.search("费用", "demo-v1") == []
    relabeled = store.preview_records("enterprise", "synthetic", package())
    assert not relabeled["valid"]


def test_csv_upload_mapping_has_row_errors_and_preview(tmp_path):
    from jinsuan.datasets import DatasetStore
    from jinsuan.ingestion import Upload

    store = DatasetStore(tmp_path)
    preview = store.preview_uploads(
        "custom", "synthetic", "mapped", {
            "offerings": Upload("services.csv", "编号,名称,显存,卡数,地域\nx1,演示,48,1,A\n".encode()),
            "prices": Upload("prices.csv", b"price_id,offering_id,amount_cny,unit,effective_from,effective_to\np1,x1,7,CNY/GPU/hour,2026-01-01,2027-12-31\n"),
        }, {"offerings": {"offering_id": "编号", "name": "名称", "vram_gib": "显存", "max_gpu_count": "卡数", "region": "地域"}}, [])
    assert preview["valid"], preview["errors"]
    assert preview["counts"]["offerings"] == 1
    assert store.active_or_none("custom") is None
    store.activate(preview["preview_id"])
    assert store.active("custom")["source_kind"] == "synthetic"


def test_forged_source_provenance_and_noncanonical_dates_are_rejected(tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    raw = package()
    raw["evidence"][0].update(file_sha256="a" * 64, page=100, source_kind="company_provided", category="background")
    raw["prices"][0]["effective_from"] = "20260101"
    report = store.preview_records("demo-v1", "synthetic", raw)
    assert not report["valid"]
    assert any(error["table"] == "evidence" for error in report["errors"])
    assert any(error["table"] == "prices" for error in report["errors"])


def test_activation_revalidates_expiry_and_corrupt_xlsx_is_preview_error(tmp_path, monkeypatch):
    from datetime import date
    import jinsuan.datasets as module
    from jinsuan.ingestion import Upload

    store = module.DatasetStore(tmp_path)
    preview = store.preview_records("demo-v1", "synthetic", package())
    assert preview["valid"]
    monkeypatch.setattr(module, "today", lambda: date(2028, 1, 1))
    with pytest.raises(ValueError, match="valid"):
        store.activate(preview["preview_id"])
    broken = store.preview_uploads("demo-v1", "synthetic", "bad", {"prices": Upload("bad.xlsx", b"not-a-zip")}, {}, [])
    assert not broken["valid"]
    assert broken["errors"][0]["table"] == "prices"
