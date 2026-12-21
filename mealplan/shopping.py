"""菜单 → 食材 → 采购清单：每一行带 source_dishes 边。

勾掉一道菜不是删行，是删边——所以「勾掉一道菜，采购清单自动少一行」是同一套结构长出来的。
"""

from __future__ import annotations

from collections import defaultdict

from .models import MenuItem, Plan, ShoppingLine


def shopping_list(items: list[MenuItem]) -> list[ShoppingLine]:
    agg: dict[tuple[str, str], dict] = {}
    for it in items:
        for ingr in it.recipe.ingredients:
            key = (ingr.name, ingr.unit)
            row = agg.setdefault(key, {"qty": 0.0, "cost": 0.0, "dishes": []})
            row["qty"] += ingr.qty
            row["cost"] += ingr.cost
            row["dishes"].append(it.recipe.id)

    lines: list[ShoppingLine] = []
    for (name, unit), row in sorted(agg.items(), key=lambda kv: (-kv[1]["cost"], kv[0])):
        lines.append(ShoppingLine(
            name=name,
            qty=round(row["qty"], 1),
            unit=unit,
            cost=round(row["cost"], 2),
            source_dishes=tuple(sorted(set(row["dishes"]))),
        ))
    return lines


def shopping_for_plan(plan: Plan) -> list[ShoppingLine]:
    return shopping_list(plan.items)


def remove_dish(plan: Plan, recipe_id_one: str) -> Plan:
    """把某道菜从菜单里勾掉（第一处出现），返回新菜单。"""
    removed = False
    keep = []
    for it in plan.items:
        if not removed and it.recipe.id == recipe_id_one:
            removed = True
            continue
        keep.append(it)
    return Plan(items=keep, week=plan.week)
