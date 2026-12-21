# 多智能体 AI 烹饪规划系统

给一家人「这周吃什么」的大脑：输入冰箱里有什么、几口人吃、忌口/过敏、预算、每顿能花多久，
输出 **一周菜单 + 采购清单 + 每道菜的做法参数**。

这是群里冻结的那版设计的可运行实现，落地的几件事：

1. **编排走显式状态机（FSM）**，不走自由对话——每轮是显式状态，可复现、可验收。
2. **生成与检查分离**：`checker` 是唯一守门人，只读【最终菜单】+【同一份约束数据】，
   不认识任何 agent、不听它们自述；评审 agent 只负责念红灯并决定退回。
3. **菜谱参数化**：每道菜 = 主料 + 调料参数（`salt_g` / `oil_ml` / `spicy`），
   反馈写回的是 **参数 delta**，不是一句备注；断网规则版照样跑得通。
4. **模型层可插拔**：规则版（默认、离线）与联网版共用同一套接口、同一个随机种子；
   接真模型只换「候选生成／口味适配」这一个状态。
5. **一句话就能改约束**：预算、单餐时长、谁对什么过敏、这周别做哪道菜、辣度上限，
   都由解析器落成结构化约束；解析器不改菜单，排菜仍走同一条 FSM。
6. **搜索、抽签、配图、外卖对比**：67 道内置菜谱（另有 AI 现场写的菜），
   按菜名/食材/口味搜；首页「抽一道」按条件随机；每道菜有配图、克数、步骤和
   「自己做 vs 同分量外卖」的账。
7. **份量三档**：标准 1.0× / 大份 1.35× / 管饱 1.7×，食材、成本、热量一起改，
   默认大份。
8. **AI 研究过程可见**：先复述需求，再列实际搜索方向、淘汰理由、专家建议；
   过敏原、时间和预算在服务端硬过滤，模型说了不算。

## 跑起来

```powershell
cd cooking-planner
py -m mealplan.demo        # 验收演示：四个瞬间 + 可复现性，结果落 outputs/demo_result.json
py -m mealplan.server      # 本机 Web 演示 → http://127.0.0.1:8017
```

演示只用标准库；Web 服务需要 `fastapi / uvicorn / pydantic`（见 `requirements.txt`，本机已装）。

## 联网模型版（真调用）

默认是离线规则版。要接真模型（OpenAI 兼容接口，默认 DeepSeek），只配环境变量，
**不要把 key 写进代码或仓库**：

```powershell
$env:MEALPLAN_ADAPTER   = "model"
$env:MEALPLAN_MODEL_API_KEY = "..."          # 必需
$env:MEALPLAN_MODEL_NAME     = "deepseek-chat"
$env:MEALPLAN_MODEL_BASE_URL = "https://api.deepseek.com"

py -m mealplan.demo --model                   # 走模型跑完整条验收
py tools\model_probe.py                       # 真联网探针：调用/改动/缓存/重跑
py -m mealplan.server                         # 服务自动识别 key，/api/adapter 可查
```

手边没有现成环境变量时，可以走本机安全录入（key 不在屏幕上回显、不进聊天）：

```powershell
powershell -ExecutionPolicy Bypass -File tools\set_model_key.ps1
```

脚本把 key 写进当前用户的 `MEALPLAN_MODEL_API_KEY`，停掉旧的 8017 python 进程，
用新环境重启服务，再用 `/api/adapter/probe` 真发一次 1-token 请求确认 key 可用。
也可以把 `MEALPLAN_MODEL_API_KEY=...` 放进 `cooking-planner\.env.local`（已 gitignore）。

模型只负责「候选生成／口味适配」这一格：给每道菜一组 `salt_g / oil_ml / spicy`。
菜单选择、过敏、预算、单餐时长、辣度上限仍由显式 FSM + 独立 checker 管，模型说了不算。

* **可复现**：同一 prompt + 种子 + 模型名的响应落 `outputs/model_cache/`，重跑直接回放；
* **可回落**：缺 key、超时、5xx、坏 JSON、未知菜 id 都抛 `ModelUnavailable`，
  orchestrator 回落规则版，原因写进 `adapter` 轮次留痕；
* **可验活**：`GET /api/adapter/probe` 用一次 1-token 请求报告 `ok / invalid_key / unreachable`，
  结果缓存 60 秒，不把 key 回显给页面；
* **可离线验收**：`py tools\test_model_adapter.py`（假 OpenAI 端点，10 项，不打真网络）。

## 几个台上看得见的瞬间

| 瞬间 | 是怎么真的发生的 |
|---|---|
| ① 花生过敏被抓、当场重排 | 创意排布先出菜单 → 独立 `checker` 报 6 处红灯（过敏原×2、超预算、超时×2、老人小孩×1）→ 记一轮退回 → 重排后 checker 违反数 = 0 |
| ② 临期食材优先 | 库存 agent 报「嫩豆腐 剩 1 天」，菜单里麻婆豆腐排在第 1 天午 |
| ③ 勾掉一道菜，采购清单跟着少 | 采购行带来源菜边，勾掉一道菜 = 删边：整行消失 + 某行少一个来源 |
| ④ 一句「太咸」→ 真改参数 | 反馈写回成员长期记忆的是 `salt_g` 的 delta，重排后同一道菜参数已变 |
| ⑤ 一句人话 → 结构化约束 | 输入「预算压到 100，这周别做麻婆豆腐，全家不吃辣」→ 三条约束落盘 → 首轮 checker 报 14 处红灯 → 重排后归零；麻婆豆腐消失，其它菜只降辣度参数、不换菜 |
| ⑥ 改家庭档案 → 约束当场生效 | 页面上改某个人的过敏原、周预算、单餐时长，保存即重排；例如给爷爷勾上「甲壳类过敏」，含虾仁的扬州炒饭从终稿消失，checker 仍为 0 |

## 验收口径（都是机器判的）

```powershell
py -m mealplan.demo
```

* **硬约束不违反**：终稿过一次独立 `checker`，违反数 = 0。
* **返工轮次可复现**：固定输入 + 固定种子跑两遍，轮次序列与终稿指纹完全一致。
* **页面真的能用**：`py tools\smoke_api.py` 跑 HTTP 冒烟（含三句自然语言调整与一句拒收）；`py tools\ui_e2e.py` 用无头浏览器点「保存并重排」和「发送」。
* **首页新功能**：`py tools\ui_portion_smoke.py` 验份量切换、详情、搜索、图片和 390px 窄屏；
  `py tools\ui_ai_smoke.py` 验 AI 过程面板和过敏原/30 分钟硬过滤。
* **解析器单测**：`py tools\test_nlu.py`。

## 目录

```
mealplan/
  models.py        数据模型（参数化菜谱 / 约束 / 菜单 / 违规 / 轮次 / 采购行）
  data.py          种子数据：一家四口、37 道参数化菜谱、冰箱库存
  extra_recipes.py 扩菜谱：30 道硬菜/汤/主食/凉菜，总计 67 道内置
  library.py       搜索、份量换算、外卖对比、随机抽菜、AI 新菜落盘
  scout.py         AI 研究员：找菜/写新菜/专家分析/过程留痕
  memory.py        成员长期记忆：反馈 → 调料参数 delta（落盘）
  agents.py        六个 agent 模块，各有输入输出契约
  checker.py       唯一守门人：只读菜单 + 约束，独立实现
  shopping.py      菜单 → 采购清单（每行带 source_dishes 边）
  orchestrator.py  显式状态机：收集约束 → 生成候选 → 排菜单 → 评审 → 过/退
  adapters.py      模型层：规则版 / 联网版（同一接口、同一种子）
  store.py         SQLite 落盘：方案 / 轮次 / 违规 / 菜单 / 采购 / 反馈
  config.py        家庭档案：成员忌口 / 周预算 / 单餐时长（页面可改，落 outputs/config.json）
  requests.py      自然语言 → 结构化约束（规则版解析，没听懂的原样交回）
  server.py        FastAPI：/api/plan /api/config /api/chat /api/state /api/check /api/toggle /api/feedback
                   /api/library /api/dish /api/random /api/ask /api/adapter/probe
  web/index.html   本机演示页：搜索 + 抽签 + 份量 + 配图 + AI 研究过程 + 菜单 + 采购清单
  demo.py          验收演示（五个瞬间 + 可复现性）
```

## 还没做的

真实下单/支付、拍照认食材、多家庭、实时外卖比价（当前外卖价是配方里的参考价）。
菜品配图来自公开图片搜索的缩略图，来源页记在 `mealplan/web/img/credits.json`。

## 许可证

本项目原创代码以 MIT 许可证发布，详见 LICENSE。第三方材料（如图片和依赖）遵循其各自的许可或授权，不因本项目许可证而重新授权。
