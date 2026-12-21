"""显式状态机：收集约束 → 生成候选 → 排菜单 → 评审 →（过 → 出清单）/（退 → 回排菜单）。

自由对话式编排给不了「可复现、可验收」，所以这里每一轮都是一个显式状态。
"""

from __future__ import annotations

from .adapters import ModelUnavailable, RuleAdapter
from .agents import (
    DEFAULT_FAVORITES,
    BudgetShoppingAgent,
    ChefAgent,
    InventoryAgent,
    NutritionSafetyAgent,
    RecipeAgent,
    ReviewerAgent,
)
from .checker import check
from .models import Member, Plan, Recipe, Round, Stock, Violation

MAX_ROUNDS = 3


def plan_week(members: list[Member], lib: list[Recipe], stock: list[Stock], memory,
              seed: int = 42, weekly_budget: float = 150.0,
              max_minutes: int = 45, banned_tags: tuple[str, ...] = ("生食",),
              max_spicy: float = 5.0,
              excluded_dish_ids: tuple[str, ...] = (),
              favorites: tuple[str, ...] = DEFAULT_FAVORITES,
              adapter=None) -> dict:
    """跑完整条 FSM，返回方案 + 每一轮的留痕。"""
    adapter = adapter or RuleAdapter()
    inv, rec, nut = InventoryAgent(), RecipeAgent(), NutritionSafetyAgent()
    chef, rev, shopper = ChefAgent(), ReviewerAgent(), BudgetShoppingAgent()

    # ① 收集约束 -------------------------------------------------------------- #
    stock_out = inv.run(stock)
    household_delta = memory.household_delta([m.id for m in members])
    nut_out = nut.run(members, weekly_budget, max_minutes, banned_tags,
                      max_spicy=max_spicy, excluded_dish_ids=excluded_dish_ids)
    constraints = nut_out["constraints"]

    # ② 生成候选 -------------------------------------------------------------- #
    adapter_note = adapter.label
    adapter_used = adapter.kind
    try:
        candidates = adapter.generate(lib, household_delta, seed, constraints)
        if hasattr(adapter, "describe"):
            adapter_note = adapter.describe()
    except (ModelUnavailable, NotImplementedError) as exc:
        adapter_note = f"{adapter.label} 不可用 → 回落规则版（{exc}）"
        adapter_used = "rule"
        candidates = rec.run(lib, household_delta)

    # ③④ 排菜单 ↔ 评审（退回重排，最多 MAX_ROUNDS 轮）------------------------- #
    rounds: list[Round] = []
    violations: list[Violation] = []
    plan: Plan | None = None
    for n in range(1, MAX_ROUNDS + 1):
        plan, change = chef.arrange(
            candidates, constraints, stock_out["soon_names"], favorites, violations, seed
        )
        violations = check(plan, constraints)          # ← 独立 checker，唯一的守门人
        decision, reason = rev.run(plan, violations)
        rounds.append(Round(n, rev.name, decision, violations,
                            f"{change}；{reason}", plan.fingerprint()))
        if decision == "通过":
            break

    # ⑤ 出采购清单 ------------------------------------------------------------ #
    shopping = shopper.run(plan)

    return {
        "constraints": constraints,
        "rules": nut_out["rules"],
        "adapter": adapter_note,
        "adapter_kind": adapter_used,
        "model_meta": getattr(adapter, "last_call", None),
        "inventory_soon": stock_out["soon"],
        "household_delta": household_delta,
        "candidates": [r.id for r in candidates],
        "plan": plan,
        "rounds": rounds,
        "violations": violations,       # 终稿的（应为 0）
        "shopping": shopping,
        "passed": len(violations) == 0,
    }
