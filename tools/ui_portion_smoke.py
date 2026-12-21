"""无头浏览器验一遍新首页：份量切换、搜索、详情和图片。"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8017"


def price(page) -> float:
    text = page.locator("#grid .card .price").first.inner_text()
    return float(text.replace("¥", "").split("/")[0])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1200})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_selector("#grid .card")

        count = int(page.locator("#heroCount").inner_text())
        assert count >= 67, f"首页菜谱数应扩到 67+，实际 {count}"
        assert page.locator("#portionSwitch .on").inner_text() == "大份"
        large = price(page)

        with page.expect_response("**/api/library*portion=standard*"):
            page.get_by_role("button", name="标准", exact=True).click()
        page.wait_for_timeout(300)
        standard = price(page)
        assert standard < large, (standard, large)

        with page.expect_response("**/api/library*portion=hearty*"):
            page.get_by_role("button", name="管饱", exact=True).click()
        page.wait_for_timeout(300)
        hearty = price(page)
        assert hearty > large, (hearty, large)

        with page.expect_response("**/api/dish/*portion=hearty*"):
            page.locator("#grid .card").first.click()
        page.wait_for_selector("#modal.on")
        sheet = page.locator("#sheet").inner_text()
        assert "管饱" in sheet and "怎么做" in sheet, sheet[:300]
        page.screenshot(path="outputs/ui-portions-detail.png", full_page=True)
        page.get_by_role("button", name="关闭").click()

        page.fill("#searchInput", "可乐鸡翅")
        page.get_by_role("button", name="搜一下").click()
        page.wait_for_timeout(500)
        assert page.locator("#grid .card", has_text="可乐鸡翅").count() == 1
        assert page.locator("#grid .card img").count() >= 1, "搜索里的菜应尽量有图"
        page.screenshot(path="outputs/ui-portions-home.png", full_page=True)

        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.goto(BASE, wait_until="networkidle")
        mobile.wait_for_selector("#grid .card")
        width = mobile.evaluate("document.documentElement.scrollWidth")
        assert width <= 392, f"手机窄屏横向溢出：{width}px"
        mobile.screenshot(path="outputs/ui-portions-mobile.png", full_page=False)
        browser.close()

    if errors:
        raise AssertionError("页面报错：" + " | ".join(errors[:5]))
    print(f"[ok] 首页 {count} 道菜，份量 标准 ¥{standard:g} < 大份 ¥{large:g} < 管饱 ¥{hearty:g}")
    print("[ok] 详情页切换管饱、步骤和克数正常")
    print("[ok] 搜索「可乐鸡翅」有结果且有图")
    print("[ok] 390px 手机窄屏无横向溢出")
    print("[ok] 无 JS 报错；截图 outputs/ui-portions-home.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
