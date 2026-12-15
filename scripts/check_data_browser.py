"""Exercise imports and real-model consultations against an isolated local server."""
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jinsuan.datasets import DatasetStore


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/verification"
BASE = "http://127.0.0.1:8766"


def upload(name, content):
    return {"name": name, "mimeType": "text/csv", "buffer": content.encode("utf-8-sig")}


def prices(amount):
    return upload("prices.csv", "price_id,offering_id,amount_cny,unit,effective_from,effective_to\n"
                  f"PRICE-1,BROWSER-GPU,{amount},CNY/GPU/hour,2026-01-01,2099-12-31\n")


def main():
    isolated = Path(os.environ["JINSUAN_DATA_DIR"]).resolve()
    assert isolated == (OUTPUT / "browser-state").resolve(), "Only the isolated browser store is permitted"
    target, original = DatasetStore(isolated), DatasetStore(ROOT / "data")
    original_version = original.active("demo-v1")["version_id"]
    payload = original.version(original_version)["payload"]
    for digest in {row["file_sha256"] for row in payload["evidence"] if row.get("file_sha256")}:
        metadata, content = original.source(original_version, digest)
        target.archive_source(metadata, content)
    target.activate(target.preview_records("demo-v1", "synthetic", payload, "company browser smoke")["preview_id"])
    errors, layouts = [], []
    dataset_id = f"browser-check-{uuid4().hex[:8]}"
    report = {"mode": "live_model_http_isolated", "passed": False}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(BASE + "/data")
        page.wait_for_load_state("networkidle")
        expect(page.locator("#error")).to_be_hidden()
        page.locator("#dataset-id").fill(dataset_id)
        page.locator("#batch-label").fill("browser-v1")
        page.locator("#upload-offerings").set_input_files(upload(
            "offerings.csv", "服务编码,服务名称,显存,张数,地域,启用\nBROWSER-GPU,浏览器模拟服务,48,1,演示区域A,true\n"))
        expect(page.locator("#inspect-status-offerings")).to_contain_text("已读取")
        for canonical, header in {
            "offering_id": "服务编码", "name": "服务名称", "vram_gib": "显存",
            "max_gpu_count": "张数", "region": "地域", "active": "启用",
        }.items():
            page.locator(f"#map-offerings-{canonical}").select_option(header)
        page.locator("#upload-prices").set_input_files(prices(6))
        page.locator("#upload-knowledge").set_input_files(upload(
            "knowledge.csv", "evidence_id,source_file,section,text\nBROWSER-FAQ,virtual.md,计费,模拟单卡按GPU小时计费，兼容及库存待人工核实。\n"))
        page.locator("#documents").set_input_files({
            "name": "virtual-background.md", "mimeType": "text/markdown",
            "buffer": "# 测试背景\n浏览器导入测试的虚拟背景，用于验证来源归档。".encode("utf-8"),
        })
        expect(page.locator("#preview-button")).to_be_enabled()
        page.locator("#preview-button").click()
        expect(page.locator("#validation-state")).to_have_text("校验通过 · 待启用")
        assert not any(row["dataset_id"] == dataset_id for row in context.request.get(BASE + "/api/datasets").json())
        expect(page.locator("#preview-counts")).to_contain_text("2")
        page.screenshot(path=str(OUTPUT / "data-import-preview.png"), full_page=True)
        page.locator("#batch-label").fill("browser-v1-reviewed")
        expect(page.locator("#activate-button")).to_be_disabled()
        expect(page.locator("#preview-state")).to_contain_text("旧预览已失效")
        page.locator("#preview-button").click()
        expect(page.locator("#activate-button")).to_be_enabled()
        page.locator("#activate-button").click()
        expect(page.locator("#notice")).to_contain_text("已启用本批次")
        expect(page.locator("#refresh")).to_be_enabled()
        versions_url = BASE + f"/api/datasets/{dataset_id}/versions"
        first = context.request.get(versions_url).json()[0]
        page.get_by_role("button", name="查看版本 browser-v1-reviewed", exact=True).click()
        expect(page.locator("#version-payload a").first).to_be_visible()
        assert context.request.get(BASE + page.locator("#version-payload a").first.get_attribute("href")).ok
        page.screenshot(path=str(OUTPUT / "data-active-version.png"), full_page=True)

        consultation = context.new_page()
        consultation.on("pageerror", lambda error: errors.append(str(error)))
        consultation.goto(BASE)
        consultation.wait_for_load_state("networkidle")
        consultation.locator("#dataset-select").select_option(dataset_id)
        consultation.locator("#new-thread").click()
        expect(consultation.locator("#thread-title")).to_have_text("新咨询")
        consultation.locator("#message").fill(
            "推理验证，需要1张GPU，单卡最低48GiB，每天8小时，总20天，GPU资源预算1500元，地域演示区域A。")
        consultation.locator("#send").click()
        expect(consultation.locator("#thread-status")).to_have_text("草稿已生成", timeout=150000)
        expect(consultation.locator("#send")).to_be_enabled(timeout=150000)
        expect(consultation.locator("#costs")).to_contain_text("960.00")
        page.locator("#batch-label").fill("browser-price7")
        page.locator("#upload-prices").set_input_files(prices(7))
        expect(page.locator("#preview-button")).to_be_enabled()
        page.locator("#preview-button").click()
        expect(page.locator("#activate-button")).to_be_enabled()
        page.locator("#activate-button").click()
        expect(page.locator("#refresh")).to_be_enabled()
        second = context.request.get(versions_url).json()[0]
        assert second["version_id"] != first["version_id"]
        consultation.locator("#message").fill("使用当前启用的数据重新计算，其余需求不变。")
        consultation.locator("#send").click()
        expect(consultation.locator("#costs")).to_contain_text("1120.00", timeout=150000)
        expect(consultation.locator("#send")).to_be_enabled(timeout=150000)
        history = consultation.locator("#proposal-history")
        expect(history).to_contain_text("需求v1")
        assert history.locator("details").count() == 2
        for detail in history.locator("details").all():
            detail.locator("summary").click()
        expect(history).to_contain_text("960.00")
        expect(history).to_contain_text("1120.00")
        consultation.screenshot(path=str(OUTPUT / "data-price-history.png"), full_page=True)
        page.get_by_role("button", name="恢复版本 browser-v1-reviewed", exact=True).click()
        expect(page.locator("#notice")).to_contain_text("已恢复")
        expect(page.locator("#refresh")).to_be_enabled()
        active = next(row for row in context.request.get(BASE + "/api/datasets").json() if row["dataset_id"] == dataset_id)
        assert active["version_id"] == first["version_id"]

        page.locator("#batch-label").fill("invalid-unit")
        page.locator("#upload-prices").set_input_files(upload(
            "invalid.csv", "price_id,offering_id,amount_cny,unit,effective_from,effective_to\n"
            "PRICE-1,BROWSER-GPU,6,CNY/GPU/month,2026-01-01,2099-12-31\n"))
        expect(page.locator("#preview-button")).to_be_enabled()
        page.locator("#preview-button").click()
        expect(page.locator("#validation-state")).to_have_text("校验未通过")
        expect(page.locator("#activate-button")).to_be_disabled()
        expect(page.locator("#preview-errors")).to_be_visible()
        page.screenshot(path=str(OUTPUT / "data-invalid-batch.png"), full_page=True)

        consultation.locator("#dataset-select").select_option("demo-v1")
        consultation.locator("#new-thread").click()
        expect(consultation.locator("#thread-title")).to_have_text("新咨询")
        consultation.locator("#message").fill("请按公司资料介绍商业合作方向并引用原文。")
        consultation.locator("#send").click()
        expect(consultation.locator("#thread-status")).to_have_text("已回答", timeout=150000)
        expect(consultation.locator("#send")).to_be_enabled(timeout=150000)
        evidence = consultation.locator("#evidence details").filter(has_text="第23页").first
        expect(evidence).to_be_visible()
        evidence.locator("summary").click()
        link = evidence.get_by_role("link")
        href = link.get_attribute("href")
        response = context.request.get(BASE + href.split("#")[0])
        assert response.ok and response.body().startswith(b"%PDF")
        assert href.endswith("#page=23")
        consultation.screenshot(path=str(OUTPUT / "company-source-page23.png"), full_page=True)
        for surface, tab in [("data", page), ("consultation", consultation)]:
            for width, height in [(1440, 1000), (768, 1024), (390, 844), (320, 740)]:
                tab.set_viewport_size({"width": width, "height": height})
                overflow = tab.evaluate("() => document.documentElement.scrollWidth > innerWidth")
                assert not overflow, f"{surface} overflows at {width}"
                tab.screenshot(path=str(OUTPUT / f"{surface}-layout-{width}.png"), full_page=True)
                layouts.append({"surface": surface, "width": width, "horizontal_overflow": False})
        assert not errors, errors
        report.update(passed=True, layouts=layouts, page_errors=errors,
                      checks=["field_mapping", "preview_without_activation", "stale_preview_block",
                              "activate", "source_download", "price6_to7", "immutable_history",
                              "restore", "invalid_unit_block", "company_pdf_page23"])
        browser.close()
    (OUTPUT / "data-browser-check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
