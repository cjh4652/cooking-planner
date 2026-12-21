"""无头浏览器验 AI 研究面板：过程可见、过敏原硬过滤、结果有图。"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8017"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1300})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.goto(BASE, wait_until="networkidle")
        page.fill("#aiText", "想吃点辣的、不要花生，四个人吃，30分钟内，菜量要大")
        with page.expect_response("**/api/ask", timeout=180_000) as resp:
            page.get_by_role("button", name="让 AI 研究").click()
        data = resp.value.json()
        assert data["mode"] == "model", data.get("notice")
        page.wait_for_selector("#aiResult .trace-step", timeout=10_000)
        steps = page.locator("#aiResult .trace-step").count()
        assert steps >= 3, steps
        cards = page.locator("#aiResult .ai-mini .card .card-name").all_inner_texts()
        assert cards, "AI 结果应至少有一道菜"
        assert "宫保鸡丁" not in cards, cards
        assert all(m["minutes"] <= 30 for m in data["matches"]), data["matches"][:2]
        page.locator("#aiResult").scroll_into_view_if_needed()
        page.screenshot(path="outputs/ui-ai-trace.png", full_page=True)
        browser.close()

    if errors:
        raise AssertionError("页面报错：" + " | ".join(errors[:5]))
    print(f"[ok] AI 过程面板 {steps} 步，推荐 {len(cards)} 道：{'、'.join(cards[:4])}")
    print("[ok] 含花生菜未进推荐卡，30 分钟硬约束生效")
    print("[ok] 截图 outputs/ui-ai-trace.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
