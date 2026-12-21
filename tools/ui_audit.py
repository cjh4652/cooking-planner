"""检查重设计后的页面：控制台错误、横向溢出、桌面/手机布局与标签切换。

    py tools/ui_audit.py

只读本机 8017 上的演示服务，会截两张图到 outputs/。
"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8017"


def audit(page, label: str) -> list[str]:
    problems: list[str] = []
    metrics = page.evaluate(
        """() => {
            const doc = document.documentElement;
            const wrap = document.querySelector('.topbar .wrap');
            const h1 = document.querySelector('h1');
            const meals = document.querySelector('.meals');
            return {
                scrollWidth: doc.scrollWidth,
                innerWidth: window.innerWidth,
                wrapWidth: wrap ? wrap.getBoundingClientRect().width : null,
                h1Size: h1 ? getComputedStyle(h1).fontSize : null,
                mealCols: meals ? getComputedStyle(meals).gridTemplateColumns : null,
                days: document.querySelectorAll('.day').length,
                dishes: document.querySelectorAll('.dish:not(.empty)').length,
            };
        }"""
    )
    print(f"[{label}] {metrics}")
    if metrics["scrollWidth"] > metrics["innerWidth"] + 1:
        problems.append(f"{label}: 横向溢出 {metrics['scrollWidth']} > {metrics['innerWidth']}")
    if metrics["wrapWidth"] and metrics["wrapWidth"] > 1361:
        problems.append(f"{label}: 内容宽度 {metrics['wrapWidth']} 超过 1360")
    if metrics["days"] != 7:
        problems.append(f"{label}: 应有 7 天，实际 {metrics['days']}")
    if metrics["dishes"] < 14:
        problems.append(f"{label}: 菜单只有 {metrics['dishes']} 道")
    return problems


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)

        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_selector(".day")
        problems += audit(page, "desktop")
        if errors:
            problems.append("desktop 控制台错误：" + " | ".join(errors))
        page.screenshot(path="outputs/ui-desktop.png", full_page=True)

        page.get_by_role("tab", name="采购清单").click()
        page.wait_for_selector("#panel-shop:not([hidden])")
        shop_rows = page.locator(".shop-item").count()
        shop_text = page.locator("#shop").inner_text()
        print(f"[desktop] 采购 {shop_rows} 行")
        if shop_rows == 0:
            problems.append("采购清单为空")
        for recipe_id in ("mapo_doufu", "fanqie_chao_dan", "sanbei_ji"):
            if recipe_id in shop_text:
                problems.append(f"采购清单仍在显示菜 id：{recipe_id}")
        if "用于" not in shop_text:
            problems.append("采购清单没有来源菜名")

        page.get_by_role("tab", name="编排过程").click()
        page.wait_for_selector("#panel-rounds:not([hidden])")
        if page.locator(".round").count() < 2:
            problems.append("编排过程不足 2 轮")
        page.screenshot(path="outputs/ui-rounds.png", full_page=True)

        mobile = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        merrors: list[str] = []
        mobile.on("console", lambda m: merrors.append(m.text) if m.type == "error" else None)
        mobile.on("pageerror", lambda e: merrors.append(str(e)))
        mobile.goto(BASE, wait_until="networkidle")
        mobile.wait_for_selector(".day")
        metrics = mobile.evaluate(
            """() => ({
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                mealCols: getComputedStyle(document.querySelector('.meals')).gridTemplateColumns,
                h1Size: getComputedStyle(document.querySelector('h1')).fontSize,
            })"""
        )
        print(f"[mobile] {metrics}")
        if metrics["scrollWidth"] > metrics["innerWidth"] + 1:
            problems.append(f"mobile: 横向溢出 {metrics['scrollWidth']} > {metrics['innerWidth']}")
        if " " in metrics["mealCols"].strip():
            problems.append(f"mobile: 单餐仍是多列 {metrics['mealCols']}")
        if merrors:
            problems.append("mobile 控制台错误：" + " | ".join(merrors))
        mobile.screenshot(path="outputs/ui-mobile.png", full_page=True)

        browser.close()

    print("\n" + ("UI 审计通过" if not problems else "UI 有问题：\n- " + "\n- ".join(problems)))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
