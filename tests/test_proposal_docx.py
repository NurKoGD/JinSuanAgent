"""Synthetic, in-memory acceptance cases for the snapshot Word exporter."""

from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document
from lxml import etree

from jinsuan.proposal_docx import build_proposal_docx


@pytest.fixture
def snapshot():
    offering = {
        "offering_id": "SYN-GPU-A", "dataset_id": "synthetic-fixture",
        "version": "catalog-old", "name": "合成候选甲", "vram_gib": "48",
        "max_gpu_count": 2, "region": "合成华东", "source_kind": "synthetic",
        "active": True, "pending": ["compatibility_unverified", "stock_unverified"],
    }
    second = {**offering, "offering_id": "SYN-GPU-B", "name": "合成候选乙"}
    third = {**offering, "offering_id": "SYN-GPU-C", "name": "合成候选丙"}
    return {
        "thread_id": "synthetic-thread", "run_id": "synthetic-run",
        "base_created_at": "2026-11-20T01:02:03+08:00",
        "proposal": {
            "run_id": "synthetic-run", "dataset_id": "synthetic-fixture",
            "data_version_id": "immutable-data-old", "source_kind": "synthetic",
            "requirements": {
                "purpose": "合成推理验证", "gpu_count": 2, "min_vram_gib": "32",
                "hours_per_day": "8", "days": 20, "budget_cny": "2000",
                "region": "合成华东", "software": "合成软件未验证",
            },
            "pricing_date": "2026-11-19", "requirement_revision": 4,
            "outcome": "candidate_available", "candidates": [offering, second, third],
            "costs": [
                {
                    "offering_id": item["offering_id"], "dataset_id": "synthetic-fixture",
                    "requirement_revision": 4, "data_version_id": "immutable-data-old",
                    "price_id": f"SYN-PRICE-{index}", "price_version": "price-old",
                    "source_kind": "synthetic", "pricing_date": "2026-11-19",
                    # Intentionally inconsistent: export must never recalculate.
                    "amount_cny": "1234.57", "over_budget_cny": "0.00",
                    "within_budget": True,
                    "inputs": {
                        "gpu_count": 2, "hours_per_day": "8", "days": 20,
                        "unit_price_cny": "6.25",
                    },
                    "formula": "gpu_count * hours_per_day * days * unit_price_cny",
                    "not_included": ["tax", "storage", "bandwidth", "technical_services"],
                }
                for index, item in enumerate([offering, second, third], 1)
            ],
            "alternatives": [
                {**offering, "offering_id": "SYN-ALT", "name": "合成备选丁"}
            ],
            "excluded": [
                {
                    **offering, "offering_id": "SYN-EXCLUDED", "name": "合成排除戊",
                    "reasons": ["region_mismatch", "insufficient_gpu_count"],
                }
            ],
            "cost_errors": {},
            "sources": [
                {
                    "evidence_id": "SYN-EVIDENCE-01", "dataset_id": "synthetic-fixture",
                    "version": "evidence-old", "source_file": "synthetic/说明.pdf",
                    "section": "合成章节二", "text": "合成证据原文，无实际部署证明。",
                    "source_kind": "synthetic", "page": 7, "file_sha256": "a" * 64,
                    "category": "compatibility", "conflict_group": "synthetic-conflict",
                }
            ],
            "pending": ["合成全局待确认事项", "软件兼容、性能、实时库存及交付均未验证。"],
        },
        "fields": {
            "title": "合成算力售前方案", "customer_name": "合成客户",
            "author": "合成编制人", "summary": "合成摘要", "notes": "合成备注",
            "selected_offering_id": "SYN-GPU-B",
        },
        "revision_id": "synthetic-rev-1", "revision_number": 1,
        "created_at": "2026-11-21T04:05:06+08:00",
        "latest_revision_id": "synthetic-rev-2",
        "revisions": [
            {
                "revision_id": "generated", "revision_number": 0,
                "created_at": "2026-11-20T01:02:03+08:00",
            },
            {
                "revision_id": "synthetic-rev-1", "revision_number": 1,
                "created_at": "2026-11-21T04:05:06+08:00",
            },
            {
                "revision_id": "synthetic-rev-2", "revision_number": 2,
                "created_at": "2026-11-22T07:08:09+08:00",
            },
        ],
    }


def exported(snapshot):
    payload = build_proposal_docx(snapshot)
    assert isinstance(payload, bytes)
    document = Document(BytesIO(payload))
    with ZipFile(BytesIO(payload)) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    return payload, document, "\n".join(root.xpath("//w:t/text()", namespaces=root.nsmap))


def test_exports_complete_snapshot_without_mutating_or_recalculating(snapshot, tmp_path, monkeypatch):
    original = deepcopy(snapshot)
    # No repository catalog or active data exists in the export working directory.
    monkeypatch.chdir(tmp_path)
    _, document, text = exported(snapshot)
    assert snapshot == original
    assert document.paragraphs[0].style.name == "Title"
    for value in (
        "合成算力售前方案", "合成客户", "合成编制人", "合成摘要", "合成备注",
        "synthetic-thread", "synthetic-run", "immutable-data-old", "catalog-old",
        "2026-11-19", "2026-11-20T01:02:03+08:00", "2026-11-21T04:05:06+08:00",
        "synthetic-rev-1", "synthetic-rev-2", "generated", "2026-11-22T07:08:09+08:00",
        "合成推理验证", "合成软件未验证", "min_vram_gib", "32", "2000",
        "SYN-GPU-A", "SYN-GPU-B", "SYN-GPU-C", "合成候选丙", "SYN-ALT",
        "SYN-EXCLUDED", "region_mismatch", "insufficient_gpu_count",
        "1234.57", "6.25", "price-old", "SYN-PRICE-3",
        "gpu_count * hours_per_day * days * unit_price_cny",
        "gpu_count", "hours_per_day", "days", "unit_price_cny", "CNY/GPU/hour",
        "tax", "storage", "bandwidth", "technical_services", "0.00",
        "compatibility_unverified", "stock_unverified", "合成全局待确认事项",
        "SYN-EVIDENCE-01", "synthetic/说明.pdf", "物理页码", "7", "a" * 64,
        "合成章节二", "合成证据原文，无实际部署证明。", "evidence-old",
        "synthetic-conflict", "compatibility", "synthetic-fixture",
        "模拟", "非正式报价", "未验证", "人工选择", "未估算",
    ):
        assert value in text
    saved_amounts = [
        row.cells[1].text
        for table in document.tables if table.rows[0].cells[1].text == "金额 CNY"
        for row in table.rows[1:]
    ]
    assert saved_amounts == ["1234.57"] * 3
    selection_rows = [
        [cell.text for cell in row.cells]
        for table in document.tables for row in table.rows
        if "人工选择" in " ".join(cell.text for cell in row.cells)
    ]
    assert any("SYN-GPU-B" in " ".join(row) for row in selection_rows)
    assert not list(tmp_path.iterdir())


def test_no_match_is_explicit_and_does_not_invent_a_zero_price(snapshot):
    proposal = snapshot["proposal"]
    proposal.update(outcome="no_match", candidates=[], costs=[], alternatives=[])
    snapshot["fields"].update(selected_offering_id="", title="")
    _, _, text = exported(snapshot)
    assert "算力售前方案" in text
    assert "没有满足当前硬约束的候选" in text
    assert "未选择" in text
    assert "SYN-EXCLUDED" in text
    assert "SYN-EVIDENCE-01" in text
    assert "0.00" not in text


def test_missing_price_preserves_error_and_never_fabricates_cost(snapshot):
    proposal = snapshot["proposal"]
    proposal.update(outcome="incomplete_price", costs=[])
    proposal["cost_errors"] = {
        "SYN-GPU-A": {
            "error": "tool_validation_failed",
            "message": "a unique current price is required",
        }
    }
    _, _, text = exported(snapshot)
    assert "费用不完整" in text
    assert "tool_validation_failed" in text
    assert "a unique current price is required" in text
    assert "缺少费用快照" in text
    assert "0.00" not in text


def test_budget_exceeded_retains_snapshot_amount_inputs_and_zero_budget(snapshot):
    proposal = snapshot["proposal"]
    proposal["outcome"] = "budget_exceeded"
    proposal["requirements"]["budget_cny"] = "0"
    for cost in proposal["costs"]:
        cost.update(amount_cny="7654.32", over_budget_cny="7654.32", within_budget=False)
    _, _, text = exported(snapshot)
    assert "所有候选资源费用均超出预算" in text
    assert "已保留原张数和使用时间" in text
    assert "7654.32" in text
    assert "预算内：否" in text
    assert "gpu_count：2" in text
    assert "hours_per_day：8" in text
    assert "budget_cny" in text and "\n0\n" in text


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("synthetic", "模拟数据"),
        ("company_provided", "企业提供资料"),
        ("user_entered", "用户录入资料"),
    ],
)
def test_limitations_follow_each_records_source_kind(snapshot, kind, expected):
    snapshot["proposal"]["source_kind"] = kind
    _, _, text = exported(snapshot)
    assert expected in text
    assert kind in text
    assert "非正式报价" in text
    assert "软件兼容、性能、实时库存及交付均未验证" in text
    assert "不构成实际可用性或部署成功证明" in text
    # Mixed evidence remains distinctly synthetic even in a company proposal.
    assert "synthetic" in text


def test_full_long_evidence_and_all_pending_are_retained(snapshot):
    evidence = snapshot["proposal"]["sources"][0]
    evidence["text"] = ("合成证据长文本0123456789" * 1600) + "\n尾部证据保留标记"
    snapshot["proposal"]["pending"] += [f"合成待确认-{index}" for index in range(50)]
    _, document, text = exported(snapshot)
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    start = paragraphs.index("证据原文") + 1
    assert "".join(paragraphs[start:]) == evidence["text"]
    assert "尾部证据保留标记" in text
    assert all(f"合成待确认-{index}" in text for index in range(50))
    assert not any("合成证据长文本" in cell.text for t in document.tables for row in t.rows for cell in row.cells)
    assert max(len(p.text) for p in document.paragraphs) < 3000


def test_multiple_sources_keep_missing_locations_explicit(snapshot):
    snapshot["proposal"]["sources"].append({
        "evidence_id": "SYN-EVIDENCE-02", "dataset_id": "synthetic-fixture",
        "version": "second-evidence", "source_file": "synthetic/faq.md",
        "section": "合成 FAQ", "text": "第二条合成证据全文。",
        "source_kind": "synthetic", "page": None, "file_sha256": None,
        "category": "guidance", "conflict_group": None,
    })
    _, _, text = exported(snapshot)
    assert "SYN-EVIDENCE-01" in text and "SYN-EVIDENCE-02" in text
    assert "合成证据原文，无实际部署证明。" in text
    assert "第二条合成证据全文。" in text
    assert "物理页码 page：未记录" in text
    assert "文件 SHA256 file_sha256：未记录" in text


def test_malicious_text_stays_literal_with_no_external_or_executable_parts(snapshot):
    malicious = (
        '<w:fldSimple w:instr="INCLUDETEXT https://invalid.example/secret">'
        '<script>alert("合成")</script> & {{7*7}} file:///C:/synthetic.txt'
    )
    snapshot["fields"]["title"] = malicious
    snapshot["fields"]["notes"] = malicious + "\x00\x0b\ud800\ufffe合法中文"
    snapshot["proposal"]["sources"][0]["text"] = malicious
    snapshot["proposal"]["sources"][0]["source_file"] = "https://invalid.example/source.pdf"
    payload, _, text = exported(snapshot)
    assert malicious in text
    assert r"\u0000\u000b\ud800\ufffe合法中文" in text
    with ZipFile(BytesIO(payload)) as archive:
        for name in archive.namelist():
            assert not any(part in name.lower() for part in ("vbaproject", "embeddings/", "activex"))
            if name.endswith(".rels"):
                root = etree.fromstring(archive.read(name))
                assert not root.xpath('//*[@TargetMode="External"]')
            if name.endswith(".xml"):
                root = etree.fromstring(archive.read(name))
                fields = root.xpath("//w:instrText/text()", namespaces={"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"})
                assert all(field.strip() in {"PAGE", "NUMPAGES"} for field in fields)
                assert not root.xpath("//*[local-name()='altChunk' or local-name()='fldSimple']")


def test_tables_repeat_headers_chinese_font_and_footer_has_page_numbers(snapshot):
    payload, document, _ = exported(snapshot)
    assert document.tables
    for table in document.tables:
        assert table.rows[0]._tr.xpath("./w:trPr/w:tblHeader")
        assert table._tbl.xpath("./w:tblPr/w:tblBorders/w:insideH")
        assert not table._tbl.xpath(".//w:trHeight[@w:hRule='exact']")
        assert all(row._tr.xpath("./w:trPr/w:cantSplit") for row in table.rows)
    assert not any(
        paragraph._p.xpath(".//w:br[@w:type='page']")
        for paragraph in document.paragraphs
    )
    assert document.styles["Normal"].element.xpath("./w:rPr/w:rFonts/@w:eastAsia") == ["宋体"]
    with ZipFile(BytesIO(payload)) as archive:
        footer = archive.read("word/footer1.xml").decode()
    assert "PAGE" in footer and "NUMPAGES" in footer


def test_used_title_has_no_border_underline_or_theme_overrides(snapshot):
    _, document, _ = exported(snapshot)
    title = document.paragraphs[0]
    assert title.style.name == "Title"
    for element in (title._p, title.style.element):
        assert not element.xpath(".//w:pBdr")
        assert not element.xpath(".//w:u")
        assert not [
            attribute
            for node in element.iter()
            for attribute in node.attrib
            if "theme" in etree.QName(attribute).localname.lower()
        ]
    assert title.style.element.xpath("./w:rPr/w:color/@w:val") == ["000000"]
    assert title.style.element.xpath("./w:rPr/w:spacing/@w:val") == ["0"]
