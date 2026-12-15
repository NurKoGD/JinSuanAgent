import csv
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from jinsuan.data import Catalog
from jinsuan.models import Evidence, Offering, Price, Requirement
from jinsuan.tools import compute_cost


ROOT = Path(__file__).resolve().parents[1]
EXPANDED = ROOT / "demo" / "expanded"
PACKAGES = [EXPANDED, EXPANDED / "replacement"]
AS_OF = date(2026, 11, 29)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("package,version", list(zip(PACKAGES, ["2026-11-29.2", "2026-11-29.3"])))
def test_package_counts_schema_identity_and_current_prices(package, version, tmp_path):
    raw = read_json(package / "catalog.json")
    assert set(raw) == {"offerings", "prices"}
    catalog = Catalog(tmp_path / "knowledge.db", source_dir=package)
    assert len(catalog.offerings) == len(catalog.prices) == 8
    assert len(catalog.evidence) == 20
    records = catalog.offerings + catalog.prices + catalog.evidence
    assert {item.dataset_id for item in records} == {"demo-v1"}
    assert {item.version for item in records} == {version}
    assert {item.source_kind for item in records} == {"synthetic"}
    assert len({item.offering_id for item in catalog.offerings}) == 8
    assert len({item.price_id for item in catalog.prices}) == 8
    assert {item.evidence_id for item in catalog.evidence} == {
        f"DEMO-FAQ-{number:02d}" for number in range(1, 21)
    }
    assert all(0 < item.vram_gib <= 96 and item.active for item in catalog.offerings)
    assert {item.offering_id for item in catalog.prices} == {
        item.offering_id for item in catalog.offerings
    }
    for offering in catalog.offerings:
        prices = [item for item in catalog.prices if item.offering_id == offering.offering_id]
        assert len(prices) == 1  # One interval per offering precludes overlapping prices.
        price = prices[0]
        assert date.fromisoformat(price.effective_from) <= AS_OF <= date.fromisoformat(price.effective_to)
        assert price.unit == "CNY/GPU/hour"


def test_expanded_preserves_legacy_specs_prices_and_faq_text():
    legacy = read_json(ROOT / "demo" / "catalog.json")
    expanded = read_json(EXPANDED / "catalog.json")
    for key in ("offerings", "prices"):
        assert [dict(item, version="2026-11-29.1") for item in expanded[key][:3]] == legacy[key]
    original = read_json(ROOT / "demo" / "knowledge.json")
    for package in PACKAGES:
        first_six = read_json(package / "knowledge.json")[:6]
        assert [
            {key: item[key] for key in ("evidence_id", "section", "text")}
            for item in first_six
        ] == [
            {key: item[key] for key in ("evidence_id", "section", "text")}
            for item in original
        ]


@pytest.mark.parametrize("package", PACKAGES)
def test_faq_is_exact_citable_source_for_all_twenty_items(package):
    faq = (package / "faq.md").read_text(encoding="utf-8")
    chunks = re.split(r"^## ", faq, flags=re.MULTILINE)
    assert "synthetic" in chunks[0]
    assert "合成" in chunks[0]
    assert len(chunks[1:]) == 20
    sections = {}
    for chunk in chunks[1:]:
        heading, text = chunk.split("\n", 1)
        sections[heading] = text.strip()
    for item in read_json(package / "knowledge.json"):
        evidence = Evidence.model_validate(item)
        assert evidence.version in chunks[0]
        assert evidence.source_file == (package / "faq.md").relative_to(ROOT).as_posix()
        assert (ROOT / evidence.source_file).is_file()
        assert sections[evidence.section] == evidence.text


@pytest.mark.parametrize("package", PACKAGES)
@pytest.mark.parametrize("table,model", [("offerings", Offering), ("prices", Price), ("knowledge", Evidence)])
def test_import_csv_matches_json_without_losing_synthetic_origin(package, table, model):
    with (package / f"{table}.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        assert len(reader.fieldnames) == len(set(reader.fieldnames))
        rows = list(reader)
    expected = read_json(package / "knowledge.json") if table == "knowledge" else read_json(package / "catalog.json")[table]
    assert set(reader.fieldnames) == set(expected[0])
    for row in rows:
        assert None not in row and None not in row.values()
        if table == "offerings":
            row["max_gpu_count"] = int(row["max_gpu_count"])
    assert [model.model_validate(row) for row in rows] == [model.model_validate(row) for row in expected]
    assert {row["source_kind"] for row in rows} == {"synthetic"}


def test_replacement_is_complete_and_changes_price_and_one_service(tmp_path):
    base = Catalog(tmp_path / "base.db", source_dir=EXPANDED)
    replacement = Catalog(tmp_path / "replacement.db", source_dir=EXPANDED / "replacement")
    before = {item.offering_id for item in base.offerings}
    after = {item.offering_id for item in replacement.offerings}
    assert before - after == {"DEMO-GPU-08"}
    assert after - before == {"DEMO-GPU-09"}
    assert {item.offering_id for item in replacement.prices} == after
    prices_before = {item.offering_id: item.amount_cny for item in base.prices}
    prices_after = {item.offering_id: item.amount_cny for item in replacement.prices}
    assert prices_before["DEMO-GPU-02"] == Decimal("6")
    assert prices_after["DEMO-GPU-02"] == Decimal("7")
    assert {
        key for key in before & after if prices_before[key] != prices_after[key]
    } == {"DEMO-GPU-02"}
    req = Requirement(purpose="inference_validation", gpu_count=1, min_vram_gib="48",
                      hours_per_day="8", days=20, budget_cny="1500")
    assert compute_cost(base, req, "DEMO-GPU-02", "demo-v1", 1)["amount_cny"] == "960.00"
    assert compute_cost(replacement, req, "DEMO-GPU-02", "demo-v1", 2)["amount_cny"] == "1120.00"


def test_csv_packages_can_be_imported_and_replaced_as_synthetic(tmp_path):
    from jinsuan.datasets import DatasetStore
    from jinsuan.ingestion import Upload

    store = DatasetStore(tmp_path)
    versions = []
    for package, expected_price in zip(PACKAGES, [Decimal("6"), Decimal("7")]):
        uploads = {
            table: Upload(f"{table}.csv", (package / f"{table}.csv").read_bytes())
            for table in ("offerings", "prices", "knowledge")
        }
        preview = store.preview_uploads("demo-v1", "synthetic", package.name, uploads, {}, [])
        assert preview["valid"], preview["errors"]
        assert not preview["warnings"]
        assert preview["counts"] == {"offerings": 8, "prices": 8, "evidence": 20}
        version = store.activate(preview["preview_id"])
        versions.append(version["version_id"])
        assert store.active("demo-v1")["version_id"] == version["version_id"]
        imported = store.catalog(version["version_id"])
        assert imported.price_for("DEMO-GPU-02", "demo-v1").amount_cny == expected_price
        assert {item.source_kind for item in imported.offerings + imported.prices + imported.evidence} == {"synthetic"}
    assert versions[0] != versions[1]
    assert store.catalog(versions[0]).price_for("DEMO-GPU-02", "demo-v1").amount_cny == 6
    assert "DEMO-GPU-08" not in {item.offering_id for item in store.catalog(versions[1]).offerings}
    assert "DEMO-GPU-09" in {item.offering_id for item in store.catalog(versions[1]).offerings}


def test_six_compatibility_notes_explicitly_retain_unknown_status(tmp_path):
    notes = read_json(EXPANDED / "compatibility.json")
    assert len(notes) == 6
    assert len({item["note_id"] for item in notes}) == 6
    offering_ids = {item["offering_id"] for item in read_json(EXPANDED / "catalog.json")["offerings"]}
    for item in notes:
        assert item["source_kind"] == "synthetic"
        assert item["dataset_id"] == "demo-v1"
        assert item["version"] == "2026-11-29.2"
        assert item["offering_id"] in offering_ids
        assert item["status"] == "unknown"
        assert item["deployment_verified"] is False
        assert "合成" in item["text"]
        assert "未验证" in item["text"]
    catalog = Catalog(tmp_path / "notes.db", source_dir=EXPANDED)
    candidates = catalog.find_offerings(Requirement(software="CUDA"), "demo-v1")["candidates"]
    assert len(candidates) == 8
    assert all("compatibility_unverified" in item["pending"] for item in candidates)


def test_twelve_labeled_consultations_have_executable_expected_outcomes(tmp_path):
    examples = read_json(EXPANDED / "consultations.json")
    assert len(examples) == 12
    assert len({item["example_id"] for item in examples}) == 12
    assert len({item["label"] for item in examples}) == 12
    catalog = Catalog(tmp_path / "examples.db", source_dir=EXPANDED)
    for item in examples:
        assert item["source_kind"] == "synthetic"
        assert item["dataset_id"] == "demo-v1"
        assert item["version"] == "2026-11-29.2"
        assert item["query"].strip()
        req = Requirement.model_validate(item["expected_constraints"])
        outcome = item["expected_outcome"]
        assert "合成" in outcome["text"]
        if outcome["status"] == "needs_input":
            assert req.missing() == outcome["missing_fields"]
        elif outcome["status"] in {"candidates", "no_match", "over_budget"}:
            assert not req.missing()
            found = catalog.find_offerings(req, "demo-v1")
            ids = [match["offering_id"] for match in found["candidates"]]
            assert ids == outcome["candidate_ids"], item["example_id"]
            assert bool(ids) == (outcome["status"] != "no_match")
            assert all("compatibility_unverified" in match["pending"] for match in found["candidates"])
            if "estimate" in outcome:
                expected = outcome["estimate"]
                cost = compute_cost(catalog, req, expected["offering_id"], "demo-v1", 1)
                for key in ("amount_cny", "over_budget_cny", "within_budget"):
                    assert cost[key] == expected[key]
        else:
            assert outcome["status"] in {"knowledge", "out_of_scope"}
            if outcome["status"] == "knowledge":
                assert outcome["evidence_ids"]
                assert set(outcome["evidence_ids"]) <= {item.evidence_id for item in catalog.evidence}


@pytest.mark.parametrize("fixture", ["wrong_unit", "orphan_price"])
def test_invalid_catalog_fixtures_are_separate_and_rejected(fixture, tmp_path):
    raw = read_json(EXPANDED / "invalid" / f"{fixture}.json")
    for record in raw["offerings"] + raw["prices"]:
        assert record["source_kind"] == "synthetic"
    (tmp_path / "catalog.json").write_text(json.dumps(raw), encoding="utf-8")
    (tmp_path / "knowledge.json").write_text("[]", encoding="utf-8")
    error, message = (ValidationError, "unit") if fixture == "wrong_unit" else (ValueError, "offering")
    with pytest.raises(error, match=message):
        Catalog(tmp_path / "invalid.db", source_dir=tmp_path)


def test_new_corpus_makes_no_company_availability_or_deployment_claims():
    for package in PACKAGES:
        evidence = read_json(package / "knowledge.json")
        assert "不代表上海锦源昇实际在售资源" in evidence[0]["text"]
        assert "不代表实时库存或现货" in evidence[3]["text"]
        for item in evidence[6:]:
            assert "合成" in item["text"]
            assert "上海锦源昇" not in item["text"]
        for item in read_json(package / "catalog.json")["offerings"]:
            assert item["name"].startswith("DEMO ")
            assert item["region"].startswith("演示区域")
    text = "\n".join(path.read_text(encoding="utf-8") for path in EXPANDED.rglob("*") if path.suffix in {".json", ".csv", ".md"})
    for claim in ("公司现货充足", "公司实际可供", "保证兼容", "保证交付", "已完成真实部署", "已通过实机测试"):
        assert claim not in text
