"""Exercise the live local interface and save screenshots at fixed viewports."""
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "verification"


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:8765")
        page.wait_for_load_state("networkidle")
        page.get_by_role("button", name="新建咨询", exact=True).click()
        expect(page.locator("#thread-title")).to_have_text("新咨询")
        page.get_by_label("客户描述 / 补充信息").fill(
            "做推理验证，1张GPU，单卡显存至少32GiB，GPU资源预算1500元。"
        )
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.locator("#thread-status")).to_have_text("等待补充", timeout=60000)
        expect(page.locator("#questions")).to_contain_text("小时")
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled(timeout=120000)
        page.screenshot(path=str(OUTPUT / "desktop-clarification.png"), full_page=True)
        page.reload()
        page.wait_for_load_state("networkidle")
        expect(page.locator("#thread-status")).to_have_text("等待补充")
        page.get_by_label("客户描述 / 补充信息").fill("每天8小时，共20天。")
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.locator("#thread-status")).to_have_text("草稿已生成", timeout=120000)
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled(timeout=120000)
        expect(page.locator("#costs")).to_contain_text("960.00")
        page.locator("#evidence summary").first.click()
        expect(page.locator(".evidence-text").first).to_be_visible()
        page.screenshot(path=str(OUTPUT / "desktop-proposal.png"), full_page=True)
        page.get_by_label("客户描述 / 补充信息").fill("预算改为800元，其余条件不变。")
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.locator("#thread-status")).to_have_text("草稿已生成", timeout=120000)
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled(timeout=120000)
        expect(page.locator("#costs")).to_contain_text("超预算 ¥160.00")
        expect(page.locator("#requirements")).to_contain_text("20")
        page.screenshot(path=str(OUTPUT / "desktop-budget-change.png"), full_page=True)
        layouts = []
        for width, height in [(1440, 1000), (768, 1024), (390, 844), (320, 740)]:
            page.set_viewport_size({"width": width, "height": height})
            overflow = page.evaluate(
                "() => ({viewport:innerWidth, document:document.documentElement.scrollWidth})"
            )
            if overflow["document"] > width:
                raise AssertionError(f"Horizontal overflow: {overflow}")
            page.screenshot(path=str(OUTPUT / f"layout-{width}.png"), full_page=True)
            layouts.append({"width": width, "height": height, "horizontal_overflow": False})
        page.reload()
        page.wait_for_load_state("networkidle")
        expect(page.locator("#costs")).to_contain_text("960.00")
        expect(page.locator("#requirements")).to_contain_text("800")
        assert not errors, errors
        browser.close()
    report = {
        "mode": "live_model_ui", "passed": True,
        "checks": [
            "create", "missing_field_clarification", "reload_pending",
            "resume", "view_source", "budget_change", "reload_result",
        ],
        "layouts": layouts, "page_errors": errors,
    }
    (OUTPUT / "browser-check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
