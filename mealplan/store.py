"""SQLite 落盘：方案 / 轮次 / 违规 / 采购 / 反馈。

每轮落一条机器可读记录：第几轮、谁提的、违反了哪条、改了什么——验收时能逐轮走。
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT, seed INTEGER, adapter TEXT,
    fingerprint TEXT, cost REAL, passed INTEGER,
    constraints_json TEXT
);
CREATE TABLE IF NOT EXISTS rounds (
    plan_id INTEGER, n INTEGER, actor TEXT, decision TEXT,
    change TEXT, plan_fingerprint TEXT
);
CREATE TABLE IF NOT EXISTS violations (
    plan_id INTEGER, round_n INTEGER, code TEXT, detail TEXT, dish_id TEXT
);
CREATE TABLE IF NOT EXISTS menu_items (
    plan_id INTEGER, day INTEGER, slot TEXT, recipe_id TEXT, name TEXT,
    minutes INTEGER, cost REAL, seasonings_json TEXT
);
CREATE TABLE IF NOT EXISTS shopping_lines (
    plan_id INTEGER, name TEXT, qty REAL, unit TEXT, cost REAL, source_json TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT,
    member_id TEXT, dish_id TEXT, kind TEXT, delta_json TEXT
);
"""


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def save_plan(conn: sqlite3.Connection, result: dict, seed: int) -> int:
    cur = conn.execute(
        "INSERT INTO plans (created_at, seed, adapter, fingerprint, cost, passed, constraints_json)"
        " VALUES (?,?,?,?,?,?,?)",
        (datetime.now().isoformat(timespec="seconds"), seed, result["adapter"],
         result["plan"].fingerprint(), result["plan"].cost(),
         1 if result["passed"] else 0,
         json.dumps(result["constraints"].to_dict(), ensure_ascii=False)),
    )
    pid = cur.lastrowid
    for rd in result["rounds"]:
        conn.execute("INSERT INTO rounds VALUES (?,?,?,?,?,?)",
                     (pid, rd.n, rd.actor, rd.decision, rd.change, rd.plan_fingerprint))
        for v in rd.violations:
            conn.execute("INSERT INTO violations VALUES (?,?,?,?,?)",
                         (pid, rd.n, v.code, v.detail, v.dish_id))
    for it in result["plan"].items:
        conn.execute("INSERT INTO menu_items VALUES (?,?,?,?,?,?,?,?)",
                     (pid, it.day, it.slot, it.recipe.id, it.recipe.name,
                      it.recipe.minutes, it.recipe.cost(),
                      json.dumps(it.recipe.seasonings, ensure_ascii=False)))
    for l in result["shopping"]["lines"]:
        conn.execute("INSERT INTO shopping_lines VALUES (?,?,?,?,?,?)",
                     (pid, l.name, l.qty, l.unit, l.cost,
                      json.dumps(list(l.source_dishes), ensure_ascii=False)))
    conn.commit()
    return int(pid)


def latest_plan_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM plans ORDER BY id DESC LIMIT 1").fetchone()
    return int(row["id"]) if row else None


def load_plan(conn: sqlite3.Connection, plan_id: int) -> dict:
    p = conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if not p:
        raise KeyError(plan_id)
    rounds = []
    for r in conn.execute("SELECT * FROM rounds WHERE plan_id=? ORDER BY n", (plan_id,)):
        vs = [dict(v) for v in conn.execute(
            "SELECT code, detail, dish_id FROM violations WHERE plan_id=? AND round_n=?",
            (plan_id, r["n"]))]
        rounds.append({"n": r["n"], "actor": r["actor"], "decision": r["decision"],
                       "change": r["change"], "plan_fingerprint": r["plan_fingerprint"],
                       "violations": vs})
    menu = [{"day": m["day"], "slot": m["slot"], "recipe_id": m["recipe_id"],
             "name": m["name"], "minutes": m["minutes"], "cost": m["cost"],
             "seasonings": json.loads(m["seasonings_json"])}
            for m in conn.execute("SELECT * FROM menu_items WHERE plan_id=? ORDER BY day, slot", (plan_id,))]
    shopping = [{"name": s["name"], "qty": s["qty"], "unit": s["unit"], "cost": s["cost"],
                 "source_dishes": json.loads(s["source_json"])}
                for s in conn.execute("SELECT * FROM shopping_lines WHERE plan_id=? ORDER BY cost DESC", (plan_id,))]
    feedback = [{"member_id": f["member_id"], "dish_id": f["dish_id"], "kind": f["kind"],
                 "delta": json.loads(f["delta_json"]), "at": f["created_at"]}
                for f in conn.execute("SELECT * FROM feedback ORDER BY id DESC LIMIT 20")]
    return {
        "plan_id": p["id"], "created_at": p["created_at"], "seed": p["seed"],
        "adapter": p["adapter"], "fingerprint": p["fingerprint"], "cost": p["cost"],
        "passed": bool(p["passed"]),
        "constraints": json.loads(p["constraints_json"]),
        "rounds": rounds, "menu": menu, "shopping": shopping, "feedback": feedback,
    }


def add_feedback(conn: sqlite3.Connection, member_id: str, dish_id: str,
                 kind: str, delta: dict) -> None:
    conn.execute("INSERT INTO feedback (created_at, member_id, dish_id, kind, delta_json)"
                 " VALUES (?,?,?,?,?)",
                 (datetime.now().isoformat(timespec="seconds"), member_id, dish_id,
                  kind, json.dumps(delta, ensure_ascii=False)))
    conn.commit()
