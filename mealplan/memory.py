"""成员长期记忆：口味反馈写回的是「调料参数 delta」，不是一句备注。

「太咸」= 一次对 salt_g 的真实减量，可留痕、可回放；断网规则版照样跑得通。
"""

from __future__ import annotations

import json
import os
from collections import defaultdict

from .models import SEASONING_FEEDBACK, Feedback


class Memory:
    def __init__(self, path: str):
        self.path = path
        self.data: dict = {"members": {}}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                self.data = json.load(fh)
        self.data.setdefault("members", {})

    # -- 读 ------------------------------------------------------------------ #
    def member(self, member_id: str) -> dict:
        return self.data["members"].setdefault(
            member_id, {"seasoning_delta": {}, "history": []}
        )

    def seasoning_delta(self, member_id: str) -> dict[str, float]:
        return dict(self.member(member_id).get("seasoning_delta", {}))

    def household_delta(self, member_ids) -> dict[str, float]:
        """全家的调料 delta 叠加（一家人吃同一锅）。"""
        total: dict[str, float] = defaultdict(float)
        for mid in member_ids:
            for k, v in self.seasoning_delta(mid).items():
                total[k] += v
        return {k: round(v, 2) for k, v in total.items()}

    # -- 写 ------------------------------------------------------------------ #
    def record_feedback(self, fb: Feedback) -> dict[str, float]:
        delta = SEASONING_FEEDBACK.get(fb.kind)
        if not delta:
            raise ValueError(f"未知反馈：{fb.kind}")
        m = self.member(fb.member_id)
        for k, d in delta.items():
            m["seasoning_delta"][k] = round(m["seasoning_delta"].get(k, 0.0) + d, 2)
        m["history"].append({"dish_id": fb.dish_id, "kind": fb.kind, "delta": delta})
        self.save()
        return dict(delta)

    def save(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
