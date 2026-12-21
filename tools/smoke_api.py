"""对跑起来的服务做一遍真实 HTTP 冒烟测试。

    py tools/smoke_api.py            # 默认 http://127.0.0.1:8017
"""

from __future__ import annotations

import json
import sys
import urllib.request
from urllib.error import HTTPError

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8017"


def call(path: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req) as r:
        raw = r.read().decode("utf-8")
        return r.status, (json.loads(raw) if raw.lstrip().startswith(("{", "[")) else raw)


def call_any(path: str, method: str = "GET", body: dict | None = None):
    """和 call 一样，但 4xx/5xx 也把状态码和响应体交回来。"""
    try:
        return call(path, method, body)
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    fails = []

    status, page = call("/")
    ok = status == 200 and "<title>今晚吃啥 · AgentChef</title>" in page
    print(f"[{'ok' if ok else 'FAIL'}] GET  /                → {status}, title 命中={ok}")
    fails += [] if ok else ["/"]

    call("/api/reset", "POST", {})
    status, st = call("/api/plan", "POST", {"seed": 42})
    ok = status == 200 and st["passed"] and len(st["rounds"]) >= 2
    r1 = st["rounds"][0]
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/plan        → 第1轮 {r1['decision']}，"
          f"违规 {len(r1['violations'])} 处；终稿通过={st['passed']}，¥{st['cost']}")
    for v in r1["violations"]:
        print(f"        ✗ [{v['code']}] {v['detail']}")
    fails += [] if ok else ["/api/plan"]

    status, chk = call("/api/check", "POST", {})
    ok = status == 200 and chk["count"] == 0
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/check       → 违反数 = {chk['count']}")
    fails += [] if ok else ["/api/check"]

    target = st["menu"][10]
    before = len(st["shopping"])
    status, tog = call("/api/toggle", "POST", {"day": target["day"], "slot": target["slot"]})
    after = len(tog["shopping"])
    ok = status == 200 and after < before
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/toggle      → 勾掉「{target['name']}」"
          f"(第{target['day']}天{target['slot']})：采购 {before} 行 → {after} 行，"
          f"合计 ¥{st['cost']} → ¥{tog['cost']}")
    fails += [] if ok else ["/api/toggle"]

    status, fb = call("/api/feedback", "POST",
                      {"member_id": "m_dad", "dish_id": "sanbei_ji", "kind": "太咸"})
    ok = status == 200 and fb["seasonings"]["salt_g"] < 4.0
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/feedback    → 记「太咸」delta "
          f"{fb['delta']}，三杯鸡 salt_g = {fb['seasonings']['salt_g']}")
    fails += [] if ok else ["/api/feedback"]

    status, cfg = call("/api/config")
    ok = status == 200 and len(cfg["members"]) == 4
    print(f"[{'ok' if ok else 'FAIL'}] GET  /api/config       → "
          f"{len(cfg.get('members', []))} 位成员")
    fails += [] if ok else ["/api/config"]

    status, lib = call("/api/library?q=%E9%B1%BC&people=4")
    ok = (status == 200 and lib["count"] >= 5
          and all(d.get("story") and d.get("minutes") for d in lib["dishes"]))
    print(f"[{'ok' if ok else 'FAIL'}] GET  /api/library       → 搜「鱼」{lib.get('count', 0)} 道，"
          f"库里共 {len(call('/api/library?people=4')[1]['dishes'])} 道")
    fails += [] if ok else ["/api/library"]

    status, one = call(f"/api/dish/{st['menu'][0]['recipe_id']}?people=6")
    ok = (status == 200 and len(one["ingredients"]) >= 2 and len(one["steps"]) >= 3
          and one["compare"]["people"] == 6 and one["compare"]["saved"] > 0)
    print(f"[{'ok' if ok else 'FAIL'}] GET  /api/dish          → {one.get('name')} 6 人份："
          f"自制 ¥{one.get('compare', {}).get('homemade')} / 外卖 ¥{one.get('compare', {}).get('takeout')}")
    fails += [] if ok else ["/api/dish"]

    status, rnd = call("/api/random?people=4&max_minutes=30&seed=7")
    ok = status == 200 and rnd["dish"]["minutes"] <= 30 and rnd["pool_size"] >= 1
    print(f"[{'ok' if ok else 'FAIL'}] GET  /api/random        → 抽到「{rnd.get('dish', {}).get('name')}」，"
          f"{rnd.get('pool_size')} 道候选")
    fails += [] if ok else ["/api/random"]

    # 把过敏档案从「小宝对花生」改成「爸爸对花生 + 甲壳类」：
    # 约束必须跟着换人，首轮仍要抓出宫保鸡丁，终稿仍要归零。
    changed = {
        "members": [
            {**m, "allergies": []} if m["id"] == "m_baobao"
            else {**m, "allergies": ["花生", "甲壳类"]} if m["id"] == "m_dad"
            else m
            for m in cfg["members"]
        ],
        "weekly_budget": cfg["weekly_budget"],
        "max_minutes": cfg["max_minutes"],
        "banned_tags": cfg["banned_tags"],
    }
    status, st2 = call("/api/config", "POST", changed)
    allergens = set(st2.get("constraints", {}).get("forbidden_allergens", []))
    codes = [v["code"] for v in st2["rounds"][0]["violations"]]
    dishes = [v["dish_id"] for v in st2["rounds"][0]["violations"]]
    menu_ids = {m["recipe_id"] for m in st2["menu"]}
    ok = (status == 200 and allergens == {"花生", "甲壳类"}
          and "allergen" in codes and "gongbao" in dishes
          and "yangzhou_chaofan" not in menu_ids and st2["passed"])
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/config       → 过敏原 {sorted(allergens)}，"
          f"首轮抓到宫保鸡丁={'gongbao' in dishes}，"
          f"扬州炒饭已移出={('yangzhou_chaofan' not in menu_ids)}，终稿通过={st2['passed']}")
    fails += [] if ok else ["/api/config 重排"]

    status, chk2 = call("/api/check", "POST", {})
    ok = status == 200 and chk2["count"] == 0
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/check       → 新约束下违反数 = {chk2['count']}")
    fails += [] if ok else ["/api/check 新约束"]

    # 一句人话改约束：预算 + 本周忌做；解析只改约束，排菜仍走同一条 FSM。
    status, cs = call_any("/api/chat", "POST",
                          {"text": "预算压到 100，这周别做麻婆豆腐", "seed": 42})
    menu_ids = {m["recipe_id"] for m in cs.get("menu", [])}
    ok = (status == 200 and cs["config"]["weekly_budget"] == 100
          and "mapo_doufu" in cs["config"]["excluded_dish_ids"]
          and "mapo_doufu" not in menu_ids and cs["passed"]
          and any(v["code"] == "excluded" for v in cs["rounds"][0]["violations"]))
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/chat        → 预算 ¥100，麻婆豆腐已移出={('mapo_doufu' not in menu_ids)}，"
          f"首轮抓到本周不做={'excluded' in [v['code'] for v in cs.get('rounds', [{}])[0].get('violations', [])]}，"
          f"终稿通过={cs.get('passed')}")
    fails += [] if ok else ["/api/chat 预算+忌做"]

    status, cs2 = call_any("/api/chat", "POST", {"text": "全家不吃辣", "seed": 42})
    max_spicy = max((m["seasonings"].get("spicy", 0) for m in cs2.get("menu", [])), default=0)
    ok = (status == 200 and cs2["config"]["max_spicy"] == 0
          and max_spicy <= 0 and cs2["passed"])
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/chat        → 辣度上限 0，菜单最高辣度 {max_spicy}，"
          f"终稿通过={cs2.get('passed')}")
    fails += [] if ok else ["/api/chat 不吃辣"]

    status, cs3 = call_any("/api/chat", "POST",
                           {"text": "把本周去掉的菜都加回来", "seed": 42})
    ok = status == 200 and cs3["config"]["excluded_dish_ids"] == []
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/chat        → 本周忌做已清空="
          f"{cs3['config']['excluded_dish_ids'] == []}")
    fails += [] if ok else ["/api/chat 恢复"]

    status, bad = call_any("/api/chat", "POST", {"text": "今天天气不错", "seed": 42})
    ok = status == 422
    print(f"[{'ok' if ok else 'FAIL'}] POST /api/chat        → 听不懂的话拒收：{status}")
    fails += [] if ok else ["/api/chat 拒收"]

    call("/api/reset", "POST", {})
    status, st3 = call("/api/plan", "POST", {"seed": 42})
    ok = status == 200 and st3["passed"] and st3["fingerprint"] == st["fingerprint"]
    print(f"[{'ok' if ok else 'FAIL'}] 重置后重跑            → 指纹回到 {st3['fingerprint']}")
    fails += [] if ok else ["重置"]

    print("\n" + ("全部通过 ✅" if not fails else f"失败：{fails} ❌"))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
