import copy
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from jinsuan.datasets import DatasetStore
from jinsuan.ingestion import Upload, read_document, read_table
from jinsuan.models import EstimateArgs, Requirement
from jinsuan.tools import compute_cost
from test_agent import COMPLETE
from test_datasets import package
from test_ingestion import text_pdf


def xlsx_with_dimension(rows, dimension):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    original = BytesIO()
    book.save(original)
    book.close()
    output = BytesIO()
    with ZipFile(BytesIO(original.getvalue())) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                sheet = ElementTree.fromstring(content)
                sheet.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}dimension").set(
                    "ref", dimension)
                content = ElementTree.tostring(sheet, encoding="utf-8")
            target.writestr(entry, content)
    return Upload("offerings.xlsx", output.getvalue())


@pytest.mark.parametrize("dimension", ["A1:A1", "A1:F1", "A1:XFD1048576"])
def test_xlsx_uses_actual_cells_and_preserves_optional_blank_columns(dimension):
    upload = xlsx_with_dimension([
        ["offering_id", "name", "vram_gib", "max_gpu_count", "region", "active"],
        ["O1", "First", 48, 1, "A", True],
        ["O2", "Second", 80, 2, "B"],
    ], dimension)
    rows = read_table(upload)
    assert [row["offering_id"] for row in rows] == ["O1", "O2"]
    assert rows[0]["active"] is True
    assert "active" not in rows[1]


def test_xlsx_formula_outside_declared_dimensions_invalidates_whole_upload(tmp_path):
    upload = xlsx_with_dimension([
        ["offering_id", "name", "vram_gib", "max_gpu_count", "region"],
        ["O1", "Valid prefix", 48, 1, "A"],
        ["O2", "Hidden formula", "=40+8", 1, "A"],
    ], "A1:E2")
    store = DatasetStore(tmp_path)
    previous = store.active("demo-v1")
    report = store.preview_uploads(
        "demo-v1", "synthetic", "formula", {"offerings": upload}, {}, [])
    assert not report["valid"]
    assert any("formula" in error["message"] for error in report["errors"])
    with pytest.raises(ValueError):
        store.activate(report["preview_id"])
    assert store.active("demo-v1") == previous


@pytest.mark.parametrize("overflow", ["rows", "columns"])
def test_xlsx_limits_apply_outside_declared_dimensions(overflow):
    rows = [["id"], *[[f"R{i}"] for i in range(5001)]] if overflow == "rows" else [
        ["id"], ["O1", *([None] * 63), "hidden"],
    ]
    with pytest.raises(ValueError, match="row/column"):
        read_table(xlsx_with_dimension(rows, "A1:A2"))


def annotate_source(monkeypatch, digest):
    original = Path.read_text

    def read_annotations(path, *args, **kwargs):
        if path.name == "source_annotations.json":
            return json.dumps({digest: {"conflict_pages": {"1": "schedule", "2": "schedule"}}})
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_annotations)


@pytest.fixture
def archived_conflict(tmp_path, monkeypatch):
    content = text_pdf()
    annotate_source(monkeypatch, sha256(content).hexdigest())
    store = DatasetStore(tmp_path)
    rows, metadata = read_document(Upload("company.pdf", content), "demo-v1", "v2")
    store.archive_source(metadata, content)
    return store, rows


@pytest.mark.parametrize("replacement", [None, "invented"])
def test_archived_source_derives_conflict_labels_even_when_table_changes_them(archived_conflict, replacement):
    store, rows = archived_conflict
    modified = [{**row, "conflict_group": replacement} for row in rows]
    report = store.preview_records("demo-v1", "synthetic", {"evidence": modified})
    assert report["valid"], report["errors"]
    assert {row["conflict_group"] for row in report["payload"]["evidence"]} == {"schedule"}
    version = store.activate(report["preview_id"])
    assert {row["conflict_group"] for row in store.version(version["version_id"])["payload"]["evidence"]} == {
        "schedule"}


@pytest.mark.parametrize("partial", ["missing_page", "excerpt_only", "duplicate_first_page"])
def test_partial_known_conflict_group_cannot_activate(archived_conflict, partial):
    store, rows = archived_conflict
    if partial == "missing_page":
        rows = rows[:1]
    elif partial == "excerpt_only":
        rows = [{**row, "text": row["text"][:8]} for row in rows]
    else:
        rows = [rows[0], {**rows[0], "evidence_id": "ANOTHER-ID"}]
    report = store.preview_records("demo-v1", "synthetic", {"evidence": rows})
    assert not report["valid"]
    assert any("conflict" in error["message"] for error in report["errors"])
    with pytest.raises(ValueError):
        store.activate(report["preview_id"])


def test_full_conflict_group_supports_custom_evidence_ids(archived_conflict):
    store, rows = archived_conflict
    rows = [{**row, "evidence_id": f"CUSTOM-{index}"} for index, row in enumerate(rows)]
    report = store.preview_records("demo-v1", "synthetic", {"evidence": rows})
    assert report["valid"], report["errors"]


def test_unannotated_archived_source_cannot_acquire_forged_conflict(tmp_path):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    rows, metadata = read_document(Upload("company.pdf", content), "demo-v1", "v2")
    store.archive_source(metadata, content)
    rows[0]["conflict_group"] = "invented"
    report = store.preview_records("demo-v1", "synthetic", {"evidence": rows})
    assert report["valid"], report["errors"]
    assert all(row["conflict_group"] is None for row in report["payload"]["evidence"])


@pytest.mark.parametrize("complete", [True, False])
def test_activation_rederives_new_source_annotations(tmp_path, monkeypatch, complete):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    rows, metadata = read_document(Upload("company.pdf", content), "demo-v1", "v2")
    store.archive_source(metadata, content)
    report = store.preview_records("demo-v1", "synthetic", {"evidence": rows if complete else rows[:1]})
    assert report["valid"], report["errors"]
    annotate_source(monkeypatch, metadata["file_sha256"])
    if complete:
        version = store.activate(report["preview_id"])
        evidence = store.version(version["version_id"])["payload"]["evidence"]
        assert {row["conflict_group"] for row in evidence} == {"schedule"}
    else:
        with pytest.raises(ValueError, match="conflict"):
            store.activate(report["preview_id"])


def test_restore_does_not_enable_obsolete_conflict_metadata(tmp_path, monkeypatch):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    report = store.preview_uploads(
        "demo-v1", "synthetic", "before-annotation", {}, {}, [Upload("company.pdf", content)])
    old = store.activate(report["preview_id"])
    original = store.version(old["version_id"])["payload"]
    annotate_source(monkeypatch, sha256(content).hexdigest())
    with pytest.raises(ValueError, match="conflict"):
        store.restore("demo-v1", old["version_id"])
    assert store.version(old["version_id"])["payload"] == original


@pytest.mark.parametrize("table,field", [
    ("offerings", "offering_id"), ("prices", "price_id"),
    ("prices", "offering_id"), ("evidence", "evidence_id"),
])
def test_import_rejects_identifiers_longer_than_tool_contract(tmp_path, table, field):
    store = DatasetStore(tmp_path)
    raw = package()
    raw[table][0][field] = "X" * 81
    if table == "prices" and field == "offering_id":
        raw["offerings"][0]["offering_id"] = "X" * 81
    report = store.preview_records("demo-v1", "synthetic", raw)
    assert not report["valid"]
    assert any(error["table"] == table and "80" in error["message"] for error in report["errors"])


def test_eighty_character_identifiers_remain_usable_by_cost_tool(tmp_path):
    store = DatasetStore(tmp_path)
    raw = package()
    identifier = "X" * 80
    raw["offerings"][1]["offering_id"] = identifier
    raw["prices"][1].update(offering_id=identifier, price_id=identifier)
    raw["evidence"][0]["evidence_id"] = identifier
    report = store.preview_records("demo-v1", "synthetic", raw)
    assert report["valid"], report["errors"]
    version = store.activate(report["preview_id"])
    args = EstimateArgs(offering_id=identifier)
    result = compute_cost(
        store.catalog(version["version_id"]), Requirement(**COMPLETE), args.offering_id, "demo-v1", 1)
    assert result["amount_cny"] == "960.00"


@pytest.mark.parametrize("suffix,content", [(".pdf", text_pdf()), (".md", b"Company background without heading.")])
def test_source_aliases_preserve_old_and_new_version_references_after_restart(tmp_path, suffix, content):
    store = DatasetStore(tmp_path)
    first_name, second_name = "original" + suffix, "renamed" + suffix
    original = store.preview_uploads(
        "demo-v1", "synthetic", "first", {}, {}, [Upload(first_name, content)])
    assert original["valid"], original["errors"]
    old = store.activate(original["preview_id"])
    renamed = store.preview_uploads(
        "demo-v1", "synthetic", "second", {}, {}, [Upload(second_name, content)])
    assert renamed["valid"], renamed["errors"]
    new = store.activate(renamed["preview_id"])
    reopened = DatasetStore(tmp_path)
    for version, name in [(old, first_name), (new, second_name)]:
        metadata, archived = reopened.source(version["version_id"], sha256(content).hexdigest())
        assert metadata["name"] == name
        assert archived == content
        payload = reopened.version(version["version_id"])["payload"]
        assert reopened.preview_records("demo-v1", "synthetic", payload)["valid"]
    reopened.restore("demo-v1", old["version_id"])
    assert reopened.active("demo-v1")["version_id"] == old["version_id"]
    with reopened.connect() as db:
        sources = db.execute("SELECT metadata FROM sources").fetchall()
    assert len(sources) == 1
    assert json.loads(sources[0][0])["name"] == first_name


def test_legacy_source_metadata_without_aliases_can_add_renamed_reference(tmp_path):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    _, metadata = read_document(Upload("legacy.pdf", content), "demo-v1", "v1")
    with store.connect() as db:
        db.execute("INSERT INTO sources VALUES(?,?,?)", (
            metadata["file_sha256"], json.dumps(metadata), content))
    report = store.preview_uploads(
        "demo-v1", "synthetic", "renamed", {}, {}, [Upload("new.pdf", content)])
    assert report["valid"], report["errors"]


def test_source_alias_must_be_registered_by_archiving_the_upload(tmp_path):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    rows, metadata = read_document(Upload("original.pdf", content), "demo-v1", "v1")
    store.archive_source(metadata, content)
    renamed = [{**row, "source_file": "unregistered.pdf"} for row in rows]
    report = store.preview_records("demo-v1", "synthetic", {"evidence": renamed})
    assert not report["valid"]


def test_source_alias_cannot_relabel_archived_origin(tmp_path):
    store = DatasetStore(tmp_path)
    content = text_pdf()
    _, metadata = read_document(Upload("company.pdf", content), "demo-v1", "v1")
    store.archive_source(metadata, content)
    relabeled = copy.deepcopy(metadata)
    relabeled.update(name="synthetic.pdf", source_kind="synthetic")
    with pytest.raises(ValueError, match="origin"):
        store.archive_source(relabeled, content)


def test_concurrent_alias_registration_keeps_every_reference(tmp_path):
    store = DatasetStore(tmp_path)
    content = b"Company background without heading."

    def register(index):
        rows, metadata = read_document(Upload(f"company-{index}.md", content), "demo-v1", "v1")
        store.archive_source(metadata, content)
        return [{**row, "evidence_id": f"ALIAS-{index}"} for row in rows]

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [row for batch in pool.map(register, range(6)) for row in batch]
    report = store.preview_records("demo-v1", "synthetic", {"evidence": rows})
    assert report["valid"], report["errors"]
