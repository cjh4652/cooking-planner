"""验收演示：四个台上看得见的瞬间 + 可复现性。

跑法（cwd = cooking-planner）：
    py -m mealplan.demo
"""

from __future__ import annotations

import json
import os
import sys

from . import config as profile
from . import data
from . import requests as nlu
from .adapters import adapter_from_env
from .memory import Memory
from .models import Feedback, Plan
from .orchestrator import plan_week
from .shopping import remove_dish, shopping_for_plan

SEED = 42
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "outputs")


def _line(ch: str = "─", n: int = 72) -> str:
    return ch * n


def _fmt_plan(plan: Plan) -> str:
    rows = [f"    第{it.day}天{it.slot}  {it.recipe.name:<8} "
            f"(¥{it.recipe.cost():>5.1f}, {it.recipe.minutes:>2}分)"
            for it in plan.items]
    return "\n".join(rows)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if "--model" in sys.argv:
        os.environ["MEALPLAN_ADAPTER"] = "model"

    os.makedirs(OUT_DIR, exist_ok=True)
    mem_path = os.path.join(OUT_DIR, "memory.json")
    if os.path.exists(mem_path):
        os.remove(mem_path)          # 演示从干净记忆起步

    members = data.members()
    lib = data.recipes()
    stock = data.inventory()
    memory = Memory(mem_path)

    print(_line("═"))
    print("多智能体 AI 烹饪规划系统 —— 验收演示")
    print(f"种子 seed = {SEED}   ·   成员：["
          + "、".join(f"{m.name}{'(' + ','.join(m.allergies) + '过敏)' if m.allergies else ''}"
                      for m in members) + "]")
    print(_line("═"))

    result = plan_week(members, lib, stock, memory, seed=SEED, adapter=adapter_from_env())
    constraints = result["constraints"]

    print("\n【硬约束规则表】（营养·安全 agent 产出，checker 认的就是这份）")
    print(f"    忌口过敏原 : {list(constraints.forbidden_allergens)}")
    print(f"    整周预算   : ¥{constraints.weekly_budget:.0f}")
    print(f"    单餐时长   : ≤ {constraints.max_minutes_per_meal} 分钟")
    print(f"    老人/小孩  : 禁做标签 {list(constraints.banned_tags)}")
    print(f"    模型层     : {result['adapter']}")

    # ── 瞬间① 过敏原被 checker 抓出、退回一轮、重排后归零 ─────────────────── #
    print("\n" + _line())
    print("瞬间① 花生过敏档案 × 含花生的菜 —— checker 抓红灯、记一轮退回、重排后归零")
    print(_line())
    for rd in result["rounds"]:
        head = f"  第{rd.n}轮  {rd.actor}  [{rd.decision}]  "
        print(head + rd.change)
        for v in rd.violations:
            print(f"        ✗ [{v.code}] {v.detail}")
        if rd.decision == "通过":
            print("        ✓ checker 违反数 = 0")
    print(f"\n  终稿菜单（{result['plan'].fingerprint()}，共 {result['plan'].cost():.1f} 元）：")
    print(_fmt_plan(result["plan"]))

    # ── 瞬间② 临期食材优先 ────────────────────────────────────────────────── #
    print("\n" + _line())
    print("瞬间② 临期食材优先")
    print(_line())
    print("  库存 agent 报出的临期（≤3 天）：")
    for s in result["inventory_soon"]:
        print(f"    · {s['name']}  剩 {s['days_left']} 天  ({s['qty']}{s['unit']})")
    soon_names = {s["name"] for s in result["inventory_soon"]}
    used = [(it, it.recipe.ingredient_names() & soon_names)
            for it in result["plan"].items if it.recipe.ingredient_names() & soon_names]
    print("  菜单里用掉临期食材的菜：")
    for it, names in used[:4]:
        print(f"    · {it.recipe.name}（第{it.day}天{it.slot}，用 {'、'.join(sorted(names))}）")

    # ── 瞬间③ 勾掉一道菜 → 采购清单少行 ──────────────────────────────────── #
    print("\n" + _line())
    print("瞬间③ 勾掉一道菜，采购清单跟着少 —— 删的是边，不是行")
    print(_line())
    full_lines = shopping_for_plan(result["plan"])
    before = {l.name: set(l.source_dishes) for l in full_lines}
    counts: dict[str, int] = {}
    for it in result["plan"].items:
        counts[it.recipe.id] = counts.get(it.recipe.id, 0) + 1

    # 挑一道「只出现一次」的菜来演示；优先挑能同时看到「整行消失」和「行少一个来源」的
    def _diff(recipe_id: str):
        aft = {l.name: set(l.source_dishes)
               for l in shopping_for_plan(remove_dish(result["plan"], recipe_id))}
        g = [n for n in before if n not in aft]
        s = [n for n in before if n in aft and before[n] != aft[n]]
        return g, s

    target_item = None
    singles = [it for it in result["plan"].items if counts[it.recipe.id] == 1]
    for it in singles:                       # 首选：两种效果都有
        g, s = _diff(it.recipe.id)
        if g and s:
            target_item = it
            break
    if target_item is None:                  # 退而求其次：至少整行消失
        for it in singles:
            g, _ = _diff(it.recipe.id)
            if g:
                target_item = it
                break
    if target_item is None:
        target_item = result["plan"].items[0]
    target_name = target_item.recipe.name
    reduced = remove_dish(result["plan"], target_item.recipe.id)
    reduced_lines = shopping_for_plan(reduced)
    after = {l.name: set(l.source_dishes) for l in reduced_lines}
    gone = [n for n in before if n not in after]
    shrunk = [n for n in before if n in after and before[n] != after[n]]
    print(f"  原清单 {len(full_lines)} 行  →  勾掉「{target_name}」后 {len(reduced_lines)} 行")
    print(f"  整行消失：{gone or '（无）'}")
    for n in shrunk:
        print(f"  行还在但少了一个来源：{n}  {sorted(before[n])} → {sorted(after[n])}")
    print(f"  合计：¥{sum(l.cost for l in full_lines):.2f} → ¥{sum(l.cost for l in reduced_lines):.2f}")

    # ── 瞬间④ 反馈「太咸」→ 真改参数 ─────────────────────────────────────── #
    print("\n" + _line())
    print("瞬间④ 一句「太咸」→ 改的是调料参数，不是一句备注")
    print(_line())
    dish = "sanbei_ji"
    dish_name = next(r.name for r in lib if r.id == dish)
    base = next(r for r in lib if r.id == dish)
    print(f"  反馈前：{dish_name} salt_g={base.seasonings['salt_g']}")
    delta = memory.record_feedback(Feedback("m_dad", dish, "太咸"))
    after_delta = memory.household_delta([m.id for m in members])
    new_recipe = base.apply_seasoning_delta(after_delta)
    print(f"  记一条反馈：爸爸 · {dish_name} · 太咸 → delta {delta}")
    print(f"  反馈后：{dish_name} salt_g={new_recipe.seasonings['salt_g']}"
          f"（写回成员长期记忆，下次排菜自动生效）")
    result2 = plan_week(members, lib, stock, memory, seed=SEED, adapter=adapter_from_env())
    changed = [it for it in result2["plan"].items if it.recipe.id == dish][:1]
    if changed:
        print(f"  重排后的菜单里：{dish_name} salt_g="
              f"{changed[0].recipe.seasonings['salt_g']}（同一道菜，参数已变）")

    # ── 瞬间⑤ 一句人话 → 结构化约束 → 同一条 FSM ─────────────────────────── #
    print("\n" + _line())
    print("瞬间⑤ 一句人话 → 结构化约束 —— 解析只改约束，排菜仍走同一条 FSM")
    print(_line())
    chat_mem = os.path.join(OUT_DIR, "chat_demo.json")
    if os.path.exists(chat_mem):
        os.remove(chat_mem)
    sentence = "预算压到 100 元，这周别做麻婆豆腐，全家不吃辣"
    chat_cfg, ops, unparsed = nlu.handle(sentence, profile.default_config(), lib)
    print(f"  输入：{sentence}")
    for op in ops:
        print(f"    → {op.label}")
    if unparsed:
        print(f"  没听懂：{unparsed}")
    chat_result = plan_week(
        profile.members(chat_cfg), lib, stock, Memory(chat_mem), seed=SEED,
        weekly_budget=chat_cfg["weekly_budget"],
        max_minutes=chat_cfg["max_minutes"],
        banned_tags=tuple(chat_cfg["banned_tags"]),
        max_spicy=chat_cfg["max_spicy"],
        excluded_dish_ids=tuple(chat_cfg["excluded_dish_ids"]),
        adapter=adapter_from_env(),
    )
    for rd in chat_result["rounds"]:
        print(f"  第{rd.n}轮 [{rd.decision}] {rd.change}")
        for v in rd.violations[:4]:
            print(f"        ✗ [{v.code}] {v.detail}")
    chat_ids = {it.recipe.id for it in chat_result["plan"].items}
    print(f"  麻婆豆腐已移出={'mapo_doufu' not in chat_ids}；"
          f"checker 违反数={len(chat_result['violations'])}")

    # ── 可复现性 ──────────────────────────────────────────────────────────── #
    print("\n" + _line())
    print("可复现性：同一输入 + 同一随机种子，跑两遍")
    print(_line())
    fresh_a = Memory(os.path.join(OUT_DIR, "repro_a.json"))
    fresh_b = Memory(os.path.join(OUT_DIR, "repro_b.json"))
    for p in (os.path.join(OUT_DIR, "repro_a.json"), os.path.join(OUT_DIR, "repro_b.json")):
        if os.path.exists(p):
            os.remove(p)
    run_a = plan_week(members, lib, stock, fresh_a, seed=SEED, adapter=adapter_from_env())
    run_b = plan_week(members, lib, stock, fresh_b, seed=SEED, adapter=adapter_from_env())
    seq_a = [(r.n, r.decision, tuple(v.code for v in r.violations)) for r in run_a["rounds"]]
    seq_b = [(r.n, r.decision, tuple(v.code for v in r.violations)) for r in run_b["rounds"]]
    same_seq = seq_a == seq_b
    same_plan = run_a["plan"].fingerprint() == run_b["plan"].fingerprint()
    print(f"  轮次序列一致：{same_seq}   {seq_a}")
    print(f"  终稿指纹一致：{same_plan}   {run_a['plan'].fingerprint()}")
    print(f"  违反数（终稿）：{len(run_a['violations'])} / {len(run_b['violations'])}")

    # ── 汇总 & 落盘 ───────────────────────────────────────────────────────── #
    headline_ok = (len(result["rounds"]) >= 2
                   and any(v.code == "allergen" for v in result["rounds"][0].violations)
                   and result["passed"]
                   and same_seq and same_plan)
    print("\n" + _line("═"))
    print(f"结论：checker 违反数 = {len(result['violations'])}；"
          f"轮次可复现={'是' if same_seq and same_plan else '否'}；"
          f"头条场景 {'通过 ✅' if headline_ok else '未通过 ❌'}")
    print(_line("═"))

    artifact = {
        "seed": SEED,
        "constraints": constraints.to_dict(),
        "adapter": result["adapter"],
        "inventory_soon": result["inventory_soon"],
        "rounds": [r.to_dict() for r in result["rounds"]],
        "final_plan": [{"day": it.day, "slot": it.slot, "recipe": it.recipe.name,
                        "cost": it.recipe.cost(), "seasonings": it.recipe.seasonings}
                       for it in result["plan"].items],
        "final_cost": result["plan"].cost(),
        "shopping": [l.to_dict() for l in full_lines],
        "reproducible": same_seq and same_plan,
        "passed": result["passed"],
    }
    out_path = os.path.join(OUT_DIR, "demo_result.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(artifact, fh, ensure_ascii=False, indent=2)
    print(f"结果已落盘：{out_path}")
    return 0 if headline_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
