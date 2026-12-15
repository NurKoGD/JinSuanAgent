from langchain_core.messages import AIMessage

from test_agent import COMPLETE, ScriptedModel, call, normal_script
from test_api import client_for
from test_datasets import package


def replace_price(client, tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    raw = package()
    raw["prices"][1]["amount_cny"] = "7"
    report = store.preview_records("demo-v1", "synthetic", raw, "price7")
    return store.activate(report["preview_id"])


def test_new_run_uses_new_price_and_old_proposal_stays_unchanged(tmp_path):
    model = ScriptedModel([COMPLETE, {"budget_cny": "1500"}], normal_script() + normal_script())
    with client_for(tmp_path, model) as client:
        thread = client.post("/api/consultations").json()["thread_id"]
        url = f"/api/consultations/{thread}"
        old = client.post(url + "/messages", json={"text": "咨询"}).json()
        assert old["proposal"]["costs"][0]["amount_cny"] == "960.00"
        current = replace_price(client, tmp_path)
        new = client.post(url + "/messages", json={"text": "按当前数据再算"}).json()
        assert new["proposal"]["costs"][0]["amount_cny"] == "1120.00"
        assert new["data_version_id"] == current["version_id"]
        history = client.get(url + "/proposals").json()
        assert len(history) == 2
        assert history[0]["proposal"]["costs"][0]["amount_cny"] == "1120.00"
        assert history[1]["proposal"]["costs"][0]["amount_cny"] == "960.00"
    with client_for(tmp_path, ScriptedModel([])) as client:
        assert len(client.get(url + "/proposals").json()) == 2
        assert client.get(url).json()["costs"][0]["amount_cny"] == "1120.00"


def test_interrupted_run_keeps_old_version_after_price_activation(tmp_path):
    incomplete = {key: value for key, value in COMPLETE.items() if key not in {"days", "hours_per_day"}}
    with client_for(tmp_path, ScriptedModel([incomplete])) as client:
        thread = client.post("/api/consultations").json()["thread_id"]
        url = f"/api/consultations/{thread}/messages"
        before = client.post(url, json={"text": "缺时间"}).json()
        assert before["status"] == "needs_input"
        replace_price(client, tmp_path)
    with client_for(tmp_path, ScriptedModel([{"days": 20, "hours_per_day": "8"}], normal_script())) as client:
        after = client.post(url, json={"text": "每天8小时20天"}).json()
        assert after["status"] == "draft"
        assert after["run_id"] == before["run_id"]
        assert after["data_version_id"] == before["data_version_id"]
        assert after["costs"][0]["amount_cny"] == "960.00"


def test_enterprise_consultation_has_no_synthetic_price_or_label(tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    raw = package()
    for values in raw.values():
        for row in values:
            row.update(dataset_id="enterprise", source_kind="company_provided")
    raw["prices"] = []
    store.activate(store.preview_records("enterprise", "company_provided", raw)["preview_id"])
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        created = client.post("/api/consultations", json={"dataset_id": "enterprise"})
        assert created.status_code == 201
        result = client.post(f'/api/consultations/{created.json()["thread_id"]}/messages', json={"text": "咨询"}).json()
        assert result["status"] == "partial"
        assert result["costs"] == []
        assert result["proposal"]["source_kind"] == "company_provided"
        assert "模拟售前方案" not in result["answer"]


def test_known_source_conflict_displays_both_sources(tmp_path):
    from jinsuan.datasets import DatasetStore

    store = DatasetStore(tmp_path)
    raw = package()
    for index in range(2):
        raw["evidence"][index].update(conflict_group="schedule", text=["工期至2028年4月", "工期六个月，年底点亮"][index])
    store.activate(store.preview_records("demo-v1", "synthetic", raw)["preview_id"])
    model = ScriptedModel([{}], [call("search_knowledge", {"query": "工期"}),
                                AIMessage(content="工期已经确认。[DEMO-FAQ-01]")], intent="knowledge")
    with client_for(tmp_path, model) as client:
        thread = client.post("/api/consultations").json()["thread_id"]
        result = client.post(f"/api/consultations/{thread}/messages", json={"text": "工期"}).json()
        assert "2028" in result["answer"] and "六个月" in result["answer"]
        assert "核实" in result["answer"]
        assert "工期已经确认" not in result["answer"]
