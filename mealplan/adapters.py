"""模型层：可插拔。规则版（默认、离线）与联网版共用同一套接口与同一个随机种子。

联网版走 OpenAI 兼容的 ``/chat/completions``（默认 DeepSeek），只负责
「候选生成／口味适配」这一格：给每道菜一个本周的 salt_g / oil_ml / spicy。
硬约束仍由独立 checker 守门，模型说好不算数。

配置只从环境变量读，不把 key 写进代码或仓库：

    MEALPLAN_MODEL_API_KEY   必填（也接受 DEEPSEEK_API_KEY / OPENAI_API_KEY）
    MEALPLAN_MODEL_BASE_URL  默认 https://api.deepseek.com
    MEALPLAN_MODEL_NAME      默认 deepseek-chat
    MEALPLAN_MODEL_CACHE     默认 <project>/outputs/model_cache

同一个 prompt + 种子 + 模型名会落一份磁盘缓存。模型本身不保证逐字复现，
缓存保证同一输入重跑时拿到同一份参数，验收口径才不是空话。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import replace

from .models import Constraints, Recipe

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
KEY_ENV_NAMES = ("MEALPLAN_MODEL_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")
SEASONING_KEYS = ("salt_g", "oil_ml", "spicy")
SEASONING_RANGES = {"salt_g": (0.0, 8.0), "oil_ml": (0.0, 40.0), "spicy": (0.0, 5.0)}


def _load_local_env() -> None:
    """可选的本机 key 文件：<project>/.env.local，只认上面三个变量名。

    文件不存在就跳过；已有环境变量优先，文件里的值只补空缺。
    key 只留在本机，不进代码、不进日志。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, ".env.local")
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                name = name.strip()
                value = value.strip().strip('"').strip("'")
                if name in KEY_ENV_NAMES and value and not os.environ.get(name):
                    os.environ[name] = value
    except OSError:
        pass

    # Windows 的 setx / SetEnvironmentVariable('User') 只写注册表，不会回到
    # 已经开着的终端或父进程。这里补读一次 HKCU\Environment，保证从任何
    # 入口（PyCharm、计划任务、手动 py）启动都能拿到同一个 key。
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                for name in KEY_ENV_NAMES:
                    if os.environ.get(name):
                        continue
                    try:
                        value, _kind = winreg.QueryValueEx(key, name)
                    except OSError:
                        continue
                    value = str(value).strip()
                    if value:
                        os.environ[name] = value
        except OSError:
            pass


_load_local_env()


class ModelUnavailable(RuntimeError):
    """模型这一格不可用：orchestrator 会回落规则版，并把原因写进轮次留痕。"""


class RuleAdapter:
    kind = "rule"
    label = "规则版（离线）"

    def generate(self, lib: list[Recipe], household_delta: dict[str, float],
                 seed: int, constraints: Constraints | None = None) -> list[Recipe]:
        return [r.apply_seasoning_delta(household_delta) for r in lib]


class ModelAdapter:
    kind = "model"

    def __init__(self, endpoint: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float = 60.0,
                 cache_dir: str | None = None):
        self.endpoint = endpoint or os.environ.get("MEALPLAN_MODEL_BASE_URL") or DEFAULT_BASE_URL
        self.api_key = api_key or _first_env(KEY_ENV_NAMES)
        self.model = model or os.environ.get("MEALPLAN_MODEL_NAME") or DEFAULT_MODEL
        self.timeout = float(timeout)
        self.cache_dir = cache_dir or os.environ.get("MEALPLAN_MODEL_CACHE") or _default_cache_dir()
        self.last_call: dict | None = None

    @property
    def label(self) -> str:
        return f"联网模型版（{self.model}）"

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def describe(self) -> str:
        """给轮次留痕用的一句话，不暴露 key。"""
        info = self.last_call or {}
        changed = info.get("changed", 0)
        covered = info.get("covered", 0)
        if info.get("cache") == "hit":
            return f"{self.label}·缓存命中·覆盖 {covered} 道"
        seconds = info.get("latency_ms", 0) / 1000.0
        return f"{self.label}·实调 {seconds:.1f}s·覆盖 {covered} 道·偏离规则 {changed} 道"

    def probe(self) -> dict:
        """用一次最小请求确认 key 现在还能不能用；不抛异常，不泄露 key。"""
        if not self.api_key:
            return {"ok": False, "status": "missing_key",
                    "detail": "未配置 MEALPLAN_MODEL_API_KEY"}

        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "ping"}],
            "temperature": 0,
            "max_tokens": 1,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        started = time.time()
        req = urllib.request.Request(_chat_url(self.endpoint), data=body,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, 20.0)) as resp:
                resp.read()
            return {
                "ok": True,
                "status": "ok",
                "latency_ms": int((time.time() - started) * 1000),
                "detail": f"{self.model} 可用",
            }
        except urllib.error.HTTPError as exc:
            code = exc.code
            status = "invalid_key" if code in (401, 403) else "http_error"
            return {
                "ok": False,
                "status": status,
                "http_status": code,
                "detail": _read_error_body(exc),
            }
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {
                "ok": False,
                "status": "unreachable",
                "detail": f"{type(exc).__name__}: {exc}",
            }
        except (ValueError, KeyError, IndexError) as exc:
            return {
                "ok": False,
                "status": "bad_response",
                "detail": f"{type(exc).__name__}: {exc}",
            }

    def chat_json(self, system: str, user: str, seed: int = 0,
                  max_tokens: int = 2400, temperature: float = 0.4,
                  timeout: float | None = None) -> dict:
        """公开的 JSON 对话入口：给「找菜 / 编新菜 / 专家分析」用。

        与口味适配共用同一个 OpenAI 兼容端点；失败一律抛 ModelUnavailable，
        由调用方决定回落到本地的哪一套。
        """
        if not self.api_key:
            raise ModelUnavailable("未配置模型 key")
        content, _meta = self._chat_messages(
            [{"role": "system", "content": system},
             {"role": "user", "content": user}],
            seed=seed, max_tokens=max_tokens, temperature=temperature,
            timeout=timeout or self.timeout,
        )
        try:
            return _extract_json(content)
        except ValueError as exc:
            raise ModelUnavailable(f"模型没给出可解析的 JSON：{exc}") from None

    # ------------------------------------------------------------------ #
    def generate(self, lib: list[Recipe], household_delta: dict[str, float],
                 seed: int, constraints: Constraints | None = None) -> list[Recipe]:
        if not self.api_key:
            raise ModelUnavailable(
                "未配 MEALPLAN_MODEL_API_KEY：候选生成/口味适配这一格回落规则版"
            )

        prompt = _build_prompt(lib, household_delta, seed, constraints)
        cache_path = os.path.join(self.cache_dir, _cache_key(prompt, self.model, seed) + ".json")
        content, meta = _load_cache(cache_path)
        if content is None:
            content, meta = self._chat(prompt, seed)
            meta["cache"] = "miss"
            _save_cache(cache_path, {
                "model": self.model,
                "endpoint": _chat_url(self.endpoint),
                "prompt_sha256": _sha256(prompt),
                "content": content,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            })
        else:
            meta["cache"] = "hit"
            meta["latency_ms"] = 0

        candidates, changed, covered = _apply_model_output(lib, household_delta, content)
        meta["changed"] = changed
        meta["covered"] = covered
        self.last_call = meta
        return candidates

    # ------------------------------------------------------------------ #
    def _chat(self, prompt: str, seed: int) -> tuple[str, dict]:
        return self._chat_messages(
            [{"role": "system",
              "content": "你是家庭菜谱的口味适配助手。只输出 JSON，不要解释，不要 markdown。"},
             {"role": "user", "content": prompt}],
            seed=seed, max_tokens=2400, temperature=0,
        )

    def _chat_messages(self, messages: list[dict], seed: int = 0,
                       max_tokens: int = 2400, temperature: float = 0,
                       timeout: float | None = None) -> tuple[str, dict]:
        url = _chat_url(self.endpoint)
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "seed": int(seed),
            "max_tokens": int(max_tokens),
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        last_error = ""
        for attempt in (1, 2):
            started = time.time()
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                data = json.loads(raw)
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage") or {}
                return content, {
                    "model": data.get("model") or self.model,
                    "endpoint": url,
                    "latency_ms": int((time.time() - started) * 1000),
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                }
            except urllib.error.HTTPError as exc:
                detail = _read_error_body(exc)
                last_error = f"HTTP {exc.code}: {detail}"
                if (exc.code in (408, 429) or exc.code >= 500) and attempt == 1:
                    time.sleep(1.5)
                    continue
                break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt == 1:
                    time.sleep(1.5)
                    continue
                break
            except (ValueError, KeyError, IndexError) as exc:
                last_error = f"响应格式不对：{type(exc).__name__}: {exc}"
                break

        raise ModelUnavailable(f"模型调用失败（{last_error[:180]}）")


# --------------------------------------------------------------------------- #
# 选择与配置
# --------------------------------------------------------------------------- #
def make_adapter(kind: str = "rule", endpoint: str | None = None, **kwargs):
    if kind == "model":
        return ModelAdapter(endpoint=endpoint, **kwargs)
    return RuleAdapter()


def adapter_from_env(force_model: bool = False):
    """MEALPLAN_ADAPTER=model 或存在 key 时走联网版；否则规则版。"""
    kind = os.environ.get("MEALPLAN_ADAPTER", "").strip().lower()
    if force_model:
        kind = "model"
    if not kind:
        kind = "model" if _first_env(KEY_ENV_NAMES) else "rule"
    return make_adapter(kind, os.environ.get("MEALPLAN_MODEL_BASE_URL"))


# --------------------------------------------------------------------------- #
# prompt / 解析 / 缓存
# --------------------------------------------------------------------------- #
def _build_prompt(lib: list[Recipe], household_delta: dict[str, float],
                  seed: int, constraints: Constraints | None) -> str:
    dishes = [
        {
            "id": r.id,
            "name": r.name,
            "base_seasonings": r.seasonings,
            "minutes": r.minutes,
            "tags": list(r.tags),
            "allergens": sorted(r.allergens()),
        }
        for r in lib
    ]
    payload = {
        "task": "按全家长期口味 delta，为每道菜给出本周建议调料值。",
        "seed": int(seed),
        "household_delta": household_delta,
        "max_spicy": constraints.max_spicy if constraints else None,
        "rules": [
            "只使用给出的 dish id，不要新增菜",
            "只改 salt_g / oil_ml / spicy，范围分别 0-8 / 0-40 / 0-5",
            "household_delta 是长期偏好：正数表示要加，负数表示要减；不要过度修正",
            "spicy 不得超过 max_spicy",
            "输出一个 JSON 对象：{\"dishes\":[{\"id\":\"...\",\"seasonings\":{\"salt_g\":4.0,\"oil_ml\":12.0,\"spicy\":1.0},\"reason\":\"不超过20字\"}]}",
            "每道菜都要出现一次；只输出 JSON",
        ],
        "dishes": dishes,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _apply_model_output(lib: list[Recipe], household_delta: dict[str, float],
                        content: str) -> tuple[list[Recipe], int, int]:
    try:
        data = _extract_json(content)
    except ValueError as exc:
        raise ModelUnavailable(f"模型没给出可解析的 JSON：{exc}") from None

    if isinstance(data, dict):
        rows = data.get("dishes") or data.get("candidates") or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    if not isinstance(rows, list) or not rows:
        raise ModelUnavailable("模型返回的 dishes 为空")

    by_id: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id", "")).strip()
        seasonings = row.get("seasonings")
        if rid and isinstance(seasonings, dict):
            by_id[rid] = seasonings
    if not by_id:
        raise ModelUnavailable("模型返回里没有带 id + seasonings 的菜")

    out: list[Recipe] = []
    changed = 0
    covered = 0
    for recipe in lib:
        fallback = recipe.apply_seasoning_delta(household_delta).seasonings
        merged = dict(fallback)
        proposal = by_id.get(recipe.id)
        item_changed = False
        if proposal:
            covered += 1
            for key in SEASONING_KEYS:
                if key not in proposal:
                    continue
                value = _clamp(proposal[key], *SEASONING_RANGES[key])
                if value is None:
                    continue
                if abs(value - float(merged.get(key, 0.0))) > 1e-9:
                    item_changed = True
                merged[key] = value
        changed += 1 if item_changed else 0
        out.append(replace(recipe, seasonings=merged))

    if covered == 0:
        raise ModelUnavailable("模型返回的 dish id 全都不在菜谱库里")
    return out, changed, covered


def _extract_json(text: str):
    if not isinstance(text, str):
        raise ValueError("content 不是字符串")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError(text[:80])
    try:
        return json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(str(exc)) from None


def _clamp(value, low: float, high: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:          # NaN
        return None
    return round(max(low, min(high, number)), 2)


def _chat_url(endpoint: str) -> str:
    url = endpoint.rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def _cache_key(prompt: str, model: str, seed: int) -> str:
    return _sha256(f"{model}\n{seed}\n{prompt}")[:32]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _default_cache_dir() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "outputs", "model_cache")


def _load_cache(path: str) -> tuple[str | None, dict]:
    if not os.path.exists(path):
        return None, {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        content = data.get("content")
        if isinstance(content, str) and content.strip():
            return content, {"model": data.get("model"), "endpoint": data.get("endpoint")}
    except (OSError, ValueError):
        pass
    return None, {}


def _save_cache(path: str, data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass                       # 缓存写不进去不影响本次结果


def _first_env(names: tuple[str, ...]) -> str | None:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _read_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")
        return raw.strip().replace("\n", " ")[:160] or str(exc.reason)
    except Exception:
        return str(exc.reason)
