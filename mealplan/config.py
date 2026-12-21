"""家庭档案：成员忌口、周预算、单餐时长。

这是演示里唯一允许人改的输入。改完之后仍然走同一条状态机，
约束由 NutritionSafetyAgent 重新产出，checker 只认最终菜单和这份约束。
"""

from __future__ import annotations

import json
import os

from .data import members as default_members, recipes as all_recipes
from .models import Member

KNOWN_ALLERGENS = ("花生", "甲壳类")
KNOWN_TAGS = ("生食",)
ROLES = ("adult", "elder", "child")


class ConfigError(ValueError):
    """配置不合法；server 会把它变成 400。"""


def default_config() -> dict:
    return {
        "members": [
            {
                "id": m.id,
                "name": m.name,
                "role": m.role,
                "allergies": list(m.allergies),
                "dislikes": list(m.dislikes),
            }
            for m in default_members()
        ],
        "weekly_budget": 150.0,
        "max_minutes": 45,
        "banned_tags": ["生食"],
        "max_spicy": 5.0,
        "excluded_dish_ids": [],
    }


def _number(value, name: str, low: float, high: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{name} 必须是数字") from None
    if not low <= n <= high:
        raise ConfigError(f"{name} 需在 {low:g}–{high:g} 之间")
    return n


def normalize(payload: dict) -> dict:
    """校验并补全一份配置，未知字段一律丢弃。"""
    if not isinstance(payload, dict):
        raise ConfigError("配置必须是一个对象")

    raw_members = payload.get("members")
    if not isinstance(raw_members, list) or not raw_members:
        raise ConfigError("至少要有一位家庭成员")

    members: list[dict] = []
    seen: set[str] = set()
    for raw in raw_members:
        if not isinstance(raw, dict):
            raise ConfigError("成员必须是对象")
        mid = str(raw.get("id", "")).strip()
        name = str(raw.get("name", "")).strip()
        role = str(raw.get("role", "adult"))
        if not mid or not name:
            raise ConfigError("成员需要有 id 和名字")
        if mid in seen:
            raise ConfigError(f"成员 id 重复：{mid}")
        if role not in ROLES:
            raise ConfigError(f"未知成员角色：{role}")
        seen.add(mid)

        allergies = raw.get("allergies", [])
        if not isinstance(allergies, list):
            raise ConfigError(f"{name} 的过敏原必须是列表")
        unknown = set(allergies) - set(KNOWN_ALLERGENS)
        if unknown:
            raise ConfigError(f"菜谱库不认识的过敏原：{', '.join(sorted(unknown))}")

        dislikes = raw.get("dislikes", [])
        if not isinstance(dislikes, list):
            raise ConfigError(f"{name} 的忌口必须是列表")

        members.append({
            "id": mid,
            "name": name,
            "role": role,
            "allergies": sorted(set(allergies)),
            "dislikes": [str(x) for x in dislikes],
        })

    banned = payload.get("banned_tags", [])
    if not isinstance(banned, list):
        raise ConfigError("禁做标签必须是列表")
    unknown_tags = set(banned) - set(KNOWN_TAGS)
    if unknown_tags:
        raise ConfigError(f"未知禁做标签：{', '.join(sorted(unknown_tags))}")

    max_spicy = _number(payload.get("max_spicy", 5.0), "辣度上限", 0, 5)

    raw_excluded = payload.get("excluded_dish_ids", [])
    if not isinstance(raw_excluded, list):
        raise ConfigError("本周不做的菜必须是列表")
    known_dishes = {r.id for r in all_recipes()}
    unknown_dishes = set(raw_excluded) - known_dishes
    if unknown_dishes:
        raise ConfigError(f"菜谱库里没有这些菜：{', '.join(sorted(unknown_dishes))}")

    return {
        "members": members,
        "weekly_budget": round(_number(payload.get("weekly_budget"), "周预算", 20, 5000), 2),
        "max_minutes": int(_number(payload.get("max_minutes"), "单餐时长", 5, 240)),
        "banned_tags": sorted(set(banned)),
        "max_spicy": round(max_spicy, 2),
        "excluded_dish_ids": sorted(set(raw_excluded)),
    }


def members(cfg: dict) -> list[Member]:
    return [
        Member(
            m["id"],
            m["name"],
            m["role"],
            allergies=tuple(m.get("allergies", [])),
            dislikes=tuple(m.get("dislikes", [])),
        )
        for m in cfg["members"]
    ]


def load(path: str) -> dict:
    """读配置；文件不存在或坏了就回到默认一家人，不阻塞演示。"""
    if not os.path.exists(path):
        return default_config()
    try:
        with open(path, encoding="utf-8") as f:
            return normalize(json.load(f))
    except (OSError, ValueError, ConfigError):
        return default_config()


def save(path: str, cfg: dict) -> dict:
    cfg = normalize(cfg)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return cfg
