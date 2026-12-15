"""Exercise proposal editing on an isolated store with synthetic graph fixtures."""
import argparse
import json
import re
import socket
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import uvicorn
from docx import Document
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from jinsuan.api import create_app
from jinsuan.datasets import DatasetStore
from test_agent import COMPLETE, ScriptedModel, normal_script
from test_api import client_for
from test_datasets import package


OUTPUT = ROOT / "data" / "verification"


def seed(isolated):
    scenarios = [
        ("正常候选", dict(COMPLETE), "candidate_available"),
        ("预算不足", {**COMPLETE, "budget_cny": "100"}, "budget_exceeded"),
        ("无匹配服务", {**COMPLETE, "min_vram_gib": "100000"}, "no_match"),
        ("缺少价格", dict(COMPLETE), "incomplete_price"),
    ]
    result = []
    model = ScriptedModel([row[1] for row in scenarios], normal_script() * len(scenarios))
    with client_for(isolated, model) as client:
        for label, requirements, outcome in scenarios:
            if outcome == "incomplete_price":
                store = DatasetStore(isolated)
                records = package()
                records["prices"] = []
                store.activate(store.preview_records(
                    "demo-v1", "synthetic", records, "合成缺价验收"
                )["preview_id"])
            thread = client.post("/api/consultations").json()["thread_id"]
            response = client.post(f"/api/consultations/{thread}/messages", json={
                "text": f"合成验收客户：{label}，仅用于软件测试。"
            })
            assert response.status_code == 200, response.text
            state = response.json()
            assert state["proposal"]["outcome"] == outcome, state
            result.append({"thread_id": thread, "run_id": state["run_id"], "case": outcome})
    return result


def word_text(content):
    doc = Document(BytesIO(content))
    return "\n".join([p.text for p in doc.paragraphs] + [
        c.text for table in doc.tables for row in table.rows for c in row.cells
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents-only", action="store_true",
                        help="Export synthetic samples before interactive UI acceptance.")
    arguments = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    isolated = OUTPUT / f"proposal-state-{uuid4().hex[:8]}"
    isolated.mkdir()
    original_version = DatasetStore(ROOT / "data").active("demo-v1")["version_id"]
    scenarios = seed(isolated)
    with socket.socket() as binding:
        binding.bind(("127.0.0.1", 0))
        port = binding.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(
        create_app(data_dir=isolated, model=ScriptedModel([])),
        host="127.0.0.1", port=port, log_level="warning",
    ))
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not worker.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("isolated acceptance server did not start")
            time.sleep(0.1)
        report = exercise(base, scenarios, documents_only=arguments.documents_only)
        assert DatasetStore(ROOT / "data").active("demo-v1")["version_id"] == original_version
        report.update(passed=True, mode="synthetic_graph_and_real_http_browser",
                      isolated_store=str(isolated), scenarios=scenarios,
                      primary_data_version=original_version)
        report_name = "proposal-samples.json" if arguments.documents_only else "proposal-browser-check.json"
        (OUTPUT / report_name).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False))
    finally:
        server.should_exit = True
        worker.join(timeout=15)
        if worker.is_alive():
            raise RuntimeError("isolated acceptance server did not stop")


def exercise(base, scenarios, *, documents_only=False):
    errors, layouts = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        case = scenarios[0]
        api = f'{base}/api/consultations/{case["thread_id"]}/proposals/{case["run_id"]}'
        editor = f'{base}/proposal?thread_id={case["thread_id"]}&run_id={case["run_id"]}'
        for row in scenarios:
            url = f'{base}/api/consultations/{row["thread_id"]}/proposals/{row["run_id"]}/export.docx'
            response = context.request.get(url)
            assert response.ok, response.text()
            text = word_text(response.body())
            assert "模拟" in text and "未验证" in text
            (OUTPUT / f'proposal-{row["case"]}.docx').write_bytes(response.body())
        if documents_only:
            browser.close()
            return {"page_errors": errors, "layouts": layouts, "checks": ["four_outcome_exports"]}
        page.goto(editor)
        page.wait_for_load_state("networkidle")
        assert page.locator("h1").count() == 1
        expect(page.locator("#snapshot")).to_be_visible()
        expect(page.locator("#export-button")).to_be_enabled()
        expect(page.locator("#costs")).to_contain_text("960.00")
        page.locator("#customer-name").fill("模拟客户甲")
        page.locator("#summary").fill("合成推理验证方案，所有资源均待人工核实。")
        page.locator("#notes").fill("人工备注验收标记")
        page.locator("#selected-offering").select_option("DEMO-GPU-02")
        expect(page.locator("#export-button")).to_be_disabled()
        expect(page.locator("#snapshot-title")).to_be_visible()
        page.locator("#save-button").click()
        expect(page.locator("#revision-info")).to_contain_text("修订 1")
        first = context.request.get(api + "/document").json()["latest_revision_id"]
        assert first != "generated"
        page.reload()
        expect(page.locator("#customer-name")).to_have_value("模拟客户甲")
        expect(page.locator("#export-button")).to_be_enabled()
        with page.expect_download() as downloaded:
            page.locator("#export-button").click()
        target = OUTPUT / "proposal-edited.docx"
        downloaded.value.save_as(target)
        text = word_text(target.read_bytes())
        assert "模拟客户甲" in text and "人工备注验收标记" in text and "960.00" in text
        page.screenshot(path=str(OUTPUT / "proposal-edited-desktop.png"), full_page=True)

        page.locator("#notes").fill("第二版模拟备注")
        page.locator("#save-button").click()
        expect(page.locator("#revision-info")).to_contain_text("修订 2")
        second = context.request.get(api + "/document").json()["latest_revision_id"]
        page.locator("#revision-select").select_option("generated")
        expect(page.locator("#customer-name")).to_have_value("")
        for control in ("#title", "#customer-name", "#author", "#summary", "#notes", "#selected-offering"):
            expect(page.locator(control)).to_be_disabled()
        page.locator("#revision-select").select_option(first)
        expect(page.locator("#notes")).to_have_value("人工备注验收标记")
        page.locator("#latest-button").click()
        expect(page.locator("#notes")).to_have_value("第二版模拟备注")
        latest = context.request.get(api + f"/document?revision_id={second}").json()
        external = context.request.post(api + "/revisions", data={
            "base_revision_id": second,
            "fields": {**latest["fields"], "notes": "外部页面保存的第三版"},
        })
        assert external.status == 201, external.text()
        page.locator("#notes").fill("冲突时必须保留的本地文字")
        page.locator("#save-button").click()
        expect(page.locator("#conflict-message")).to_be_visible()
        expect(page.locator("#notes")).to_have_value("冲突时必须保留的本地文字")
        expect(page.locator("#export-button")).to_be_disabled()
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#latest-button").click()
        expect(page.locator("#notes")).to_have_value("外部页面保存的第三版")
        expect(page.locator("#error")).to_be_hidden()

        page.locator("#notes").fill("放弃此临时修改")
        page.locator("#discard-button").click()
        expect(page.locator("#notes")).to_have_value("外部页面保存的第三版")
        page.route("**/document*", lambda route: route.abort("failed"))
        page.locator("#reload-button").click()
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#reload-button")).to_be_enabled()
        expect(page.locator("#export-button")).to_be_disabled()
        page.unroute("**/document*")
        page.locator("#reload-button").click()
        expect(page.locator("#error")).to_be_hidden()
        expect(page.locator("#export-button")).to_be_enabled()
        multiline_base = context.request.get(
            api + f'/document?revision_id={external.json()["revision_id"]}'
        ).json()
        multiline_revision = context.request.post(api + "/revisions", data={
            "base_revision_id": multiline_base["revision_id"],
            "fields": {**multiline_base["fields"], "summary": "第一行\r\n第二行"},
        })
        assert multiline_revision.status == 201, multiline_revision.text()
        page.goto(editor + f'&revision_id={multiline_revision.json()["revision_id"]}')
        expect(page.locator("#summary")).to_have_value("第一行\n第二行")
        expect(page.locator("#export-button")).to_be_enabled()
        assert context.request.get(api + "/document").json()["latest_revision_id"] == multiline_revision.json()["revision_id"]
        for width, height in [(1440, 1000), (768, 1024), (390, 844), (320, 740)]:
            page.set_viewport_size({"width": width, "height": height})
            assert not page.evaluate("() => document.documentElement.scrollWidth > innerWidth")
            page.screenshot(path=str(OUTPUT / f"proposal-layout-{width}.png"), full_page=True)
            layouts.append({"width": width, "horizontal_overflow": False})
        for scenario in scenarios[1:]:
            page.goto(f'{base}/proposal?thread_id={scenario["thread_id"]}&run_id={scenario["run_id"]}')
            expect(page.locator("#snapshot")).to_be_visible()
            expect(page.locator("#export-button")).to_be_enabled()
            assert page.locator("#outcome").inner_text()
        page.goto(base + "/proposal")
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#export-button")).to_be_disabled()
        page.goto(base + "/")
        page.wait_for_load_state("networkidle")
        page.locator("#thread-list .thread").first.click()
        history_record = page.locator("#proposal-history details").first
        expect(history_record).to_be_visible()
        history_record.locator("summary").click()
        history_link = page.locator("#proposal-history a").first
        expect(history_link).to_be_visible()
        expect(history_link).to_have_attribute("href", re.compile(r"^/proposal\?thread_id="))
        history_link.click()
        expect(page.locator("#snapshot")).to_be_visible()
        assert not errors, errors
        browser.close()
    return {"page_errors": errors, "layouts": layouts, "checks": [
        "four_outcome_exports", "dirty_export_block", "save_revision", "reload",
        "download_exact_revision", "original_and_saved_history", "concurrency_conflict",
        "discard", "network_failure_recovery", "responsive_layouts", "missing_locator",
        "history_to_editor", "multiline_revision_load",
    ]}


if __name__ == "__main__":
    main()
