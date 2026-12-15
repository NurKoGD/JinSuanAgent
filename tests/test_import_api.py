import json
from hashlib import sha256

import pytest

from test_agent import ScriptedModel
from test_api import client_for
from test_import_integrity import xlsx_with_dimension
from test_ingestion import text_pdf


def upload_parts():
    return [
        ("offerings", ("offerings.csv", b"offering_id,name,vram_gib,max_gpu_count,region\nO1,Demo,48,1,A\n", "text/csv")),
        ("prices", ("prices.csv", b"price_id,offering_id,amount_cny,unit,effective_from,effective_to\nP1,O1,7,CNY/GPU/hour,2026-01-01,2027-12-31\n", "text/csv")),
        ("documents", ("company.pdf", text_pdf(), "application/pdf")),
    ]


def test_upload_preview_activate_source_download_restore(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        old = client.get("/api/datasets").json()[0]
        response = client.post("/api/imports/preview", data={
            "dataset_id": "demo-v1", "source_kind": "synthetic", "label": "uploaded",
            "mappings": "{}",
        }, files=upload_parts())
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["valid"], report["errors"]
        assert report["counts"] == {"offerings": 1, "prices": 1, "evidence": 2}
        assert client.get("/api/datasets").json()[0]["version_id"] == old["version_id"]
        active = client.post(f'/api/imports/{report["preview_id"]}/activate', json={}).json()
        version = active["version_id"]
        digest = sha256(text_pdf()).hexdigest()
        source = client.get(f"/api/versions/{version}/sources/{digest}")
        assert source.status_code == 200
        assert source.content == text_pdf()
        assert source.headers["content-type"] == "application/pdf"
        assert client.get(f'/api/versions/{old["version_id"]}/sources/{digest}').status_code == 404
        detail = client.get(f"/api/datasets/demo-v1/versions/{version}").json()
        assert detail["payload"]["evidence"][1]["page"] == 2
        restored = client.post("/api/datasets/demo-v1/restore", json={"version_id": old["version_id"]})
        assert restored.status_code == 200
        assert restored.json()["version_id"] == old["version_id"]
        assert len(client.get("/api/datasets/demo-v1/versions").json()) == 2


def test_inspect_mapping_templates_and_bad_upload(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        response = client.post("/api/imports/inspect", files={"file": ("x.csv", b"code,name\nx,Demo\n")})
        assert response.json()["columns"] == ["code", "name"]
        template = client.get("/api/templates/prices?format=csv")
        assert template.status_code == 200
        assert "amount_cny" in template.text and "effective_to" in template.text
        assert client.get("/data").status_code == 200
        bad = client.post("/api/imports/preview", data={"dataset_id": "x", "source_kind": "synthetic", "mappings": "[]"}, files=upload_parts())
        assert bad.status_code == 422
        invalid = client.post("/api/imports/preview", data={"dataset_id": "x", "source_kind": "synthetic"},
                              files={"prices": ("x.csv", b"unit\nCNY/month\n")}).json()
        assert not invalid["valid"]
        assert client.post(f'/api/imports/{invalid["preview_id"]}/activate', json={}).status_code == 422
        assert client.post("/api/imports/preview", headers={"Content-Length": str(61 * 1024 * 1024)}).status_code == 413


def test_cross_origin_import_rejected(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        assert client.post("/api/imports/preview", headers={"Origin": "https://other.example"}).status_code == 403


@pytest.mark.parametrize("dimension", ["A1:A1", "A1:XFD1048576"])
def test_inspect_xlsx_columns_uses_actual_header_cells(tmp_path, dimension):
    upload = xlsx_with_dimension([
        ["offering_id", "name", "vram_gib", "max_gpu_count", "region"],
        ["O1", "Demo", 48, 1, "A"],
    ], dimension)
    with client_for(tmp_path, ScriptedModel([])) as client:
        response = client.post(
            "/api/imports/inspect", files={"file": (upload.name, upload.content)})
        assert response.status_code == 200
        assert response.json()["columns"] == [
            "offering_id", "name", "vram_gib", "max_gpu_count", "region"]
