"""Browser regression checks with model-free API fixtures."""
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()

        def fixture(route):
            path = route.request.url.split("8765", 1)[-1]
            if path == "/api/health":
                value = {"mode": "test_double", "model_id": "fixture"}
            elif path == "/api/consultations":
                value = [
                    {"thread_id": "a", "title": "已有咨询"},
                    {"thread_id": "b", "title": "空咨询"},
                ]
            elif path == "/api/consultations/a":
                value = {
                    "thread_id": "a", "title": "已有咨询", "status": "draft",
                    "dialogue": [{"role": "assistant", "text": "仅属于已有咨询的内容"}],
                }
            elif path == "/api/consultations/b":
                value = {"thread_id": "b", "title": "空咨询", "status": "new", "dialogue": []}
            elif path in {"/api/consultations/a/proposals", "/api/consultations/b/proposals"}:
                value = []
            else:
                raise AssertionError(path)
            route.fulfill(json=value)

        page.route("**/api/**", fixture)
        page.goto("http://127.0.0.1:8765")
        page.wait_for_load_state("networkidle")
        page.get_by_role("button", name="已有咨询", exact=True).click()
        expect(page.locator("#dialogue")).to_contain_text("仅属于已有咨询的内容")
        page.get_by_role("button", name="空咨询", exact=True).click()
        expect(page.locator("#thread-title")).to_have_text("空咨询")
        expect(page.locator("#dialogue")).not_to_contain_text("仅属于已有咨询的内容")
        page.route("**/api/consultations", lambda route: route.abort("failed"))
        page.get_by_label("客户描述 / 补充信息").fill("检查网络失败后的恢复")
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled(timeout=5000)
        expect(page.get_by_label("客户描述 / 补充信息")).to_be_enabled()
        expect(page.locator("#error")).to_be_visible()
        browser.close()
    output = ROOT / "data" / "verification" / "ui-regressions.json"
    output.write_text(
        json.dumps({"passed": True, "mode": "api_fixtures", "checks": ["empty_thread", "network_failure_cleanup"]}),
        encoding="utf-8",
    )
    print("UI regression checks passed: empty-thread isolation, network failure cleanup.")


if __name__ == "__main__":
    main()
