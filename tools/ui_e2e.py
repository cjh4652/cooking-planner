"""无头浏览器点一遍页面：改家庭档案 → 保存并重排 → 再说一句人话调整。

    py tools/ui_e2e.py

需要本机已装 Playwright 与 Edge；只读本机 8017 上的演示服务。
"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8017"
SHOT = "outputs/ui-config.png"
SHOT_CHAT = "outputs/ui-chat.png"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1400})
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_selector(".member")

        assert page.locator(".member").count() == 4, "家庭档案应有 4 位成员"
        baby = page.locator('.member[data-mid="m_baobao"]')
        assert baby.locator('input[data-allergen="花生"]').is_checked(), "小宝应已勾花生过敏"

        page.locator(
            '.member[data-mid="m_grandpa"] input[data-allergen="甲壳类"]'
        ).check()
        with page.expect_response("**/api/config") as resp:
            page.get_by_role("button", name="保存并重排").click()
        data = resp.value.json()

        allergens = set(data["constraints"]["forbidden_allergens"])
        assert allergens == {"花生", "甲壳类"}, allergens
        assert data["passed"], "重排后 checker 应归零"
        assert all(m["recipe_id"] != "yangzhou_chaofan" for m in data["menu"])

        page.wait_for_function(
            "document.querySelector('#meta').textContent.includes('通过')"
        )
        assert page.locator(".dish", has_text="扬州炒饭").count() == 0
        page.screenshot(path=SHOT, full_page=True)

        # 一句人话：预算 + 本周忌做，页面要同时显示解析结果和重排后的菜单。
        page.fill("#utterance", "预算压到 100，这周别做麻婆豆腐")
        with page.expect_response("**/api/chat") as resp:
            page.get_by_role("button", name="发送").click()
        data = resp.value.json()
        assert data["config"]["weekly_budget"] == 100, data["config"]
        assert "mapo_doufu" in data["config"]["excluded_dish_ids"]
        assert data["passed"], "对话改约束后 checker 应归零"
        assert all(m["recipe_id"] != "mapo_doufu" for m in data["menu"])
        assert "本周不做 麻婆豆腐" in page.locator("#heard").inner_text()
        assert "麻婆豆腐" in page.locator("#excluded").inner_text()
        assert page.locator(".dish", has_text="麻婆豆腐").count() == 0
        page.wait_for_function(
            "document.querySelector('#meta').textContent.includes('通过')"
        )
        page.screenshot(path=SHOT_CHAT, full_page=True)
        browser.close()

    print(f"[ok] UI 端到端：4 位成员 → 勾爷爷甲壳类 → 约束 {sorted(allergens)}")
    print("[ok] 扬州炒饭已从菜单消失，checker 违反数 = 0")
    print("[ok] 对话调整：预算 ¥100 + 本周不做麻婆豆腐，页面已同步")
    print(f"[ok] 截图：{SHOT}")
    print(f"[ok] 截图：{SHOT_CHAT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
