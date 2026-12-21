"""FastAPI 服务：本机演示用。

跑法（cwd = cooking-planner）：
    py -m mealplan.server            # 默认 127.0.0.1:8017
"""

from __future__ import annotations

import json
import os
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config as profile
from . import data, library, requests as nlu, store
from .adapters import adapter_from_env
from .checker import check
from .memory import Memory
from .models import Constraints, Feedback, MenuItem, Plan, SEASONING_FEEDBACK
from .orchestrator import plan_week
from .scout import Scout
from .shopping import shopping_for_plan

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "outputs")
DB_PATH = os.path.join(OUT_DIR, "app.db")
MEM_PATH = os.path.join(OUT_DIR, "memory.json")
CFG_PATH = os.path.join(OUT_DIR, "config.json")

app = FastAPI(title="多智能体 AI 烹饪规划系统")
app.mount("/img", StaticFiles(directory=os.path.join(HERE, "web", "img")), name="img")
conn = store.connect(DB_PATH)


def _db_plan_to_plan(state: dict) -> Plan:
    lib = {r.id: r for r in data.recipes()}
    items = []
    for m in state["menu"]:
        base = lib[m["recipe_id"]]
        delta = {k: v - base.seasonings.get(k, 0.0) for k, v in m["seasonings"].items()}
        items.append(MenuItem(m["day"], m["slot"], base.apply_seasoning_delta(delta)))
    return Plan(items=items)


def _refresh_shopping(plan_id: int, plan: Plan) -> None:
    conn.execute("DELETE FROM shopping_lines WHERE plan_id=?", (plan_id,))
    for l in shopping_for_plan(plan):
        conn.execute("INSERT INTO shopping_lines VALUES (?,?,?,?,?,?)",
                     (plan_id, l.name, l.qty, l.unit, l.cost,
                      json.dumps(list(l.source_dishes), ensure_ascii=False)))
    conn.execute("UPDATE plans SET cost=? WHERE id=?", (plan.cost(), plan_id))
    conn.commit()


def _decorate_state(st: dict) -> dict:
    """补上"同一口径"的外卖合计：方案成本按菜谱基准份算，外卖也必须按基准份。

    网页原先拿大份（people=4, portion=large）的价格去比标准份的自制价，
    小程序又自己乘 2.6，两端会差一倍多。现在只由这里算一次。
    """
    lib = {r.id: r for r in data.recipes()}
    takeout = 0.0
    for m in st["menu"]:
        r = lib.get(m["recipe_id"])
        if r is None:
            m["serving_base"] = 3
            takeout += round(float(m["cost"]) * 2.6, 1)
            continue
        base = max(1, int(r.serving_base or 2))
        m["serving_base"] = base
        takeout += library.takeout_for(r, base, "standard")
    st["takeout"] = round(takeout, 1)
    return st


def _state_or_404() -> dict:
    pid = store.latest_plan_id(conn)
    if pid is None:
        raise HTTPException(404, "还没有方案，先 POST /api/plan")
    return _decorate_state(store.load_plan(conn, pid))


def _config_out(cfg: dict) -> dict:
    """配置 + 被排除菜的名字，页面不用自己再查一遍菜谱库。"""
    lib = {r.id: r for r in data.recipes()}
    out = dict(cfg)
    out["excluded_dishes"] = [
        {"id": i, "name": lib[i].name}
        for i in cfg.get("excluded_dish_ids", []) if i in lib
    ]
    return out


# --------------------------------------------------------------------------- #
class PlanReq(BaseModel):
    seed: int = 42


class ToggleReq(BaseModel):
    day: int
    slot: str


class FeedbackReq(BaseModel):
    member_id: str
    dish_id: str
    kind: str


class MemberReq(BaseModel):
    id: str
    name: str
    role: str = "adult"
    allergies: list[str] = []
    dislikes: list[str] = []


class ConfigReq(BaseModel):
    members: list[MemberReq]
    weekly_budget: float = 150.0
    max_minutes: int = 45
    banned_tags: list[str] = ["生食"]
    max_spicy: float = 5.0
    excluded_dish_ids: list[str] = []
    seed: int = 42


class ChatReq(BaseModel):
    text: str
    seed: int = 42


class AskReq(BaseModel):
    text: str
    people: int = 4
    seed: int = 0
    portion: str = "large"
    fresh: bool = False


def _run_plan(seed: int) -> dict:
    cfg = profile.load(CFG_PATH)
    memory = Memory(MEM_PATH)
    return plan_week(
        profile.members(cfg), data.recipes(), data.inventory(), memory,
        seed=seed,
        weekly_budget=cfg["weekly_budget"],
        max_minutes=cfg["max_minutes"],
        banned_tags=tuple(cfg["banned_tags"]),
        max_spicy=cfg.get("max_spicy", 5.0),
        excluded_dish_ids=tuple(cfg.get("excluded_dish_ids", [])),
        adapter=adapter_from_env(),
    )


def _constraints_from_state(st: dict) -> Constraints:
    c = st["constraints"]
    return Constraints(
        forbidden_allergens=tuple(c.get("forbidden_allergens", [])),
        weekly_budget=float(c["weekly_budget"]),
        max_minutes_per_meal=int(c["max_minutes_per_meal"]),
        banned_tags=tuple(c.get("banned_tags", [])),
        max_spicy=float(c.get("max_spicy", 5.0)),
        excluded_dish_ids=tuple(c.get("excluded_dish_ids", [])),
    )


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "web", "index.html"))


@app.post("/api/plan")
def make_plan(req: PlanReq):
    result = _run_plan(req.seed)
    pid = store.save_plan(conn, result, req.seed)
    return _decorate_state(store.load_plan(conn, pid))


@app.get("/api/config")
def get_config():
    return _config_out(profile.load(CFG_PATH))


@app.get("/api/adapter")
def get_adapter():
    adapter = adapter_from_env()
    return {
        "kind": adapter.kind,
        "label": adapter.label,
        "configured": bool(getattr(adapter, "available", True)),
        "model": getattr(adapter, "model", None),
    }


def _people(value: int) -> int:
    return max(1, min(12, int(value or 4)))


@app.get("/api/library")
def get_library(q: str = "", category: str = "", max_minutes: int | None = None,
                max_cost: float | None = None, people: int = 4,
                portion: str = "large"):
    people = _people(people)
    info = library.portion_info(portion)
    rows = library.search(q, category, max_minutes, max_cost, people, info["key"])
    return {
        "count": len(rows),
        "categories": library.categories(),
        "portions": library.portion_options(),
        "portion": info,
        "dishes": [library.summary(r, people, info["key"]) for r in rows],
        "query": {"q": q, "category": category,
                  "max_minutes": max_minutes, "max_cost": max_cost,
                  "people": people, "portion": info["key"]},
    }


@app.get("/api/dish/{recipe_id}")
def get_dish(recipe_id: str, people: int = 4, portion: str = "large"):
    recipe = library.get(recipe_id)
    if not recipe:
        raise HTTPException(404, "菜谱库里没有这道菜")
    return library.detail(recipe, _people(people), portion=portion)


@app.get("/api/dish/{recipe_id}/expert")
def dish_expert(recipe_id: str, people: int = 4, portion: str = "large"):
    recipe = library.get(recipe_id)
    if not recipe:
        raise HTTPException(404, "菜谱库里没有这道菜")
    scout = Scout(adapter_from_env())
    return {
        "dish_id": recipe.id,
        "dish": recipe.name,
        "expert": scout.expert(recipe, _people(people), portion),
        "model_ready": scout.model_ready,
    }


@app.get("/api/random")
def random_dish(q: str = "", category: str = "", max_minutes: int | None = None,
                max_cost: float | None = None, people: int = 4, seed: int | None = None,
                portion: str = "large"):
    people = _people(people)
    info = library.portion_info(portion)
    recipe = library.pick(q, category, max_minutes, max_cost, people, seed, info["key"])
    if not recipe:
        raise HTTPException(404, "这些条件下没有菜，放宽一点再抽")
    pool = library.search(q, category, max_minutes, max_cost, people, info["key"])
    return {
        "dish": library.detail(recipe, people, portion=info["key"]),
        "pool_size": len(pool),
        "portion": info,
        "filters": {"q": q, "category": category,
                    "max_minutes": max_minutes, "max_cost": max_cost,
                    "people": people, "portion": info["key"]},
    }


@app.post("/api/ask")
def ask(req: AskReq):
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "先说想吃什么")
    cfg = profile.load(CFG_PATH)
    avoid: list[str] = []
    for m in cfg.get("members", []):
        avoid.extend(m.get("allergies", []))
    scout = Scout(adapter_from_env())
    result = scout.research(text, _people(req.people), sorted(set(avoid)), req.seed,
                            portion=req.portion, fresh=req.fresh)
    result["avoid_allergens"] = sorted(set(avoid))
    result["portions"] = library.portion_options()
    return result


_PROBE_TTL = 60.0
_probe_cache: dict = {"at": 0.0, "data": None}


@app.get("/api/adapter/probe")
def probe_adapter(refresh: bool = False):
    """真发一次 1-token 请求，确认 key 还有效；结果缓存 60 秒。"""
    adapter = adapter_from_env()
    if adapter.kind != "model":
        return {"kind": "rule", "ok": True, "status": "rule",
                "detail": "当前是离线规则版，不需要 key"}

    now = time.time()
    if not refresh and _probe_cache["data"] and now - _probe_cache["at"] < _PROBE_TTL:
        return _probe_cache["data"]

    result = adapter.probe()
    result.update({
        "kind": adapter.kind,
        "model": adapter.model,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    _probe_cache.update(at=now, data=result)
    return result


@app.post("/api/config")
def set_config(req: ConfigReq):
    try:
        cfg = profile.save(CFG_PATH, req.model_dump())
    except profile.ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    result = _run_plan(req.seed)
    pid = store.save_plan(conn, result, req.seed)
    out = _decorate_state(store.load_plan(conn, pid))
    out["config"] = _config_out(cfg)
    return out


@app.post("/api/chat")
def chat(req: ChatReq):
    cfg = profile.load(CFG_PATH)
    try:
        new_cfg, ops, unparsed = nlu.handle(req.text, cfg, data.recipes())
    except nlu.ParseError as exc:
        raise HTTPException(422, str(exc)) from None

    try:
        saved = profile.save(CFG_PATH, new_cfg)
    except profile.ConfigError as exc:
        raise HTTPException(400, str(exc)) from None

    result = _run_plan(req.seed)
    pid = store.save_plan(conn, result, req.seed)
    out = _decorate_state(store.load_plan(conn, pid))
    out["config"] = _config_out(saved)
    out["interpretation"] = [op.label for op in ops]
    out["unparsed"] = unparsed
    reply = "听懂了：" + "；".join(op.label for op in ops) + "。"
    if unparsed:
        reply += "没听懂：" + "；".join(unparsed) + "。"
    out["reply"] = reply
    return out


@app.get("/api/state")
def state():
    return _state_or_404()


@app.post("/api/check")
def recheck():
    st = _state_or_404()
    plan = _db_plan_to_plan(st)
    violations = check(plan, _constraints_from_state(st))
    return {"violations": [v.to_dict() for v in violations], "count": len(violations)}


@app.post("/api/toggle")
def toggle(req: ToggleReq):
    st = _state_or_404()
    pid = st["plan_id"]
    row = conn.execute(
        "SELECT rowid FROM menu_items WHERE plan_id=? AND day=? AND slot=?",
        (pid, req.day, req.slot)).fetchone()
    if not row:
        raise HTTPException(404, "这一顿没有菜")
    conn.execute("DELETE FROM menu_items WHERE rowid=?", (row["rowid"],))
    conn.commit()
    st = store.load_plan(conn, pid)
    _refresh_shopping(pid, _db_plan_to_plan(st))
    return _decorate_state(store.load_plan(conn, pid))


@app.post("/api/feedback")
def feedback(req: FeedbackReq):
    if req.kind not in SEASONING_FEEDBACK:
        raise HTTPException(400, f"未知反馈：{req.kind}")
    memory = Memory(MEM_PATH)
    delta = memory.record_feedback(Feedback(req.member_id, req.dish_id, req.kind))
    store.add_feedback(conn, req.member_id, req.dish_id, req.kind, delta)
    base = next(r for r in data.recipes() if r.id == req.dish_id)
    new = base.apply_seasoning_delta(memory.household_delta([m.id for m in data.members()]))
    return {"delta": delta, "recipe_id": req.dish_id, "seasonings": new.seasonings}


@app.post("/api/reset")
def reset():
    conn.execute("DELETE FROM plans")
    conn.execute("DELETE FROM rounds")
    conn.execute("DELETE FROM violations")
    conn.execute("DELETE FROM menu_items")
    conn.execute("DELETE FROM shopping_lines")
    conn.execute("DELETE FROM feedback")
    conn.commit()
    if os.path.exists(MEM_PATH):
        os.remove(MEM_PATH)
    if os.path.exists(CFG_PATH):
        os.remove(CFG_PATH)
    return {"ok": True}


def main() -> None:
    import uvicorn
    port = int(os.environ.get("MEALPLAN_PORT", "8017"))   # 8000 被别的服务占着
    host = os.environ.get("MEALPLAN_HOST", "0.0.0.0")
    print(f"http://127.0.0.1:{port}  (LAN: http://0.0.0.0:{port})")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
