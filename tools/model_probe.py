"""真联网探针：确认模型真的被调用、真的改了参数、重跑真的走缓存。

跑法（cwd = cooking-planner，先把 key 放进环境变量）：
    $env:MEALPLAN_MODEL_API_KEY = "..."
    py tools\\model_probe.py

只打印模型名、耗时、token 数和改了哪几道菜，不打印 key。
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mealplan import data  # noqa: E402
from mealplan.adapters import adapter_from_env  # noqa: E402
from mealplan.memory import Memory  # noqa: E402
from mealplan.orchestrator import plan_week  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    adapter = adapter_from_env(force_model=True)
    if not adapter.available:
        print("未配置 MEALPLAN_MODEL_API_KEY（或 DEEPSEEK_API_KEY / OPENAI_API_KEY）")
        return 2

    lib = data.recipes()
    constraints = data.default_constraints()
    print(f"端到端探针 · 模型 {adapter.model} · 缓存 {adapter.cache_dir}")

    for label, delta in (("无口味偏差", {}), ("全家反馈偏咸", {"salt_g": -1.5})):
        probe = adapter_from_env(force_model=True)
        out = probe.generate(lib, delta, seed=2026, constraints=constraints)
        info = probe.last_call or {}
        print(f"\n[{label}] {probe.describe()}")
        print(f"  cache={info.get('cache')} covered={info.get('covered')} "
              f"tokens={info.get('prompt_tokens')}/{info.get('completion_tokens')}")
        diffs = []
        for base, new in zip(lib, out):
            for key in ("salt_g", "oil_ml", "spicy"):
                before, after = base.seasonings.get(key), new.seasonings.get(key)
                if before != after:
                    diffs.append(f"{base.name}.{key} {before}→{after}")
        print("  改动：" + ("；".join(diffs[:8]) if diffs else "无（模型认为原参数合适）"))

    print("\n[同一种子跑两遍整条 FSM]")
    fingerprints = []
    with tempfile.TemporaryDirectory() as tmp:
        for n in (1, 2):
            mem = Memory(os.path.join(tmp, f"mem{n}.json"))
            result = plan_week(data.members(), lib, data.inventory(), mem, seed=2026,
                               adapter=adapter_from_env(force_model=True))
            fingerprints.append(result["plan"].fingerprint())
            print(f"  第{n}遍：{result['adapter']} · 违反数={len(result['violations'])} "
                  f"· 指纹={fingerprints[-1]}")
    ok = len(set(fingerprints)) == 1
    print(f"\n结论：{'同一输入重跑一致（缓存命中）' if ok else '重跑不一致'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
