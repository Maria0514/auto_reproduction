# Auto-Reproduction · 论文自动复现系统

输入 arXiv ID 或用关键词找论文，系统会读论文、寻找参考仓库、检查本机环境，再请你审核复现计划。你可以只生成代码，也可以让系统在本机执行实验、尝试修复错误并生成 Markdown 报告。

**当前限制**　系统可能在所有预期结果都「无法核实」时仍给出「复现成功」。请先查看报告中每项目标的核验结果和证据，再判断实验是否支持论文结论。修复进度见[当前待办](docs/TODO.md)。

## 在本机运行

需要 Python 3.10 或更高版本、Git 和能调用工具的 OpenAI 兼容模型。项目本身使用 Python，无需安装 Node.js 或 Docker。下面的命令在项目根目录执行。

### 1. 安装依赖

本机用 Python 3.13 验证过首页。以下命令单独安装 DeepXiv SDK，并沿用这次验证的几个关键版本。其余依赖按 [requirements.txt](requirements.txt) 安装。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt "deepxiv-sdk==0.2.5" "langgraph==1.1.10" "streamlit==1.58.0" "streamlit-shadcn-ui==0.1.19"
```

**macOS / Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt "deepxiv-sdk==0.2.5" "langgraph==1.1.10" "streamlit==1.58.0" "streamlit-shadcn-ui==0.1.19"
```

已有可用的 `.venv` 可以跳过这一步。使用 uv 创建且未安装 pip 的环境时，可用 `uv pip install` 代替上面的 `python -m pip install`。保留依赖清单中 SQLite 检查点组件的版本限制，以免旧任务无法读取。

### 2. 配置模型和论文服务

在根目录新建 `.env`。下面以 DeepSeek 为例，替换两项占位值。使用其他服务时，同时修改地址、模型名和对应密钥。

```dotenv
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
LLM_API_KEY=替换为模型服务密钥
DEEPXIV_TOKEN=替换为论文服务令牌
```

应用优先使用进程已有的环境变量，随后从项目和用户主目录的 `.env` 补齐缺项。修改后重启应用。若页面中的地址或模型名与预期不符，先核对环境变量，再提交任务。

`.env` 已被 Git 忽略。建议把密钥放在这里，页面上的 API Key 留空。手动填入表单的密钥可能随任务状态保存。可选的节点模型配置和调用追踪见[技术架构](docs/technical-architecture.md)。

### 3. 启动页面

Windows PowerShell 使用以下命令。

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

macOS / Linux 使用以下命令。

```bash
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

打开终端显示的本地地址，通常是 [http://127.0.0.1:8501](http://127.0.0.1:8501)。首次启动可能需要联网下载分词器词表。按 `Ctrl+C` 停止前台服务。

## 第一次复现

1. **选择论文。** 输入 arXiv ID，或先搜索再选择论文。核对模型配置，点击「开始复现」。检索和模型调用可能消耗配额。
2. **审核计划。** 核对数据来源、机器资源、实验规模、执行命令、预期产物和成功标准。可以给出修改意见、更换参考仓库或终止任务。
3. **选择执行方式。** 「批准计划」会生成代码并在本机执行。「仅复现代码」跳过正式实验，编码阶段仍可能运行自检命令。
4. **处理暂停。** 缺少参数或凭证时按页面提示操作。自动修复无法继续时，可以导出代码和诊断信息、重新规划或终止。
5. **查看结果。** 对照报告中的目标、论文基准值和本次实验产物。需要返回已有任务时，从「查看任务列表 / 挂回历史任务」进入。中断后选择续跑可能重复执行上次未完成的节点。

**执行前请检查代码来源和权限。** 本地虚拟环境只隔离 Python 依赖。生成的程序仍可能读写本机文件或访问网络。只在可信环境中运行，避免提供与实验无关的凭证。

## 文件在哪里

| 内容 | 默认位置 |
| --- | --- |
| 复现报告 | `workspace/<arxiv_id>/report.md` |
| 生成的代码及实验产物 | `workspace/<arxiv_id>/code/`，具体产物位置看计划和报告 |
| 各轮执行日志 | `workspace/<arxiv_id>/code/exec_logs/round_<n>.log` |
| 参考仓库 | `workspace/repos/` |
| 任务进度 | 项目根目录的 `checkpoints.db`，使用时可能有配套文件 |

同一篇论文的不同任务可能共用输出目录。需要对比两次运行时，先备份前一次的代码、报告和日志。重新克隆仓库不会带回这些本地文件。

## 开发与测试

项目入口是 [app.py](app.py)，流程定义在 [core/graph.py](core/graph.py)。修改前先看[当前待办](docs/TODO.md)。

常用回归命令如下。macOS / Linux 请将 Python 路径替换为 `.venv/bin/python`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not e2e and not browser and not platform_limit"
```

此命令跳过真实端到端测试、浏览器测试和受平台限制的测试。直接运行 pytest 时默认会包含浏览器测试。浏览器测试需要安装 Playwright 的 Chromium。真实论文测试可能消耗模型费用和论文配额，运行前先确认范围。详见 [pytest.ini](pytest.ini)。

## 文档导航

| 想了解什么 | 从这里开始 |
| --- | --- |
| 已完成什么、下一步做什么、缺哪些数据 | [项目进度与待办](docs/TODO.md) |
| 用户如何操作、系统怎样判定复现结果 | [产品说明](docs/product-design-specification.md) |
| 代码入口、数据流、恢复机制和安全边界 | [技术架构](docs/technical-architecture.md) |
| 当前迭代的需求、设计和开发记录 | [Sprint 8 需求](docs/sprint8/prd.md) · [架构](docs/sprint8/architecture.md) · [开发计划](docs/sprint8/dev-plan.md) · [交接与测试](docs/sprint8/handoff.md) |
| 历史决策和运行记录 | [Sprint 1～7 索引](docs/sprints-1-7.md) · [Sprint 8 产品决策](docs/sprint8/global-prd-review.md) |

各 Sprint 文档和测试报告记录当时的设计与验证结果。查当前行为时以本页、全局说明和对应实现为准。
