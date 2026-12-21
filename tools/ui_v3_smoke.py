"""新首页的端到端冒烟：搜索 → 抽签 → 详情 → 专家分析 → 本周菜单。

    py tools/ui_v3_smoke.py

只读 8017 上跑着的服务；会调一次真模型做专家分析（约 2-10 秒）。
"""

from __future__ import annotations

import os
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8017"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_selector("#grid .card")

        cards = page.locator("#grid .card").count()
        assert cards >= 35, f"菜谱太少：{cards}"
        photos = page.locator("#statPhotos").inner_text()
        assert int(photos) >= 10, f"实拍太少：{photos}"
        print(f"[ok] 首页 {cards} 道菜，{photos} 张实拍")
        broken = page.evaluate(
            "Array.from(document.querySelectorAll('.card-art img')).filter(i => i.complete && i.naturalWidth === 0).map(i => i.src)"
        )
        assert not broken, f"图片没加载：{broken[:3]}"
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 2, f"桌面横向溢出 {overflow}px"

        # 搜索
        page.fill("#searchInput", "鱼")
        page.press("#searchInput", "Enter")
        page.wait_for_timeout(700)
        fish_cards = page.locator("#grid .card").count()
        assert 3 <= fish_cards < cards, fish_cards
        print(f"[ok] 搜索「鱼」→ {fish_cards} 道")

        # 抽签
        page.locator("#rollBtn").click()
        page.wait_for_selector("#againBtn:visible", timeout=15000)
        picked = page.locator("#rollName").inner_text()
        assert picked and picked != "—"
        assert page.locator("#againBtn").is_visible()
        assert not page.locator("#rollBtn").is_visible()
        print(f"[ok] 抽到：{picked}")

        # 详情
        page.locator("#rollStage").click()
        page.wait_for_selector("#modal.on")
        title = page.locator(".sheet-title h2").inner_text()
        steps = page.locator(".steps li").count()
        ings = page.locator(".ingredients li").count()
        assert title and steps >= 3 and ings >= 2
        print(f"[ok] 详情：{title}，{ings} 样食材，{steps} 步")

        # 专家
        page.locator("#expertBtn").click()
        page.wait_for_selector(".expert-headline", timeout=70000)
        print("[ok] 专家分析：", page.locator(".expert-headline").inner_text()[:50])
        page.screenshot(path=os.path.join(ROOT, "outputs", "ui-v3-detail.png"))
        page.locator(".sheet-close").click()

        # 本周菜单
        page.locator('.nav button[data-view="week"]').click()
        page.wait_for_selector("#weekDays .day")
        days = page.locator("#weekDays .day").count()
        assert days == 7, days
        print(f"[ok] 本周菜单 {days} 天，checker 状态：{page.locator('#weekStrip .badge').first.inner_text()}")

        page.locator('.nav button[data-view="discover"]').click()
        page.screenshot(path=os.path.join(ROOT, "outputs", "ui-v3-home.png"), full_page=True)

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(350)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 2, f"手机横向溢出 {overflow}px"
        page.screenshot(path=os.path.join(ROOT, "outputs", "ui-v3-mobile.png"), full_page=True)
        print("[ok] 1440 / 390 宽度均无横向溢出")
        assert not errors, errors[:3]
        browser.close()
    print("[ok] 无控制台错误；截图 outputs/ui-v3-home.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
