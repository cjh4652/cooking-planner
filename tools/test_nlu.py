"""自然语言解析的离线单测（不入网、不依赖服务）。

    py tools/test_nlu.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mealplan import config, data  # noqa: E402
from mealplan import requests as nlu  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    lib = data.recipes()
    base = config.default_config()
    fails: list[str] = []

    def check(text: str, expect_ops: list[tuple], expect_cfg: dict | None = None,
              expect_raise: bool = False):
        try:
            cfg, ops, unparsed = nlu.handle(text, base, lib)
        except nlu.ParseError:
            ok = expect_raise
            print(f"[{'ok' if ok else 'FAIL'}] {text!r} → 拒收" + ("" if ok else "（应当能解析）"))
            if not ok:
                fails.append(text)
            return
        got = [(o.kind, o.member_id, o.dish_id, o.value) for o in ops]
        ok = (not expect_raise) and got == expect_ops
        if ok and expect_cfg:
            for key, value in expect_cfg.items():
                actual = cfg.get(key)
                if isinstance(value, list):
                    ok = ok and sorted(actual or []) == sorted(value)
                else:
                    ok = ok and actual == value
        print(f"[{'ok' if ok else 'FAIL'}] {text!r} → {got}"
              + (f"（没听懂：{unparsed}）" if unparsed else ""))
        if not ok:
            fails.append(text)

    check("预算压到 100", [("set_budget", None, None, 100.0)],
          {"weekly_budget": 100.0})
    check("把预算改成 180 元", [("set_budget", None, None, 180.0)],
          {"weekly_budget": 180.0})
    check("每顿最多 30 分钟", [("set_max_minutes", None, None, 30)],
          {"max_minutes": 30})
    check("做饭时间控制在 20 分钟以内", [("set_max_minutes", None, None, 20)],
          {"max_minutes": 20})
    check("爷爷对甲壳类过敏", [("add_allergy", "m_grandpa", None, "甲壳类")])
    check("小宝不能吃虾", [("add_allergy", "m_baobao", None, "甲壳类")])
    check("全家不吃辣", [("set_max_spicy", None, None, 0)], {"max_spicy": 0})
    check("少辣一点", [("set_max_spicy", None, None, 1)], {"max_spicy": 1})
    check("这周别做麻婆豆腐", [("exclude_dish", None, "mapo_doufu", None)],
          {"excluded_dish_ids": ["mapo_doufu"]})
    check("别做鱼和宫保鸡丁",
          [("exclude_dish", None, "qingzheng_luyu", None),
           ("exclude_dish", None, "gongbao", None)])
    check("周三晚上别做辣", [], expect_raise=True)
    check("今天天气不错", [], expect_raise=True)
    check("这周不做那个绿绿的菜", [], expect_raise=True)

    excluded = config.normalize({**base, "excluded_dish_ids": ["mapo_doufu"]})
    cfg, ops, _ = nlu.handle("把麻婆豆腐加回来", excluded, lib)
    ok = ops[0].kind == "include_dish" and cfg["excluded_dish_ids"] == []
    print(f"[{'ok' if ok else 'FAIL'}] '把麻婆豆腐加回来' → {ops[0].label}")
    if not ok:
        fails.append("把麻婆豆腐加回来")

    cfg, ops, _ = nlu.handle("把本周去掉的菜都加回来", excluded, lib)
    ok = ops[0].kind == "include_all" and cfg["excluded_dish_ids"] == []
    print(f"[{'ok' if ok else 'FAIL'}] '把本周去掉的菜都加回来' → {ops[0].label}")
    if not ok:
        fails.append("把本周去掉的菜都加回来")

    print("\n" + ("全部通过 ✅" if not fails else f"失败：{fails} ❌"))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
