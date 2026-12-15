import json
from io import BytesIO

import pytest
from docx import Document

from test_agent import COMPLETE, ScriptedModel, normal_script
from test_api import client_for
from test_data_versions import replace_price


def generated(client):
    thread = client.post("/api/consultations").json()["thread_id"]
    state = client.post(
        f"/api/consultations/{thread}/messages", json={"text": "模拟客户的推理验证"}
    ).json()
    return thread, state, f'/api/consultations/{thread}/proposals/{state["run_id"]}'


def text_from_docx(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    document = Document(BytesIO(response.content))
    return "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    )


def test_document_edit_save_and_exact_revision_export(tmp_path):
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        thread, state, url = generated(client)
        response = client.get(url + "/document")
        assert response.status_code == 200
        original = response.json()
        assert original["proposal"] == state["proposal"]
        assert original["revision_id"] == original["latest_revision_id"] == "generated"
        fields = {**original["fields"], "customer_name": "模拟客户甲", "notes": "人工确认交付前提"}
        saved = client.post(
            url + "/revisions", json={"base_revision_id": "generated", "fields": fields}
        )
        assert saved.status_code == 201
        revision = saved.json()
        assert revision["revision_number"] == 1
        assert revision["proposal"] == original["proposal"]
        latest_id = revision["revision_id"]
        assert client.get(url + "/document").json()["fields"] == original["fields"]
        assert client.get(url + f"/document?revision_id={latest_id}").json()["fields"] == fields
        assert "模拟客户甲" in text_from_docx(client.get(url + f"/export.docx?revision_id={latest_id}"))
        assert "模拟客户甲" not in text_from_docx(client.get(url + "/export.docx"))
        assert client.get("/proposal").status_code == 200
    with client_for(tmp_path, ScriptedModel([])) as client:
        restored = client.get(url + f"/document?revision_id={latest_id}").json()
        assert restored["fields"] == fields
        assert len(restored["revisions"]) == 2


def test_document_rejects_stale_cross_thread_and_tampered_fields(tmp_path):
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        thread, state, url = generated(client)
        document = client.get(url + "/document")
        assert document.status_code == 200
        fields = document.json()["fields"]
        payload = {"base_revision_id": "generated", "fields": fields}
        assert client.post(url + "/revisions", json=payload).status_code == 201
        assert client.post(url + "/revisions", json=payload).status_code == 409
        assert client.post(url + "/revisions", json={
            **payload, "fields": {**fields, "amount_cny": "1"}
        }).status_code == 422
        assert client.post(url + "/revisions", json={
            **payload, "fields": {**fields, "selected_offering_id": "NONEXISTENT"}
        }).status_code in (409, 422)
        assert client.get(url + "/document?revision_id=unknown").status_code == 404
        other = client.post("/api/consultations").json()["thread_id"]
        invalid = f'/api/consultations/{other}/proposals/{state["run_id"]}'
        for suffix in ("/document", "/export.docx"):
            assert client.get(invalid + suffix).status_code == 404
        assert client.post(invalid + "/revisions", json=payload).status_code == 404
        assert client.post(url + "/revisions", json=payload, headers={
            "Origin": "https://unrelated.example"
        }).status_code == 403


def test_export_uses_saved_price_snapshot_after_new_dataset_activation(tmp_path):
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        thread, state, url = generated(client)
        assert client.get(url + "/document").status_code == 200
        replace_price(client, tmp_path)
        text = text_from_docx(client.get(url + "/export.docx"))
        assert "960.00" in text
        assert "1120.00" not in text
        assert state["proposal"]["data_version_id"] in text
        assert "模拟" in text


@pytest.mark.parametrize("case,outcome", [
    ("no_match", "no_match"),
    ("missing_price", "incomplete_price"),
    ("over_budget", "budget_exceeded"),
])
def test_export_retains_unfavorable_outcomes(tmp_path, case, outcome):
    from jinsuan.datasets import DatasetStore
    from test_datasets import package

    requirements = dict(COMPLETE)
    if case == "no_match":
        requirements["min_vram_gib"] = "100000"
    elif case == "over_budget":
        requirements["budget_cny"] = "100"
    else:
        store = DatasetStore(tmp_path)
        data = package()
        data["prices"] = []
        store.activate(store.preview_records("demo-v1", "synthetic", data)["preview_id"])
    with client_for(tmp_path, ScriptedModel([requirements], normal_script())) as client:
        thread, state, url = generated(client)
        assert state["proposal"]["outcome"] == outcome
        response = client.get(url + "/document")
        assert response.status_code == 200
        assert response.json()["proposal"] == state["proposal"]
        text = text_from_docx(client.get(url + "/export.docx"))
        if case == "over_budget":
            assert "960.00" in text
        else:
            assert "960.00" not in text
        assert "未验证" in text


@pytest.mark.parametrize("invalid", ["\ud800", "\udfff"])
def test_revision_api_rejects_invalid_unicode_as_validation_error(tmp_path, invalid):
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        thread, state, url = generated(client)
        response = client.post(url + "/revisions", content=json.dumps({
            "base_revision_id": "generated", "fields": {"notes": invalid}
        }, ensure_ascii=True), headers={"content-type": "application/json"})
        assert response.status_code == 422
        assert response.json()["detail"]
        assert client.get(url + "/document").json()["latest_revision_id"] == "generated"
