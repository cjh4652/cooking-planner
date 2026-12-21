"""自然语言调整：一句话 → 结构化约束补丁。

规则版解析，不联网、可复现。命中什么、没听懂什么，都原样交回；
解析器只产出约束，排菜仍然走同一条 FSM，checker 仍然是唯一的守门人。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

from . import config as profile
from .models import Recipe


class ParseError(ValueError):
    """一句话里没有识别出任何可执行调整。"""


@dataclass(frozen=True)
class Op:
    kind: str
    label: str
    member_id: str | None = None
    dish_id: str | None = None
    value: float | int | None = None


ALLERGEN_ALIASES = {
    "花生": "花生",
    "花生米": "花生",
    "甲壳类": "甲壳类",
    "虾": "甲壳类",
    "螃蟹": "甲壳类",
    "海鲜": "甲壳类",
}

DISH_ALIASES = {
    "鱼": "qingzheng_luyu",
    "鲈鱼": "qingzheng_luyu",
    "清蒸鱼": "qingzheng_luyu",
    "豆腐": "mapo_doufu",
    "麻婆": "mapo_doufu",
    "鸡丁": "gongbao",
    "宫保": "gongbao",
    "炒饭": "yangzhou_chaofan",
    "扬州": "yangzhou_chaofan",
    "粥": "xiaomi_nangua_zhou",
    "南瓜粥": "xiaomi_nangua_zhou",
    "三杯": "sanbei_ji",
    "茄子": "yuxiang_qiezi",
    "回锅肉": "huiguorou",
    "炒蛋": "fanqie_chao_dan",
    "鸡蛋羹": "jidan_geng",
    "娃娃菜": "shangtang_wawacai",
    "土豆丝": "qingjiao_tudousi",
    "牛腩": "fanqie_niunan",
    "猪脚": "huasheng_dun_zhujiao",
    "黄瓜": "liangban_huanggua",
}

SPICY_OFF = ("不吃辣", "不能吃辣", "别做辣", "不要辣", "不要放辣", "别放辣",
             "戒辣", "一点辣都不要", "不要辣的")
SPICY_LOW = ("少辣", "微辣", "稍微辣", "一点点辣", "清淡一点", "清淡点")
SPICY_ON = ("可以吃辣", "能吃辣", "恢复正常辣度", "不用忌辣", "辣度恢复", "正常辣度")

DAY_RE = re.compile(r"(?:周|星期)[一二三四五六日天]|今天|明天|后天")
BUDGET_RE = re.compile(
    r"(?:周|每周|一周|这周)?\s*预算\s*"
    r"(?:改成|改到|调到|设为|定在|变成|压到|控制在|是|为|：|:)?\s*"
    r"(?:¥|￥)?\s*(\d+(?:\.\d+)?)\s*元?"
)
BUDGET_RE2 = re.compile(
    r"(?:一周|每周|这周)\s*(?:最多|不超过|只花|花|控制在)?\s*"
    r"(?:¥|￥)?\s*(\d+(?:\.\d+)?)\s*元"
)
TIME_RE = re.compile(
    r"(?:单餐|每餐|每顿|一顿饭|做饭|做菜)\s*(?:时间)?\s*"
    r"(?:最多|不超过|控制在|限制在|改成|改到|压到|是|为)?\s*(\d+)\s*分钟"
)
TIME_RE2 = re.compile(r"(\d+)\s*分钟\s*(?:以内|之内|以下)")


def _clean_token(raw: str) -> str:
    token = raw.strip()
    token = re.sub(r"^(?:把|将|这周|本周|最近|再)", "", token)
    token = re.sub(r"(?:这道菜|这个菜|这一道|了|吧|呀|啊|哈|呢)$", "", token)
    return token.strip(" 　")


def _resolve_dish(token: str, lib: list[Recipe]) -> tuple[Recipe | None, list[str]]:
    token = _clean_token(token)
    if not token:
        return None, []

    exact = [r for r in lib if r.name == token or r.id == token]
    if len(exact) == 1:
        return exact[0], []

    alias = DISH_ALIASES.get(token)
    if alias:
        return next((r for r in lib if r.id == alias), None), []

    contains = [r for r in lib if token in r.name or r.name in token]
    if len(contains) == 1:
        return contains[0], []
    if len(contains) > 1:
        return None, [r.name for r in contains]

    return None, []


def _member_ids_for(cfg: dict, seg: str) -> list[str]:
    everyone = any(w in seg for w in ("全家", "大家", "家里", "所有人", "都"))
    named = [m["id"] for m in cfg["members"] if m["name"] in seg]
    if everyone:
        return [m["id"] for m in cfg["members"]]
    if named:
        return named
    # 没说是谁，就按全家处理——约束取并集，结果一样保守。
    return [m["id"] for m in cfg["members"]]


def _try_reset(seg: str) -> list[Op]:
    if re.search(r"^(?:重置|恢复默认|全部重置|从头来|重新开始)", seg):
        return [Op("reset", "恢复默认家庭档案与本周安排")]
    return []


def _try_budget(seg: str) -> tuple[list[Op], str | None]:
    m = BUDGET_RE.search(seg) or BUDGET_RE2.search(seg)
    if not m:
        return [], None
    value = float(m.group(1))
    if not 20 <= value <= 5000:
        return [], f"「{seg}」（预算需在 20–5000 元之间）"
    return [Op("set_budget", f"周预算 → ¥{value:g}", value=value)], None


def _try_time(seg: str) -> tuple[list[Op], str | None]:
    m = TIME_RE.search(seg) or TIME_RE2.search(seg)
    if not m:
        return [], None
    value = int(m.group(1))
    if not 5 <= value <= 240:
        return [], f"「{seg}」（单餐时长需在 5–240 分钟之间）"
    return [Op("set_max_minutes", f"单餐时长 → ≤{value} 分钟", value=value)], None


def _try_spicy(seg: str) -> list[Op]:
    if any(p in seg for p in SPICY_OFF):
        return [Op("set_max_spicy", "辣度上限 → 0（重排时把超标的菜降到上限，不换菜）", value=0)]
    if any(p in seg for p in SPICY_ON):
        return [Op("set_max_spicy", "辣度上限 → 5（恢复正常辣度）", value=5)]
    if any(p in seg for p in SPICY_LOW):
        return [Op("set_max_spicy", "辣度上限 → 1（只留微辣）", value=1)]
    return []


def _try_allergy(seg: str, cfg: dict) -> tuple[list[Op], str | None]:
    if not re.search(r"过敏|忌口|不能吃", seg):
        return [], None
    allergens = sorted({canon for alias, canon in ALLERGEN_ALIASES.items() if alias in seg})
    if not allergens:
        return [], None
    ids = _member_ids_for(cfg, seg)
    ops = [
        Op("add_allergy", f"{name} + {a}过敏", member_id=mid, value=a)
        for mid in ids
        for name in [next(m["name"] for m in cfg["members"] if m["id"] == mid)]
        for a in allergens
    ]
    return ops, None


def _try_dish(seg: str, lib: list[Recipe]) -> tuple[list[Op], str | None]:
    if re.search(r"(?:都|全部)(?:加回来|放回来|恢复)", seg):
        return [Op("include_all", "本周排除了的菜全部恢复")], None

    m = (re.search(r"(?:把|将)?\s*(.+?)\s*(?:加回来|放回来|加回去)", seg)
         or re.search(r"(?:把|将)?\s*(.+?)\s*(?:恢复上|恢复供应)", seg))
    if m:
        ops, missing = _dish_ops(m.group(1), lib, "include_dish", "恢复")
        if ops:
            return ops, ("没认出：" + "、".join(missing)) if missing else None
        return [], f"「{seg}」（菜谱库里没找到）"

    m = (re.search(r"(?:这周|本周|最近)?\s*(?:别|不要|不想)(?:再)?\s*(?:做|吃|安排|上)?\s*(.+)", seg)
         or re.search(r"(?:把|将)?\s*(.+?)\s*(?:去掉|拿掉|删掉|换掉|撤掉|别做了|不要了)", seg))
    if m:
        ops, missing = _dish_ops(m.group(1), lib, "exclude_dish", "本周不做")
        if ops:
            return ops, ("没认出：" + "、".join(missing)) if missing else None
        return [], f"「{seg}」（菜谱库里没找到）"
    return [], None


def _dish_ops(raw: str, lib: list[Recipe], kind: str, verb: str) -> tuple[list[Op], list[str]]:
    ops: list[Op] = []
    missing: list[str] = []
    for token in re.split(r"[、和及]", raw):
        token = _clean_token(token)
        if not token:
            continue
        dish, candidates = _resolve_dish(token, lib)
        if dish is None:
            missing.append(token + (f"（可能是指 {'/'.join(candidates)}）" if candidates else ""))
            continue
        ops.append(Op(kind, f"{verb} {dish.name}", dish_id=dish.id))
    return ops, missing


def parse(text: str, cfg: dict, lib: list[Recipe]) -> tuple[list[Op], list[str]]:
    """解析一句话；返回（可执行的操作，没听懂的片段）。"""
    ops: list[Op] = []
    unparsed: list[str] = []
    if not isinstance(text, str):
        return [], []

    segments = [s.strip() for s in re.split(r"[，,。；;\n]+", text) if s.strip()]
    for seg in segments:
        if DAY_RE.search(seg) and re.search(r"别|不要|过敏|忌口|辣|预算|分钟", seg):
            unparsed.append(f"「{seg}」（按天调整暂不支持）")
            continue

        got = _try_reset(seg)
        if got:
            ops += got
            continue

        got, bad = _try_budget(seg)
        if got:
            ops += got
            continue
        if bad:
            unparsed.append(bad)
            continue

        got, bad = _try_time(seg)
        if got:
            ops += got
            continue
        if bad:
            unparsed.append(bad)
            continue

        got = _try_spicy(seg)
        if got:
            ops += got
            continue

        got, bad = _try_allergy(seg, cfg)
        if got:
            ops += got
            if bad:
                unparsed.append(bad)
            continue

        got, bad = _try_dish(seg, lib)
        if got:
            ops += got
            if bad:
                unparsed.append(bad)
            continue
        if bad:
            unparsed.append(bad)
            continue

        unparsed.append(f"「{seg}」")

    return ops, unparsed


def apply_ops(cfg: dict, ops: list[Op]) -> dict:
    """把操作写进一份配置副本，最后统一走 config.normalize 校验。"""
    out = copy.deepcopy(cfg)
    for op in ops:
        if op.kind == "reset":
            out = profile.default_config()
        elif op.kind == "set_budget":
            out["weekly_budget"] = op.value
        elif op.kind == "set_max_minutes":
            out["max_minutes"] = op.value
        elif op.kind == "set_max_spicy":
            out["max_spicy"] = op.value
        elif op.kind == "add_allergy":
            for m in out["members"]:
                if m["id"] == op.member_id and op.value not in m["allergies"]:
                    m["allergies"].append(op.value)
        elif op.kind == "exclude_dish":
            if op.dish_id not in out.setdefault("excluded_dish_ids", []):
                out["excluded_dish_ids"].append(op.dish_id)
        elif op.kind == "include_dish":
            out["excluded_dish_ids"] = [
                d for d in out.get("excluded_dish_ids", []) if d != op.dish_id
            ]
        elif op.kind == "include_all":
            out["excluded_dish_ids"] = []
    return profile.normalize(out)


def handle(text: str, cfg: dict, lib: list[Recipe]) -> tuple[dict, list[Op], list[str]]:
    ops, unparsed = parse(text, cfg, lib)
    if not ops:
        raise ParseError(
            "这句话里没有能落成约束的调整。可以说："
            "「预算压到 100」「爷爷对甲壳类过敏」「这周别做麻婆豆腐」「全家不吃辣」。"
        )
    return apply_ops(cfg, ops), ops, unparsed
