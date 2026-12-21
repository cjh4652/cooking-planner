"""唯一的守门人。

它只读【最终菜单】+【同一份约束数据】，不认识任何 agent，也不听它们自述。
「违反数 = 0」这句话之所以能被机器判，就是因为这里是独立的一份实现。
"""

from __future__ import annotations

from .models import Constraints, Plan, Violation


def check(plan: Plan, constraints: Constraints) -> list[Violation]:
    out: list[Violation] = []

    # 1) 过敏原
    for it in plan.items:
        hit = it.recipe.allergens() & set(constraints.forbidden_allergens)
        if hit:
            out.append(Violation(
                "allergen",
                f"{it.recipe.name} 含过敏原 {sorted(hit)}",
                it.recipe.id,
            ))

    # 2) 预算（整周合计）
    total = plan.cost()
    if total > constraints.weekly_budget:
        out.append(Violation(
            "budget",
            f"整周合计 {total:.1f} 元 > 预算 {constraints.weekly_budget:.0f} 元",
            "ALL",
        ))

    # 3) 单餐时长 与 4) 老人/小孩规则
    for it in plan.items:
        r = it.recipe
        if r.minutes > constraints.max_minutes_per_meal:
            out.append(Violation(
                "time",
                f"{r.name} 单餐用时 {r.minutes} 分钟 > 上限 {constraints.max_minutes_per_meal} 分钟",
                r.id,
            ))
        banned = set(r.tags) & set(constraints.banned_tags)
        if banned:
            out.append(Violation(
                "elder_child",
                f"{r.name} 命中老人/小孩规则 {sorted(banned)}",
                r.id,
            ))

    # 5) 本周明确不做的菜
    excluded = set(constraints.excluded_dish_ids)
    if excluded:
        for it in plan.items:
            if it.recipe.id in excluded:
                out.append(Violation(
                    "excluded",
                    f"{it.recipe.name} 本周被明确排除",
                    it.recipe.id,
                ))

    # 6) 辣度上限
    for it in plan.items:
        spicy = float(it.recipe.seasonings.get("spicy", 0.0))
        if spicy > constraints.max_spicy:
            out.append(Violation(
                "spicy",
                f"{it.recipe.name} 辣度 {spicy:g} > 上限 {constraints.max_spicy:g}",
                it.recipe.id,
            ))

    return out
