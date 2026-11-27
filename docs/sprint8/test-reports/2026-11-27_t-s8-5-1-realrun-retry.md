# 批次 5 重跑尝试记录（2026-11-27，三次）

> **授权**：Maria「授权」（2026-11-22，针对我在前一轮提出的「重跑 1301.3342、计划压到 3–4 步」）。
> **结论先行**：**`AC-S8-24` 仍未达成**。但三次尝试各自把失败点往前推进了一层，其中两条证据对批次 6 的修复是**正面**的。
> **靶**：`1301.3342` Barnes-Hut-SNE（与 2026-11-18 同一篇）。

---

## 0. 环境前置（与 11-18 的差异）

| 项 | 11-18 | 11-27 |
|---|---|---|
| LLM 端点 | `inference-api.nvidia.com`（`azure/openai/gpt-5.4`） | **换**：`newapi.sufe.edu.cn/v1`（Maria 提供） |
| 可用模型 | — | `deepseek-v4.1-flash` / `deepseek-v4-flash` / `qwen3.8-27b`（+2 个 embedding/rerank） |
| `LLM_REQUEST_TIMEOUT` | 60s（写死） | **300s**（改为 env 可覆盖，`fa0a9a5`） |
| `DEFAULT_LLM_MAX_TOKENS` | 8192 | **16000**（改为 env 可覆盖，`1fc8b63`） |

⚠ **端点没有 GPT-OSS**（Maria 提到「服务器上部署了 GPT OSS」，但这台 newapi 的模型表里没有；三个聊天模型里**只有 `deepseek-v4.1-flash` 会调工具**）。
⚠ 首次重试时旧 key 已失效（`401 token_not_found_in_db`），换新 key 后才通。

---

## 1. 三次尝试

| # | 阶段 | 结果 | 耗时 |
|---|---|---|---|
| 1 | start | **失败**：20 分钟内反复 `LLM call attempt 1/4 failed: Request timed out`，实质零进展 | 20 min（人工 kill） |
| 2 | start → approve | start 成功（14 步计划，全部声明 `estimated_minutes`）→ approve 跑到 interrupt#2 | start 34 min / approve **2h15m** |
| 3 | start | 成功（17 步计划）→ 我发起 `revise_plan` 压规模 → **revise 卡住 30 分钟无返回** | start 14 min / revise 30 min（人工 kill） |

### 尝试 1 的归因
端点健康（`/models` 0.2s）但**单次生成 >60s**，而 `LLM_REQUEST_TIMEOUT` 写死 60s、无 env 覆盖 ⇒ 全部调用在重试里空转。

### 尝试 2 的结果（**最有价值的一次**）
```
step_reconciliation: planned=14  planned_actionable=14  executed=14  completed=1
attribution_unavailable = false
run_ledger: 14 步 · code_fingerprint=d36f41bd097ae2da · artifacts_code_fingerprint 同值
conclusion.level = 失败   success = False   report_path = None
degraded_nodes = ['coding']
```

- 🔴 **对账归口（`D-S8-03①`）实测生效**：11-18 那次记的是 **0/14**，这次 **14/14 条命令全部归到计划步骤上**；`attribution_unavailable` 也从 True 变 False。
- 🔴 **`run_ledger` 与 `code_fingerprint` 都真的落盘了**（14 条明细 + 指纹）。
- 只有 **1 步成功**（`pip install`），其余 13 步报「文件路径错误」——因为 **`coding` 没有产出任何代码文件**。

**coding 为什么空**（日志原文）：
```
[coding] tool write_code_file error: path Field required / content Field required, input_value={}
LLM call attempt 1/4 failed: Invalid json output:
[coding] 未产出代码文件，标记 degraded
```

**模型层探针（决定性）**：

| 模型 | `max_tokens` | 结果 |
|---|---|---|
| `deepseek-v4.1-flash` | 400 | `content` **长度 0**，`finish=length`（推理吃光预算） |
| `deepseek-v4.1-flash` | **8000** | ✅ 工具调用参数完整，`content` **10936 字符** |
| `deepseek-v4.1-flash` | 16000 | ✅ 工具调用，`content` 11161 字符（推理 token 4250） |
| `deepseek-v4-flash` | 3000 | ❌ `tool_calls=0`（纯文本模型，不调工具） |
| `qwen3.8-27b` | — | ❌ 超时 |

⇒ **失败是模型预算问题，不是批次 6 的产品逻辑**：推理型模型先烧 reasoning token，8192 时写不完代码文件 ⇒ 工具参数为空。

### 尝试 3 的归因（新缺陷线索）
start 成功给出 **17 步 / 声明 126 分钟**的计划，但含三处本机不可能完成的步骤：`g++ --version` + 编译 C++ 核心、下载 **NORB**、以及 20000/70000/60000 点规模。

我发起 `revise_plan` 压规模（要求：纯 numpy、去掉 C++ 编译与 NORB、N≤5000、6–8 步、每步 ≤10 分钟）。
**revise 卡住 30 分钟**：CPU 仅 5s、证据文件零更新、`run_meta.history` 无该阶段记录；同时段端点探针健康（`chat 0.58s`）。

🔴 **与 `D-S8-04` 是同一症状**（11-18 那次也是 `revise_plan` 卡 15 分钟无返回）。而且这暴露出一个**射程问题**：
批次 6 的 watchdog（`T-S8-6-2`）落在 `app.py` 的 `GraphController` + `_THREAD_WORKERS`，**脚本化驱动 `graph.invoke()` 直接绕过它** ⇒ **脚本入口没有上界保护**。
（`D-S8-04` 的根因本来就未定位，这次又复现一次，可作为一个新的复现样本。）

---

## 2. 结论（如实）

| 项 | 状态 |
|---|---|
| `AC-S8-24`（端到端真值：判出具体一档且不是失败） | ❌ **未达成** |
| `AC-S8-25`（护栏真值） | ⏸ 未取证（同上） |
| 对账归口（`D-S8-03①`） | ✅ **实测生效**（0/14 → 14/14，`attribution_unavailable` True→False） |
| `run_ledger` / 代码指纹 | ✅ 落盘且自洽 |
| 判定语义 | ✅ 未受污染（档位=失败是执行真失败，不是对账误判） |
| `coding` 环节 | ❌ 模型预算不足导致零产出（**外部依赖，非本仓库缺陷**） |

**不得表述为**：「批次 6 修好了真跑」——**没有**。批次 6 的修复在**归口与台账**这一层被实测证实有效；真跑失败卡在**模型能力/端点**与**计划规模**两个外部因素上。

---

## 3. 建议（下次窗口）

1. 🔴 **换靶**：`AC-S8-24` 只要求「判出具体一档且不是失败」，**不要求是 Barnes-Hut-SNE**。选一篇数据小、无需编译、CPU 几分钟能跑完的论文，比在这篇上反复压规模更省时间。
2. **不要再靠 `revise_plan` 压规模**——该路径本身会卡（`D-S8-04` 症状复现，脚本入口无 watchdog）。要么在 `start` 前把约束写进用户输入，要么直接接受系统给的计划（哪怕偏大），用「执行侧失败」来验证判定链路。
3. **模型侧**：`deepseek-v4.1-flash` 必须先给足预算（≥16000）；若要稳定做工具调用，建议让服务器再暴露一个支持 function calling 的非推理模型。
4. **脚本入口的上界保护**（watchdog 只覆盖 UI）登记为待办，与 `D-S8-04` 根因一并处理。

---

## 4. 证据文件

- `workspace/_s8_smoke/run.db`（三次 thread）
- `workspace/_s8_smoke/evidence/state_after_start.json` / `state_after_approve.json` / `interrupt1_payload.json` / `interrupt2_payload.json`
- `workspace/_s8_smoke/run_meta.json`
- 环境适配提交：`fa0a9a5`（超时）、`1fc8b63`（max_tokens）

---

## 5. 尝试 4：小靶约束（2026-11-27 08:27–09:11）—— **卡在编码环节**

### 怎么把计划压小的（这条经验可复用）
`revise_plan` 会卡（见尝试 3），所以改用**规划前置注入**：`real_run.py start --feedback "..."`，把约束写进 `state["_planning_user_feedback"]`（规划节点在 `planning.py:538` 直接读它）。
约束只限**规模与手段**，**不碰成功标准**（避免撞 `R-S8-02`「规划把及格线画低」）。

### 结果：计划完美，编码零产出

计划（6 步 / 10–12 分钟，全部声明 `estimated_minutes`）：

| # | 步骤 | 声明 |
|---|---|---|
| 0 | `pip install numpy scikit-learn matplotlib` | 2 min |
| 1–3 | digits 上 θ=0.5 / 1.0 / 0（精确基线），250 迭代 | 各 2 min |
| 4 | iris 上 θ=0.5 | 1 min |
| 5 | 汇总 + 画 θ 权衡图 | 1 min |

成功标准由模型**自己按小规模写**（1-NN 误差接近 / θ 增大质量下降 / 散点有簇结构），未被人工干预。

🔴 **但编码环节 60 分钟内零产出**：`workspace/1301.3342` 下**没有任何新文件**（递归现查，排除 `.venv`）。日志只有反复的：

```
LLM call attempt 1/4 failed: Request timed out.
```

同期端点**其它路径健康**（`/models` 0.24s、`chat` 4.5s）⇒ **不是端点挂了，是 coding 的大提示词（system + 计划 + 论文分析 + 上下文）在 300s 内跑不完**，4 次重试 = 20 分钟，两轮就是 40 分钟。

### 归因（与尝试 2 合起来看）
- 尝试 2 证明：**给足 `max_tokens` 时，`deepseek-v4.1-flash` 能正确发出 `write_code_file` 工具调用**（content 10936 字符）；
- 尝试 4 证明：**给足超时也没用** —— 大提示词下这个模型生成太慢，300s 不够；
- 另两个模型不可用：`deepseek-v4-flash` 不调工具（`tool_calls=0`），`qwen3.8-27b` 超时。

⇒ **`AC-S8-24` 被 LLM 端点能力阻塞**，不是本仓库缺陷。要么服务器侧提供一个能扛 coding 提示词的工具型模型（或她提到的 GPT-OSS），要么把 coding 提示词改造收敛（属产品改造，需立项）。

---

## 6. 尝试 5（同日 21:10–22:00，重试）—— **端点窗口式可用**

- 21:10 探针：`chat` **3.6s / 2.9s**（健康）；
- 21:10 start → 21:23 完成（6 步计划，同样干净，只需 2 个脚本）；
- 21:23 approve → **30 分钟零产出**（`workspace/1301.3342/code` 无任何新文件；`outputs/` 里 14 个文件是 04:46–04:52 的上一轮遗留）；
- 22:00 **杀掉进程后**（无并发）连测：`/models` ×3 全部 **15.1s `RemoteDisconnected`**，`chat` 同样 15.1s 断开。

🔴 **关键判据**：`/models` **不调用任何模型**，它也在 15.1s 被断开 ⇒ **不是模型慢、不是提示词大、不是并发抢占，是网关在掉连接**。
`D-S8-04` 那晚"卡 15 分钟"的形态，与这个 15 秒断连是否同源**仍未定**，但两者都表现为"等不到响应"。

### 结论
端点在**窗口式**可用（好时 3s、坏时全断）。一次完整真跑需要 30–60 分钟、几十次调用，而当天 5 次尝试**没有一次窗口够长**。
⇒ 在端点稳定前，继续重试等于赌运气。可行做法：写"等窗口"启动器（连续 5 分钟健康再开跑），或把 `AC-S8-24` 标为**受环境阻塞**并保留代码层证据。


