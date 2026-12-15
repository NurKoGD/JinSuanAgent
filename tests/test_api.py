import pytest
from fastapi.testclient import TestClient

from test_agent import COMPLETE, ScriptedModel, normal_script


def client_for(tmp_path, model):
    from jinsuan.api import create_app

    return TestClient(create_app(data_dir=tmp_path, model=model))


def test_api_creates_runs_and_restores_public_state(tmp_path):
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        created = client.post("/api/consultations")
        assert created.status_code == 201
        thread_id = created.json()["thread_id"]
        response = client.post(f"/api/consultations/{thread_id}/messages", json={"text": "咨询"})
        assert response.status_code == 200
        state = response.json()
        assert state["status"] == "draft"
        assert state["costs"][0]["amount_cny"] == "960.00"
        assert "messages" not in state
        assert "api_key" not in response.text
        assert client.get("/").status_code == 200
        assert client.get("/api/consultations").json()[0]["thread_id"] == thread_id
    with client_for(tmp_path, ScriptedModel([])) as client:
        restored = client.get(f"/api/consultations/{thread_id}").json()
        assert restored["proposal"]["costs"][0]["amount_cny"] == "960.00"


def test_api_resumes_pending_consultation(tmp_path):
    incomplete = {"purpose": "inference_validation", "gpu_count": 1, "min_vram_gib": "32", "budget_cny": "1500"}
    model = ScriptedModel([incomplete, {"hours_per_day": "8", "days": 20}], normal_script())
    with client_for(tmp_path, model) as client:
        thread_id = client.post("/api/consultations").json()["thread_id"]
        url = f"/api/consultations/{thread_id}/messages"
        first = client.post(url, json={"text": "测试"}).json()
        assert first["status"] == "needs_input"
        assert first["pending_questions"]
        second = client.post(url, json={"text": "每天8小时，共20天"}).json()
        assert second["status"] == "draft"
        assert second["run_id"] == first["run_id"]


def test_api_rejects_missing_thread_and_empty_input(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        assert client.get("/api/consultations/nonexistent").status_code == 404
        thread_id = client.post("/api/consultations").json()["thread_id"]
        assert client.post(f"/api/consultations/{thread_id}/messages", json={"text": ""}).status_code == 422
        assert client.post("/api/consultations", json={"dataset_id": "enterprise"}).status_code == 422


def test_api_rejects_cross_origin_mutations(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        response = client.post("/api/consultations", headers={"Origin": "https://unrelated.example"})
        assert response.status_code == 403


def test_health_does_not_report_test_model_as_live(tmp_path):
    with client_for(tmp_path, ScriptedModel([])) as client:
        result = client.get("/api/health").json()
        assert result["mode"] == "test_double"
        assert result["model_id"] == "scripted-boundary"
