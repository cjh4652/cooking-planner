"""公开网页搜索：给 AI 研究员补一层“真的去搜”。

只用 Bing 的公开搜索结果页，不依赖 key；结果缓存在 outputs/search_cache.json。
网络不通、页面结构变了都返回空列表，研究员回落到自己的知识，不编来源。
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE_PATH = os.path.join(ROOT, "outputs", "search_cache.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")


def _load_cache() -> dict:
    try:
        with open(CACHE_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, CACHE_PATH)


def _text(fragment: str) -> str:
    fragment = re.sub(r"<[^>]+>", "", fragment or "")
    return re.sub(r"\s+", " ", html.unescape(fragment)).strip()


def _safe_url(url: str) -> str:
    url = html.unescape(url or "").strip()
    parsed = urllib.parse.urlparse(url)
    return url if parsed.scheme in ("http", "https") and parsed.netloc else ""


def search(query: str, limit: int = 4, timeout: int = 8,
           use_cache: bool = True) -> list[dict]:
    """返回 [{title, snippet, url}]；失败时返回空列表。"""
    query = re.sub(r"\s+", " ", (query or "").strip())
    if not query:
        return []
    cache = _load_cache() if use_cache else {}
    hit = cache.get(query)
    if isinstance(hit, dict) and time.time() - float(hit.get("at", 0)) < 86400:
        return list(hit.get("rows") or [])[:limit]

    url = "https://www.bing.com/search?q=" + urllib.parse.quote(query)
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            page = resp.read().decode("utf-8", "replace")
    except Exception:
        return []

    rows: list[dict] = []
    for block in re.findall(r'<li class="b_algo".*?</li>', page, re.S):
        head = re.search(
            r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not head:
            continue
        link = _safe_url(head.group(1))
        title = _text(head.group(2))
        if not link or not title:
            continue
        if any(bad in title for bad in ("汉典", "汉语文字", "拼音", "部首", "笔顺",
                                        "字典", "词典", "汉字")):
            continue
        if any(bad in link for bad in ("zidian", "hanyuguoxue")):
            continue
        recipeish = any(word in title for word in ("做法", "菜谱", "食谱", "怎么做好吃",
                                                   "家常版", "教程"))
        if not recipeish:
            continue
        para = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        snippet = _text(para.group(1)) if para else ""
        rows.append({"title": title[:120], "snippet": snippet[:320], "url": link})
        if len(rows) >= limit:
            break

    if rows:
        cache[query] = {"at": time.time(), "rows": rows}
        try:
            _save_cache(cache)
        except OSError:
            pass
    return rows


def search_many(queries: list[str], per: int = 3, total: int = 6) -> list[dict]:
    """多条查询去重合并，给模型一份不超过 total 条的网页摘要。"""
    out: list[dict] = []
    seen: set[str] = set()
    for query in queries:
        for row in search(query, limit=per):
            if row["url"] in seen:
                continue
            seen.add(row["url"])
            out.append(row)
            if len(out) >= total:
                return out
    return out
