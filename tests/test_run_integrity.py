from datetime import datetime, timedelta, timezone

from jinsuan.data import Catalog
from jinsuan.datasets import DatasetStore
from test_agent import COMPLETE, ScriptedModel, normal_script
from test_api import client_for
from test_datasets import package


def test_resume_keeps_pricing_date_across_midnight(tmp_path, monkeypatch):
    import jinsuan.data as module

    base = datetime.now(timezone(timedelta(hours=8)))
    first = base.date()
    second = first + timedelta(days=1)
    store = DatasetStore(tmp_path)
    raw = package()
    raw["prices"][1]["effective_to"] = first.isoformat()
    replacement = {**raw["prices"][1], "price_id": "NEXT-DAY", "amount_cny": "7",
                   "effective_from": second.isoformat(), "effective_to": "2099-12-31"}
    raw["prices"].append(replacement)
    store.activate(store.preview_records("demo-v1", "synthetic", raw)["preview_id"])
    incomplete = {key: value for key, value in COMPLETE.items() if key not in {"days", "hours_per_day"}}
    with client_for(tmp_path, ScriptedModel([incomplete])) as client:
        thread = client.post("/api/consultations").json()["thread_id"]
        url = f"/api/consultations/{thread}/messages"
        pending = client.post(url, json={"text": "start"}).json()
        assert pending["status"] == "needs_input"

    class Tomorrow:
        @classmethod
        def now(cls, tz):
            return base + timedelta(days=1)

    monkeypatch.setattr(module, "datetime", Tomorrow)
    with client_for(tmp_path, ScriptedModel([{"days": 20, "hours_per_day": "8"}], normal_script())) as client:
        result = client.post(url, json={"text": "resume"}).json()
    assert result["costs"][0]["amount_cny"] == "960.00"
    assert result["proposal"]["pricing_date"] == first.isoformat()


def test_response_snapshot_is_captured_with_consultation_lock(tmp_path, monkeypatch):
    from jinsuan.service import ConsultationService

    original = ConsultationService.public_state

    async def checked(self, thread):
        assert self.locks[thread].locked()
        return await original(self, thread)

    monkeypatch.setattr(ConsultationService, "public_state", checked)
    with client_for(tmp_path, ScriptedModel([COMPLETE], normal_script())) as client:
        thread = client.post("/api/consultations").json()["thread_id"]
        result = client.post(f"/api/consultations/{thread}/messages", json={"text": "start"}).json()
        assert result["status"] == "draft"
        assert result["busy"] is False


def test_all_known_conflicts_keep_the_ranked_hit(tmp_path):
    raw = package()
    template = raw["evidence"][0]
    raw["evidence"] = [
        {**template, "evidence_id": f"GROUP-{index}", "conflict_group": "schedule",
         "text": "targetneedle" if index == 6 else f"other excerpt {index}"}
        for index in range(7)
    ]
    results = Catalog.from_records(tmp_path / "index.db", raw).search("targetneedle", "demo-v1")
    assert results[0]["evidence_id"] == "GROUP-6"
    assert {row["evidence_id"] for row in results} == {f"GROUP-{index}" for index in range(7)}
