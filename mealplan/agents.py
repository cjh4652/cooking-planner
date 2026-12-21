"""六个 agent 模块：每个都是状态机某一格里的一个处理模块，输入输出有明确契约。

注意分工：生成（菜谱/主厨）只管出候选和排菜单；守门的是 checker，评审只负责念红灯。
"""

from __future__ import annotations

import random

from .data import EXPIRY_SOON_DAYS
from .models import Constraints, Member, MenuItem, Plan, Recipe, Stock, Violation
from .shopping import shopping_for_plan

DAYS = 7
SLOTS = ("午", "晚")
DEFAULT_FAVORITES = ("gongbao", "sanbei_ji", "fanqie_chao_dan")


def all_slots() -> list[tuple[int, str]]:
    return [(d, s) for d in range(1, DAYS + 1) for s in SLOTS]


# --------------------------------------------------------------------------- #
class InventoryAgent:
    name = "库存"
    contract = "输入：库存(list[Stock]) → 输出：临期食材清单（先吃）"

    def run(self, stock: list[Stock]) -> dict:
        soon = sorted(
            [s for s in stock if s.days_left <= EXPIRY_SOON_DAYS],
            key=lambda s: s.days_left,
        )
        return {
            "soon": [{"name": s.name, "days_left": s.days_left, "qty": s.qty, "unit": s.unit}
                     for s in soon],
            "soon_names": {s.name for s in soon},
        }


# --------------------------------------------------------------------------- #
class RecipeAgent:
    name = "菜谱"
    contract = "输入：本地菜谱库 + 全家调料 delta → 输出：候选菜谱（参数已按记忆调整）"

    def run(self, lib: list[Recipe], household_delta: dict[str, float]) -> list[Recipe]:
        return [r.apply_seasoning_delta(household_delta) for r in lib]


# --------------------------------------------------------------------------- #
class NutritionSafetyAgent:
    name = "营养·安全"
    contract = "输入：成员档案 → 输出：可执行的硬约束规则表（checker 认的就是这份数据）"

    def run(self, members: list[Member], weekly_budget: float,
            max_minutes: int, banned_tags: tuple[str, ...],
            max_spicy: float = 5.0,
            excluded_dish_ids: tuple[str, ...] = ()) -> dict:
        constraints = Constraints.from_members(
            members, weekly_budget, max_minutes, banned_tags,
            max_spicy=max_spicy, excluded_dish_ids=excluded_dish_ids,
        )
        rules = [
            {"code": "allergen", "rule": "菜单中任何菜的过敏原 ∩ 忌口 = ∅",
             "data": list(constraints.forbidden_allergens)},
            {"code": "budget", "rule": "整周合计 ≤ 预算",
             "data": constraints.weekly_budget},
            {"code": "time", "rule": "单餐用时 ≤ 上限",
             "data": constraints.max_minutes_per_meal},
            {"code": "elder_child", "rule": "命中老人/小孩禁做标签的菜不得入选",
             "data": list(constraints.banned_tags)},
            {"code": "excluded", "rule": "本周明确不做的菜不得入选",
             "data": list(constraints.excluded_dish_ids)},
            {"code": "spicy", "rule": "每道菜的辣度参数 ≤ 辣度上限",
             "data": constraints.max_spicy},
        ]
        return {"constraints": constraints, "rules": rules}


# --------------------------------------------------------------------------- #
class BudgetShoppingAgent:
    name = "预算·采购"
    contract = "输入：菜单 → 输出：采购清单（每行带来源菜）+ 合计"

    def run(self, plan: Plan) -> dict:
        lines = shopping_for_plan(plan)
        return {
            "lines": lines,
            "total": round(sum(l.cost for l in lines), 2),
        }


# --------------------------------------------------------------------------- #
class ChefAgent:
    name = "主厨（编排）"
    contract = "输入：候选 + 约束 + 临期 + 上轮违规 → 输出：菜单(Plan) + 本轮改动说明"

    def arrange(self, candidates: list[Recipe], constraints: Constraints,
                soon_names: set[str], favorites: tuple[str, ...],
                violations: list[Violation], seed: int) -> tuple[Plan, str]:
        rng = random.Random(seed)
        slots = all_slots()

        if not violations:
            # 第一遍：创意优先——临期先吃 + 家人爱吃 + 求变化，只做软的取舍。
            # 硬约束一律交给 checker，编排者不自己当守门人。
            def score(r: Recipe) -> float:
                s = rng.random() * 10.0
                if r.ingredient_names() & soon_names:
                    s += 100.0
                if r.id in favorites:
                    s += 50.0
                return s

            ordered = sorted(candidates, key=score, reverse=True)
            picked = ordered[:len(slots)]
            items = [MenuItem(d, s, r) for (d, s), r in zip(slots, picked)]
            change = "创意排布：临期食材优先 + 家人爱吃 + 求变化（未过硬约束）"
            return Plan(items=items), change

        # 退回重排：把 checker 点出的红灯逐条消掉，并压进预算。
        # 辣度红灯不走「换菜」，走口味适配——把参数压到上限，菜本身保留。
        bad_ids = {v.dish_id for v in violations if v.code != "spicy"}
        safe = [
            r for r in candidates
            if r.id not in bad_ids
            and r.id not in set(constraints.excluded_dish_ids)
            and not (r.allergens() & set(constraints.forbidden_allergens))
            and r.minutes <= constraints.max_minutes_per_meal
            and not (set(r.tags) & set(constraints.banned_tags))
        ]
        if not safe:
            raise RuntimeError("过滤后没有可选菜谱")

        over_budget = any(v.code == "budget" for v in violations)

        def rank(r: Recipe):
            soon = 0 if r.ingredient_names() & soon_names else 1
            fav = 0 if r.id in favorites else 1
            # 超预算时先压成本，再谈临期和爱吃；否则按 临期→爱吃→便宜。
            return (r.cost(), soon, fav) if over_budget else (soon, fav, r.cost())

        if over_budget:
            # 先把临期的排前面，再按价格从低到高；仍超预算就从最贵的开始砍。
            ordered = sorted(
                safe,
                key=lambda r: (0 if r.ingredient_names() & soon_names else 1, r.cost()),
            )

            def projected(seq: list[Recipe]) -> float:
                if len(seq) >= len(slots):
                    return sum(r.cost() for r in seq[:len(slots)])
                return (sum(r.cost() for r in seq)
                        + (len(slots) - len(seq)) * seq[0].cost())

            while ordered and projected(ordered) > constraints.weekly_budget:
                del ordered[max(range(len(ordered)), key=lambda i: ordered[i].cost())]
            if not ordered:
                raise RuntimeError("预算下没有可选菜谱")
            basis = "按 临期→便宜 压成本"
        else:
            ordered = sorted(safe, key=rank)
            basis = "按 临期→爱吃→便宜 重排"

        clamped = sum(1 for r in ordered if r.seasonings.get("spicy", 0) > constraints.max_spicy)
        ordered = [r.apply_spicy_cap(constraints.max_spicy) for r in ordered]
        # 便宜的先上，凑满每一顿；允许重复（可当前一晚剩菜）。
        filled: list[Recipe] = []
        i = 0
        while len(filled) < len(slots):
            filled.append(ordered[i % len(ordered)])
            i += 1
        items = [MenuItem(d, s, r) for (d, s), r in zip(slots, filled)]
        removed = len(bad_ids - {"ALL"})
        change = (f"退回重排：剔除 {removed} 道红灯菜，"
                  f"{basis}，凑满 {len(slots)} 顿")
        if clamped:
            change += f"；{clamped} 道菜按辣度上限降到 ≤{constraints.max_spicy:g}"
        return Plan(items=items), change


# --------------------------------------------------------------------------- #
class ReviewerAgent:
    name = "评审"
    contract = "输入：菜单 + 独立 checker 的违规 → 输出：通过/退回 + 轮次留痕（不自己判定）"

    def run(self, plan: Plan, violations: list[Violation]) -> tuple[str, str]:
        if violations:
            kinds: dict[str, int] = {}
            for v in violations:
                kinds[v.code] = kinds.get(v.code, 0) + 1
            label = {"allergen": "过敏原", "budget": "超预算",
                     "time": "超时", "elder_child": "老人/小孩规则",
                     "excluded": "本周不做", "spicy": "超辣度"}
            summary = "、".join(f"{label.get(k, k)}×{n}" for k, n in kinds.items())
            return "退回", f"checker 报 {len(violations)} 处红灯（{summary}）"
        return "通过", "checker 违反数 = 0"
