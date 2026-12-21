"""给菜谱卡片抓一组本机图片（Bing 图片搜索的公开缩略图）。

    py tools/fetch_dish_photos.py            # 补齐缺少的图
    py tools/fetch_dish_photos.py --force    # 全部重抓

图片只落在 mealplan/web/img/，并把来源页写进 credits.json；
抓不到就跳过，页面会自动回落到 emoji 卡片。
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "mealplan", "web", "img")
CREDITS = os.path.join(OUT, "credits.json")
sys.path.insert(0, ROOT)

DISHES = {
    "gongbao": "宫保鸡丁",
    "mapo_doufu": "麻婆豆腐",
    "huiguorou": "回锅肉",
    "hongshao_rou": "红烧肉",
    "tangcu_paigu": "糖醋排骨",
    "xiaoji_dun_mogu": "小鸡炖蘑菇",
    "fanqie_chao_dan": "番茄炒蛋",
    "suanrong_xilanhua": "蒜蓉西兰花",
    "qingzheng_luyu": "清蒸鲈鱼",
    "baiqie_ji": "白切鸡",
    "suancai_yu": "酸菜鱼",
    "yangzhou_chaofan": "扬州炒饭",
    "luosong_tang": "罗宋汤",
}

try:
    from mealplan import library
    DISHES = {r.id: r.name for r in library.all_recipes()}
except Exception as exc:
    print(f"[warn] 读不到菜谱库，退回内置名单：{exc}")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def get(url: str, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.bing.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def candidates(query: str) -> list[tuple[str, str]]:
    url = "https://www.bing.com/images/search?q=" + urllib.parse.quote(query + " 家常菜")
    page = get(url).decode("utf-8", "replace")
    urls = [html.unescape(x) for x in re.findall(r'murl&quot;:&quot;(.*?)&quot;', page)]
    pages = [html.unescape(x) for x in re.findall(r'purl&quot;:&quot;(.*?)&quot;', page)]
    out = []
    for i, u in enumerate(urls):
        if u.startswith("http"):
            out.append((u, pages[i] if i < len(pages) else url))
    return out


def save_photo(raw: bytes, path: str) -> None:
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    img = ImageOps.exif_transpose(img)
    img = ImageOps.fit(img, (1200, 800), method=Image.Resampling.LANCZOS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "JPEG", quality=88, optimize=True)


def fetch_one(dish_id: str, name: str, force: bool) -> tuple[bool, str]:
    target = os.path.join(OUT, dish_id + ".jpg")
    if os.path.exists(target) and not force:
        return True, ""
    try:
        for img_url, page_url in candidates(name)[:8]:
            try:
                raw = get(img_url, timeout=25)
                if len(raw) < 20_000:
                    continue
                save_photo(raw, target)
                return True, json.dumps(
                    {"image": img_url, "source_page": page_url, "query": name},
                    ensure_ascii=False)
            except Exception:
                continue
    except Exception as exc:
        return False, str(exc)
    return False, ""


def main() -> int:
    force = "--force" in sys.argv
    workers = 4
    for i, arg in enumerate(sys.argv):
        if arg == "--workers" and i + 1 < len(sys.argv):
            workers = max(1, min(8, int(sys.argv[i + 1])))
    os.makedirs(OUT, exist_ok=True)
    credits = {}
    if os.path.exists(CREDITS):
        try:
            credits = json.load(open(CREDITS, encoding="utf-8"))
        except ValueError:
            credits = {}

    pending = [(dish_id, name) for dish_id, name in DISHES.items()
               if force or not os.path.exists(os.path.join(OUT, dish_id + ".jpg"))]
    ok = len(DISHES) - len(pending)
    failed = []
    print(f"[i] 已有 {ok} 张，本次要抓 {len(pending)} 张，{workers} 路并发")
    lock = threading.Lock()
    if pending:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(fetch_one, dish_id, name, force): (dish_id, name)
                    for dish_id, name in pending}
            for n, fut in enumerate(as_completed(futs), 1):
                dish_id, name = futs[fut]
                got, info = fut.result()
                if got:
                    ok += 1
                    if info:
                        with lock:
                            credits[dish_id] = json.loads(info)
                    print(f"[{n}/{len(pending)}][ok] {name}", flush=True)
                else:
                    failed.append(name)
                    print(f"[{n}/{len(pending)}][miss] {name}"
                          + (f" ({info[:60]})" if info else ""), flush=True)
    with open(CREDITS, "w", encoding="utf-8") as fh:
        json.dump(credits, fh, ensure_ascii=False, indent=2)
    print(f"\n{ok} 张就绪，{len(failed)} 张没抓到")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
