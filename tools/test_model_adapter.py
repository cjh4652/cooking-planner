"""联网 adapter 的离线验收：假 OpenAI 兼容端点，不打真网络。

跑法（cwd = cooking-planner）：
    py tools\\test_model_adapter.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mealplan.adapters import ModelAdapter, ModelUnavailable  # noqa: E402
from mealplan.data import members, recipes  # noqa: E402
from mealplan.memory import Memory  # noqa: E402
from mealplan.orchestrator import plan_week  # noqa: E402


class FakeHandler(BaseHTTPRequestHandler):
    server_version = "FakeOpenAI/1.0"
    response_text = ""
    status = 200
    calls = 0

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        type(self).calls += 1
        if type(self).status >= 400:
            body = json.dumps({"error": {"message": "boom"}}).encode()
            self.send_response(type(self).status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({
            "model": "fake-model",
            "choices": [{"message": {"role": "assistant",
                                     "content": type(self).response_text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _dish_payload():
    return {
        "dishes": [
            {"id": r.id,
             "seasonings": {
                 "salt_g": round(float(r.seasonings["salt_g"]) - 0.5, 2),
                 "oil_ml": r.seasonings["oil_ml"],
                 "spicy": r.seasonings["spicy"],
             },
             "reason": "全家减盐"}
            for r in recipes()
        ]
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    FakeHandler.response_text = "```json\n" + json.dumps(_dish_payload(), ensure_ascii=False) + "\n```"
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_address[1]}"
    passed = []

    with tempfile.TemporaryDirectory() as tmp:
        lib = recipes()
        delta = {"salt_g": -1.0}

        first = ModelAdapter(endpoint=endpoint, api_key="test-key",
                             model="fake-model", timeout=5, cache_dir=tmp)
        out1 = first.generate(lib, delta, seed=7)
        assert len(out1) == len(lib)
        # 模型返回的是「本周最终值」，不是再叠一次 delta；它已经看到了 household_delta。
        assert all(r.seasonings["salt_g"] == round(float(base.seasonings["salt_g"]) - 0.5, 2)
                   for r, base in zip(out1, lib))
        assert first.last_call["cache"] == "miss", first.last_call
        assert first.last_call["covered"] == len(lib), first.last_call
        assert FakeHandler.calls == 1
        passed.append("首调：解析 fenced JSON、按 delta 合并、真实发出 1 次请求")

        second = ModelAdapter(endpoint=endpoint, api_key="test-key",
                              model="fake-model", timeout=5, cache_dir=tmp)
        out2 = second.generate(lib, delta, seed=7)
        assert second.last_call["cache"] == "hit", second.last_call
        assert FakeHandler.calls == 1, FakeHandler.calls
        assert [r.seasonings for r in out2] == [r.seasonings for r in out1]
        passed.append("同 prompt+种子：磁盘缓存命中，第二次不发请求，参数逐字一致")

        changing = ModelAdapter(endpoint=endpoint, api_key="test-key",
                                model="fake-model", timeout=5, cache_dir=tmp)
        changing.generate(lib, delta, seed=8)
        assert FakeHandler.calls == 2, FakeHandler.calls
        passed.append("换种子：新请求，不复用上一份缓存")

        FakeHandler.response_text = "这不是 JSON"
        with tempfile.TemporaryDirectory() as bad_tmp:
            bad = ModelAdapter(endpoint=endpoint, api_key="test-key",
                               model="fake-model", timeout=5, cache_dir=bad_tmp)
            try:
                bad.generate(lib, delta, seed=9)
            except ModelUnavailable as exc:
                assert "JSON" in str(exc)
            else:
                raise AssertionError("坏响应没有触发 ModelUnavailable")
        passed.append("坏响应：明确抛 ModelUnavailable，不吞错")

        FakeHandler.response_text = json.dumps(
            {"dishes": [{"id": "not_a_dish", "seasonings": {"salt_g": 1}}]},
            ensure_ascii=False,
        )
        with tempfile.TemporaryDirectory() as id_tmp:
            stranger = ModelAdapter(endpoint=endpoint, api_key="test-key",
                                    model="fake-model", timeout=5, cache_dir=id_tmp)
            try:
                stranger.generate(lib, delta, seed=11)
            except ModelUnavailable as exc:
                assert "dish id" in str(exc), exc
            else:
                raise AssertionError("全是不认识的 dish id 时应回落")
        passed.append("未知 dish id：不冒充模型结果，明确回落")

        FakeHandler.status = 500
        with tempfile.TemporaryDirectory() as err_tmp:
            broken = ModelAdapter(endpoint=endpoint, api_key="test-key",
                                  model="fake-model", timeout=5, cache_dir=err_tmp)
            before = FakeHandler.calls
            try:
                broken.generate(lib, delta, seed=10)
            except ModelUnavailable as exc:
                assert "HTTP 500" in str(exc), exc
            else:
                raise AssertionError("500 没有触发 ModelUnavailable")
            assert FakeHandler.calls == before + 2, "5xx 应只重试一次"
        FakeHandler.status = 200
        FakeHandler.response_text = json.dumps(_dish_payload(), ensure_ascii=False)
        passed.append("HTTP 500：重试一次后回落 ModelUnavailable")

        no_key = ModelAdapter(endpoint=endpoint, api_key="", model="fake-model", timeout=5,
                              cache_dir=tmp)
        no_key.api_key = ""
        try:
            no_key.generate(lib, delta, seed=7)
        except ModelUnavailable as exc:
            assert "MEALPLAN_MODEL_API_KEY" in str(exc)
        else:
            raise AssertionError("缺 key 没有触发 ModelUnavailable")
        passed.append("缺 key：明确回落，不假装调用过")

        FakeHandler.status = 401
        revoked = ModelAdapter(endpoint=endpoint, api_key="revoked-key",
                               model="fake-model", timeout=5, cache_dir=tmp)
        verdict = revoked.probe()
        assert verdict["ok"] is False and verdict["status"] == "invalid_key", verdict
        assert "revoked-key" not in json.dumps(verdict, ensure_ascii=False)
        passed.append("探针 401：明确报 key 失效，且不回显 key")

        FakeHandler.status = 200
        healthy = ModelAdapter(endpoint=endpoint, api_key="test-key",
                               model="fake-model", timeout=5, cache_dir=tmp)
        verdict = healthy.probe()
        assert verdict["ok"] is True and verdict["status"] == "ok", verdict
        passed.append("探针 200：报告模型可用")

        dead = ModelAdapter(endpoint="http://127.0.0.1:9", api_key="test-key",
                            model="fake-model", timeout=1, cache_dir=tmp)
        mem = Memory(os.path.join(tmp, "mem.json"))
        result = plan_week(members(), lib, [], mem, seed=7, adapter=dead)
        assert result["adapter_kind"] == "rule"
        assert "回落规则版" in result["adapter"], result["adapter"]
        assert result["rounds"], "回落以后仍然要跑完整条 FSM"
        passed.append("端点不可达：orchestrator 回落规则版，并把原因写进 adapter 留痕")

    server.shutdown()
    server.server_close()

    print("联网 adapter 离线验收")
    for line in passed:
        print(f"  ✓ {line}")
    print(f"共 {len(passed)} 项，全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
