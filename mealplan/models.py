"""数据模型：菜谱/食材/成员/约束/菜单/违规/轮次。

这里是「菜单 → 食材 → 采购 → 反馈」这条链的落点：采购行带 source_dish 边可回溯，
反馈落在「这一顿的这道菜」上并写回成员长期记忆。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace


# --------------------------------------------------------------------------- #
# 食材
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Ingredient:
    name: str
    qty: float
    unit: str
    unit_price: float          # 每 unit 的价格
    allergens: tuple[str, ...] = ()
    category: str = "other"    # meat / veg / staple / seasoning ...
    shelf_days: int = 30       # 买来后能放的天数（库存临期判断用）

    @property
    def cost(self) -> float:
        return round(self.qty * self.unit_price, 2)


# --------------------------------------------------------------------------- #
# 菜谱（参数化）
# --------------------------------------------------------------------------- #
@dataclass
class Recipe:
    id: str
    name: str
    ingredients: list[Ingredient]
    seasonings: dict[str, float]   # salt_g / oil_ml / spicy(0-5)，反馈直接改这些
    minutes: int
    tags: tuple[str, ...] = ()     # 例如 "生食"
    # ---- 展示与"像人一样推荐"需要的字段（都可选，老调用方不用改）-------- #
    category: str = "家常"
    emoji: str = "🍲"
    story: str = ""
    steps: tuple[str, ...] = ()
    serving_base: int = 2          # 这份食材够几人吃
    takeout_price: float = 0.0     # 同分量外卖参考价（元）
    kcal: int = 0                  # 每份热量
    protein_g: float = 0.0         # 每份蛋白质
    difficulty: int = 2            # 1 快手 / 2 家常 / 3 费工夫
    image: str = ""                # web/img 下的文件名；空则用 emoji 卡片
    source: str = "builtin"        # builtin / ai

    def cost(self) -> float:
        return round(sum(i.cost for i in self.ingredients), 2)

    def allergens(self) -> set[str]:
        out: set[str] = set()
        for i in self.ingredients:
            out |= set(i.allergens)
        return out

    def ingredient_names(self) -> set[str]:
        return {i.name for i in self.ingredients}

    def apply_seasoning_delta(self, delta: dict[str, float]) -> "Recipe":
        """把反馈 delta 应用到调料参数上，返回新菜谱（原菜谱不动）。"""
        if not delta:
            return self
        new = dict(self.seasonings)
        for key, d in delta.items():
            if key in new:
                new[key] = round(max(0.0, new[key] + d), 2)
        return replace(self, seasonings=new)

    def apply_spicy_cap(self, cap: float) -> "Recipe":
        """口味适配：把辣度参数压到上限以内，菜本身不换。"""
        spicy = self.seasonings.get("spicy")
        if spicy is None or spicy <= cap:
            return self
        new = dict(self.seasonings)
        new["spicy"] = round(max(0.0, cap), 2)
        return replace(self, seasonings=new)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "minutes": self.minutes,
            "tags": list(self.tags),
            "seasonings": self.seasonings,
            "allergens": sorted(self.allergens()),
            "cost": self.cost(),
            "category": self.category,
            "emoji": self.emoji,
            "story": self.story,
            "steps": list(self.steps),
            "serving_base": self.serving_base,
            "takeout_price": self.takeout_price,
            "kcal": self.kcal,
            "protein_g": self.protein_g,
            "difficulty": self.difficulty,
            "image": self.image,
            "source": self.source,
            "ingredients": [
                {"name": i.name, "qty": i.qty, "unit": i.unit,
                 "cost": i.cost, "allergens": list(i.allergens)}
                for i in self.ingredients
            ],
        }


# --------------------------------------------------------------------------- #
# 人 与 约束
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Member:
    id: str
    name: str
    role: str                                  # adult / elder / child
    allergies: tuple[str, ...] = ()
    dislikes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Constraints:
    forbidden_allergens: tuple[str, ...]
    weekly_budget: float
    max_minutes_per_meal: int
    banned_tags: tuple[str, ...] = ()          # 老人/小孩规则，例如 "生食"
    max_spicy: float = 5.0                     # 辣度上限（0–5）
    excluded_dish_ids: tuple[str, ...] = ()    # 本周明确不做的菜

    @classmethod
    def from_members(cls, members, weekly_budget, max_minutes, banned_tags,
                     max_spicy=5.0, excluded_dish_ids=()):
        allergens: set[str] = set()
        for m in members:
            allergens |= set(m.allergies)
        return cls(
            forbidden_allergens=tuple(sorted(allergens)),
            weekly_budget=weekly_budget,
            max_minutes_per_meal=max_minutes,
            banned_tags=tuple(sorted(banned_tags)),
            max_spicy=float(max_spicy),
            excluded_dish_ids=tuple(sorted(excluded_dish_ids)),
        )

    def to_dict(self) -> dict:
        return {
            "forbidden_allergens": list(self.forbidden_allergens),
            "weekly_budget": self.weekly_budget,
            "max_minutes_per_meal": self.max_minutes_per_meal,
            "banned_tags": list(self.banned_tags),
            "max_spicy": self.max_spicy,
            "excluded_dish_ids": list(self.excluded_dish_ids),
        }

    def fingerprint(self) -> str:
        return hashlib.sha256(
            json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:12]


# --------------------------------------------------------------------------- #
# 库存
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Stock:
    name: str
    qty: float
    unit: str
    days_left: int        # 距离过期还剩几天


# --------------------------------------------------------------------------- #
# 菜单 与 方案
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MenuItem:
    day: int              # 1..7
    slot: str             # 午 / 晚
    recipe: Recipe

    def key(self) -> str:
        return f"d{self.day}-{self.slot}-{self.recipe.id}"


@dataclass
class Plan:
    items: list[MenuItem]
    week: int = 1

    def cost(self) -> float:
        return round(sum(it.recipe.cost() for it in self.items), 2)

    def total_minutes(self) -> int:
        return sum(it.recipe.minutes for it in self.items)

    def dish_ids(self) -> list[str]:
        return [it.recipe.id for it in self.items]

    def fingerprint(self) -> str:
        payload = [
            {"day": it.day, "slot": it.slot, "recipe": it.recipe.id,
             "seasonings": it.recipe.seasonings}
            for it in self.items
        ]
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 违规 / 轮次
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Violation:
    code: str        # allergen / budget / time / elder_child
    detail: str
    dish_id: str

    def to_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "dish_id": self.dish_id}


@dataclass
class Round:
    n: int
    actor: str
    decision: str                 # "退回" / "通过"
    violations: list[Violation]
    change: str                   # 这一轮做了什么改动
    plan_fingerprint: str

    def to_dict(self) -> dict:
        return {
            "n": self.n,
            "actor": self.actor,
            "decision": self.decision,
            "violations": [v.to_dict() for v in self.violations],
            "change": self.change,
            "plan_fingerprint": self.plan_fingerprint,
        }


# --------------------------------------------------------------------------- #
# 采购 与 反馈
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ShoppingLine:
    name: str
    qty: float
    unit: str
    cost: float
    source_dishes: tuple[str, ...]     # 来源菜 id，勾掉一道菜就是删边

    def to_dict(self) -> dict:
        return {
            "name": self.name, "qty": self.qty, "unit": self.unit,
            "cost": self.cost, "source_dishes": list(self.source_dishes),
        }


@dataclass(frozen=True)
class Feedback:
    member_id: str
    dish_id: str
    kind: str            # 太咸 / 太油 / 太辣 / 太淡


SEASONING_FEEDBACK: dict[str, dict[str, float]] = {
    "太咸": {"salt_g": -1.5},
    "太淡": {"salt_g": +1.5},
    "太油": {"oil_ml": -5.0},
    "太辣": {"spicy": -1.0},
}
