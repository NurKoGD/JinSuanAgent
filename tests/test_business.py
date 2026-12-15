from decimal import Decimal

import pytest
from pydantic import ValidationError


def requirements(**overrides):
    from jinsuan.models import Requirement

    return Requirement(
        **{
            "purpose": "inference_validation",
            "gpu_count": 1,
            "min_vram_gib": "32",
            "hours_per_day": "8",
            "days": 20,
            "budget_cny": "1500",
            **overrides,
        }
    )


def test_filter_uses_single_card_memory_and_keeps_unknown_constraints(tmp_path):
    from jinsuan.data import Catalog

    catalog = Catalog.demo(tmp_path / "knowledge.db")
    result = catalog.find_offerings(requirements(), "demo-v1")
    assert [item["offering_id"] for item in result["candidates"]] == ["DEMO-GPU-02", "DEMO-GPU-03"]
    assert result["excluded"][0]["offering_id"] == "DEMO-GPU-01"
    assert all("compatibility_unverified" in item["pending"] for item in result["candidates"])


@pytest.mark.parametrize(
    ("requested", "stored"),
    [
        ("A", "演示区域A"),
        ("区域B", "演示区域B"),
        ("演示区域 C", "演示区域C"),
        ("region-a", "region-a"),
    ],
)
def test_region_filter_accepts_shorthand_without_switching_regions(tmp_path, requested, stored):
    from jinsuan.data import Catalog
    from jinsuan.models import Offering

    catalog = Catalog.demo(tmp_path / f"{requested.replace(' ', '')}.db")
    catalog.offerings.append(
        Offering(
            offering_id="SYN-REGION",
            dataset_id="demo-v1",
            version="test",
            name="synthetic region fixture",
            vram_gib="48",
            max_gpu_count=1,
            region=stored,
            source_kind="synthetic",
        )
    )
    result = catalog.find_offerings(
        requirements(region=requested),
        "demo-v1",
    )
    assert "SYN-REGION" in {item["offering_id"] for item in result["candidates"]}
    assert all(
        item["offering_id"] == "SYN-REGION"
        or item["region"] == stored
        or "region_mismatch" in item["reasons"]
        for item in result["excluded"]
    )


def test_region_filter_does_not_fall_back_to_a_different_label(tmp_path):
    from jinsuan.data import Catalog

    catalog = Catalog.demo(tmp_path / "region-mismatch.db")
    result = catalog.find_offerings(
        requirements(region="D"),
        "demo-v1",
    )
    assert result["candidates"] == []
    assert all("region_mismatch" in item["reasons"] for item in result["excluded"])


def test_cost_uses_decimal_and_does_not_silently_shorten_usage(tmp_path):
    from jinsuan.data import Catalog
    from jinsuan.tools import compute_cost

    catalog = Catalog.demo(tmp_path / "knowledge.db")
    result = compute_cost(catalog, requirements(budget_cny="800"), "DEMO-GPU-02", "demo-v1", 2)
    assert result["amount_cny"] == "960.00"
    assert result["over_budget_cny"] == "160.00"
    assert result["inputs"]["days"] == 20
    assert result["requirement_revision"] == 2
    assert result["source_kind"] == "synthetic"
    assert Decimal(result["amount_cny"]) == Decimal("960")


@pytest.mark.parametrize(
    "changes",
    [
        {"gpu_count": 0}, {"gpu_count": 1.5}, {"days": -1},
        {"hours_per_day": "25"}, {"hours_per_day": "NaN"},
        {"budget_cny": "-1"}, {"min_vram_gib": "0"},
        {"days": 10**28}, {"budget_cny": "1e500"},
        {"hours_per_day": "0." + "1" * 100},
    ],
)
def test_invalid_requirements_are_rejected(changes):
    with pytest.raises(ValidationError):
        requirements(**changes)


def test_missing_fields_block_estimate(tmp_path):
    from jinsuan.data import Catalog
    from jinsuan.models import Requirement
    from jinsuan.tools import compute_cost

    req = Requirement(gpu_count=1, min_vram_gib="32", budget_cny="1500")
    assert "days" in req.missing()
    with pytest.raises(ValueError, match="missing"):
        compute_cost(Catalog.demo(tmp_path / "kb.db"), req, "DEMO-GPU-02", "demo-v1", 1)


def test_retrieval_supports_chinese_short_words_and_dataset_isolation(tmp_path):
    from jinsuan.data import Catalog

    catalog = Catalog.demo(tmp_path / "kb.db")
    hits = catalog.search("算力", "demo-v1")
    assert hits
    assert all(hit["dataset_id"] == "demo-v1" for hit in hits)
    assert all(hit["source_kind"] == "synthetic" for hit in hits)
    assert catalog.search("算力", "enterprise-v1") == []
    assert catalog.search("公司董事长私人电话", "demo-v1") == []


def test_price_absent_and_wrong_dataset_fail_closed(tmp_path):
    from jinsuan.data import Catalog
    from jinsuan.tools import compute_cost

    catalog = Catalog.demo(tmp_path / "kb.db")
    with pytest.raises(ValueError, match="offering"):
        compute_cost(catalog, requirements(), "DEMO-GPU-02", "enterprise-v1", 1)
    catalog.prices = []
    with pytest.raises(ValueError, match="price"):
        compute_cost(catalog, requirements(), "DEMO-GPU-02", "demo-v1", 1)


def test_price_magnitude_is_bounded():
    from jinsuan.models import Price

    with pytest.raises(ValidationError):
        Price(
            price_id="p", offering_id="o", dataset_id="d", version="1",
            amount_cny="1e500", unit="CNY/GPU/hour", effective_from="2026-01-01",
            effective_to="2027-01-01", source_kind="synthetic",
        )
