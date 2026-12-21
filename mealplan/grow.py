"""菜谱库扩容器：让真模型一批一批地"想"新菜，过闸门后写进本机菜谱库。

    py -m mealplan.grow --batches 16 --per 8 --workers 4

每次运行从一个游标接着往后走（outputs/grow_cursor.json），所以反复跑不会
一直围着同一批主题打转。生成结果按菜名去重；结构不合格的草稿直接丢掉并
在输出里给出原因，不会硬塞进库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace

from . import library
from .adapters import ModelUnavailable, adapter_from_env
from .scout import Scout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "outputs")
CURSOR_PATH = os.path.join(OUT_DIR, "grow_cursor.json")
LOG_PATH = os.path.join(OUT_DIR, "grow_log.jsonl")

CUISINES = [
    "川菜", "粤菜", "湘菜", "鲁菜", "淮扬菜", "江浙菜", "闽南菜", "客家菜",
    "东北菜", "西北菜", "云南菜", "贵州菜", "湖北菜", "江西菜", "徽菜", "京菜",
    "沪上本帮", "潮汕菜", "新疆风味", "内蒙风味",
]

SCENES = [
    ("家常下饭", "工作日晚饭，简单但下饭"),
    ("宴客硬菜", "来客人时端得上桌的一道"),
    ("一人食", "一个人吃，量小、好收拾"),
    ("带饭便当", "装进饭盒、中午加热不变味"),
    ("减脂轻食", "少油、高蛋白、有饱腹感"),
    ("老人小孩", "少辣少盐、易嚼易消化"),
    ("秋冬暖身", "热乎、汤汁浓、适合冷天"),
    ("夏日开胃", "清爽、酸辣或凉拌，适合热天"),
    ("早餐快手", "早上二十分钟内能上桌"),
    ("深夜宵夜", "简单顶饱，不必太复杂"),
]

MAIN_POOLS = [
    ("猪肉", "猪肉、排骨、五花、里脊、猪蹄"),
    ("牛肉", "牛腩、牛里脊、肥牛、牛筋"),
    ("羊肉", "羊排、羊肉片、羊蝎子"),
    ("鸡肉", "整鸡、鸡腿、鸡翅、鸡胸"),
    ("鸭肉", "鸭腿、老鸭、鸭胗"),
    ("鱼", "鲈鱼、鲫鱼、草鱼、带鱼、鳕鱼"),
    ("虾蟹贝", "虾仁、基围虾、蛤蜊、扇贝"),
    ("蛋", "鸡蛋、鸭蛋、皮蛋、咸蛋"),
    ("豆腐豆制品", "嫩豆腐、老豆腐、豆干、腐竹"),
    ("菌菇", "香菇、口蘑、杏鲍菇、木耳"),
    ("叶菜", "菠菜、青菜、娃娃菜、芥蓝"),
    ("根茎", "土豆、萝卜、山药、莲藕"),
    ("瓜果", "番茄、茄子、黄瓜、南瓜"),
    ("面米主食", "面条、米粉、年糕、米饭"),
    ("杂粮", "燕麦、藜麦、玉米、红薯"),
    ("豆类", "黄豆、毛豆、四季豆、豇豆"),
]

STYLE_TAGS = ["香辣", "麻辣", "咸鲜", "酸甜", "酱香", "清蒸", "红烧", "干锅",
              "小炒", "炖汤", "凉拌", "焖煮", "烤制", "蒸菜", "砂锅"]


def themes():
    """笛卡尔积式的主题表；游标只往前走，所以每跑一次都是新组合。"""
    out = []
    for cuisine in CUISINES:
        for scene_name, scene_desc in SCENES:
            for pool, examples in MAIN_POOLS:
                out.append({
                    "cuisine": cuisine, "scene": scene_name,
                    "scene_desc": scene_desc, "pool": pool, "examples": examples,
                })
    return out


def _load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _norm(name: str) -> str:
    return re.sub(r"[\s··（）()\-—_]+", "", name or "").lower()


def canon_category(raw: str) -> str:
    """模型爱写"川菜家常""宴客硬菜"这类自由分类；收口成页面上的固定几档。"""
    text = str(raw or "")
    for keys, value in (
        (("宴客",), "宴客"),
        (("汤", "煲", "羹"), "汤羹"),
        (("主食", "面", "饭", "粉"), "主食"),
        (("凉",), "凉菜"),
        (("早餐",), "早餐"),
        (("轻食", "减脂"), "轻食"),
        (("粤", "广式"), "粤式"),
        (("川", "湘", "辣"), "川湘"),
    ):
        if any(k in text for k in keys):
            return value
    return "家常"


class Grower:
    def __init__(self, per: int = 8, workers: int = 4, max_tokens: int = 8000):
        self.adapter = adapter_from_env()
        self.scout = Scout(self.adapter)
        self.per = per
        self.workers = workers
        self.max_tokens = max_tokens
        self.lock = threading.Lock()
        self.saved: list[str] = []
        self.rejected: list[str] = []
        self.errors: list[str] = []

    @property
    def ready(self) -> bool:
        return self.scout.model_ready

    def _prompt(self, theme: dict, existing_names: list[str]) -> str:
        return json.dumps({
            "task": f"为「{theme['cuisine']} · {theme['scene']} · {theme['pool']}」"
                    f"想 {self.per} 道真正能做的中式菜。",
            "scene": theme["scene_desc"],
            "main_ingredients": theme["examples"],
            "avoid_names": existing_names,
            "rules": [
                "只输出 JSON，不要 markdown。",
                "菜名要具体、像饭店或家里真会叫的名字；不要和 avoid_names 重复。",
                "每道菜 4-7 步，每步一句话，写清火候、时间或判断标准（如“煸到边缘起皱”）。",
                "ingredients 至少 3 项；qty 是 serving_base 人份的量；"
                "unit_price 是每 g/ml/个 的人民币价格，按 2025 年中国菜市场常见价估。",
                "只使用常见食材，菜市场/超市买得到；不要写松露、鱼子酱这类。",
                "allergens 只用这些中文标签：花生、甲壳类、蛋、奶、小麦、大豆、鱼、芝麻、坚果；没有就空数组。",
                "seasonings.salt_g 是整锅盐量（2-8g），oil_ml 整锅油量（5-40ml），spicy 0-5。",
                "kcal / protein_g 按每份估算；takeout_price 是同分量外卖参考价（元）。",
                "id 用英文小写加下划线，全库唯一。",
            ],
            "output": {"dishes": [{
                "id": "unique_id", "name": "菜名", "category": "家常",
                "emoji": "🍲", "story": "一句话卖点，20字内", "minutes": 30,
                "serving_base": 3, "takeout_price": 38, "kcal": 420,
                "protein_g": 26, "difficulty": 2, "tags": ["下饭"],
                "seasonings": {"salt_g": 4, "oil_ml": 15, "spicy": 1},
                "ingredients": [{"name": "食材", "qty": 300, "unit": "g",
                                 "unit_price": 0.03, "allergens": [], "category": "meat"}],
                "steps": ["步骤1", "步骤2", "步骤3", "步骤4"],
            }]},
        }, ensure_ascii=False)

    def _one_batch(self, theme: dict, existing_names: list[str], seed: int) -> None:
        data = None
        last: Exception | None = None
        for attempt in range(2):
            try:
                data = self.adapter.chat_json(
                    "你是中式家常菜研发主厨，熟悉各菜系、食材价格和厨房火候。只输出 JSON。",
                    self._prompt(theme, existing_names[:120]),
                    seed=seed + attempt * 101, max_tokens=self.max_tokens,
                    temperature=0.85 if attempt == 0 else 0.6, timeout=180,
                )
                break
            except ModelUnavailable as exc:
                last = exc
                # 输出被截断时重试一次，提示收短
                if "JSON" not in str(exc) and "json" not in str(exc):
                    break
        if data is None:
            with self.lock:
                self.errors.append(f"{theme['cuisine']}/{theme['pool']}：{last}")
            return

        rows = data.get("dishes") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            with self.lock:
                self.errors.append(f"{theme['cuisine']}/{theme['pool']}：返回里没有 dishes 数组")
            return

        for row in rows[: self.per]:
            if not isinstance(row, dict):
                continue
            try:
                recipe = self.scout._recipe_from_model(row, [])
                self._validate(recipe)
            except (KeyError, TypeError, ValueError) as exc:
                with self.lock:
                    self.rejected.append(f"{str(row.get('name') or '?')[:18]}：{exc}")
                continue
            with self.lock:
                recipe = replace(recipe, category=canon_category(recipe.category))
                known = {_norm(r.name) for r in library.all_recipes()}
                if _norm(recipe.name) in known:
                    self.rejected.append(f"{recipe.name}：库里已有同名")
                    continue
                try:
                    library.add_custom(recipe)
                except OSError as exc:
                    self.errors.append(f"{recipe.name}：写入失败 {exc}")
                    continue
                self.saved.append(recipe.name)

    @staticmethod
    def _validate(recipe) -> None:
        if len(recipe.name) < 2:
            raise ValueError("菜名太短")
        if not 100 <= recipe.kcal <= 1500 and recipe.kcal:
            raise ValueError("热量不像一道菜")
        if recipe.cost() < 2:
            raise ValueError("成本低得不像真的")
        if recipe.cost() > 200:
            raise ValueError("成本高得不像家常菜")
        if not recipe.steps or len(recipe.steps) < 3:
            raise ValueError("步骤不完整")
        if recipe.serving_base < 1:
            raise ValueError("份数不对")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="批量让模型写新菜并入库")
    ap.add_argument("--batches", type=int, default=8)
    ap.add_argument("--per", type=int, default=8)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)

    grower = Grower(per=args.per, workers=args.workers)
    if not grower.ready:
        print("[x] 模型没接上：先配好 key（tools/set_model_key.ps1）再扩库。")
        return 2

    table = themes()
    cursor = int(_load_json(CURSOR_PATH, {}).get("cursor", 0))
    start = cursor % len(table)
    picks = [table[(start + i) % len(table)] for i in range(args.batches)]
    before = len(library.all_recipes())
    print(f"[i] 现有 {before} 道；这次 {args.batches} 批 × {args.per} 道，"
          f"{args.workers} 路并发，从主题 #{start} 开始。", flush=True)

    began = time.time()
    existing = [r.name for r in library.all_recipes()]
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {
            pool.submit(grower._one_batch, theme, existing,
                        (args.seed + start + i) % 100000 or 7): theme
            for i, theme in enumerate(picks)
        }
        done = 0
        for fut in as_completed(futs):
            done += 1
            theme = futs[fut]
            try:
                fut.result()
            except Exception as exc:  # noqa: BLE001 - 单批失败不该拖垮整轮
                grower.errors.append(f"{theme['cuisine']}/{theme['pool']}：{exc}")
            print(f"[{done}/{len(picks)}] {theme['cuisine']}·{theme['scene']}·{theme['pool']}"
                  f"  → 累计新增 {len(grower.saved)}", flush=True)

    _write_json(CURSOR_PATH, {"cursor": (start + len(picks)) % len(table)})
    elapsed = time.time() - began
    after = len(library.all_recipes())
    print(f"\n[done] 新增 {len(grower.saved)} 道，库 {before} → {after} 道，"
          f"用时 {elapsed:.0f}s")
    print(f"[gate] 草稿被拦 {len(grower.rejected)} 条，失败批次 {len(grower.errors)} 个")
    for line in grower.rejected[:10]:
        print("  · " + line)
    for line in grower.errors[:5]:
        print("  ! " + line)

    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "before": before,
            "after": after, "saved": grower.saved,
            "rejected": grower.rejected, "errors": grower.errors,
        }, ensure_ascii=False) + "\n")
    return 0 if grower.saved else 1


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    raise SystemExit(main())
