# 技术架构

本文对应 `master` 的 `511ce2c`。系统是一个本地 Python 应用。Streamlit 负责交互，LangGraph 管理任务流程，SQLite 保存进度，实验文件保存在本机。复现评级的含义见[产品说明](product-design-specification.md)，未实现的改动见[当前待办](TODO.md)。

## 1. 代码入口与数据流

| 要找的逻辑 | 入口 |
| --- | --- |
| 页面切换、工作线程、任务状态与恢复 | [app.py](../app.py) 中的 `GraphController`、`derive_task_status` 和 [ui/pages](../ui/pages) |
| 节点顺序和分支 | [core/graph.py](../core/graph.py) 中的 `build_graph` 与三个 `_route_after_*` 函数 |
| 跨节点数据结构、初始值和默认配置 | [core/state.py](../core/state.py) 与 [config.py](../config.py) |
| 节点内部的模型和工具调用 | [core/react_base.py](../core/react_base.py)、[core/llm_client.py](../core/llm_client.py) 和 [core/tools](../core/tools) |
| 本机命令、虚拟环境和运行结果 | [sandbox/local_venv.py](../sandbox/local_venv.py)、[执行节点](../core/nodes/execution.py) |
| 保存进度和生成报告 | [core/checkpointer.py](../core/checkpointer.py)、[报告节点](../core/nodes/reporting.py) |

```mermaid
flowchart TD
    A[读取论文] --> B[分析论文] --> C[搜索资源和探测环境] --> D[制订并审核计划]
    D -->|修改或换仓库| D
    D -->|批准或仅生成代码| E[编写代码]
    D -->|取消| X[结束]
    E -->|仅生成代码| G[生成报告]
    E -->|完整执行| F[运行实验并核验]
    F -->|可自动修复| E
    F -->|保存本轮结果后重新进入| I{等待用户决定}
    I -->|重新规划| D
    I -->|导出代码| G
    I -->|终止| X
    F -->|完成或降级| G
    G --> X
```

图中的「等待用户决定」发生在 `execution` 内部。编码和执行还可以在工具调用时暂停，索取参数或凭证。报告节点使用已保存的结果生成 Markdown，不再调用模型评价实验。

### 七个节点传递什么

| 节点 | 主要工作与输出 |
| --- | --- |
| [paper_intake](../core/nodes/paper_intake.py) | 通过 DeepXiv 获取题名、摘要、作者、分类和相关链接，写入 `paper_meta` |
| [paper_analysis](../core/nodes/paper_analysis.py) | 阅读相关章节，提取方法、数据集、指标、超参数、硬件要求和论文基准值 `paper_analysis.baseline_results` |
| [resource_scout](../core/nodes/resource_scout.py) | 搜索候选资源、检查链接、浅克隆并分析仓库。候选及选择保存在 `resource_info`，本机探测摘要单独放在 `local_env_facts` |
| [planning](../core/nodes/planning.py) | 把论文事实、可用资源、本机条件和用户反馈整理成 `reproduction_plan`，等待审核 |
| [coding](../core/nodes/coding.py) | 生成或修订 `code_output_dir` 内的代码。记录写入文件和修复说明，下一轮可读上一轮日志 |
| [execution](../core/nodes/execution.py) | 准备环境、运行命令、核对步骤与产物、检查证据、确定评级并写入 `execution_result`。失败时决定是否返回编码阶段 |
| [reporting](../core/nodes/reporting.py) | 检查最终代码、呈现已保存的结论和限制、写入 `report_path` 与 `honesty_audit` |

各节点只返回自己更新的字段。完整字段以 `GlobalState` 和各子类型为准。编码和执行通过状态、文件及修复记录交接，不依赖共享对话历史。

## 2. 模型调用和外部服务

### 配置与密钥

`app.py` 加载项目根目录的 `.env`，再加载用户主目录的 `.env`，均不覆盖已有环境变量。`config.py` 中部分常量在加载这些文件前已经初始化。需要覆盖导入时读取的超时、输出上限或缓存开关时，在启动进程前设置环境变量。

| 配置 | 用途 |
| --- | --- |
| `LLM_BASE_URL`、`LLM_MODEL` | 默认模型服务和模型名。页面可覆盖。部署时明确填写，避免沿用不匹配的默认端点 |
| `LLM_API_KEY` | 表单留空时由 `create_llm` 读取。显式填写的表单值优先，可能进入会话和检查点 |
| `DEEPXIV_TOKEN` | [DeepXiv 封装](../core/tools/deepxiv_tools.py)用于搜索、摘要、章节、全文和网页搜索 |
| `LLM_REQUEST_TIMEOUT`、`DEFAULT_LLM_MAX_TOKENS` | 默认请求超时 300 秒，单次请求的默认输出上限为 16384 个 token |
| `LLM_ENABLE_PROMPT_CACHE` | 控制客户端的缓存统计日志。服务端是否缓存取决于模型服务 |
| `LANGSMITH_TRACING`、`LANGSMITH_API_KEY`、`LANGSMITH_PROJECT` | 可选的外部调用追踪。启用前确认允许上传的内容，普通本地运行不需要这些变量 |

`LLMConfigSet` 包含默认配置和节点覆盖项。当前页面可以分别配置论文读取、论文分析、资源搜索和规划节点。`resolve_llm_config` 先找对应节点，找不到时使用默认值。`create_llm` 构造 `ChatOpenAI` 实例。多个服务混用时要逐项核对地址和密钥，空密钥会回退到同一个环境变量。

更换接口时先检查模型列表，再用一次工具调用验证结果能否传回模型、模型能否继续回答。模型列表可访问只证明地址和授权可用。固定系统提示和工具定义，论文内容、路径和运行结果放入后续消息，便于复用稳定的请求前缀。

### 模型怎样使用工具

`core/react_base.py` 管理 ReAct 循环。模型选择工具，系统执行并以 `ToolMessage` 返回结果，再由模型决定下一步。接近轮次限制时要求模型结束并提交结果。工具异常也会返回给模型。排查空参数时应分别看原始参数、错误消息和下一次调用，不能只检查日志里有没有异常。

[Git 工具](../core/tools/git_tools.py)调用本机 Git。`git_clone_and_analyze` 合并克隆和仓库分析，`check_url_reachable_tool` 检查链接，底层函数名为 `check_url_reachable`。当前流程不要求单独配置 GitHub Search API。

### 错误与重试

[异常类型](../core/errors.py)区分暂时性错误和无法靠重复请求解决的错误。`invoke_with_retry` 对模型限流和服务端故障执行退避，默认首次请求后最多再试 3 次，初始间隔 2 秒。模型鉴权失败需要检查配置。DeepXiv 的每日额度耗尽有单独错误，不能当作普通瞬时限流处理。

节点按情况记录 `node_errors`、`degraded_nodes` 或任务错误。模型请求重试、修改代码再执行、用户恢复任务是三种不同操作。重试请求不会改实验代码，恢复节点则可能重复之前的外部操作。

## 3. 计划与本机环境

[环境探测工具](../core/tools/env_probe_tool.py)将命令拆成参数，只有整组参数与允许清单完全一致时才执行。现有 15 种查询覆盖 GPU、内存、系统、磁盘、Python、Git 和构建工具。每次默认最多等待 30 秒，输出有长度限制。部分命令只适用于特定系统，缺失时不能推断硬件不存在。

计划中有三类容易混淆的内容。

- `execution_steps` 记录怎么做。每一步列命令、预计分钟数 `estimated_minutes` 和预期输出 `expected_output`。规划提示要求单步目标不超过 20 分钟，给默认 30 分钟的命令超时留出余量。
- `deliverables` 和 `expected_results` 分别记录要交付哪些文件、要检验哪些主张。生成文件和验证主张需要分开检查。
- `success_criteria` 只用一段文字描述这篇论文的达标条件。系统另行定义统一的四级评级。单个文本字段方便用户审核。评级函数不解析这段描述，避免因论文类型不同而采用不同的评级规则。

[计划检查](../core/plan_checks.py)在审核前返回提醒，不会代替用户决定。

| 规则 | 检查内容 |
| --- | --- |
| W1、W2 | 声明了数据准备或预期结果，却没有相应的操作步骤 |
| W3 | 计划需要数据，但没有找到数据来源或选定仓库 |
| W4、W5 | 命令试图进入参考仓库，或在命令里直接写代码 |
| W6 | 论文分析有可用事实，但成功标准没有引用相关指标、数据集或论文基准值等信息 |
| W7 | 可能耗时较长的训练或大样本任务缺少有效的步骤耗时估计 |

W6 只判断有无相关词，无法判断阈值是否合理。没有候选事实时跳过，以免把信息不足当成用户写错。触发时也允许批准，因为合理标准可能采用不同表述。审核页负责提醒，工具层仍会独立拒绝不支持的命令。

## 4. 编码、执行与修复

### 文件和命令边界

- [文件工具](../core/tools/code_fs_tools.py)检查工作区边界。执行节点使用 `read_code_file` 和 `list_dir` 查看产物或参考仓库以排查错误，不提供写文件工具。评级时产物证据只能来自本次代码输出目录。
- 编码阶段可用 [run_command](../core/tools/run_command_tool.py) 做自检，默认超时 120 秒。正式执行由 `prepare_venv` 和 `run_in_venv` 负责。创建环境、安装依赖、单条实验命令的默认上限分别为 300、1200、1800 秒。
- [命令解析](../core/shell_tokens.py)与计划检查共用分词规则。子进程不用 `shell=True`。不支持的复合语法、重定向和内联写代码会受到限制。优先把逻辑放进脚本，每步给出独立命令。
- 虚拟环境隔离依赖，子进程按允许清单继承环境。超时处理在 Windows 和 POSIX 上分别实现。这些措施不提供容器级文件系统或网络隔离，生成的程序仍以本机权限运行。

### 步骤归属和结果复用

`execution.py` 记录实际运行的命令和模型声明的步骤。`_effective_runs` 对参数完全相同的多次命令只取最后一次判定，日志保留全部尝试。`_reconcile_steps` 将运行记录与计划中的可执行步骤对照，计划外命令单独记录。检查完成度时优先使用可执行步骤数。

**旧协议。** 修复后，`_precheck_carryover` 从上轮成功的步骤中筛选复用候选。它只核对能从每步 `expected_output` 提取的产物路径。没有识别到路径时，文件可读性和指纹检查会跳过。结算时 `_settle_carryover` 复查候选产物的指纹。

程序把变动文件与命令参数中的路径比对，命中后要求该步及后续步骤重跑。它不追踪脚本导入的模块或运行中动态读取的文件。例如，`python train.py` 间接导入的 `utils.py` 发生变化，旧结果仍可能获准复用。报告列出沿用步骤和完成时间，具体原因在 `conclusion.run_ledger.steps` 中。详见 [Sprint 8 技术设计第 2 节](sprint8/architecture.md)。

**新版任务。** 使用 Coding Agent 交付的 `step_outputs` 和运行台账。Execution Agent 先判断每步是否受影响，再由程序核验。仅执行获准步骤，复用冲突退回执行节点。只改提取脚本、只补评以及已有恢复证据的环境探测失败都不应触发整轮实验。见[逐步续跑设计](sprint8/architecture.md#修复后的逐步续跑)。

### 修复预算

| 项目 | 默认值与行为 |
| --- | --- |
| 节点轮次 | 读取论文 10，论文分析 24，资源搜索 30，规划 16，编码 24 |
| 执行轮次 | 计划步骤数加 10，最少 20，最多 60。实际执行还受剩余预算约束 |
| 全局记录 | `retry_budget_remaining` 初始为 240，按调用轮次扣减。该计数不能直接换算成费用 |
| 编码与执行 | `_dev_loop_llm_calls` 上限 120。自动修复最多 20 轮，开始新一轮至少要有 4 次剩余预算 |

只有错误可自动修复、预算足够且未连续出现无有效产出时，才会返回编码节点。编码节点读取错误摘要、上次修改的文件及日志，修复记录保存在 `fix_loop_history`。预算用尽或无法继续时，系统暂停让用户选择。

从执行阶段返回计划审核（`revise_plan`）会清除旧批准状态，重置修复次数和全局剩余预算，保留修复历史和编码执行累计调用数。因此，同一任务经过重新规划后，累计调用可能超过 240 次。

## 5. 证据、评级与报告

[执行节点](../core/nodes/execution.py)负责判定，[报告节点](../core/nodes/reporting.py)使用已保存的结论。排查评级错误时，按以下顺序检查。

1. **检查实际运行。** 核对环境准备结果、有效命令退出码和步骤完成度。先处理没有跑完的步骤，再处理没有可核验产物的情况。
2. **建立证据记录。** `_build_evidence_ledger` 按首次出现的顺序给去重后的证据分配 `E1`、`E2` 等编号。产物按路径、字段和数值区分，论文值按指标名和数值区分。每条证据保留核验结果及原因。
3. **核对来源和数值。** `_verify_evidence` 检查来源是否唯一、路径是否在允许范围、文件能否读取以及数值是否匹配。`_locate_field_value` 支持 JSON、CSV、TSV。参考仓库中的文件不能直接用于证明实验结果。新旧流程均不按计划外命令中的路径拒收证据。新流程的 `EvidenceReader` 还检查本轮来源和提取前的文件指纹。新流程按目标引用从 `paper_analysis.baseline_results` 读取唯一且有内容的论文分析记录，保留原始描述与已有出处。执行模型结合实测结果判断可比性和差异。
4. **形成结论。** `_decide_conclusion` 分开处理 `goal_checks` 和 `level_evidence_ids`。单项目标缺少证据或引用了无效证据时判为「无法核实」。总体评级仍取模型评级与三条现有限制中最低的一档。具体规则见[产品说明第 4 节](product-design-specification.md)。
5. **决定后续流程。** 当前 `execution_result.success` 对「复现成功」和「部分复现」均为真。其余评级可能触发修复或用户决定。统计完整复现数量时必须读取 `conclusion.level`，不能直接数 `success`。
6. **生成报告。** `_determine_report_form` 先检查是否仅生成代码，再按执行结果选择完整或降级报告。`_assemble_conclusion` 读取结论，补入模拟、凭证降级、步骤不完整和缩小规模等说明。[代码审计](../core/honesty_audit.py)查找可疑的硬编码和答案泄漏，报告呈现发现，不重新计算评级。

例如，报告里可以写「方法 X 的错误率为 0.12」，同时提交可定位的产物证据。

```json
{"path": "outputs/summary.json", "key": "error_rate", "value": "0.12"}
```

这条证据只证明指定文件中有这个值。要比较论文数据，还需要对应的论文指标和实验条件。旧协议要求每条实测证据只填一个原始数值。

**S8-16**　新流程仅按核验后的 `plan_check` 限制目标评级，`paper_check` 用于报告逐项说明，并区分旧记录缺少字段与新任务明确交回空列表。实验完整且有证据支持多数方案目标未达标时，保留「仅代码跑通」和 `success=False`，直接出报告并附差异说明。该情形不能误报为产物缺失，也不能因此进入自动修复。设计见 [Sprint 8 架构第 22 节](sprint8/architecture.md)。

## 6. 暂停、恢复和线程

Streamlit 主线程负责读取状态和渲染页面，后台线程负责执行 `graph.invoke`。主线程与工作线程分别创建图和 SQLite 连接，共用 `checkpoints.db`。`get_checkpointer` 设置 WAL 模式，任务按 `thread_id` 区分。活动记录由 [activity_stream.py](../core/activity_stream.py) 采集，用于显示最近事件。

| 暂停位置 | 恢复行为 |
| --- | --- |
| 计划审核 | `resume_with` 传入用户决定。修改或换仓库回到规划，批准后进入编码，取消后结束 |
| 编码或执行缺少输入 | [交互工具](../core/tools/interaction_tools.py)调用 `interrupt`，界面收集参数或凭证后用 `Command(resume=...)` 继续 |
| 自动修复无法继续 | 先保存本轮结果及 `await_dev_loop_interrupt` 标记。图再次进入执行节点，读取已保存结果后暂停，避免用户回答时重复运行整轮命令 |

**任务状态的判断顺序很重要。** 空记录不展示。错误或用户取消优先，其次检查是否等待输入。即使 `snapshot.next` 为空，仍可能存在待处理的中断。没有中断且没有下一步时，根据报告路径区分完成和无报告。还有下一步时，根据工作线程状态区分运行中和已中断。

- 「挂回」只恢复页面。等待输入的任务先处理当前问题。中断且没有有效工作线程的任务由用户明确选择 `resume_task`，以 `graph.invoke(None, config)` 从检查点续跑。未完成节点可能从头执行。
- 默认轮询间隔为 1.5 秒。工作线程按启动时待执行节点选择等待上限。一般节点为 30 分钟，执行节点或无法确定节点时为 120 分钟。页面停止等待并不等于操作系统已终止旧线程。重试前应检查已有进程和输出文件。
- 升级 LangGraph 或检查点组件前，用历史数据库副本验证列表、等待输入、恢复和报告读取。[依赖清单](../requirements.txt)将 `langgraph-checkpoint-sqlite` 限制在 `>=3.0.0,<3.1`，用于兼容已有表结构。

## 7. 本地数据与排错

| 数据 | 位置或排查入口 |
| --- | --- |
| 任务状态 | `checkpoints.db` 及 SQLite 配套文件。备份前停止写入，保留一致的数据库副本 |
| 参考仓库和依赖缓存 | `workspace/repos/` 和 `workspace/pip-cache/` |
| 生成文件 | 优先使用状态中的 `code_output_dir`。新任务通常写入 `workspace/<arxiv_id>/code/`，缺少 ID 时回退到 `task` 目录 |
| 执行日志 | `<code_output_dir>/exec_logs/round_<n>.log`。查看本轮命令、错误和重试过程 |
| 复现报告 | 优先写入代码目录上一级的 `report.md`。查找历史结果时以保存的 `report_path` 为准 |
| 凭证 | 服务配置从环境读取。任务中选择记住的凭证由 [secrets_store.py](../core/secrets_store.py) 写入 `workspace/.secrets`，会话中提供的值优先 |

工作区文件独立于检查点。同一篇论文的不同任务有不同 `thread_id`，却可能写入同一路径。恢复数据库不会自动恢复产物。分享日志、检查点或运行记录前，检查是否包含表单密钥、用户输入、环境信息或私有路径。Windows 上不能依赖 POSIX 的 `0600` 权限位限制访问。

出现故障时先区分发生在哪一层。首页无法加载，检查解释器、DeepXiv SDK 和分词器词表。模型调用失败，检查端点、工具调用格式和错误分类。命令失败，先看当轮日志与工作目录。报告缺少结果，则依次核对计划步骤、产物路径、证据编号和核验失败原因。
