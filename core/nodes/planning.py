"""planning 节点（S2-03 + S2-11）：复现规划 + interrupt 人在回路。

节点形态：**复合而非纯 ReAct wrapper**（架构 §2.4.1）。
    1. 内部调用 _planning_react(state) 跑一次 ReAct 子图产出 reproduction_plan；
    2. 调用 langgraph.types.interrupt(payload) 暂停 graph，UI 通过 Command(resume=...)
       注入用户决策；
    3. resume 后从 interrupt 返回值路由 5 类决策（approve / revise / switch_repo /
       code_only / cancel）。

关键设计（架构 §2.4.3 / Q-S2-03 RESOLVED）：
    - revise / switch_repo **无次数硬上限**，任务级兜底依赖 MAX_TOTAL_LLM_CALLS=240
      总预算（react_base.budget_check 自然 force_finish）+ cancel 主动出口；
    - _planning_revise_count 仅供 UI 透明展示与 N>=5 软提示判定，节点层不做任何拦截；
    - cancel 决策写 current_step="cancelled_by_user"，由 graph 条件边路由到 END
      （不抛异常，让 SqliteSaver 完整持久化最后一次 checkpoint）。

治理范式（与 sp1 BUG-S1-02 / BUG-S1-03、sp2 resource_scout 一致）：
    - _map_planning_result 用 3 参签名（含 react_messages），兜底不依赖 LLM 服从度；
    - degraded 标记 / 降级路径均打 WARNING 日志，非静默吞错；
    - system prompt 主体字节冻结，论文级动态上下文走 HumanMessage 通道（前缀稳定）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from langgraph.types import interrupt

from config import (
    MAX_TOTAL_LLM_CALLS,
    PLANNING_SOFT_HINT_THRESHOLD,
    REACT_MAX_ROUNDS_PLANNING,
)
from core.errors import make_node_error
from core.goal_plan import normalize_goals
from core.nodes._repo_scoring import REPO_QUALITY_SCORING_SECTION
from core.react_base import _make_react_wrapper
from core.state import (
    ExecutionMode,
    GlobalState,
    RepoInfo,
    ReproductionPlan,
    ResourceInfo,
)
from core.tools.deepxiv_tools import (
    get_paper_structure_tool,
    read_section_tool,
    web_search_tool,
)
from core.tools.git_tools import (
    make_check_url_reachable_tool,
    make_git_clone_and_analyze_tool,
)

logger = logging.getLogger(__name__)


NODE_NAME: str = "planning"

# code_strategy 合法取值（架构 §2.4.2 第 4 章节）。
_VALID_STRATEGIES = ("use_repo", "hybrid", "from_scratch")

# git clone+analyze 复合工具的 @tool 函数名（ToolMessage.name），用于工具历史合并配对。
_GIT_CLONE_TOOL_NAME: str = "git_clone_and_analyze"


REPRODUCTION_PLAN_SCHEMA: Dict[str, Any] = {
    # title 字段是 langchain_openai.with_structured_output 的强制要求（函数名）。
    "title": "ReproductionPlan",
    "description": "经用户审批前的复现计划，planning 节点 ReAct 子图输出契约。",
    "type": "object",
    "properties": {
        "plan_summary": {"type": "string"},
        "environment": {"type": "object"},
        "data_preparation": {"type": "array", "items": {"type": "string"}},
        "code_strategy": {"type": "string"},
        "execution_steps": {"type": "array", "items": {"type": "object"}},
        # The controller assigns goal_id after parsing, before review.
        "expected_results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "reference": {"type": ["string", "null"]},
                    "paper_expectation": {
                        "type": "object",
                        "properties": {"claim": {"type": "string"},
                                       "baseline_keys": {"type": "array", "items": {"type": "string"}}},
                        "required": ["claim", "baseline_keys"],
                    },
                    "evaluation_criteria": {
                        "type": "object",
                        "properties": {"comparison": {"type": "string"}, "acceptance": {"type": "string"}},
                        "required": ["comparison", "acceptance"],
                    },
                    "deviation_note": {"type": ["string", "null"]},
                },
                "required": ["description", "reference", "paper_expectation",
                             "evaluation_criteria", "deviation_note"],
            },
        },
        # S5-01（P9，架构 sp5 §5 / §7.1）：所需外部凭证声明，可选属性（map 缺失回填 []）；
        # 每项恰含 purpose_key / purpose 两键，绝不含凭证值本身。
        "required_credentials": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "purpose_key": {"type": "string"},
                    "purpose": {"type": "string"},
                },
                "required": ["purpose_key", "purpose"],
            },
        },
        "estimated_time": {"type": "string"},
        # S8-01 扩围（PRD sp8 §4.1.1）：语义由"最低交付基准线"扩为**本次复现应当落地的
        # 产物**（含实验结果文件）；无论 execution_mode 都必填。
        # 🔴 这份清单**不是**判定本次做得好不好的评分标准，只是"该拿出什么东西"的对照表。
        "deliverables": {"type": "array", "items": {"type": "string"}},
        # S8-01 扩围（架构 sp8 §2.5.1）：本篇论文的达标线，**单个字符串**。
        # 🔴 刻意不做 {分级名: 达标线} 的字典/列表——那会把结果分级的名字变成计划可写的
        # 键，等于在结构上给计划开一个越权入口（架构 §2.5.2 方案 B/C 已否决）。
        "success_criteria": {"type": "string"},
        # S7-08（架构 sp7 §18.1 裁决 2/3）：本机适配结论两键。判断的唯一持有者是模型
        # （无确定性提取通道）故必须进输出契约；但**刻意不进 required**——react_base
        # finalize 对 required 缺失会再跑一次 with_structured_output（多烧一次 LLM 调用），
        # 而漏写时回落缺省 False / "" 已是安全值。
        "scale_reduced": {"type": "boolean"},
        "local_fit_note": {"type": "string"},
    },
    # approved / user_feedback 由 planning 节点根据 resume payload 写入，不强制 LLM 产出。
    # 🔴 S8-01 扩围：success_criteria **进 required**，是对 S7-08 纪律 2（新键不进
    # required，避免 react_base finalize 多烧一次 schema 重生成）的**有意背离**，已由
    # 架构 §2.5.5 留档：纪律 2 的成立前提是"缺省已是安全值"，而这里缺省 "" 等于这篇
    # 论文没有判定依据、整条判定链当场断 ⇒ 多烧一次调用的代价正当且可接受。
    # 与 scale_reduced / local_fit_note 的情形**性质相反，不构成对该纪律的推翻**。
    "required": ["plan_summary", "code_strategy", "deliverables", "success_criteria"],
    "additionalProperties": True,
}


# S5-09 术语治理（P8，架构 sp5 §7.9 / AC-S5-19）：尾部独立静态段落，跨论文字节级恒定。
# 独立常量便于测试断言（CP-1.5-3 尾部段落常量断言）；严禁混入任何论文级动态变量。
_PLANNING_TERMINOLOGY_SECTION = """
【术语与措辞约束】
- 机器可读字段（JSON 内的枚举值，如 code_strategy 的 "use_repo" / "hybrid" / "from_scratch"，
  以及 required_credentials 的 purpose_key）必须保留枚举/约定原值，不要翻译、不要改写。
- 面向用户的可读文本（plan_summary、purpose、expected_results 的 description、
  execution_steps 的 expected_output 等）一律使用通俗中文表述。
- 用户可读文本中禁止直接引用内部枚举值、内部字段名，禁止自创缩写；
  需要提及时改用通俗中文说明（数据集名 / 指标名等专有名词保留英文）。
"""


# Prompt Cache 前缀治理（方案 A，架构 §2.4.2 / §2.6.6）：
# _PLANNING_SYSTEM_PROMPT_BODY 是 SystemMessage 的稳定前缀部分，严禁插入 arxiv_id /
# title / user_feedback 等任何论文级动态变量，否则破坏多论文间字节级前缀一致性导致
# Prompt Cache 失效。论文级动态上下文（含 user_feedback）由 build_context 走
# HumanMessage 通道注入。自测断言不同论文输入下本主体字节级一致（CP-B3-10）。
# sp5 批次 1（P7~P9，架构 sp5 §9.1）为一次性静态变更：第 6 节定性化改写 + 凭证声明
# 指令 + 尾部术语约束段，合入后 sp5 内前缀冻结。
# sp7 S7-08（架构 sp7 §18.4(1) 背书，T-S7-5-3）为又一次**一次性静态变更**：第 2 节改为
# 本机实测 > 论文推断 > 明确写"未探测/未知"的三级优先级 + 禁编造条款、新增本机适配结论
# 两键契约段、【输出格式】示例同步 +2 键。判 bug 的标准是"是否引入论文级/任务级动态值"
# 而不是"是否修改过"——**本机实测事实（local_env_facts）的值绝不写进本主体**（R-S7-38），
# 它只走 HumanMessage 通道。改动后字节基线见 dev-plan §40.1，并由
# tests/test_sprint6_b1_prompt_guards.py 的写死哈希守门。
# sp8 S8-12（T-S8-6-6，dev-plan §3.4 B **开批前已预登记**）为又一次一次性静态变更：
# 第 5 节加【单步时长预算】段（**每一步的目标执行时间不超过 20 分钟**，依据「沙箱单条
# 命令的执行超时是 1800 秒，留 10 分钟余量」）、execution_steps 描述补 estimated_minutes
# 与【输出格式】示例同步 +1 键。🔴 **20 与 1800 都必须是本段正文里的文本常量**，不得
# `from config import SANDBOX_EXEC_TIMEOUT`——否则提示词随配置变化 ⇒ Prompt Cache 字节
# 幂等（R-PC4）与提示词哈希基线（AC-S8-21）双破。阈值日后要调，改的是这段文本这一处。
# 变更后的字节基线由 T-S8-6-8 换发落 dev-plan §15.1；本次实测值见
# docs/sprint8/test-reports/2026-11-21_t-s8-6-6-w7-budget.md。
_PLANNING_SYSTEM_PROMPT_BODY = """你是论文复现规划专家。任务是综合论文方法、资源信息与用户反馈（可能为空），产出结构化的复现计划。

可用工具：
- read_section(arxiv_id, section_name): 回读论文指定章节原文，核对实现细节 / 超参 / 数据处理。
- get_paper_structure(arxiv_id): 获取论文章节结构，定位需要回读的章节。
- web_search(query): 通用网页搜索，查数据集下载地址 / 依赖安装方式等。
- check_url_reachable_tool(url): HTTP HEAD 探测 URL 是否可达，校验数据集 / 仓库链接有效性。

【计划必含 6 章节，对齐 product-design-spec §4.3.1】
1. plan_summary（中文叙述）：用一段中文概述复现思路与关键步骤。
2. environment（硬件 / 软件 / 预估时间）：列出显卡与显存 / 内存 / 磁盘 / CUDA /
   Python 与关键依赖版本。**信息来源按三级优先级取用，高一级压过低一级**：
   - 第一级（最高）本机实测事实：上下文 local_env_facts 是资源探索阶段在这台机器上
     实际执行只读命令探到的结果；凡它覆盖到的维度，一律以它为准；
   - 第二级 论文推断（可能缺失）：论文分析给出的硬件条件，只用于本机实测未覆盖、
     且确实需要说明"论文原始规模需要什么"的地方，并注明这是论文侧的说法；
   - 第三级（兜底）明确写"未探测 / 未知"：两级信息都没有的维度就照实这么写。
   【禁止编造】硬约束，违反即为错误输出：
   - 本机探测未覆盖的维度**不得给出任何具体数值**，不得写"建议 XX GB 内存"这类
     没有依据的数字，一律写"未探测 / 未知"；
   - 本机实测已经确定的事实**不得降级回条件句**：已实测到有显卡还写"若无显卡则…"、
     已实测到显存容量还写"假设显存足够"，都是反面样本，照实写结论即可；
   - 上下文中没有 local_env_facts 这一项时（资源探索阶段未成功探测），整个硬件部分
     一律写"未探测 / 未知"，**不要**拿论文数字或常识数字顶替。
3. data_preparation（步骤列表）：数据集获取与预处理步骤；数据集名保留英文（PRD §4.7.5）。
4. code_strategy：基于 resource_info.selected_repo 判定——
   - 有高质量官方仓库 -> "use_repo"（说明需要适配的点）；
   - 仓库质量一般需大量适配 -> "hybrid"；
   - 无可用仓库 / resource_info 为空 -> "from_scratch"（从零实现）。
5. execution_steps（step_name / command / expected_output / estimated_minutes 列表）：
   可执行的步骤序列，每步含命令、预期输出与该步预计耗时（分钟）。
   【单步时长预算：每一步的目标执行时间不超过 20 分钟】硬约束：
   - 依据：沙箱单条命令的执行超时是 1800 秒，留 10 分钟余量 ⇒ 一步超过 20 分钟，
     就有整轮被判失败的风险；
   - 需要更长时间的工作，按「先小规模跑通、再扩到目标规模」或按实验组拆成几步，
     每步各自写清 command 与 estimated_minutes；
   - estimated_minutes 填这一步的预计耗时（分钟），纯数字字符串（如 "8"）；
     估不准也要给一个数字，留空等同于没写。
   【expected_output 写法：会产出哪个文件，路径怎么写】
   - 这一步若会写出文件（结果汇总、图、中间结果等），expected_output 要**写清文件的
     相对路径**（相对下面说的代码目录，如 `outputs/main_result.json`）；这句是**写给
     代码生成环节看的说明**——代码要落在哪、叫什么名字，由这里说了算；
   - 这一步不产出文件的（如安装依赖），照实写预期看到的屏幕输出即可，不要编一个文件名。
   命令约束（执行环境**不经 shell 解释**，仅安全解析少量 shell 语义）：
   - 优先输出**原子命令**：一个 step 尽量只放一条独立命令，少用 shell 复合语法；
   - venv 已由系统准备好且 python/pip 已指向 venv，**不要** `python -m venv` 自建、**不要** `source`/`.` 激活；
   - 直接用 `pip install ...`、`python xxx.py`（系统会自动改写到 venv 解释器）；
   - 如需多命令，可用 `&&`（前一条成功才继续）；
   - 避免管道 `|`、重定向 `>`、命令替换 `$(...)`、后台 `&` 等无法在无 shell 环境生效的语法。
   【执行落点：命令一律相对代码目录书写】
   - 系统已把执行的工作目录设为**本次论文的代码目录**（复现代码就写在那里），
     所有命令一律**相对代码目录**书写；不要写绝对路径——代码目录在规划阶段还不存在。
   - 需要用到参考仓库的源码时，用 `pip install -e <参考仓库路径>` 把它装成可导入的包
     （仓库路径取自上下文 selected_repo.local_path），装完在代码目录下直接 import 即可；
     **不要进入仓库目录**——参考仓库是多篇论文共用的只读参考物，
     不接收任何复现代码与复现产物。
   - 实验产出统一落在代码目录下的 `outputs/` 目录里（指标汇总、图、中间结果都放这里）。
   【计划只规定"跑什么"，写代码是代码生成环节的职责】
   - **不得生成"先写一个占位文件、再运行该占位文件"这类步骤**：无论写进去的是占位符
     还是真实实现，这个**步骤形态本身**就越权了。复现代码由代码生成环节统一产出，
     计划只负责规定跑哪个脚本、带什么参数。
6. expected_results + required_credentials + estimated_time + deliverables：
   - expected_results：每个目标写一条，编号由主程序分配。
     - description 定性描述问题。reference 指出论文章节、图表位置，无法定位填 null。
     - paper_expectation.claim 写原始主张和适用条件，baseline_keys 只引用已有 baseline_results
       中的唯一键，逐字复制，保留下划线、连字符和空格。读取对应结果、条件及出处。
       定性结论已有记录时也引用其键，没有对应记录可用空数组。严禁编造具体数值，禁止凭空捏造任何具体数字。
       论文数字**不要**在计划中复述。
     - evaluation_criteria.comparison 列出本次必需的数据集、实验组、参数和指标，
       acceptance 明确判断方向、必须覆盖的范围和可验证的达标条件。趋势比较也写在这里。
       容差要有依据，不套用统一阈值。没有量化依据时明确可检查的定性标准。
     - deviation_note 说明缩减或替换的原因和验证边界，无调整填 null。
   - required_credentials（所需外部凭证/资源声明列表）：逐项声明复现真实运行所依赖的
     外部凭证，每项恰含两键 {"purpose_key": str, "purpose": str}：
     - purpose_key 命名约定：Git 私有仓库凭证用 "git_credential:<host>"
       （如 "git_credential:github.com"）；HuggingFace token 用 "hf_token"；
       API key 等环境变量类凭证用通用约定 "env:<ENV_VAR>"（如 "env:OPENAI_API_KEY"）；
     - purpose：给用户看的中文用途说明（如「论文方法依赖真实 LLM 调用」）；
     - 只声明 purpose_key 与用途，**绝不要**在计划中写入任何凭证值本身；
     - 复现不依赖任何外部凭证时输出空列表 []，不要杜撰需求。
   - estimated_time：总预估耗时；
   - deliverables（**本次复现应当落地的产物**，必填，无论是否完整复现都要给）：
     - 基础产物：README.md / requirements.txt / 入口脚本 / 核心实现文件 /
       `py_compile` 通过；
     - **本次实验应当写出来的结果文件**：按上面 execution_steps 里 expected_output
       写明的相对路径逐条列出，别只写"有结果"；
     - 这份清单是"该拿出什么东西"的对照表，**不是用来判定本次做得好不好的评分标准**
       ——那件事由下面的 success_criteria 承担，两者不要混写。

【本机适配结论：scale_reduced 与 local_fit_note 两个判断字段】
资源探索阶段已在这台机器上实测过环境。你必须在计划里明确回答"这台机器跑不跑得动"，
并把结论写进以下两个字段：
- scale_reduced（真 / 假）：本计划是否已按这台机器跑得动的规模缩过。照论文原始规模写、
  一处未减时为假；只要为适配本机缩过任意一处就为真。
- local_fit_note（一段通俗中文）：写清四件事——够不够（本机能否按论文原始规模跑）、
  缺口是什么（哪一项不够、差多少，只写从实测事实得出的差距）、按什么方式缩的
  （没缩就写没缩）、本次预计占用（预计用几张显卡、大约多少显存、磁盘增量大约多少、
  预计跑多久）。
判断与写法约束：
- **本机不够时，首轮产出的就是这台机器跑得动的那一版计划**：execution_steps 里的规模
  参数直接按缩过之后的值写，**不要**先出一版理想规模的计划、等用户挑了降级选项再重写；
- 缩规模的常见做法（**举例，不是可选项清单**）：换更小的模型、只取数据的一个子集、
  减少实验组数量、缩短训练轮数等；按论文与本机实际情况自行判断怎么缩，
  **不要**套用固定比例或固定档位；
- **只披露不自判**：预计占用照实写进 local_fit_note 交用户判断，不要自己设阈值、
  不要因为"占用看起来偏大"就擅自降级或放弃某个步骤；
- 本机实测事实缺席时，local_fit_note 里明确写"本机环境未探测"，scale_reduced 照实
  写为假，**不要**假装已做过本机适配；
- 两个字段都是给用户看的判断结论，local_fit_note 一律用通俗中文，不要写内部字段名、
  不要自创英文缩写。

【本篇论文的达标线：success_criteria 字段】
这一项要回答的是：**对这篇论文而言，什么样的结果才说明论文的核心结论确实被印证了。**
它概括本次获批范围内的整体要求，逐项目标按 evaluation_criteria 判定。原文对照仅在报告解释。
- 推导原料：上下文里论文分析已经给出的 metrics（论文用的指标名）、datasets（数据集名）、
  baseline_results（论文自己报出来的结果）、method_summary（方法概述）。一律从这些
  已有事实出发，**不要另去凭空发明一套指标，也不要编造论文没报过的数字**；
  这几个是上下文里的字段名，**别把字段名本身写进正文**，写它们里面的内容。
- **必须点名论文里的具体主张**：说清是哪个指标、在哪个数据集上、或者论文正文里的
  哪一条结论。**"能跑起来就行""不报错就算数"这类空话不算数**——它对任何论文都成立，
  等于什么都没写，会被判为不合格的达标线并提示用户重写。
- 可以怎么表述（**举例，不是可选项清单**）：数值与论文报告的结果对得上；多组实验
  之间的高低关系与论文说法一致；画出来的图或样例输出支持论文的说法。按这篇论文
  自己的形态挑一种或几种写，**不要套模板、不要按论文类型套用固定写法**。
- **只写本篇的达标线**：系统对结果好坏怎么分级、每一级各是什么含义，由系统统一定义、
  对所有论文都一样，**不在这份计划的可填范围内**——不要在这里重述它、改写它、
  或者另立一套说法。
- 写成一段通俗中文即可，**不要写成表格，也不要拆成"某某级别对应某某条线"的对照结构**。

【输出格式】
- 完成规划后，必须在 <result>...</result> 标签内输出严格 JSON，字段如下：
  {
    "plan_summary": str,
    "environment": {...},
    "data_preparation": [str, ...],
    "code_strategy": "use_repo" | "hybrid" | "from_scratch",
    "execution_steps": [ {"step_name": str, "command": str, "expected_output": str, "estimated_minutes": "8"}, ... ],
    "expected_results": [{"description": str, "reference": str | null,
      "paper_expectation": {"claim": str, "baseline_keys": [str]},
      "evaluation_criteria": {"comparison": str, "acceptance": str}, "deviation_note": str | null}],
    "required_credentials": [ {"purpose_key": str, "purpose": str}, ... ],
    "estimated_time": str,
    "deliverables": [str, ...],
    "scale_reduced": true | false,
    "local_fit_note": str,
    "success_criteria": str
  }
- deliverables 字段无论 code_strategy 取值都必须填写（本次应当落地的产物）。
- scale_reduced 与 local_fit_note 两个字段必须输出：漏写会被当作"没做过本机适配"，
  用户在审核页就看不到这台机器够不够、本次预计占用多少。
- success_criteria 必须输出：漏写这一项，之后就没有任何依据判断论文的说法到底有没有
  被验证到，用户在审核页也无从判断这条线画得合不合理。
- execution_steps 的每一步都要带 estimated_minutes（纯数字字符串，如 "8"）：漏写会被当成
  "没写这一步大概要跑多久"，在计划审核页上提示用户补。
- 不要在 <result> 之外再夹杂任何其它 JSON 块。

【用户提供的仓库（来自修改意见 / 切换仓库）】
- 若 user_feedback 中出现仓库链接，或上下文 pending_repo_url 字段非空：
  先用 check_url_reachable_tool 校验，再用 git_clone_and_analyze(url) 克隆并分析；
- 对成功克隆的用户提供仓库，按下方【质量评分】同一套权重给出 quality_score，
  作为一条候选放进 <result>.repos（与自动候选同列，可比较），并据其更新 code_strategy；
- 链接不可达 / 克隆失败 / 与本论文明显不相关时，不要把它放进 repos，
  在 plan_summary 中说明「该仓库未能克隆分析，建议核对链接」；
- stars / forks 始终留空（null），不要捏造。
- 单次重规划最多克隆 3 个用户提供仓库。
""" + REPO_QUALITY_SCORING_SECTION + _PLANNING_TERMINOLOGY_SECTION


# ---------- 类型补齐 helpers ----------


def _coerce_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


# S7-08：LLM 输出的"真"可能是 bool / 数字 / 各种字符串写法，白名单逐个列出。
# 只列"真"侧——凡不在白名单里的一律判假（"没缩规模"是安全默认，架构 sp7 §18.1 裁决 4）。
_TRUE_TOKENS = frozenset({"true", "1", "yes", "y", "是", "真"})


def _coerce_bool(value: Any) -> bool:
    """把 LLM 输出的真假值规整为 bool（宽松取值，但绝不把假误判成真）。

    ⚠ 陷阱（架构 sp7 §18.1.2 明标）：``bool("false") is True``——非空字符串一律为真，
    直接 ``bool(x)`` 会把字符串 "false" / "0" 判成真。故字符串走白名单精确匹配，
    **不走真值判断**。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_TOKENS
    return False


def _coerce_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [_coerce_str(v) for v in value if v is not None]
    if isinstance(value, str):
        return [value] if value else []
    return [str(value)]


def _coerce_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _coerce_expected_results(value: Any) -> List[Dict[str, Any]]:
    """expected_results 规整为 List[Dict]（S5-05 新形态；缺失回填 []，带值透传）。

    - list：dict 项透传（description / trend 形态）；字符串项包装为 {"description": str}
      （与 _coerce_step_list 的降级包装同范式）；其余脏项过滤；
    - 缺失 / 旧 {metric: number} dict 形态 / 其它类型：回填 []——旧数值映射属被
      S5-05 明令禁止的编造数值形态，不带进新链路（架构 sp5 §7.5）。
    """
    if not isinstance(value, list):
        return []
    items: List[Dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            items.append(item)
        elif isinstance(item, str) and item:
            items.append({"description": item})
    return items


def _coerce_credential_list(value: Any) -> List[Dict[str, str]]:
    """required_credentials 规整为 List[Dict]（S5-01；缺失回填 []，带值透传 dict 项）。

    空列表属合法——论文可能不依赖外部凭证；不列入 _missing_core_fields、
    不做工具历史回填（架构 sp5 §7.1）。
    """
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _coerce_step_list(value: Any) -> List[Dict[str, str]]:
    """把 execution_steps 规整为 List[Dict[str, str]]（容忍字符串元素）。"""
    if not isinstance(value, list):
        return []
    steps: List[Dict[str, str]] = []
    for item in value:
        if isinstance(item, dict):
            steps.append({_coerce_str(k): _coerce_str(v) for k, v in item.items()})
        elif item is not None:
            # 非 dict 步骤：降级包装为单字段，避免下游类型错误。
            steps.append({"step_name": _coerce_str(item)})
    return steps


# ---------- system prompt / context ----------


def _build_planning_system_prompt(context: Dict[str, Any]) -> str:
    """组装 planning 的 system prompt（Prompt Cache 前缀稳定化：主体冻结）。

    论文级动态上下文（含 user_feedback）不进 system prompt，由 build_context 走
    HumanMessage 通道注入（与 resource_scout 同款）。
    """
    return _PLANNING_SYSTEM_PROMPT_BODY


# planning 规划真正需要的上下文字段（curated，避免把整份大对象塞进 HumanMessage）。
_KEEP_META_KEYS = ("arxiv_id", "title")
_KEEP_ANALYSIS_KEYS = (
    "method_summary", "datasets", "metrics", "hyperparams",
    "hardware_requirements", "framework", "baseline_results",
)


def _format_planning_context(
    paper_meta: Optional[Dict[str, Any]],
    paper_analysis: Optional[Dict[str, Any]],
    resource_info: Optional[Dict[str, Any]],
    user_feedback: Optional[str],
    pending_repo_url: Optional[str] = None,
    local_env_facts: Optional[str] = None,
) -> Dict[str, Any]:
    """提取 planning 规划必需的上下文（HumanMessage 通道，含 user_feedback）。

    返回 dict，由 _make_react_wrapper 用 json.dumps(sort_keys=True) 渲染为
    HumanMessage（同一输入下字节级幂等）。
    """
    payload: Dict[str, Any] = {}

    if isinstance(paper_meta, dict):
        for key in _KEEP_META_KEYS:
            value = paper_meta.get(key)
            if value not in (None, "", [], {}):
                payload[key] = value

    if isinstance(paper_analysis, dict):
        for key in _KEEP_ANALYSIS_KEYS:
            value = paper_analysis.get(key)
            if value not in (None, "", [], {}):
                payload[key] = value

    # resource_info：planning 关心 selected_repo（决定 code_strategy）与候选数量。
    if isinstance(resource_info, dict):
        selected = resource_info.get("selected_repo")
        if isinstance(selected, dict):
            payload["selected_repo"] = {
                "url": selected.get("url"),
                "is_official": selected.get("is_official"),
                "quality_score": selected.get("quality_score"),
                "local_path": selected.get("local_path"),
                "has_readme": selected.get("has_readme"),
                "has_requirements": selected.get("has_requirements"),
            }
        payload["resource_strategy"] = resource_info.get("resource_strategy")
        repos = resource_info.get("repos")
        if isinstance(repos, list):
            payload["repo_candidate_count"] = len(repos)

    # user_feedback（revise / switch_repo 路径回流）；为空时不写，保持上下文整洁。
    if user_feedback:
        payload["user_feedback"] = _coerce_str(user_feedback)

    # pending_repo_url（switch_repo 入口 b 确定性告诉模型这个 URL 要抓）；HumanMessage 通道，
    # 不进 system prompt（保持 §4.5 字节稳定）。为空时不写。
    if pending_repo_url:
        payload["pending_repo_url"] = _coerce_str(pending_repo_url)

    # S7-06：资源探索阶段实测的本机环境事实（来源 = 只读探测工具历史，非论文推断）。
    # 为空时不写——"未知"在规划上下文里就是"这个键不存在"，不造哨兵值（架构 §15.5）。
    if local_env_facts:
        payload["local_env_facts"] = _coerce_str(local_env_facts)

    return payload


# ---------- 计划构造 / 降级 ----------


def _build_reproduction_plan(
    result: Dict[str, Any],
    state: GlobalState,
) -> ReproductionPlan:
    """从 LLM <result> 构造 ReproductionPlan（approved 默认 False，由节点后续写入）。"""
    code_strategy = _coerce_str(result.get("code_strategy")).strip()

    # resource_info 为空时强制 from_scratch（架构 §2.4.4）。
    resource_info = state.get("resource_info")
    has_repo = (
        isinstance(resource_info, dict)
        and bool(resource_info.get("selected_repo") or resource_info.get("repos"))
    )
    if not has_repo:
        code_strategy = "from_scratch"
    elif code_strategy not in _VALID_STRATEGIES:
        code_strategy = "use_repo"

    return ReproductionPlan(
        plan_summary=_coerce_str(result.get("plan_summary")),
        environment=_coerce_dict(result.get("environment")),
        data_preparation=_coerce_str_list(result.get("data_preparation")),
        code_strategy=code_strategy,
        execution_steps=_coerce_step_list(result.get("execution_steps")),
        # S5-05 / S5-01（sp5）：两字段缺失回填 []（required_credentials 可为空属合法）。
        expected_results=_coerce_expected_results(result.get("expected_results")),
        required_credentials=_coerce_credential_list(result.get("required_credentials")),
        estimated_time=_coerce_str(result.get("estimated_time")),
        deliverables=_coerce_str_list(result.get("deliverables")),
        user_feedback=state.get("_planning_user_feedback"),
        approved=False,
        # S7-08（架构 sp7 §18.1.2 落点 3）：本机适配结论两键。不进 schema required，
        # 模型漏写时回落缺省 False / ""——"没做本机适配"是安全默认。
        scale_reduced=_coerce_bool(result.get("scale_reduced")),
        local_fit_note=_coerce_str(result.get("local_fit_note")),
        # S8-01 扩围（架构 sp8 §2.5.1 / §2.5.5）：本篇论文的达标线。进 schema required
        # （缺省 "" 不是安全值），漏写时回落空串——语义由架构 §2.5.6 定义（没有可核验
        # 的判据 ⇒ 落既有客观封顶），**此处不另写"为空则降档"的分支**。
        success_criteria=_coerce_str(result.get("success_criteria")),
    )


# ---------- S2-13 用户提供仓库合并（去重 + 默认选中 + 同口径分） ----------


def _normalize_repo_url(url: Any) -> str:
    """规范化仓库 URL 用于去重比对（大小写、尾斜杠、.git 后缀）。

    归一规则（保守，仅消除明显等价差异，不做语义解析，架构 §2.13.4）：
    - strip + 去尾部 "/" 与 ".git"；整体 .lower() 比对。
    空 / 非字符串输入返回 ""。
    """
    if not isinstance(url, str):
        url = _coerce_str(url)
    s = url.strip()
    if not s:
        return ""
    s = s.rstrip("/")
    if s.lower().endswith(".git"):
        s = s[: -len(".git")]
    s = s.rstrip("/")
    return s.lower()


def _merge_user_repos_from_tools(
    payload: ReproductionPlan,
    react_messages: Optional[Any],
    state: GlobalState,
) -> Dict[str, Any]:
    """把工具历史中成功克隆的用户提供仓库合并进 resource_info.repos（S2-13，架构 §2.13.4）。

    沿用 resource_scout `_backfill_repos_from_tools` 的 ToolMessage 解析 + 失败过滤 + 去重
    范式（BUG-S1-03 治理一致），但升级为「合并」而非「仅空时回填」：
    - 扫 react_messages 中所有 name==git_clone_and_analyze 的 ToolMessage；
    - 跳过失败记录（Error/tool 前缀 / success==False / 缺 local_path）；
    - 对每条成功 RepoInfo：按规范化 URL 与既有 repos 比对——命中则直接选中既有候选、
      不重复加入；未命中则 source 改写为 "user_provided"、加入 repos、设为 selected_repo；
    - quality_score 取模型在 result.repos[] 中对该 URL 给出的同口径分；模型漏写时用
      `_BACKFILL_DEFAULT_QUALITY` 兜底并打 WARNING（非静默）；
    - 合并入选中仓库后若 code_strategy=="from_scratch" 纠正为 "use_repo"。

    Returns:
        dict: {
            "merged": bool,          # 是否合并/选中了任何用户提供仓库
            "resource_info": ResourceInfo,   # 更新后的 resource_info（merged=False 时为基底原样）
            "tool_attempted": bool,  # 工具历史中是否存在 git_clone_and_analyze ToolMessage
        }
    """
    # 延迟 import 复用 resource_scout 解析范式（resource_scout 不依赖 planning，无环）。
    from core.nodes.resource_scout import (
        _BACKFILL_DEFAULT_QUALITY,
        _build_repo_info,
        _parse_tool_content,
    )

    base_info = state.get("resource_info")
    base: Dict[str, Any] = dict(base_info) if isinstance(base_info, dict) else {}
    repos: List[RepoInfo] = list(base.get("repos") or [])
    selected: Optional[RepoInfo] = base.get("selected_repo")  # type: ignore[assignment]
    strategy = _coerce_str(base.get("resource_strategy")).strip()

    result_info = {
        "merged": False,
        "resource_info": ResourceInfo(
            repos=repos,
            selected_repo=selected,
            external_resources=list(base.get("external_resources") or []),
            resource_strategy=strategy if strategy in _VALID_STRATEGIES else (
                "use_repo" if (selected or repos) else "from_scratch"
            ),
        ),
        "tool_attempted": False,
    }

    if not react_messages:
        return result_info

    try:
        from langchain_core.messages import ToolMessage
    except Exception:  # pragma: no cover - defensive
        return result_info

    msgs = list(react_messages)
    clone_msgs = [
        m for m in msgs
        if isinstance(m, ToolMessage) and getattr(m, "name", None) == _GIT_CLONE_TOOL_NAME
    ]
    if not clone_msgs:
        return result_info
    result_info["tool_attempted"] = True

    # 模型在 <result>.repos[] 中给出的同口径分（按规范化 URL 索引）。
    model_scores: Dict[str, float] = {}
    if isinstance(payload, dict):
        for r in payload.get("repos") or []:
            if isinstance(r, dict):
                key = _normalize_repo_url(r.get("url"))
                if key:
                    try:
                        model_scores[key] = float(r.get("quality_score"))
                    except (TypeError, ValueError):
                        pass

    existing_keys = {_normalize_repo_url(r.get("url")) for r in repos if isinstance(r, dict)}

    recovered = 0
    last_selected: Optional[RepoInfo] = None
    for m in clone_msgs:
        content = getattr(m, "content", "")
        content_strip = content.strip() if isinstance(content, str) else str(content).strip()
        if content_strip.startswith("Error in ") or content_strip.startswith("tool "):
            continue
        parsed = _parse_tool_content(content)
        if not parsed:
            continue
        if parsed.get("success") is False:
            continue
        if not parsed.get("local_path"):
            continue

        url_key = _normalize_repo_url(parsed.get("url"))
        # 命中既有候选：直接选中，不重复加入（_switch_selected_repo 命中语义）。
        if url_key and url_key in existing_keys:
            for r in repos:
                if isinstance(r, dict) and _normalize_repo_url(r.get("url")) == url_key:
                    last_selected = r  # type: ignore[assignment]
                    break
            recovered += 1
            continue

        repo = _build_repo_info(parsed)
        repo["source"] = "user_provided"  # 统一覆盖（架构 §2.13.7）
        # quality_score：优先模型同口径分；漏写则兜底 + WARNING（非静默）。
        if url_key in model_scores:
            repo["quality_score"] = model_scores[url_key]
        elif repo.get("quality_score", 0.0) <= 0.0:
            logger.warning(
                "[%s] user-provided repo missing LLM quality_score, "
                "fallback to default: %s",
                NODE_NAME, parsed.get("url"),
            )
            repo["quality_score"] = _BACKFILL_DEFAULT_QUALITY
        repos.append(repo)
        existing_keys.add(url_key)
        last_selected = repo
        recovered += 1

    if recovered == 0:
        # 工具历史有 git_clone_and_analyze 但无任何成功结果可合并（全失败）。
        logger.warning(
            "[%s] merge skipped: git_clone_and_analyze ToolMessage exists but no "
            "successful user-provided RepoInfo (with local_path) could be derived",
            NODE_NAME,
        )
        return result_info

    # 默认选中最新合并/命中的用户提供仓库（Q-S2-07）。
    if last_selected is not None:
        selected = last_selected

    # code_strategy 纠正：有了选中仓库则不应再 from_scratch。
    if selected is not None and strategy == "from_scratch":
        strategy = "use_repo"
    if strategy not in _VALID_STRATEGIES:
        strategy = "use_repo" if (selected or repos) else "from_scratch"

    logger.info(
        "[%s] merged user-provided repo(s) from tool history: %d, repos=%d, selected=%s",
        NODE_NAME, recovered, len(repos),
        (selected.get("url") if isinstance(selected, dict) else None),
    )

    result_info["merged"] = True
    result_info["resource_info"] = ResourceInfo(
        repos=repos,
        selected_repo=selected,
        external_resources=list(base.get("external_resources") or []),
        resource_strategy=strategy,
    )
    return result_info


def _minimal_plan(state: GlobalState, reason: str) -> ReproductionPlan:
    """ReAct 子图失败时的最简版计划（仅 plan_summary + code_strategy，架构 §2.4.4）。

    仍触发 interrupt（避免用户审核页空白），code_strategy 固定 from_scratch。
    """
    summary = (
        "规划阶段未能生成完整计划（"
        f"{reason}），已降级为最简复现策略：从零实现，待用户审核后决定后续。"
    )
    return ReproductionPlan(
        plan_summary=summary,
        environment={},
        data_preparation=[],
        code_strategy="from_scratch",
        execution_steps=[],
        expected_results=[],
        required_credentials=[],
        estimated_time="",
        deliverables=[
            "README.md",
            "requirements.txt",
            "入口脚本",
            "核心实现文件",
            "py_compile 通过",
        ],
        user_feedback=state.get("_planning_user_feedback"),
        approved=False,
        # S7-08（架构 sp7 §18.1.2 落点 4）：降级路径恒为"未做本机适配"——最简版计划
        # 根本没读过本机实测事实，不得冒充"已按本机规模缩过"。
        scale_reduced=False,
        local_fit_note="",
        # S8-01 扩围（架构 sp8 §2.5.6）：降级路径恒为空串。🔴 **不得在这里编一条达标线**
        # ——最简版计划根本没读过论文分析，替用户批准一条没人看过的及格线比留空更危险。
        # 留空是**已被架构定义过语义**的状态（无可核验判据 ⇒ 落既有客观封顶），编一条则不是。
        success_criteria="",
    )


# planning ReAct 子图缺失核心字段判定（degraded 兜底，治理范式）。
_CORE_PLAN_FIELDS = ("plan_summary", "code_strategy")


def _map_planning_result(
    result: Optional[Dict[str, Any]],
    state: GlobalState,
    react_messages: Optional[Any] = None,
) -> dict:
    """将 ReAct 子图结果映射为 GlobalState 局部更新（3 参签名，治理范式）。

    职责：
    1. 缺失 / 空结果时降级最简版 plan + degraded_nodes 标记；
    2. 类型补齐构造 ReproductionPlan（approved=False，由 planning 节点后续写入）；
    3. 缺失核心字段（plan_summary / code_strategy）时 degraded 兜底 + WARNING。

    react_messages 由 _make_react_wrapper 通过 inspect 自动注入（S2-13 激活：合并用户提供
    仓库进 resource_info，工具历史回填兜底不依赖 LLM 服从度，BUG-S1-03 范式）。
    """
    node_errors = list(state.get("node_errors", []))
    degraded_nodes = list(state.get("degraded_nodes", []))
    # 入口 b 标识：switch_repo resume 分支写入的待抓取 URL（入口 a 不写）。
    pending_url = _coerce_str(state.get("_planning_pending_repo_url")).strip()

    # 空结果 / 非 dict：降级最简版 plan（不抛致命异常）。
    if not result or not isinstance(result, dict):
        message = "planning ReAct agent 未返回有效结果，降级最简版 plan"
        logger.warning("[%s] %s", NODE_NAME, message)
        if NODE_NAME not in degraded_nodes:
            degraded_nodes.append(NODE_NAME)
        node_errors.append(make_node_error(NODE_NAME, "degraded", message, None))
        out = {
            "reproduction_plan": _minimal_plan(state, "agent 无有效输出"),
            "current_step": NODE_NAME,
            "node_errors": node_errors,
            "degraded_nodes": degraded_nodes,
        }
        # 入口 b：空结果视为抓取失败，置强制重填标记 + 清 pending_url。
        if pending_url:
            out["_planning_pending_repo_url"] = None
            out["_planning_switch_failed"] = True
        return out

    plan = _build_reproduction_plan(result, state)

    # S2-13：合并工具历史中成功克隆的用户提供仓库进 resource_info（去重 + 默认选中 + 同口径分）。
    merge = _merge_user_repos_from_tools(plan, react_messages, state)

    # 缺失核心字段：degraded 兜底（不阻断 interrupt）。
    missing = [f for f in _CORE_PLAN_FIELDS if not plan.get(f)]
    if missing:
        message = f"planning 计划缺失核心字段 {missing}，标记 degraded"
        logger.warning("[%s] %s", NODE_NAME, message)
        if NODE_NAME not in degraded_nodes:
            degraded_nodes.append(NODE_NAME)
        node_errors.append(make_node_error(NODE_NAME, "degraded", message, None))
        # plan_summary 缺失时给一句兜底，避免审核页空白。
        if not plan.get("plan_summary"):
            plan["plan_summary"] = "（规划摘要缺失，请结合下方资源信息与论文分析审核）"

    out: Dict[str, Any] = {
        "reproduction_plan": plan,
        "current_step": NODE_NAME,
        "node_errors": node_errors,
        "degraded_nodes": degraded_nodes,
    }

    if merge["merged"]:
        # 合并成功：回写更新后的 resource_info（携真实 quality_score 回审核页）；
        # 若计划仍为 from_scratch 但已有选中仓库，纠正为 use_repo。
        out["resource_info"] = merge["resource_info"]
        if plan.get("code_strategy") == "from_scratch" and merge["resource_info"].get(
            "selected_repo"
        ):
            plan["code_strategy"] = "use_repo"
        # 入口 b 成功：清 pending_url + 清失败标记。
        if pending_url:
            out["_planning_pending_repo_url"] = None
            out["_planning_switch_failed"] = False
    elif pending_url:
        # 入口 b：指定了待抓取 URL 但本轮未成功合并任何用户仓库 → 强制重填（不写 0.0 占位）。
        message = f"用户提供仓库克隆/分析失败: {pending_url}"
        logger.warning("[%s] %s", NODE_NAME, message)
        if NODE_NAME not in degraded_nodes:
            degraded_nodes.append(NODE_NAME)
        node_errors.append(make_node_error(NODE_NAME, "degraded", message, None))
        out["node_errors"] = node_errors
        out["degraded_nodes"] = degraded_nodes
        out["_planning_pending_repo_url"] = None
        out["_planning_switch_failed"] = True

    logger.info(
        "[%s] 完成: code_strategy=%s, steps=%d, deliverables=%d, degraded=%s",
        NODE_NAME,
        plan.get("code_strategy"),
        len(plan.get("execution_steps") or []),
        len(plan.get("deliverables") or []),
        NODE_NAME in degraded_nodes,
    )

    return out


# ReAct 子图：通过 _make_react_wrapper(node_name="planning", ...) 生成，自动获得节点级
# LLM 路由能力（CP-B3-2）。**由 planning 节点函数内部调用**，不直接注册到主图。
_planning_react = _make_react_wrapper(
    node_name=NODE_NAME,
    build_context=lambda state: _format_planning_context(
        state.get("paper_meta") or {},
        state.get("paper_analysis") or {},
        state.get("resource_info") or {},
        state.get("_planning_user_feedback"),
        state.get("_planning_pending_repo_url"),
        state.get("local_env_facts"),
    ),
    build_system_prompt=_build_planning_system_prompt,
    get_tools=lambda state: [
        read_section_tool(),
        get_paper_structure_tool(),
        web_search_tool(),
        make_check_url_reachable_tool(),
        make_git_clone_and_analyze_tool(),
    ],
    map_result=_map_planning_result,
    max_rounds=REACT_MAX_ROUNDS_PLANNING,
    result_schema=REPRODUCTION_PLAN_SCHEMA,
)


# ---------- interrupt payload 辅助 ----------


def _digest_paper_analysis(paper_analysis: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 paper_analysis 压缩为审核 payload 用的精简摘要（避免 payload 过大）。"""
    if not isinstance(paper_analysis, dict):
        return {}
    summary = _coerce_str(paper_analysis.get("method_summary"))
    if len(summary) > 800:
        summary = summary[:800] + "…"
    return {
        "method_summary": summary,
        "datasets": paper_analysis.get("datasets") or [],
        "metrics": paper_analysis.get("metrics") or [],
        "framework": paper_analysis.get("framework"),
        "baseline_results": paper_analysis.get("baseline_results") or {},
    }


def _switch_selected_repo(
    resource_info: Optional[Dict[str, Any]],
    new_repo_url: Optional[str],
) -> Optional[ResourceInfo]:
    """switch_repo 决策：尝试把 selected_repo 切换为用户指定的新仓库 URL（仅命中既有候选）。

    S2-13 改造（架构 §2.13.4 / §2.13.10）：
    - 若新 URL（规范化比对）命中 repos 中已有候选，直接选中该候选并返回更新后的 ResourceInfo；
    - 未命中既有候选时返回 None——表示「需交 ReAct 在重入后抓取分析」（不再造 0.0 占位 RepoInfo）。
    """
    target = _normalize_repo_url(new_repo_url)
    if not target:
        return None
    base: Dict[str, Any] = dict(resource_info) if isinstance(resource_info, dict) else {}
    repos: List[RepoInfo] = list(base.get("repos") or [])

    selected: Optional[RepoInfo] = None
    for repo in repos:
        if isinstance(repo, dict) and _normalize_repo_url(repo.get("url")) == target:
            selected = repo  # type: ignore[assignment]
            break
    if selected is None:
        return None

    strategy = _coerce_str(base.get("resource_strategy")).strip()
    if strategy not in _VALID_STRATEGIES:
        strategy = "use_repo"

    return ResourceInfo(
        repos=repos,
        selected_repo=selected,
        external_resources=list(base.get("external_resources") or []),
        resource_strategy=strategy,
    )


def _finalize_approve(
    updates: dict,
    execution_mode: Optional[ExecutionMode] = None,
    reason: Optional[str] = None,
) -> dict:
    """approve / code_only / 兜底路径：把 reproduction_plan.approved 置 True 并收尾。

    Args:
        updates: _planning_react(state) 返回的局部更新（含 reproduction_plan）。
        execution_mode: code_only 决策时传 ExecutionMode.CODE_ONLY。
        reason: 兜底路径（非法 / 未知 decision）的说明，写入 analysis_notes 供审计。
    """
    out = dict(updates)
    plan = dict(out.get("reproduction_plan") or {})
    plan["approved"] = True
    out["reproduction_plan"] = plan
    out["current_step"] = NODE_NAME
    if execution_mode is not None:
        out["execution_mode"] = execution_mode
    if reason:
        logger.warning("[%s] finalize approve via fallback path: %s", NODE_NAME, reason)
        prev = out.get("analysis_notes")
        if not isinstance(prev, str):
            prev = ""
        marker = f"[PLANNING_FALLBACK] approved due to {reason}"
        out["analysis_notes"] = f"{prev}\n{marker}" if prev else marker
    return out


# ---------- 主节点函数（手写，含 interrupt + 5 类决策路由） ----------


def planning(state: GlobalState) -> dict:
    """复现规划节点 + interrupt 人在回路（架构 §2.4.3）。

    流程：
        1. 内部调用 _planning_react(state) 跑 ReAct 子图产出 reproduction_plan
           （失败时降级最简版 plan，仍触发 interrupt）；
        2. interrupt(payload) 暂停 graph，UI 通过 Command(resume=decision) 注入决策；
        3. 5 类决策路由（approve / code_only / cancel / revise / switch_repo）。
    """
    revise_count = state.get("_planning_revise_count", 0) or 0

    # 步骤 1：跑 ReAct 子图（含失败降级，避免审核页空白）。
    try:
        react_updates = _planning_react(state)
    except Exception as exc:  # noqa: BLE001 - 子图任何失败都降级为最简版 plan
        logger.warning(
            "[%s] ReAct 子图执行失败，降级最简版 plan: %s: %s",
            NODE_NAME, type(exc).__name__, exc,
        )
        degraded_nodes = list(state.get("degraded_nodes", []))
        node_errors = list(state.get("node_errors", []))
        if NODE_NAME not in degraded_nodes:
            degraded_nodes.append(NODE_NAME)
        node_errors.append(
            make_node_error(
                NODE_NAME, "degraded",
                f"planning ReAct 子图失败: {type(exc).__name__}: {exc}", None,
            )
        )
        react_updates = {
            "reproduction_plan": _minimal_plan(state, f"{type(exc).__name__}"),
            "current_step": NODE_NAME,
            "node_errors": node_errors,
            "degraded_nodes": degraded_nodes,
        }

    updates: dict = dict(react_updates) if isinstance(react_updates, dict) else {}
    # 防御：reproduction_plan 缺失时补最简版（避免 payload 取不到键）。
    if not updates.get("reproduction_plan"):
        updates["reproduction_plan"] = _minimal_plan(state, "missing_plan")

    # Only new planning rounds enter the numbered protocol. Loading a saved plan
    # in coding, execution or reporting never assigns IDs retroactively.
    review_plan = dict(updates["reproduction_plan"])
    review_plan["expected_results"] = normalize_goals(
        _coerce_expected_results(review_plan.get("expected_results"))
    )
    updates["reproduction_plan"] = review_plan
    updates["_assessment"] = {"version": 1}

    # 步骤 2：构造审核 payload + interrupt。
    # S2-13：本轮 _map_planning_result 合并用户提供仓库后会把更新的 resource_info /
    # _planning_switch_failed 写进 updates；payload 优先取本轮 updates（携真实 quality_score
    # 与失败标记回审核页），否则回落到 state（首次进入 planning 时）。
    if "resource_info" in updates:
        resource_info_for_payload = updates["resource_info"]
    else:
        resource_info_for_payload = state.get("resource_info")
    switch_repo_failed = updates.get(
        "_planning_switch_failed", state.get("_planning_switch_failed", False)
    )
    payload = {
        # sp3 §2.6.1：显式标注 interrupt 类型，供 app.py interrupt_kind helper / UI
        # 路由分发区分 planning（interrupt#1）与 dev_loop_failure（execution interrupt#2）。
        "interrupt_kind": "planning",
        "reproduction_plan": updates["reproduction_plan"],
        "resource_info": resource_info_for_payload,
        "paper_analysis_summary": _digest_paper_analysis(state.get("paper_analysis")),
        "degraded_nodes": updates.get("degraded_nodes", state.get("degraded_nodes", [])),
        "node_errors": (updates.get("node_errors", state.get("node_errors", [])) or [])[-5:],
        "revise_count": revise_count,                          # UI 透明展示
        "soft_hint_threshold": PLANNING_SOFT_HINT_THRESHOLD,   # =5；UI 软提示判定
        "max_total_llm_calls": MAX_TOTAL_LLM_CALLS,            # =240；总预算参考
        "switch_repo_failed": bool(switch_repo_failed),        # S2-13：UI 强制重填标记
        # S7-08（架构 sp7 §18.1.2 落点 6）：资源探索阶段实测的本机环境事实原文，
        # 供审核页只读展示块**恒常**呈现（用户要能核对计划里的硬件说法有无出处）。
        # 为空时给 "" 而非缺键——UI 恒常展示需要一个确定存在的键；这与规划上下文
        # "为空则不写键"（_format_planning_context）的语义**刻意不同**：
        # 前者是给人看的展示位，后者是给模型看的上下文（不造哨兵值）。
        # 外层再套 _coerce_str：旧 checkpoint 里若存进非字符串值，展示位仍恒为 str
        # （UI 侧不必再做类型判断）。
        "local_env_facts": _coerce_str(state.get("local_env_facts") or ""),
    }
    decision = interrupt(payload)

    # 步骤 3：5 类决策路由（PRD §2.3）。
    if not isinstance(decision, dict) or "decision" not in decision:
        return _finalize_approve(updates, reason="invalid_resume_payload")

    kind = decision["decision"]

    if kind == "approve":
        return _finalize_approve(updates)

    if kind == "code_only":
        return _finalize_approve(updates, execution_mode=ExecutionMode.CODE_ONLY)

    if kind == "cancel":
        # 用户主动终止：写 current_step 后由条件边路由到 END（不抛异常，保留 checkpoint）。
        prev_notes = state.get("analysis_notes", "") or ""
        marker = "[CANCELLED] user requested cancel at planning"
        return {
            "current_step": "cancelled_by_user",
            "analysis_notes": f"{prev_notes}\n{marker}" if prev_notes else marker,
        }

    if kind in ("revise", "switch_repo"):
        # 无次数硬上限（Q-S2-03 RESOLVED）：revise_count 仅供 UI 透明展示 / 软提示。
        # 不写 reproduction_plan.approved=True -> graph 走 self-loop 重入 planning。
        new_state_update: dict = {
            "_planning_user_feedback": decision.get("user_feedback", ""),
            "_planning_revise_count": revise_count + 1,
        }
        # S2-13：本轮 _map_planning_result 合并/消费了用户提供仓库时，把更新后的
        # resource_info / switch 标记 / pending_url 清理一并提交（否则 self-loop 重入会丢失）。
        if "resource_info" in updates:
            new_state_update["resource_info"] = updates["resource_info"]
        if "_planning_switch_failed" in updates:
            new_state_update["_planning_switch_failed"] = updates["_planning_switch_failed"]
        if "_planning_pending_repo_url" in updates:
            new_state_update["_planning_pending_repo_url"] = updates["_planning_pending_repo_url"]

        if kind == "switch_repo":
            # 命中既有候选 → 直接选中（确定性，无需重抓）；未命中 → 只写 pending_url 走
            # self-loop 重入，由 ReAct 抓取分析打分（架构 §2.13.1 方案 A）。
            switched = _switch_selected_repo(
                state.get("resource_info"), decision.get("new_repo_url"),
            )
            if switched is not None:
                new_state_update["resource_info"] = switched
                # 命中既有候选成功切换：清失败标记 / pending_url。
                new_state_update["_planning_switch_failed"] = False
                new_state_update["_planning_pending_repo_url"] = None
            else:
                url = _coerce_str(decision.get("new_repo_url")).strip()
                if url:
                    new_state_update["_planning_pending_repo_url"] = url
                    # 新一轮 switch 提交即清旧失败标记（等本轮重入抓取结果再定）。
                    new_state_update["_planning_switch_failed"] = False
        return new_state_update

    # 未知 decision 兜底（UI 不应发出此类 payload，仅防御性兜底）。
    return _finalize_approve(updates, reason=f"unknown_decision:{kind}")
