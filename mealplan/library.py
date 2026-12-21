"""菜谱发现层：搜索、详情、份量换算、外卖对比、随机抽菜。

内置菜谱来自 data.py；AI 现场研究出来的新菜落到 outputs/custom_recipes.json，
重启后还在。搜索只读本地库，不依赖网络。

份量分三档：standard / large / hearty。老大明确要「菜量一定要大」，
所以页面默认用 large（1.35 倍），需要时还能选管饱（1.7 倍）。
"""

from __future__ import annotations

import json
import os
import random
import re
from dataclasses import replace

from . import data
from .models import Ingredient, Recipe

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "outputs")
CUSTOM_PATH = os.path.join(OUT_DIR, "custom_recipes.json")
IMG_DIR = os.path.join(HERE, "web", "img")

PORTIONS = (
    {"key": "standard", "label": "标准", "factor": 1.0, "note": "一人一份"},
    {"key": "large", "label": "大份", "factor": 1.35, "note": "多三成，管够"},
    {"key": "hearty", "label": "管饱", "factor": 1.7, "note": "放开吃，剩了打包"},
)
_PORTION_BY_KEY = {p["key"]: p for p in PORTIONS}


def portion_info(key: str = "large") -> dict:
    """非法值回落到大份，页面不用为拼错参数报错。"""
    return _PORTION_BY_KEY.get(str(key or "").strip().lower(), _PORTION_BY_KEY["large"])


def portion_options() -> list[dict]:
    return [dict(p) for p in PORTIONS]


# --------------------------------------------------------------------------- #
# 读库
# --------------------------------------------------------------------------- #
def load_custom(path: str = CUSTOM_PATH) -> list[Recipe]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        return []
    out: list[Recipe] = []
    for row in rows if isinstance(rows, list) else []:
        try:
            out.append(recipe_from_dict(row))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def all_recipes(custom_path: str = CUSTOM_PATH) -> list[Recipe]:
    builtin = data.recipes()
    custom = load_custom(custom_path)
    seen = {r.id for r in builtin}
    rows = builtin + [r for r in custom if r.id not in seen]
    # 图片按 id 命名；抓图脚本补上后不用改菜谱数据，重启即生效。
    out = []
    for r in rows:
        if not r.image and os.path.exists(os.path.join(IMG_DIR, r.id + ".jpg")):
            r = replace(r, image=r.id + ".jpg")
        out.append(r)
    return out


def save_custom(recipes: list[Recipe], path: str = CUSTOM_PATH) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    rows = [recipe_to_dict(r) for r in recipes]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def add_custom(recipe: Recipe, path: str = CUSTOM_PATH) -> None:
    rows = {r.id: r for r in load_custom(path)}
    rows[recipe.id] = recipe
    save_custom(list(rows.values()), path)


def get(recipe_id: str, custom_path: str = CUSTOM_PATH) -> Recipe | None:
    for r in all_recipes(custom_path):
        if r.id == recipe_id:
            return r
    return None


# --------------------------------------------------------------------------- #
# 搜索
# --------------------------------------------------------------------------- #
def _haystack(r: Recipe) -> str:
    bits = [r.name, r.category, r.story, *r.tags,
            *(i.name for i in r.ingredients)]
    return " ".join(bits).lower()


def search(query: str = "", category: str = "", max_minutes: int | None = None,
           max_cost: float | None = None, people: int = 4, portion: str = "large",
           custom_path: str = CUSTOM_PATH) -> list[Recipe]:
    q = (query or "").strip().lower()
    terms = [t for t in re.split(r"[\s,，、]+", q) if t]
    out = []
    for r in all_recipes(custom_path):
        if category and category not in ("全部", "所有") and r.category != category:
            continue
        if max_minutes is not None and r.minutes > max_minutes:
            continue
        cost = cost_for(r, people, portion)
        if max_cost is not None and cost > max_cost:
            continue
        hay = _haystack(r)
        if terms and not all(t in hay for t in terms):
            # 几个口语词按属性理解，别要求菜名里真的写「下饭」
            ok = True
            for t in terms:
                if t in hay:
                    continue
                if t == "下饭" and r.seasonings.get("spicy", 0) >= 1 and r.minutes <= 40:
                    continue
                if t == "清淡" and r.seasonings.get("spicy", 0) == 0 and r.seasonings.get("oil_ml", 0) <= 14:
                    continue
                if t in ("高蛋白", "减脂") and r.protein_g >= 25:
                    continue
                if t == "快手" and r.minutes <= 20:
                    continue
                if t == "硬菜" and r.serving_base >= 3 and r.takeout_price >= 40:
                    continue
                if t == "汤" and r.category == "汤羹":
                    continue
                ok = False
                break
            if not ok:
                continue
        out.append(r)
    return out


def categories(custom_path: str = CUSTOM_PATH) -> list[str]:
    seen: list[str] = []
    for r in all_recipes(custom_path):
        if r.category not in seen:
            seen.append(r.category)
    return seen


# --------------------------------------------------------------------------- #
# 份量与外卖对比
# --------------------------------------------------------------------------- #
def portion_multiplier(recipe: Recipe, people: int, portion: str = "large") -> float:
    base = max(1, int(recipe.serving_base or 2))
    people = max(1, min(12, int(people or base)))
    return round(people / base * portion_info(portion)["factor"], 2)


def cost_for(recipe: Recipe, people: int = 4, portion: str = "large") -> float:
    return round(recipe.cost() * portion_multiplier(recipe, people, portion), 2)


def takeout_for(recipe: Recipe, people: int = 4, portion: str = "large") -> float:
    base_takeout = recipe.takeout_price or round(recipe.cost() * 2.6, 1)
    return round(base_takeout * portion_multiplier(recipe, people, portion), 1)


def scaled_ingredients(recipe: Recipe, people: int = 4,
                       portion: str = "large") -> list[dict]:
    mult = portion_multiplier(recipe, people, portion)
    rows = []
    for i in recipe.ingredients:
        qty = i.qty * mult
        if qty >= 10:
            qty = round(qty)
        else:
            qty = round(qty, 1)
        rows.append({
            "name": i.name,
            "qty": qty,
            "unit": i.unit,
            "cost": round(i.cost * mult, 2),
            "allergens": list(i.allergens),
            "category": i.category,
        })
    return rows


def compare(recipe: Recipe, people: int = 4, portion: str = "large") -> dict:
    info = portion_info(portion)
    homemade = cost_for(recipe, people, portion)
    takeout = takeout_for(recipe, people, portion)
    saved = round(takeout - homemade, 1)
    return {
        "people": people,
        "portion": info["key"],
        "portion_label": info["label"],
        "portion_factor": info["factor"],
        "multiplier": portion_multiplier(recipe, people, portion),
        "homemade": homemade,
        "takeout": takeout,
        "saved": saved,
        "saved_pct": round(saved / takeout * 100, 1) if takeout > 0 else 0,
        "verdict": "自己做更划算" if saved > 0 else "这顿点外卖更省事",
    }


# --------------------------------------------------------------------------- #
# 输出给页面
# --------------------------------------------------------------------------- #
def summary(r: Recipe, people: int = 4, portion: str = "large") -> dict:
    cmp = compare(r, people, portion)
    info = portion_info(portion)
    return {
        "id": r.id,
        "name": r.name,
        "category": r.category,
        "emoji": r.emoji,
        "image": r.image,
        "story": r.story,
        "minutes": r.minutes,
        "difficulty": r.difficulty,
        "tags": list(r.tags),
        "allergens": sorted(r.allergens()),
        "kcal": round((r.kcal or 0) * cmp["multiplier"]),
        "protein_g": round((r.protein_g or 0) * cmp["multiplier"], 1),
        "serving_base": r.serving_base,
        "serving_people": people,
        "portion": info["key"],
        "portion_label": info["label"],
        "portion_factor": info["factor"],
        "spicy": r.seasonings.get("spicy", 0),
        "cost": cmp["homemade"],
        "takeout": cmp["takeout"],
        "saved": cmp["saved"],
        "saved_pct": cmp["saved_pct"],
        "source": r.source,
    }


def detail(r: Recipe, people: int = 4, expert: dict | None = None,
           portion: str = "large") -> dict:
    out = summary(r, people, portion)
    out.update({
        "ingredients": scaled_ingredients(r, people, portion),
        "steps": list(r.steps),
        "seasonings": r.seasonings,
        "compare": compare(r, people, portion),
        "portion_options": portion_options(),
        "expert": expert or {},
    })
    return out


def pick(query: str = "", category: str = "", max_minutes: int | None = None,
         max_cost: float | None = None, people: int = 4, seed: int | None = None,
         portion: str = "large",
         custom_path: str = CUSTOM_PATH) -> Recipe | None:
    pool = search(query, category, max_minutes, max_cost, people, portion, custom_path)
    if not pool:
        return None
    return random.Random(seed).choice(pool)


# --------------------------------------------------------------------------- #
# 序列化（AI 新菜落盘）
# --------------------------------------------------------------------------- #
def recipe_to_dict(r: Recipe) -> dict:
    return {
        "id": r.id, "name": r.name, "category": r.category, "emoji": r.emoji,
        "story": r.story, "steps": list(r.steps), "minutes": r.minutes,
        "seasonings": r.seasonings, "tags": list(r.tags),
        "serving_base": r.serving_base, "takeout_price": r.takeout_price,
        "kcal": r.kcal, "protein_g": r.protein_g, "difficulty": r.difficulty,
        "image": r.image, "source": r.source,
        "ingredients": [
            {"name": i.name, "qty": i.qty, "unit": i.unit,
             "unit_price": i.unit_price, "allergens": list(i.allergens),
             "category": i.category, "shelf_days": i.shelf_days}
            for i in r.ingredients
        ],
    }


def recipe_from_dict(row: dict) -> Recipe:
    return Recipe(
        id=str(row["id"]),
        name=str(row["name"]),
        ingredients=[
            Ingredient(
                name=str(i["name"]),
                qty=float(i["qty"]),
                unit=str(i.get("unit", "g")),
                unit_price=float(i.get("unit_price", 0.01)),
                allergens=tuple(i.get("allergens", [])),
                category=str(i.get("category", "other")),
                shelf_days=int(i.get("shelf_days", 30)),
            )
            for i in row.get("ingredients", [])
        ],
        seasonings={k: float(v) for k, v in (row.get("seasonings") or {}).items()},
        minutes=int(row.get("minutes", 30)),
        tags=tuple(row.get("tags", [])),
        category=str(row.get("category", "家常")),
        emoji=str(row.get("emoji", "🍲")),
        story=str(row.get("story", "")),
        steps=tuple(row.get("steps", [])),
        serving_base=int(row.get("serving_base", 2)),
        takeout_price=float(row.get("takeout_price", 0)),
        kcal=int(row.get("kcal", 0)),
        protein_g=float(row.get("protein_g", 0)),
        difficulty=int(row.get("difficulty", 2)),
        image=str(row.get("image", "")),
        source=str(row.get("source", "ai")),
    )
