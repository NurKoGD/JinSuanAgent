import importlib
import importlib.util
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest


BASE_CREATED_AT = "2026-11-29T19:00:00+08:00"
DEFAULT_FIELDS = {
    "title": "算力服务初步方案",
    "customer_name": "",
    "author": "",
    "summary": "",
    "notes": "",
    "selected_offering_id": "",
}


def revision_module():
    assert importlib.util.find_spec("jinsuan.proposal_revisions") is not None, (
        "proposal revision storage has not been implemented")
    return importlib.import_module("jinsuan.proposal_revisions")


def snapshot(run_id="run-a"):
    return {
        "run_id": run_id, "dataset_id": "synthetic-test", "data_version_id": "frozen-v1",
        "source_kind": "synthetic", "pricing_date": "2026-11-29",
        "requirements": {"gpu_count": 1, "hours_per_day": "8", "days": 20},
        "requirement_revision": 1, "outcome": "candidate_available",
        "candidates": [{"offering_id": "O1", "name": "Synthetic GPU", "vram_gib": "48"}],
        "alternatives": [{"offering_id": "ALTERNATIVE"}],
        "excluded": [{"offering_id": "EXCLUDED", "reasons": ["region_mismatch"]}],
        "costs": [{"offering_id": "O1", "amount_cny": "960.00", "price_version": "v1"}],
        "cost_errors": {},
        "sources": [{"evidence_id": "SOURCE1", "text": "Synthetic background"}],
        "pending": ["Stock and compatibility remain unverified."],
    }


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "consultations.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE consultations("
                   "thread_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, "
                   "created_at TEXT NOT NULL, title TEXT NOT NULL)")
        db.execute("CREATE TABLE proposals("
                   "thread_id TEXT NOT NULL, run_id TEXT NOT NULL, created_at TEXT NOT NULL, "
                   "proposal TEXT NOT NULL, PRIMARY KEY(thread_id,run_id))")
        for thread_id in ["thread-a", "thread-b", "thread-empty"]:
            db.execute("INSERT INTO consultations VALUES(?,?,?,?)",
                       (thread_id, "synthetic-test", BASE_CREATED_AT, "Synthetic consultation"))
        for thread_id, run_id in [
            ("thread-a", "run-a"), ("thread-a", "run-b"), ("thread-b", "run-a"),
            ("thread-orphan", "run-orphan"),
        ]:
            db.execute("INSERT INTO proposals VALUES(?,?,?,?)",
                       (thread_id, run_id, BASE_CREATED_AT, json.dumps(snapshot(run_id))))
    return path


def test_generated_document_contract_and_detached_snapshot(registry):
    store = revision_module().ProposalDocuments(registry)
    original = store.document("thread-a", "run-a")
    assert original == {
        "thread_id": "thread-a", "run_id": "run-a", "base_created_at": BASE_CREATED_AT,
        "proposal": snapshot(), "fields": DEFAULT_FIELDS, "revision_id": "generated",
        "revision_number": 0, "created_at": BASE_CREATED_AT, "latest_revision_id": "generated",
        "revisions": [{"revision_id": "generated", "revision_number": 0, "created_at": BASE_CREATED_AT}],
    }
    original["proposal"]["costs"][0]["amount_cny"] = "0"
    original["fields"]["title"] = "Changed in caller"
    assert store.document("thread-a", "run-a")["proposal"] == snapshot()
    assert store.document("thread-a", "run-a")["fields"] == DEFAULT_FIELDS


def test_saved_revisions_are_immutable_persistent_and_default_is_generated(registry):
    module = revision_module()
    store = module.ProposalDocuments(registry)
    first_fields = {**DEFAULT_FIELDS, "title": "First", "selected_offering_id": "O1"}
    first = store.save("thread-a", "run-a", "generated", first_fields)
    second = store.save("thread-a", "run-a", first["revision_id"], {"summary": "Second"})
    first_fields["title"] = "Caller tampering"
    assert first["revision_number"] == 1
    assert first["revision_id"] != "generated"
    assert first["latest_revision_id"] == first["revision_id"]
    assert first["fields"]["title"] == "First"
    assert second["revision_number"] == 2
    assert second["fields"] == {**DEFAULT_FIELDS, "summary": "Second"}
    assert second["proposal"] == snapshot()
    reopened = module.ProposalDocuments(registry)
    saved = reopened.document("thread-a", "run-a", first["revision_id"])
    assert saved["fields"]["title"] == "First"
    assert saved["latest_revision_id"] == second["revision_id"]
    assert [entry["revision_number"] for entry in saved["revisions"]] == [0, 1, 2]
    assert all(set(entry) == {"revision_id", "revision_number", "created_at"}
               for entry in saved["revisions"])
    original = reopened.document("thread-a", "run-a")
    assert original["revision_id"] == "generated"
    assert original["fields"] == DEFAULT_FIELDS
    assert original["latest_revision_id"] == second["revision_id"]
    with sqlite3.connect(registry) as db:
        raw = db.execute("SELECT proposal FROM proposals WHERE thread_id=? AND run_id=?",
                         ("thread-a", "run-a")).fetchone()[0]
    assert json.loads(raw) == snapshot()


@pytest.mark.parametrize("thread_id,run_id", [
    ("missing", "run-a"), ("thread-empty", "run-a"),
    ("thread-a", "missing"), ("thread-orphan", "run-orphan"),
])
def test_document_and_save_require_thread_run_ownership(registry, thread_id, run_id):
    store = revision_module().ProposalDocuments(registry)
    with pytest.raises(KeyError):
        store.document(thread_id, run_id)
    with pytest.raises(KeyError):
        store.save(thread_id, run_id, "generated", {})


@pytest.mark.parametrize("thread_id,run_id", [("thread-b", "run-a"), ("thread-a", "run-b")])
def test_revision_and_base_lookups_are_scoped(registry, thread_id, run_id):
    store = revision_module().ProposalDocuments(registry)
    saved = store.save("thread-a", "run-a", "generated", {"notes": "Private to one proposal"})
    with pytest.raises(KeyError):
        store.document(thread_id, run_id, saved["revision_id"])
    with pytest.raises(KeyError):
        store.save(thread_id, run_id, saved["revision_id"], {})
    assert store.document(thread_id, run_id)["latest_revision_id"] == "generated"


def test_unknown_revision_is_missing_but_known_stale_base_is_conflict(registry):
    module = revision_module()
    store = module.ProposalDocuments(registry)
    first = store.save("thread-a", "run-a", "generated", {})
    second = store.save("thread-a", "run-a", first["revision_id"], {})
    for stale in ["generated", first["revision_id"]]:
        with pytest.raises(module.RevisionConflict):
            store.save("thread-a", "run-a", stale, {})
    assert issubclass(module.RevisionConflict, ValueError)
    with pytest.raises(KeyError):
        store.document("thread-a", "run-a", "unknown")
    with pytest.raises(KeyError):
        store.save("thread-a", "run-a", "unknown", {})
    assert store.document("thread-a", "run-a")["latest_revision_id"] == second["revision_id"]


def test_concurrent_writers_append_exactly_one_revision(registry):
    module = revision_module()
    stores = [module.ProposalDocuments(registry) for _ in range(4)]
    ready = Barrier(len(stores))

    def save(index):
        ready.wait(timeout=10)
        try:
            return stores[index].save("thread-a", "run-a", "generated", {"notes": str(index)})
        except module.RevisionConflict:
            return None

    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        results = list(pool.map(save, range(len(stores))))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert winners[0]["revision_number"] == 1
    current = module.ProposalDocuments(registry).document("thread-a", "run-a")
    assert current["latest_revision_id"] == winners[0]["revision_id"]
    assert len(current["revisions"]) == 2
    next_document = stores[0].save("thread-a", "run-a", winners[0]["revision_id"], {})
    assert next_document["revision_number"] == 2


@pytest.mark.parametrize("field,value", [
    ("proposal", {}), ("costs", []), ("sources", []),
    ("requirements", {}), ("source_kind", "company_provided"),
    ("revision_number", 100), ("data_version_id", "current"),
])
def test_tampered_computed_or_source_fields_are_rejected(registry, field, value):
    store = revision_module().ProposalDocuments(registry)
    with pytest.raises(ValueError):
        store.save("thread-a", "run-a", "generated", {field: value})
    original = store.document("thread-a", "run-a")
    assert original["proposal"] == snapshot()
    assert len(original["revisions"]) == 1


@pytest.mark.parametrize("field,limit", [
    ("title", 160), ("customer_name", 160), ("author", 100),
    ("summary", 4000), ("notes", 8000), ("selected_offering_id", 80),
])
def test_editable_schema_enforces_length_and_accepts_boundary(registry, field, limit):
    module = revision_module()
    assert module.EditableFields.model_validate({field: "X" * limit}).model_dump()[field] == "X" * limit
    with pytest.raises(ValueError):
        module.EditableFields.model_validate({field: "X" * (limit + 1)})
    store = module.ProposalDocuments(registry)
    with pytest.raises(ValueError):
        store.save("thread-a", "run-a", "generated", {field: "X" * (limit + 1)})
    assert store.document("thread-a", "run-a")["latest_revision_id"] == "generated"


@pytest.mark.parametrize("field", list(DEFAULT_FIELDS))
@pytest.mark.parametrize("value", [None, 1, True, [], {}])
def test_editable_fields_are_strict_strings(field, value):
    with pytest.raises(ValueError):
        revision_module().EditableFields.model_validate({field: value})


@pytest.mark.parametrize("character", [
    "\x00", "\x01", "\x08", "\x0b", "\x0c", "\x0e", "\x1f",
    "\ud800", "\udfff", "\ufffe", "\uffff",
])
def test_word_xml_invalid_characters_are_rejected(registry, character):
    module = revision_module()
    for field in DEFAULT_FIELDS:
        with pytest.raises(ValueError):
            module.EditableFields.model_validate({field: "Before" + character + "After"})
    with pytest.raises(ValueError):
        module.ProposalDocuments(registry).save(
            "thread-a", "run-a", "generated", {"notes": character})


def test_safe_unicode_and_xml_sensitive_text_is_preserved(registry):
    store = revision_module().ProposalDocuments(registry)
    text = "中文 <tag> & \"quoted\"\tline\nnext\r\u0085\U0001f680"
    saved = store.save("thread-a", "run-a", "generated", {"summary": text})
    assert saved["fields"]["summary"] == text
    assert store.document("thread-a", "run-a", saved["revision_id"])["fields"]["summary"] == text


@pytest.mark.parametrize("offering_id", ["O2", "ALTERNATIVE", "EXCLUDED"])
def test_selection_must_be_a_snapshot_candidate(registry, offering_id):
    store = revision_module().ProposalDocuments(registry)
    with pytest.raises(ValueError, match="candidate"):
        store.save("thread-a", "run-a", "generated", {"selected_offering_id": offering_id})
    assert store.document("thread-a", "run-a")["latest_revision_id"] == "generated"


def test_no_match_allows_empty_selection_and_ignores_cost_only_offerings(registry):
    raw = snapshot()
    raw["candidates"] = []
    raw["outcome"] = "no_match"
    with sqlite3.connect(registry) as db:
        db.execute("UPDATE proposals SET proposal=? WHERE thread_id=? AND run_id=?",
                   (json.dumps(raw), "thread-a", "run-a"))
    store = revision_module().ProposalDocuments(registry)
    saved = store.save("thread-a", "run-a", "generated", {"notes": "No candidate"})
    with pytest.raises(ValueError, match="candidate"):
        store.save("thread-a", "run-a", saved["revision_id"], {"selected_offering_id": "O1"})
    assert saved["fields"]["selected_offering_id"] == ""
    assert saved["proposal"] == raw


def test_eighty_character_selection_is_accepted_when_in_snapshot(registry):
    raw = snapshot()
    raw["candidates"][0]["offering_id"] = "X" * 80
    with sqlite3.connect(registry) as db:
        db.execute("UPDATE proposals SET proposal=? WHERE thread_id=? AND run_id=?",
                   (json.dumps(raw), "thread-a", "run-a"))
    store = revision_module().ProposalDocuments(registry)
    saved = store.save("thread-a", "run-a", "generated", {"selected_offering_id": "X" * 80})
    assert saved["fields"]["selected_offering_id"] == "X" * 80


def test_fields_must_be_a_dictionary(registry):
    store = revision_module().ProposalDocuments(registry)
    for value in [None, [], "notes", 1]:
        with pytest.raises(ValueError):
            store.save("thread-a", "run-a", "generated", value)


@pytest.mark.parametrize("title", ["", " ", "\t\r\n", "\u3000", "\u00a0"])
def test_blank_title_is_rejected_without_appending_revision(registry, title):
    module = revision_module()
    with pytest.raises(ValueError, match="title"):
        module.EditableFields.model_validate({"title": title})
    store = module.ProposalDocuments(registry)
    with pytest.raises(ValueError, match="title"):
        store.save("thread-a", "run-a", "generated", {"title": title})
    original = store.document("thread-a", "run-a")
    assert original["fields"]["title"] == DEFAULT_FIELDS["title"]
    assert len(original["revisions"]) == 1
