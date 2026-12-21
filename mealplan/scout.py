"""AI 菜谱研究员：真模型去找菜、补新菜、做专家分析。

和口味适配那条区别：这里模型不再是「给已有菜调盐」，而是真的读需求、
读现有菜谱，必要时写出一道新菜的完整配方；写出来的菜仍要过本地校验，
过敏原、时间、成本、步骤完整性不合格就不入库。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

from . import library, websearch
from .adapters import ModelAdapter, ModelUnavailable, RuleAdapter
from .models import Ingredient, Recipe

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "outputs")
EXPERT_CACHE = os.path.join(OUT_DIR, "expert_cache.json")

ALLERGEN_HINTS = {
    "花生": ("花生", "花生米", "花生酱"),
    "甲壳类": ("虾", "蟹", "龙虾", "小龙虾", "虾仁", "虾皮", "蟹棒"),
}


def _load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _slug(name: str) -> str:
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return "ai_" + digest


def _clean_allergens(names: list[str], given: list[str]) -> list[str]:
    out = set(given or [])
    for name in names:
        for allergen, hints in ALLERGEN_HINTS.items():
            if any(h in name for h in hints):
                out.add(allergen)
    return sorted(out)


def _clamp(value, low: float, high: float, default: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n:
        return default
    return round(max(low, min(high, n)), 2)


class Scout:
    """模型版研究员；模型不可用时仍有本地搜索与本地专家意见。"""

    def __init__(self, adapter=None, custom_path: str = library.CUSTOM_PATH,
                 expert_cache: str = EXPERT_CACHE):
        self.adapter = adapter
        self.custom_path = custom_path
        self.expert_cache = expert_cache

    @property
    def model_ready(self) -> bool:
        return isinstance(self.adapter, ModelAdapter) and bool(self.adapter.api_key)

    # ------------------------------------------------------------------ #
    # 研究：搜索 + 必要时写新菜
    # ------------------------------------------------------------------ #
    def research(self, request: str, people: int = 4,
                 avoid_allergens: list[str] | None = None,
                 seed: int = 0, portion: str = "large",
                 fresh: bool = False) -> dict:
        avoid = sorted(set(avoid_allergens or []))
        pinfo = library.portion_info(portion)
        portion = pinfo["key"]
        local = library.search(request, people=people, portion=portion,
                               custom_path=self.custom_path)
        if not local:
            # 用户说的是整句话（「想吃酸辣、半小时内、三个人」），
            # 整句当一个关键词去搜必然搜不到。拆成短词再找一轮。
            seen: set[str] = set()
            for term in self._loose_terms(request):
                for r in library.search(term, people=people, portion=portion,
                                        custom_path=self.custom_path):
                    if r.id not in seen:
                        seen.add(r.id)
                        local.append(r)
        if not self.model_ready:
            return {
                "mode": "local",
                "reply": "模型没接上，先从现有菜谱里搜到这些。",
                "filters": {"query": request},
                "matches": [library.summary(r, people, portion) for r in local[:12]],
                "new_dishes": [],
                "notice": "未配置模型 key，本次没有生成新菜。",
                "portion": pinfo,
                "trace": self._local_trace(request, local, people, portion, avoid),
                "rejected": [],
            }

        # 库只会越用越大，不能把整库连食材一起塞进提示词：
        # 那会让请求越来越慢，输出也更容易被截断。只给模型「可能相关的候选」，
        # 另附一份轻量菜名清单用来去重。
        existing = [
            {"id": r.id, "name": r.name, "category": r.category,
             "minutes": r.minutes, "ingredients": [i.name for i in r.ingredients],
             "tags": list(r.tags)}
            for r in local[:40]
        ]
        known_names = sorted({r.name for r in library.all_recipes(self.custom_path)})
        web_queries = self._search_plan(request, people, avoid) or \
            self._web_queries(request, local)
        web_rows = websearch.search_many(web_queries, per=3, total=6)
        payload = {
            "task": (
                "用户点了「再写一批」：不要只推荐库里已有的，必须新写 3-5 道真正可做、"
                "不重名的菜，让库这次真的变大。"
                if fresh else
                "读懂用户想吃什么，从现有菜谱中挑出最合适的；如果现有菜单覆盖不了，"
                "就新写 3-5 道真正可做的菜，让这次研究真正把库扩大。"
            ),
            "request": request,
            "people": int(people),
            "portion": {"label": pinfo["label"], "factor": pinfo["factor"]},
            "avoid_allergens": avoid,
            "existing_dishes": existing,
            "known_dish_names": known_names,
            "web_results": web_rows,
            "rules": [
                "只输出 JSON，不要 markdown。",
                "新菜必须是中式家常菜，食材在中国菜场/超市买得到，步骤具体到火候和时间。",
                "不要使用 avoid_allergens 中的过敏原；花生、虾蟹要特别检查。",
                "每道新菜 4-7 个步骤，每步一句，能照着做。",
                "ingredients 的 qty 是 serving_base 人份的量；unit_price 是每 g/ml/个 的人民币价格，别离谱。",
                "takeout_price 是同分量外卖参考价；kcal / protein_g 是每份估算。",
                "id 用英文小写加下划线；只新增不重复 known_dish_names 的名字。",
                "trace 里的内容必须是真的判断过程：先写你怎么理解需求，再写你实际用的搜索词，"
                "然后写你淘汰了哪些菜以及具体原因，最后写对入选菜的一句专家建议。不要写套话。",
                "web_results 是刚刚从公开网页抓到的标题和摘要，用来核对做法和食材；"
                "不足时按你自己的中餐知识补，不要编造来源或链接。",
            ],
            "output_schema": {
                "reply": "一句对用户说的话，20-50字",
                "understanding": "用一句话复述你理解到的关键约束（口味/时间/人数/忌口/份量）",
                "search_queries": ["你实际会用来找菜的 2-4 个关键词或短句"],
                "selected": ["最终推荐的菜名，按优先级排序；只能从 existing_dishes 或 new_dishes 里选"],
                "rejected": [{"dish": "被淘汰的菜名", "reason": "具体原因，20字内"}],
                "expert_notes": [{"dish": "入选菜名", "note": "一句可执行的主厨或营养建议"}],
                "filters": {"query": "核心关键词", "category": "川湘/家常/粤式/快手/汤羹/轻食/主食/全部",
                            "max_minutes": "数字或null", "max_cost": "数字或null"},
                "new_dishes": [{
                    "id": "new_dish_id", "name": "菜名", "category": "家常",
                    "emoji": "🍲", "story": "一句话卖点", "minutes": 30,
                    "serving_base": 3, "takeout_price": 38, "kcal": 420,
                    "protein_g": 26, "difficulty": 2, "tags": [],
                    "seasonings": {"salt_g": 4, "oil_ml": 15, "spicy": 1},
                    "ingredients": [{"name": "食材", "qty": 300, "unit": "g",
                                     "unit_price": 0.03, "allergens": [], "category": "meat"}],
                    "steps": ["步骤1", "步骤2", "步骤3", "步骤4"],
                }],
            },
            "seed": int(seed),
        }
        try:
            data = self.adapter.chat_json(
                "你是家庭厨房的研究员兼菜谱作者，懂中餐、营养、采购和成本。只输出 JSON。",
                json.dumps(payload, ensure_ascii=False),
                seed=seed, max_tokens=8192, temperature=0.5, timeout=150,
            )
        except ModelUnavailable as exc:
            return {
                "mode": "local",
                "reply": "模型这次没答上来，先把本地搜到的给你。",
                "filters": {"query": request},
                "matches": [library.summary(r, people, portion) for r in local[:12]],
                "new_dishes": [],
                "notice": f"模型不可用：{exc}",
                "portion": pinfo,
                "trace": self._local_trace(request, local, people, portion, avoid),
                "rejected": [],
            }

        created: list[Recipe] = []
        rejected: list[str] = []
        existing_names = {r.name.strip() for r in library.all_recipes(self.custom_path)}
        for row in (data.get("new_dishes") or [])[:5]:
            try:
                recipe = self._recipe_from_model(row, avoid)
                if recipe.name in existing_names:
                    raise ValueError("已有同名菜，改成新做法或换一道")
                library.add_custom(recipe, self.custom_path)
                created.append(recipe)
                existing_names.add(recipe.name)
            except (KeyError, TypeError, ValueError) as exc:
                rejected.append(f"{row.get('name', '?')}：{exc}")

        filters = data.get("filters") or {}
        q = str(filters.get("query") or request)
        cat = str(filters.get("category") or "")
        if cat in ("全部", "所有", "any"):
            cat = ""
        max_minutes = filters.get("max_minutes")
        max_cost = filters.get("max_cost")
        try:
            max_minutes = int(max_minutes) if max_minutes not in (None, "", "null") else None
        except (TypeError, ValueError):
            max_minutes = None
        try:
            max_cost = float(max_cost) if max_cost not in (None, "", "null") else None
        except (TypeError, ValueError):
            max_cost = None

        # 用户明确写了几分钟/多少预算，就以用户原话为准再收一道口子；
        # 模型偶尔会在文案里把 35 分钟的菜说成 30 分钟，不能让它带过去。
        time_hit = re.search(r"(\d{1,3})\s*(?:分钟|分)", request)
        if time_hit:
            asked = int(time_hit.group(1))
            max_minutes = asked if max_minutes is None else min(int(max_minutes), asked)
        budget_hit = re.search(r"(?:预算|不超过|以内)\s*(\d{1,4})\s*元", request)
        if budget_hit:
            asked = float(budget_hit.group(1))
            max_cost = asked if max_cost is None else min(float(max_cost), asked)

        avoid_set = set(avoid)

        def fits(recipe: Recipe) -> bool:
            if set(recipe.allergens()) & avoid_set:
                return False
            if max_minutes is not None and recipe.minutes > max_minutes:
                return False
            if max_cost is not None and library.cost_for(recipe, people, portion) > max_cost:
                return False
            return True

        # 硬过滤：不管模型怎么说，含家庭成员过敏原、超时、超预算的菜不能进推荐。
        matches = [r for r in library.search(q, cat, max_minutes, max_cost, people,
                                             portion, self.custom_path) if fits(r)]
        if not matches:
            matches = [r for r in (local or library.all_recipes(self.custom_path)) if fits(r)]

        selected = [str(n).strip() for n in (data.get("selected") or []) if str(n).strip()]
        by_name = {r.name: r for r in matches}
        by_name.update({r.name: r for r in created})
        ordered: list[Recipe] = []
        for name in selected:
            recipe = by_name.get(name)
            if recipe and recipe not in ordered:
                ordered.append(recipe)
        for recipe in matches:
            if recipe not in ordered:
                ordered.append(recipe)
        matches = ordered
        notices: list[str] = []
        if created:
            notices.append("新写了 " + "、".join(r.name for r in created) + "。")
        if time_hit:
            notices.append(f"按你说的 {asked} 分钟硬筛，超时的菜已剔除。")
        if budget_hit:
            notices.append(f"按 {asked:.0f} 元预算硬筛。")
        if not matches:
            notices.append("这个条件下本地库没有合规的菜，放宽时间或预算再试。")
        return {
            "mode": "model",
            "reply": str(data.get("reply") or "按你说的找了几道。"),
            "filters": {"query": q, "category": cat,
                        "max_minutes": max_minutes, "max_cost": max_cost},
            "matches": [library.summary(r, people, portion) for r in matches[:60]],
            "new_dishes": [library.summary(r, people, portion) for r in created],
            "notice": "".join(notices),
            "rejected_drafts": rejected,
            "rejected": self._clean_rejected(data.get("rejected")),
            "trace": self._model_trace(data, request, matches, created, people,
                                       portion, avoid, web_rows, web_queries),
            "expert_notes": [
                {"dish": str(n.get("dish") or "")[:20],
                 "note": str(n.get("note") or "")[:100]}
                for n in (data.get("expert_notes") or [])
                if isinstance(n, dict) and n.get("note")
            ][:6],
            "portion": pinfo,
            "web_queries": web_queries,
            "sources": [{"title": r["title"], "url": r["url"]} for r in web_rows],
            "model": getattr(self.adapter, "model", ""),
        }

    @staticmethod
    def _loose_terms(text: str) -> list[str]:
        """把一句口语需求拆成可搜索的短词，丢掉虚词和数量词。"""
        stop = (
            "想吃", "想吃点", "想", "要", "来点", "来一道", "做", "不要",
            "不吃", "别放", "三个人", "两个人", "四个人", "一个人", "人份",
            "晚饭", "午饭", "早饭", "晚餐", "午餐", "早餐", "以内", "分钟",
            "半小时", "小时", "左右", "一下", "的", "和", "跟", "点",
        )
        cleaned = str(text or "")
        for word in stop:
            cleaned = cleaned.replace(word, " ")
        terms = [t for t in re.split(r"[\s,，、。！？!?；;]+", cleaned) if len(t) >= 2]
        return terms[:6]

    # ------------------------------------------------------------------ #
    # 让"怎么想的"可见
    # ------------------------------------------------------------------ #
    @staticmethod
    def _clean_rejected(rows) -> list[dict]:
        out: list[dict] = []
        for row in rows or []:
            if isinstance(row, dict):
                dish = str(row.get("dish") or row.get("name") or "").strip()[:20]
                reason = str(row.get("reason") or "").strip()[:100]
            else:
                dish, reason = "", str(row).strip()[:100]
            if dish and reason:
                out.append({"dish": dish, "reason": reason})
        return out[:8]

    def _local_trace(self, request: str, pool: list[Recipe], people: int,
                     portion: str, avoid: list[str]) -> list[dict]:
        info = library.portion_info(portion)
        terms = [t for t in re.split(r"[\s,，、]+", request.strip()) if t]
        total = len(library.all_recipes(self.custom_path))
        trace = [
            {"step": "理解", "title": "先拆需求",
             "detail": f"{people} 人 · {info['label']}（食材 ×{info['factor']:g}）"
                       + (f" · 关键词 {' / '.join(terms[:6])}" if terms else "")
                       + (f" · 避开 {'、'.join(avoid)}" if avoid else "")},
            {"step": "搜索", "title": "在本地菜谱库找",
             "detail": f"本地共 {total} 道，按关键词和口味筛出 {len(pool)} 道。"},
        ]
        if pool:
            names = "、".join(r.name for r in pool[:5])
            trace.append({"step": "筛选", "title": "按硬条件过一遍",
                          "detail": f"候选：{names}；过敏原、时间、预算不满足的不进来。"})
            trace.append({"step": "推荐", "title": "给出可做的",
                          "detail": f"先看 {pool[0].name}：{pool[0].minutes} 分钟，"
                                    f"{people} 人{info['label']}约 "
                                    f"¥{library.cost_for(pool[0], people, portion):.0f}。"})
        else:
            trace.append({"step": "兜底", "title": "本地库没命中",
                          "detail": "可以让我现场研究一道新菜，写进本机菜谱库。"})
        return trace

    @staticmethod
    def _web_queries(request: str, local: list[Recipe] | None = None) -> list[str]:
        """只拿菜名/口味/食材去搜，不把人数、预算、过敏这些私人条件发给搜索引擎。"""
        names = [r.name for r in (local or [])][:2]
        if names:
            return [f"{name} 做法" for name in names]
        cleaned = re.sub(
            r"(不要|别放|不吃|过敏|花生|甲壳类|四个人|四人|两人|个人|人吃|预算|"
            r"不超过|以内|菜量要大|想吃|多一点|少一点|的|了)",
            " ", request or "")
        cleaned = re.sub(r"\d+\s*(?:元|分钟|分)", " ", cleaned)
        words = [w for w in re.split(r"[\s,，、。！？!?]+", cleaned)
                 if 0 < len(w) <= 10 and w not in {"想", "吃", "内", "多", "少", "点",
                                                   "人", "菜", "大", "要", "刺", "做"}]
        core = " ".join(words[:6]).strip() or (request or "")[:20]
        return [f"{core} 做法", f"{core} 菜谱 食材"]

    def _search_plan(self, request: str, people: int, avoid: list[str]) -> list[str]:
        """先让模型把口语需求折成具体菜名/搜索词，再去搜。

        这一步只花几百 token，却能把「想吃鱼、刺少」变成「清蒸鲈鱼 做法」
        这种能搜到东西的词。失败就回落到规则拆词。
        """
        payload = {
            "task": "把用户想吃的转成 2-3 个具体的中文菜名或菜谱搜索词。",
            "request": request,
            "people": int(people),
            "avoid_allergens": avoid,
            "rules": [
                "只输出 JSON。",
                "搜索词要具体到菜名或食材，不要写人数、预算、过敏。",
                "不要输出解释。",
            ],
            "output_schema": {"queries": ["清蒸鲈鱼 做法", "龙利鱼 家常菜谱"]},
        }
        try:
            data = self.adapter.chat_json(
                "你是中餐搜索助手，只输出 JSON。",
                json.dumps(payload, ensure_ascii=False),
                seed=0, max_tokens=260, temperature=0.2, timeout=30,
            )
        except ModelUnavailable:
            return []
        out = []
        for q in data.get("queries") or []:
            q = str(q).strip()[:40]
            if q and q not in out:
                out.append(q)
        return out[:3]

    def _model_trace(self, data: dict, request: str, matches: list[Recipe],
                     created: list[Recipe], people: int, portion: str,
                     avoid: list[str], web_rows: list[dict] | None = None,
                     web_queries: list[str] | None = None) -> list[dict]:
        info = library.portion_info(portion)
        queries = [str(q).strip() for q in (data.get("search_queries") or []) if str(q).strip()]
        understood = str(data.get("understanding") or "").strip()
        rejected = self._clean_rejected(data.get("rejected"))
        trace = [{
            "step": "理解", "title": "模型先复述需求",
            "detail": understood or f"{people} 人 · {info['label']} · {request[:40]}"
                      + (f" · 避开 {'、'.join(avoid)}" if avoid else ""),
        }]
        trace.append({
            "step": "搜索", "title": "实际用的搜索方向",
            "detail": " / ".join(queries[:5]) if queries else f"围绕「{request[:30]}」找菜",
        })
        if web_rows:
            trace.append({
                "step": "联网", "title": "真的去公开网页搜了",
                "detail": "搜「" + " / ".join((web_queries or [])[:2])
                          + f"」拿到 {len(web_rows)} 条：" 
                          + "、".join(r["title"][:28] for r in web_rows[:3]),
            })
        else:
            trace.append({
                "step": "联网", "title": "这次没搜到可用结果",
                "detail": "按模型自己的中餐知识来，不编来源。",
            })
        if rejected:
            trace.append({
                "step": "淘汰", "title": "这些为什么不选",
                "detail": "；".join(f"{r['dish']}：{r['reason']}" for r in rejected[:4]),
            })
        if created:
            trace.append({
                "step": "补菜", "title": "本地库没有，现写新配方",
                "detail": "、".join(r.name for r in created) + " 已过过敏原和步骤检查，写进本地库。",
            })
        if matches:
            trace.append({
                "step": "推荐", "title": "最后给出可做的",
                "detail": "、".join(r.name for r in matches[:4]) + "；都按当前人数和份量算过成本。",
            })
        return trace

    def _recipe_from_model(self, row: dict, avoid: list[str]) -> Recipe:
        name = str(row.get("name", "")).strip()
        if not name:
            raise ValueError("没有菜名")
        minutes = int(row.get("minutes", 30))
        if not 5 <= minutes <= 180:
            raise ValueError("时间不合理")

        ingredients: list[Ingredient] = []
        saw_allergens: list[str] = []
        for i in row.get("ingredients") or []:
            iname = str(i.get("name", "")).strip()
            if not iname:
                continue
            qty = _clamp(i.get("qty"), 0.1, 5000, 100)
            price = _clamp(i.get("unit_price"), 0.0005, 0.3, 0.02)
            allergens = _clean_allergens([iname], list(i.get("allergens") or []))
            saw_allergens.extend(allergens)
            ingredients.append(Ingredient(
                iname, qty, str(i.get("unit", "g") or "g"), price,
                tuple(allergens), str(i.get("category", "other")), 30,
            ))
        if len(ingredients) < 2:
            raise ValueError("食材太少")
        hit = set(saw_allergens) & set(avoid)
        if hit:
            raise ValueError(f"含过敏原 {sorted(hit)}")

        steps = [str(s).strip() for s in (row.get("steps") or []) if str(s).strip()]
        if len(steps) < 3:
            raise ValueError("步骤不完整")

        seasonings = row.get("seasonings") or {}
        return Recipe(
            id=_slug(name),
            name=name[:20],
            ingredients=ingredients,
            seasonings={
                "salt_g": _clamp(seasonings.get("salt_g"), 0, 8, 4),
                "oil_ml": _clamp(seasonings.get("oil_ml"), 0, 40, 15),
                "spicy": _clamp(seasonings.get("spicy"), 0, 5, 0),
            },
            minutes=minutes,
            tags=tuple(str(t) for t in (row.get("tags") or [])),
            category=str(row.get("category") or "家常")[:6],
            emoji=str(row.get("emoji") or "🍲")[:4],
            story=str(row.get("story") or "")[:80],
            steps=tuple(steps[:8]),
            serving_base=max(1, min(8, int(row.get("serving_base", 3)))),
            takeout_price=_clamp(row.get("takeout_price"), 0, 500, 0),
            kcal=int(_clamp(row.get("kcal"), 0, 3000, 0)),
            protein_g=_clamp(row.get("protein_g"), 0, 300, 0),
            difficulty=max(1, min(3, int(row.get("difficulty", 2)))),
            image="",
            source="ai",
        )

    # ------------------------------------------------------------------ #
    # 专家分析
    # ------------------------------------------------------------------ #
    def expert(self, recipe: Recipe, people: int = 4,
               portion: str = "large") -> dict:
        info = library.portion_info(portion)
        cache = _load_json(self.expert_cache, {})
        key = f"{recipe.id}:{people}:{info['key']}:{getattr(self.adapter, 'model', 'local')}"
        if key in cache:
            out = dict(cache[key])
            out["cached"] = True
            return out

        if not self.model_ready:
            return self._local_expert(recipe, people, info["key"])

        payload = {
            "task": "以主厨 + 营养师的双重视角分析这道菜，给家庭做饭的人可执行建议。",
            "dish": {
                "name": recipe.name, "category": recipe.category,
                "minutes": recipe.minutes, "story": recipe.story,
                "ingredients": [f"{i.name} {i.qty}{i.unit}" for i in recipe.ingredients],
                "steps": list(recipe.steps),
                "seasonings": recipe.seasonings,
                "kcal_per_serving": recipe.kcal,
                "protein_per_serving": recipe.protein_g,
                "allergens": sorted(recipe.allergens()),
            },
            "people": int(people),
            "portion": {"label": info["label"], "factor": info["factor"]},
            "output_schema": {
                "headline": "一句最有用的判断",
                "chef": "主厨建议：火候/顺序/关键动作，60字内",
                "nutrition": "营养师建议：这顿的结构与搭配，60字内",
                "portion": "按当前人数的份量建议，40字内",
                "pairing": "配什么菜或主食，30字内",
                "watch_out": ["最多两条真正需要注意的点"],
                "upgrade": "一个让这道菜明显更好吃的小升级，40字内",
            },
        }
        try:
            data = self.adapter.chat_json(
                "你是经验丰富的中餐主厨兼注册营养师，说话直接、具体、不堆术语。只输出 JSON。",
                json.dumps(payload, ensure_ascii=False),
                seed=0, max_tokens=900, temperature=0.5, timeout=60,
            )
        except ModelUnavailable as exc:
            out = self._local_expert(recipe, people, info["key"])
            out["notice"] = f"模型不可用，用本地规则给出建议：{exc}"
            return out

        out = {
            "headline": str(data.get("headline") or "")[:80],
            "chef": str(data.get("chef") or "")[:180],
            "nutrition": str(data.get("nutrition") or "")[:180],
            "portion": str(data.get("portion") or "")[:120],
            "pairing": str(data.get("pairing") or "")[:80],
            "watch_out": [str(x)[:80] for x in (data.get("watch_out") or [])][:2],
            "upgrade": str(data.get("upgrade") or "")[:120],
            "cached": False,
        }
        cache[key] = out
        _save_json(self.expert_cache, cache)
        return out

    def _local_expert(self, recipe: Recipe, people: int,
                      portion: str = "large") -> dict:
        kcal = recipe.kcal or 350
        protein = recipe.protein_g or 15
        if kcal >= 600:
            nutrition = "热量偏高，这一顿配一道清炒绿叶菜，主食减半更稳。"
        elif protein >= 30:
            nutrition = "蛋白质够，配一份深色蔬菜和半碗杂粮饭就是完整一餐。"
        else:
            nutrition = "这道的蛋白质不算高，建议再加一个蛋或一份豆制品。"
        info = library.portion_info(portion)
        mult = library.portion_multiplier(recipe, people, portion)
        return {
            "headline": f"{people} 人{info['label']}约 "
                        f"{library.cost_for(recipe, people, portion):.1f} 元，"
                        f"{recipe.minutes} 分钟能上桌。",
            "chef": "先把所有食材切配好再开火；需要大火快炒的菜，锅一定要烧到微微冒烟再下油。",
            "nutrition": nutrition,
            "portion": f"这份配方是 {recipe.serving_base} 人份，"
                       f"按 {people} 人吃、{info['label']}要乘以 {mult:g}。",
            "pairing": "配米饭和一道清炒时蔬。",
            "watch_out": ([f"含过敏原：{'、'.join(sorted(recipe.allergens()))}"] if recipe.allergens() else []),
            "upgrade": "出锅前尝一口汤/汁，缺什么补什么，比照本子加调料更准。",
            "cached": False,
        }
