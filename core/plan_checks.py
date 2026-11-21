"""plan_checks.py — 计划自洽确定性交叉检查（S6-05，架构 §7.5；S7-10 扩两条 + 共用谓词；
S8-11 扩第六条；S8-12 扩第七条）。

零 LLM、零 state 写入的纯函数模块。
调用 check_plan(plan, resource_info[, paper_analysis]) 返回警示列表，
由 UI 渲染消费（不阻断审批）。

七条规则（rule 用字符串字面量，不建 Enum）：
  W1 数据步骤脱节 ── data_preparation 非空 ∧ 执行步骤无数据关键词
  W2 指标产出脱节 ── expected_results 非空 ∧ 执行步骤无实验/指标关键词
  W3 数据不可得   ── resource_info 无 dataset ∧ selected_repo=None ∧ data_preparation 非空
  W4 步骤进参考仓库目录 ── 任一步骤的顶层子命令 `cd` 到参考仓库（S7-10 约束 A 软防线）
  W5 步骤内联写代码     ── 任一步骤命中 is_inline_code_write（S7-10 约束 B/C 的计划期观测）
  W6 达标线没引用论文主张 ── 本篇达标线未出现论文分析里的任何事实层名词
                            （S8-11 护栏 3，架构 sp8 §15；只产警示、不阻断审批）
  W7 长跑步骤没声明时长 ── 任一步骤的 command 命中大样本 / 训练类关键词 ∧ 该步
                            `estimated_minutes` 缺失 / 空 / 非数字
                            （S8-12 单步预算落点二，架构 sp8 §19.5 第 2 条；
                             只判"有没有声明"、不判阈值；只产警示、不阻断审批）

S8-12（单步预算）沿 S8-11 的同一条落点纪律：**只在末尾新增第七段，前面六段一字不动**。
W7 **只读 `plan`**、不需要新形参 ⇒ `check_plan` 签名不变；W1~W6 的 rule 字符串、
message 与触发条件逐字节未改（AC-S8-27④）。

S8-11（护栏 3 落点，架构 sp8 §15.1/§15.2）：**零改动红线本次再解锁，范围严格限于两项**
——①新增 W6；②`check_plan` 加**一个带默认值的关键字形参** `paper_analysis`。其余一字
不动。既有五条 W 的 rule 字符串、message、触发条件逐字节未改；既有调用点不改也能跑
（默认 `None` ⇒ 候选集为空 ⇒ W6 不触发 ⇒ 既有行为字节级零扰动）。先例：S7-10 曾解锁过
一次（W4/W5 就是那次加的）。

S7-10（约束 A/B/C 落点对齐）新增职责：本模块额外承载 **`is_inline_code_write` 这条
共用纯谓词**——同一条不变量在**计划期**（W5，本模块）与**执行期**（`run_in_sandbox`
工具层硬拦截）**各查一次，一处定义两处调用**，不是造两套机制。谓词住这里的理由是
本模块位于 `core/` 顶层、零项目内依赖，被 `core.nodes.execution` import 不成环。

S7-12（沙箱 shell 元字符）沿同一条落点纪律再放一条共用纯谓词：
`has_unsupported_shell_syntax` —— 沙箱禁 shell，管道 / 重定向这类元字符**现在就已经
不生效**（被静默当普通参数传给程序，还回 exit_code=0）。该谓词由 execution 与 coding
两处工具层共用，**命中即拒**，把「悄悄不工作」改成「明说不工作 + 指路」。它**不参与
check_plan 的任何一条 W 规则**（计划期不产警示），住这里只为"一处定义两处调用"。

误报防线（R-S6-A5）：关键词宁窄勿宽；警示不阻断审批；纯函数调用方决定展示方式。
S7-10 补一条：W4/W5 同样**只产警示、不阻断审批**——人在回路的计划审核本身就是硬门；
约束 C 的**硬**保证在工具层（命中即拒、不进台账），本模块只负责把它前移成可见告警。
"""
from __future__ import annotations

from core import shell_tokens
from pathlib import PurePosixPath
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

# ──────────────────────────────────────────────────────────────────────────────
# 关键词静态小表（宁窄勿宽——宁漏报不误报）
# ──────────────────────────────────────────────────────────────────────────────

# W1：数据准备相关关键词（英文全小写匹配，中文直接 in 判断）
_DATA_KEYWORDS: List[str] = [
    "data",
    "dataset",
    "download",
    "prepare",
    "预处理",
    "数据",
]

# W2：实验/指标相关关键词
_METRIC_KEYWORDS: List[str] = [
    "run",
    "train",
    "eval",
    "experiment",
    "metric",
    "summary.json",
    "实验",
    "评测",
    "指标",
]

# W7：大样本 / 训练类关键词（S8-12，架构 sp8 §19.5 第 2 条）
#
# 这一张表只回答一个问题：**这条命令看起来会不会跑很久**。它**不判阈值**
# （声明了 `"45"` 分钟也照样不报——W7 只管"你连打算跑多久都没写"，PRD §9.6 U-1）。
#
# 宁窄勿宽（R-S6-A5）：只收"一眼就是长跑"的词，**不收** run / exec / experiment 这类
# 任何计划都会出现的动词——它们的命中率高但信息量是零，只会把 W7 变成噪声。
# 真跑现场撞超时的那一步就是「10k 规模 exact t-SNE 对比」，故 t-SNE 与明确的规模数字
# 都在表内。
#
# ⚠ 已接受的误报残留（如实登记，不包装）：`constraints` 里含子串 `train`，
# 于是「装依赖时带约束文件」那一步可能被多报一条 W7。代价是一条**不阻断审批**的警示，
# 比漏掉真长跑小得多；若日后语料证明这一条噪声不可接受，改的是本表，**不是加第二条规则**。
_TRAINING_KEYWORDS: List[str] = [
    # 训练 / 微调 / 预训练（裸词 `train` 已覆盖 train.py / train_model / torchrun train）
    "train",
    "finetune",
    "fine-tune",
    "pretrain",
    "pre-train",
    # 多轮：epoch 本身就是"要跑很多遍"的量尺
    "epoch",
    # 大样本量的降维 / 调参（t-SNE 那条是 D-S8-01 的真实现场）
    "t-sne",
    "tsne",
    "grid search",
    "hyperparameter",
    "sweep",
    # 明确的规模数字
    "10k",
    "10000",
    "100k",
    "million",
]


# ──────────────────────────────────────────────────────────────────────────────
# S7-10 约束 C：内联写码判定（共用纯谓词，计划期 W5 + 执行期工具层共用）
# ──────────────────────────────────────────────────────────────────────────────

#: 行内 ``python -c`` 载荷的字符数上限；超过即判「在命令行里写代码」。
#:
#: **定稿值 120（Q-S7-21，2026-07-31 用两轮真实日志语料标定，不是拍脑袋）**。
#: 语料 = ``workspace/1802.03426/code/exec_logs/round_0.log`` + ``round_1.log`` 的
#: 全部 ``python -c`` 子命令（两轮各 7 条，**去重后 9 条**——见架构 §19.5 那张 9 行
#: 标定表；dev-plan 与本处早先写的"8 条"是笔误，已由 §48 P-34 订正，阈值结论不变）：
#:
#:   必须放行（真·短探针）      36 / 46 / 98
#:   必须命中（在命令行里写码）  127 / 144 / 183 / 510 / 1304
#:
#: ⇒ 可行窗口 **[98, 126]**，120 落在窗口内。其中 183 那条（加载真实数据集 + 按论文
#: 超参跑完整降维 + 打印结果）被架构重标为「把整条实验流水线塞进命令行」= PRD §12.5.3
#: 定义的**形态 2**，必须命中；181 那条（三连 mkdir）在窗口内任何取值下都会被拒，
#: 属**预期命中且可恢复**（拒绝文案会指路"拆短或先落成脚本"），不算误伤。
#:
#: ⚠ **单一规则，不做动词枚举、不做后缀白名单**（PRD §12.3 非目标 5 + dev-plan §41.3
#: 红线末条 + Q-S7-24）。dev-plan R-S7-48 原回退列写的"上调 200 + 补 OR 分支"**已作废**：
#: T=200 会在 [120,200] 区间给形态 2 开门，而 183 正是这扇门里真实存在的样本。
#: 需要调值时**只能在可行窗口 [98,126] 内单点调整**；窗口被新语料证伪时回头重议手段，
#: **不得自行新增第二条规则**。
#:
#: 已知且被接受的残留（R-S7-57）：极短写码（如 ``open('x.py','w').write('pass')`` 约 30
#: 字符）任何可行阈值都拦不住 —— 这是"单一规则"的代价，由约束 B（计划不写占位步骤）
#: + W5 + 人在回路审核兜。**不得以此为由回头加动词枚举。**
_INLINE_PY_MAX_CHARS: int = 120

#: 被认作 Python 解释器的可执行文件名（含 venv 绝对路径形态，取 basename 判断）。
_PYTHON_BASENAMES: Tuple[str, ...] = ("py",)

#: ``env`` 包装器的可执行名（``env python -c ...`` 是实测出现过的形态）。
_ENV_WRAPPER_BASENAME: str = "env"

#: CPython **命令行文法**里"额外吃一个参数"的短选项（``-X utf8`` / ``-W ignore`` / ``-Q new``）。
#:
#: ⚠ 这**不是第二条判定规则**：它只用于在 argv 里**定位 ``-c`` 载荷的真实位置**，
#: 不参与"是不是在写代码"的判断——判断永远只有"载荷长度 > 阈值"这一条
#: （PRD §12.3 非目标 5 / Q-S7-24）。把解释器的选项文法和内容判据混为一谈，
#: 就会走回被明令作废的"动词 / 后缀枚举"老路。
_PY_OPTS_TAKING_ARG: str = "XWQ"

#: ``-m <module>``：其后的一切（含 ``-c``）都属于该模块，不再是解释器自己的选项。
#: 这条正是 ``python -m pip install -c constraints.txt`` 不被误判的依据。
_PY_OPT_MODULE: str = "m"


def _basename(token: str) -> str:
    """取可执行路径的文件名（兼容 Windows 反斜杠形态）。"""
    return PurePosixPath(token.replace("\\", "/")).name


def _is_python_exe(token: str) -> bool:
    """该 token 是否为 Python 解释器（裸 ``python`` / ``python3.11`` / venv 绝对路径均算）。"""
    if not token:
        return False
    name = _basename(token)
    return name.startswith("python") or name in _PYTHON_BASENAMES


def _python_exe_index(argv: List[str]) -> Optional[int]:
    """定位 argv 里 Python 解释器所在的下标（这条 argv 不是 Python 命令则 None）。

    通常就是 ``argv[0]``；额外覆盖 ``env [VAR=VALUE ...] python ...`` 这一层包装
    （BUG-S7-10-01 实测的绕过形态之一）。``bash`` / ``pip`` / ``node`` 等其它程序
    一律返回 None ⇒ 它们的 ``-c`` 参数与本谓词无关。
    """
    if not argv:
        return None
    if _is_python_exe(argv[0]):
        return 0
    if _basename(argv[0]) != _ENV_WRAPPER_BASENAME:
        return None
    idx = 1
    while idx < len(argv) and "=" in argv[idx] and not argv[idx].startswith("-"):
        idx += 1  # env 的 VAR=VALUE 环境赋值段
    return idx if idx < len(argv) and _is_python_exe(argv[idx]) else None


def _inline_python_payload(argv: List[str]) -> Optional[str]:
    """取出这条 argv 交给 Python 解释器 ``-c`` 的**载荷**（无则 None）。

    **BUG-S7-10-01 的修复要害**：载荷位靠**扫描**定位，不再硬编码成 ``argv[1]``。
    旧写法要求 ``argv[1] == "-c"``，于是 ``python -u -c`` / ``python -X utf8 -c`` /
    ``python3 -uc`` / ``env python -c`` 只要多一个前置 flag 就整条短路，
    约束 C 的唯一硬防线被一个 token 绕过（实测：文件真落盘、还进 step_ledger）。

    扫描按 CPython 自己的选项文法走，逐 token 判：

      * 位置参数（不以 ``-`` 开头，或就是 ``-``）⇒ 已到脚本路径，解释器选项到此为止；
      * ``--`` 开头的长选项 ⇒ 与 ``-c`` 无关，跳过；
      * 短选项簇逐字符看：``c`` 命中（载荷 = 簇内剩余部分，为空则取下一 token，
        故 ``-uc "<载荷>"`` 与 ``-c"<载荷>"`` 都认）；``m`` 直接终止（模块模式）；
        ``X`` / ``W`` / ``Q`` 会吃掉一个参数（贴在簇内或落在下一 token）。
    """
    idx = _python_exe_index(argv)
    if idx is None:
        return None
    pos = idx + 1
    while pos < len(argv):
        token = argv[pos]
        if len(token) < 2 or not token.startswith("-"):
            return None  # 位置参数（脚本路径 / `-`）——其后的 -c 不属于解释器
        if token.startswith("--"):
            pos += 1
            continue
        cursor = 1
        takes_next_token = False
        while cursor < len(token):
            char = token[cursor]
            if char == "c":
                # `-c` 之后的一切都是载荷：贴在本簇里，或落在下一个 token。
                attached = token[cursor + 1:]
                if attached:
                    return attached
                return argv[pos + 1] if pos + 1 < len(argv) else None
            if char == _PY_OPT_MODULE:
                return None
            if char in _PY_OPTS_TAKING_ARG:
                takes_next_token = cursor + 1 == len(token)
                break
            cursor += 1
        pos += 2 if takes_next_token else 1
    return None


def _split_top_level_argv(command: str) -> List[List[str]]:
    """把命令串按**顶层** ``&&`` / ``;`` 拆成多条 argv（禁 shell，引号内不误拆）。

    与 ``core.nodes.execution._split_top_level`` 同款 ``shlex`` 语义，但**刻意不 import
    它**——那会造成 ``execution → plan_checks → execution`` 循环依赖，且本模块的定位
    就是 ``core/`` 顶层零依赖纯函数。解析失败（未闭合引号等）退化为整条 whitespace
    split 单条 argv，交由调用方自然处理（宁可漏判也不抛异常）。

    ⟦A 类修复（2026-10-21）⟧ 实现已抽到零依赖单点 :mod:`core.shell_tokens`（**反斜杠
    不转义**）⇒ 本函数是薄包装，**仍不 import ``core.nodes.execution``**（那条循环依赖
    的禁令继续成立，见上）。行为契约一字未改：``&&`` / ``;`` 作为分隔符被消费掉，
    不进任何 argv。
    """
    return [argv for argv, _connector in shell_tokens.split_top_level(command)]


def is_inline_code_write(command: str) -> bool:
    """命令串里是否**以字面量形式**携带了成段代码载荷（S7-10 约束 C 的唯一判据）。

    界线走「**内容从哪来**」而非「文件类型」：

      违规 —— 文件内容 / 实现逻辑以**字面量**出现在命令串里；
      合规 —— 内容由**被执行的既有脚本在运行时算出来**，命令串里只有脚本路径与参数。

    判定对象是**命令字符串本身**、不是文件系统副作用 ⇒ 纯函数、零 IO、零时序、可单测。
    ``python run_repro_basics.py`` 写出多少结果文件与图**永远合规**（零误伤正常复现）。

    单一规则（Q-S7-21）：**先按顶层 ``&&`` / ``;`` 拆分再逐条判**，任一子命令是
    "Python 解释器 + ``-c`` 载荷" 且 ``len(payload) > _INLINE_PY_MAX_CHARS`` 即为 True。
    先拆分是硬要求——否则 ``pip install x && python -c "<超长载荷>"`` 会整条漏判。

    ⚠ **载荷位靠扫描定位、不是硬编码 ``argv[1]``**（BUG-S7-10-01）：``python -u -c`` /
    ``python -B -c`` / ``python -X utf8 -c`` / ``python -W ignore -c`` / ``python3 -uc``
    （组合短选项）/ ``env python -c`` 与裸 ``python -c`` **判定完全一致**。
    定位逻辑见 :func:`_inline_python_payload`；**规则本身仍只有长度这一条**，
    没有也不得有动词 / 后缀枚举（PRD §12.3 非目标 5）。

    误伤边界：``-c`` 属于**别的程序**时一律不触发——``bash -c`` / ``pip install -c
    constraints.txt``（argv[0] 不是 Python 解释器）、``python -m pip install -c ...``
    （``-m`` 之后归模块）、``python train.py -c ...``（``-c`` 是脚本自己的参数）。

    Args:
        command: 单条命令字符串（可含顶层 ``&&`` / ``;`` 复合）。

    Returns:
        True 表示命中「在命令行里写代码」。非字符串 / 空串 / 非 Python ``-c`` 形态 /
        argv 缺载荷一律 False，**任何输入都不抛异常**。
    """
    if not isinstance(command, str) or not command.strip():
        return False
    for argv in _split_top_level_argv(command):
        payload = _inline_python_payload(argv)
        if payload is not None and len(payload) > _INLINE_PY_MAX_CHARS:
            return True
    return False


# ──────────────────────────────────────────────────────────────────────────────
# S7-12：沙箱不认的 shell 元字符（共用纯谓词，execution / coding 两处工具层共用）
#
# 背景：项目全局禁 shell=True，`execution._split_top_level` 自己实现了一层迷你 shell
# 解析，**只认 `&&` 和 `;`**。其余元字符会被静默当成普通 argv token 传给程序 ⇒
# `python train.py > train.log` 实跑得到 **exit_code=0**、stdout 里原样打印
# `> train.log`、而 train.log **根本没被创建**。危害不是安全（没有 shell，这些字符是
# 哑弹），而是可靠性三连：①假 exit 0 污染成功判定（execution.py 的 exit_ok）；
# ②错误信号错位（真因在第 3 步，报错却发生在第 5 步的"文件不存在"）毒害修复循环；
# ③返回 0 是正反馈，agent 下次还这么写。
#
# ⚠ 本模块的处置是**识别后拒绝**，不是识别后支持。绝不在这里实现管道 / 重定向语义
#   ——那等于自己写一个完整 shell，正是当初禁 shell=True 要逃离的东西，且边界无穷。
#   这也不是"新增禁令"：这些语法**现在就已经不工作了**，本条只是把「悄悄不工作」
#   改成「明说不工作 + 告诉 agent 该怎么写」，功能上零变化。
# ──────────────────────────────────────────────────────────────────────────────

#: 沙箱执行通道**不支持**的 shell 元字符（整个 token 精确相等才算命中，见谓词说明）。
#:
#: **刻意不覆盖的四类，逐条写死理由（后人别顺手补全）**：
#:   1. ``&&`` / ``;`` —— ``run_in_sandbox`` **真支持**它们（``_split_top_level`` 把它们
#:      消费成子命令连接符），收进来会当场打死正常的复合命令。``run_command``（coding
#:      侧）确实不支持，但那属另一件事且**失败可见**（多出的怪参数通常直接非 0 退出），
#:      不构成本条要治的"假 exit 0"。
#:   2. **贴写形态**（``>train.log`` / ``2>err.txt``，无空格）—— shlex 之后是单个 token
#:      ``>train.log``，精确相等匹配不到。要覆盖必须做前缀匹配，**违反"不做模糊匹配"**
#:      这条纪律 ⇒ 已知漏判，等于现状（无损）。
#:   3. **引号内的裸元字符** —— shlex 剥引号后无法区分 ``grep '|' f.txt`` 的字面量与真
#:      元字符，前者会被误拒。这是唯一已知的误伤形态，**登记接受**（复现命令里把裸
#:      ``|`` 当参数传极罕见），**不为它引入模糊匹配**。
#:   4. ``$VAR`` / ``$(...)`` / 反引号 / ``~`` 展开 —— 同样不生效，但它们不会被 shlex
#:      拆成独立 token（``$(date)`` 是一个 token），token 相等法则上识别不了；且失败
#:      通常可见（程序收到字面量）。本批不扩围。
#:
#: 误判优先级：**宁可漏判，不可误伤**。漏判 = 回到现状（无损）；误伤 = 挡住合法复现
#: 命令（有损）。故只做整 token 精确相等 —— 实测 ``python -c "print(1>2)"`` 经 shlex
#: 之后 ``print(1>2)`` 是一整个 token，与本集合任何元素都不相等，零误伤。
_UNSUPPORTED_SHELL_TOKENS: FrozenSet[str] = frozenset({
    # 管道 / 或
    "|", "||", "|&",
    # 输出重定向
    ">", ">>", "1>", "1>>", "2>", "2>>", "&>", "&>>",
    # 输入重定向 / heredoc
    "<", "<<", "<<<",
    # 描述符合并（`>&2` 等价 `1>&2`、`>&1` 等价 `1>&1`；`>& file` 在 bash 里等价 `&>`；
    # `<>` 是读写双向打开。均为 shlex 之后的**独立 token** ⇒ 补入零成本、零模糊匹配、
    # 零误伤，故与上文第 2 类"贴写形态"性质不同，不归入已接受漏判。）
    "2>&1", "1>&2", ">&", ">&1", ">&2", "<>",
    # 后台
    "&",
})

#: 命中上表时返回给 agent 的拒绝说明（execution / coding 两处工具层**共用同一份**）。
#:
#: 这是**给模型看的**文本（不是给用户看的 UI 文案）⇒ 不入 tests/test_s708_user_text_guard.py
#: 守门面，判定口径与 execution 的 `_INLINE_CODE_WRITE_REJECTION` 一致。
#:
#: ⚠ **必须可行动**：告诉 agent「该怎么做」而不只是「不能怎么做」——提示语烂会让它反复
#: 撞墙，比静默走偏更糟。关键事实：**命令输出本来就被自动完整捕获**（工具返回里逐条带
#: stdout/stderr 尾部，执行环节还把每轮完整原文落盘到 exec_logs/round_{N}.log）⇒ agent
#: 用 `>` 是在重复造一个已存在、且被它造坏了的轮子，文案必须把这一点讲明白。
UNSUPPORTED_SHELL_SYNTAX_MESSAGE: str = (
    "这条命令用到了管道或重定向（例如 | 和 >），已被拒绝执行："
    "命令不经过命令行解释器，这些符号只会被当成普通参数原样传给程序，写了不会生效，"
    "还会让一条其实没干成事的命令返回成功、把问题拖到后面几步才暴露。"
    "命令的输出（正常输出和报错）都会被自动完整记录下来并返回给你，"
    "不需要自己把输出转存到文件——直接运行命令即可；"
    "确实需要生成文件时，请让脚本自己去写。"
)


def has_unsupported_shell_syntax(command: str) -> bool:
    """命令串里是否出现了**沙箱执行通道不支持**的 shell 元字符（管道 / 重定向 / 后台）。

    判定对象是**命令字符串本身** ⇒ 纯函数、零 IO、零时序、可单测（与
    :func:`is_inline_code_write` 同款纪律）。

    单一规则：**先按顶层 ``&&`` / ``;`` 拆分再逐条看 token**，任一 token
    **精确等于** :data:`_UNSUPPORTED_SHELL_TOKENS` 中的某一项即为 True。

      * **精确相等、不做子串 / 前缀 / 正则匹配** —— ``python -c "print(1>2)"`` 经 shlex
        之后 ``print(1>2)`` 是一整个 token，不含裸 ``>``，因此不会被误伤；
      * 复用 :func:`_split_top_level_argv` 拿 token，顺带把 ``&&`` / ``;`` 消费掉 ——
        这正好落实"**连接符不在覆盖范围内**"这条取舍（``run_in_sandbox`` 真支持它们）；
      * 未闭合引号等解析失败退化为 whitespace split（同上游 helper），**宁可漏判不抛异常**。

    Args:
        command: 单条命令字符串（可含顶层 ``&&`` / ``;`` 复合）。

    Returns:
        True 表示命中不支持的 shell 语法。非字符串 / 空串 / 空白一律 False，
        **任何输入都不抛异常**。
    """
    if not isinstance(command, str) or not command.strip():
        return False
    for argv in _split_top_level_argv(command):
        for token in argv:
            if token in _UNSUPPORTED_SHELL_TOKENS:
                return True
    return False


# ──────────────────────────────────────────────────────────────────────────────
# S7-10：W4 / W5 两条用户可见警示文案（具名常量 → 进 tests/test_s708_user_text_guard.py）
#
# ⚠ 它们经 ui/pages/plan_review.py 的 st.warning 直达用户 ⇒ 必须通俗中文、
#   零内部枚举值 / 字段名 / 节点名 / 工具名 / 英文缩写。
# ──────────────────────────────────────────────────────────────────────────────

_W4_MESSAGE: str = (
    "计划里有步骤先切换到参考仓库目录再执行命令。"
    "参考仓库是多篇论文共用的参考资料，复现代码与实验产出都应该留在本次论文自己的代码目录里；"
    "需要用到仓库源码时，把仓库装成可导入的包即可，不必进到仓库目录里去跑。"
)

_W5_MESSAGE: str = (
    "计划里有步骤把成段代码直接写在命令行里。"
    "复现代码应当由写代码的环节产出成脚本文件，计划只负责规定运行哪个脚本、带什么参数；"
    "这类步骤在实际执行时会被拒绝。"
)

_W6_MESSAGE: str = (
    "计划里那条「拿到什么结果才算把论文验证到了」的标准，没有点到论文里的任何一个"
    "具体指标、数据集或结论。这样写出来的标准对任何一篇论文都成立，等于没有给出判断依据。"
    "请在批准之前，把它改成能对着论文原文逐条核对的说法。"
)

#: W7：单步预算落点二（S8-12，架构 sp8 §19.5）。**直达用户** ⇒ 与 W4/W5/W6 同一条
#: 用户可见文案红线：通俗中文、零内部字段名 / 枚举值 / 英文缩写。
#:
#: ⚠ 文案里**不得**出现 `estimated_minutes` 这类字段名：审核页上给用户看的是"预计耗时"
#: 这件事本身，字段名只会让人去猜机器要什么。
#: ⚠ 也不得把它写成"必须补上才能批准"——W7 **只告警、不阻断审批**（AC-S8-27③）。
_W7_MESSAGE: str = (
    "计划里有一步要跑训练、大样本量的计算或调参这类耗时很长的命令，但没有写这一步"
    "大概要跑多久。执行环境对单条命令最多等 30 分钟，超过就会被判为失败；"
    "请在批准之前给这一步补上预计耗时（分钟），或者把它拆成几步更小的。"
)

#: W4 判定用的路径信号：克隆下来的参考仓库统一放在工作区的这个目录下。
_REPO_DIR_MARKER: str = "/repos/"


def _cd_targets(command: str) -> List[str]:
    """取出命令串里所有顶层 ``cd <target>`` 的目标（无则空列表）。"""
    targets: List[str] = []
    for argv in _split_top_level_argv(command):
        if len(argv) >= 2 and argv[0] == "cd":
            targets.append(argv[1])
    return targets


def _selected_repo_path(resource_info: Dict[str, Any]) -> Optional[str]:
    """从 resource_info 取选中参考仓库的本地路径（缺失 / 结构异常一律 None，不抛）。"""
    if not isinstance(resource_info, dict):
        return None
    selected = resource_info.get("selected_repo")
    if not isinstance(selected, dict):
        return None
    local_path = selected.get("local_path")
    if not isinstance(local_path, str) or not local_path.strip():
        return None
    return local_path.strip().rstrip("/")


def _step_text(step: Any) -> str:
    """将单个执行步骤提取为可搜索文本（name + command 拼接，忽略 None）。"""
    if not isinstance(step, dict):
        return ""
    parts = [
        str(step.get("name") or ""),
        str(step.get("step_name") or ""),
        str(step.get("command") or ""),
    ]
    return " ".join(parts).strip()


def _any_step_matches(steps: List[Any], keywords: List[str]) -> bool:
    """任意步骤的文本命中关键词列表中的任意一个则返回 True。

    匹配策略：文本转小写后 in 判断（避免大小写误差）。
    中文关键词本身不区分大小写，也走相同路径不特殊处理。
    """
    for step in steps:
        text = _step_text(step).lower()
        for kw in keywords:
            if kw.lower() in text:
                return True
    return False


def _step_hits_training_keywords(command: str) -> bool:
    """命令串是否命中大样本 / 训练类关键词表（W7 判据的前半个；纯字符串、零 IO）。

    只看 ``command``（架构 sp8 §19.5 第 2 条），**不看 step_name / expected_output**：
    W7 要判的是"这一步真跑起来会不会很长"，而名字里写着"训练"、命令却是
    ``python eval.py`` 的步骤并不长跑；反过来命令里写着 ``train.py`` 就是长跑。

    匹配方式与 :func:`_any_step_matches` 同款：转小写后 ``in`` 判断。
    """
    if not isinstance(command, str) or not command:
        return False
    lowered = command.lower()
    for keyword in _TRAINING_KEYWORDS:
        if keyword in lowered:
            return True
    return False


def _declares_estimated_minutes(step: Dict[str, Any]) -> bool:
    """该步是否**声明**了预计耗时（W7 判据的后半个；纯字符串、零 IO）。

    🔴 只判"有没有声明一个数字"，**不判这个数字是多少**：声明 ``"45"`` 也算声明，
    W7 **不**报（PRD §9.6 U-1：阈值是给人眼看的，不是给机器判的）。

    三种形态的处置（架构 sp8 §19.5 第 2 条「缺失 / 空 / 非数字 ⇒ 报」）：
      * 键缺失 / ``None`` / ``""`` / 纯空白 ⇒ **未声明**；
      * 纯数字字符串（``"8"`` / ``"45"`` / ``"7.5"``）或真数字 ⇒ 已声明；
      * 其它文本（``"大约十分钟"`` / ``"about 10"``）⇒ **未声明** —— 它是给人眼看的
        散文，下游没有任何确定性通道能读它，与"没写"等价。
    """
    raw = step.get("estimated_minutes")
    if raw is None or isinstance(raw, bool):
        return False
    if isinstance(raw, (int, float)):
        return True
    text = str(raw).strip()
    if not text:
        return False
    try:
        value = float(text)
    except (TypeError, ValueError):
        return False
    # NaN 不算声明：`float("nan")` 能解析成功，但 NaN 自证 `value != value`。
    return value == value


def _expected_results_nonempty(expected_results: Any) -> bool:
    """判断 expected_results 字段是否「非空」（有实质内容）。

    兼容两种形态：
      - dict 形态：{"trend": ..., "description": ...} —— 至少一键有非空值
      - list 形态：[{"description": ..., "trend": ...}, ...] —— 至少一项非空 dict

    空 dict / 空 list / None / "" 均视作空。
    """
    if not expected_results:
        return False
    if isinstance(expected_results, list):
        for item in expected_results:
            if isinstance(item, dict) and any(v for v in item.values()):
                return True
        return False
    if isinstance(expected_results, dict):
        return any(v for v in expected_results.values())
    # 其他类型（str 等）：转 bool
    return bool(expected_results)


def _has_dataset_resource(resource_info: Dict[str, Any]) -> bool:
    """resource_info 的 external_resources 中是否含有 dataset 类条目。

    判断逻辑（宁窄勿宽）：
      - external_resources 为 list
      - 至少一条 entry 的 type/category/kind 字段（大小写不敏感）含 "dataset"，
        或 url/name 字段含 "dataset"/"huggingface" 等数据集强信号关键词。
    """
    if not resource_info:
        return False
    ext = resource_info.get("external_resources")
    if not isinstance(ext, list) or not ext:
        return False
    _dataset_signals = {"dataset", "huggingface", "kaggle", "zenodo"}
    for entry in ext:
        if not isinstance(entry, dict):
            continue
        # 检查 type / category / kind 字段
        for field in ("type", "category", "kind"):
            val = str(entry.get(field) or "").lower()
            if "dataset" in val:
                return True
        # 检查 url / name 字段含数据集强信号
        for field in ("url", "name", "description"):
            val = str(entry.get(field) or "").lower()
            if any(sig in val for sig in _dataset_signals):
                return True
    return False


def _paper_fact_terms(paper_analysis: Optional[Dict[str, Any]]) -> List[str]:
    """取论文分析里的**事实层名词**候选集（W6 判据用；纯字符串、零 IO）。

    三处来源（架构 sp8 §15.3 第 1 条）：
      - ``metrics``：列表元素（论文用的指标名）
      - ``datasets``：列表元素（数据集名）
      - ``baseline_results``：**字典的键**（论文自己报出来的那些结果的名字）

    去空白、去空串；**只取 str 元素**——非 str 是脏数据，转成字符串反而会造出
    ``"42"`` 这类会命中任意文本的伪候选（宁窄勿宽：候选造多了只会让 W6 漏报，
    但那属于本模块既有的误报防线取向 R-S6-A5，仍不如干脆不收）。
    """
    terms: List[str] = []
    if not isinstance(paper_analysis, dict):
        return terms

    for key in ("metrics", "datasets"):
        value = paper_analysis.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    terms.append(item.strip())

    baseline = paper_analysis.get("baseline_results")
    if isinstance(baseline, dict):
        for name in baseline.keys():
            if isinstance(name, str) and name.strip():
                terms.append(name.strip())

    return terms


def check_plan(
    plan: Dict[str, Any],
    resource_info: Dict[str, Any],
    paper_analysis: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """对复现计划做确定性交叉检查，返回警示列表。

    Args:
        plan: ReproductionPlan dict（来自 interrupt payload）。
        resource_info: ResourceInfo dict（来自 interrupt payload 或 state）。
        paper_analysis: PaperAnalysis dict（来自 interrupt payload 的论文分析摘要）。
            **S8-11 新增的第三个带默认值形参**（架构 sp8 §15.2 方案 A）：不传即 ``None``
            ⇒ 候选集为空 ⇒ **W6 不触发** ⇒ 既有两参调用行为字节级零扰动。
            🔴 精确表述是「**向后兼容、既有调用零改动、既有五条警示行为一字不变**」，
            **不是**「函数签名一字不变」——PRD sp8 §8 那句在实现上不成立，架构 §15.2
            已如实登记，交接时须逐字照抄这条更正。

    Returns:
        警示列表，每项为 {"rule": str, "message": str}。
        空列表表示无警示（干净计划）。
        零 LLM 调用、零 state 写入。
    """
    plan = plan or {}
    resource_info = resource_info or {}

    warnings: List[Dict[str, str]] = []

    data_preparation: Any = plan.get("data_preparation")
    execution_steps: List[Any] = plan.get("execution_steps") or []
    expected_results: Any = plan.get("expected_results")

    # ── W1：数据步骤脱节 ──────────────────────────────────────────────────────
    # data_preparation 非空 AND 全部执行步骤均无数据关键词
    data_prep_nonempty = bool(data_preparation)  # None/[]/""/"" → False
    if data_prep_nonempty:
        if not _any_step_matches(execution_steps, _DATA_KEYWORDS):
            warnings.append({
                "rule": "W1",
                "message": "计划声明了数据准备工作，但执行步骤中没有任何数据相关步骤",
            })

    # ── W2：指标产出脱节 ──────────────────────────────────────────────────────
    # expected_results 非空 AND 全部执行步骤均无实验/指标关键词
    if _expected_results_nonempty(expected_results):
        if not _any_step_matches(execution_steps, _METRIC_KEYWORDS):
            warnings.append({
                "rule": "W2",
                "message": "计划有指标性预期，但执行步骤中没有产出指标的步骤",
            })

    # ── W3：数据不可得 ────────────────────────────────────────────────────────
    # resource_info 无 dataset 类条目 AND selected_repo=None AND data_preparation 非空
    if data_prep_nonempty:
        selected_repo = resource_info.get("selected_repo")
        has_dataset = _has_dataset_resource(resource_info)
        if not has_dataset and selected_repo is None:
            warnings.append({
                "rule": "W3",
                "message": "所需数据集未在资源侦察中找到，请决策",
            })

    # ── W4：步骤切进参考仓库目录（S7-10 约束 A 的计划期软防线）─────────────────
    # 只产警示不阻断：硬拦 `cd` 进仓库已被架构明确否决（部分仓库依赖以仓库根为工作
    # 目录的相对资源路径，硬拦会打死这类复现）⇒ A 只走软防线，硬防线只给约束 C。
    repo_path = _selected_repo_path(resource_info)
    for step in execution_steps:
        command = str(step.get("command") or "") if isinstance(step, dict) else (
            step if isinstance(step, str) else ""
        )
        if not command.strip():
            continue
        hit = False
        for target in _cd_targets(command):
            normalized = target.rstrip("/")
            if repo_path and (normalized == repo_path or normalized.startswith(repo_path + "/")):
                hit = True
            elif _REPO_DIR_MARKER in target:
                hit = True
            if hit:
                break
        if hit:
            warnings.append({"rule": "W4", "message": _W4_MESSAGE})
            break

    # ── W5：步骤在命令行里内联写代码（与工具层硬拦截共用同一条谓词）───────────
    for step in execution_steps:
        command = str(step.get("command") or "") if isinstance(step, dict) else (
            step if isinstance(step, str) else ""
        )
        if is_inline_code_write(command):
            warnings.append({"rule": "W5", "message": _W5_MESSAGE})
            break

    # ── W6：本篇达标线没引用论文的任何具体主张（S8-11 护栏 3，架构 sp8 §15.3）──────
    # 判定顺序是**被硬约束逼出来的，不能调**：候选集为空的早退必须在最前面。
    # 既有 37 处两参调用一律拿不到 paper_analysis ⇒ 候选集恒空 ⇒ 必须在读 plan 之前
    # 就 return，否则那些计划普遍没写达标线、会被"空串则报"这条规则集体打上 W6，
    # 「既有五条 W 行为一字不变」的契约当场破（G5）。
    #
    # ⚠ **局限，必须如实登记、不得包装**（架构 sp8 §15.4 / R-S8-17）：
    # **它挡的是空话，挡不住"具体但宽松"** —— 「knn_accuracy 大于 0 即算成功」引用了
    # 具体指标名，照样过。**真正兜底的是计划审核页上的人眼**（护栏 1）。
    # 🔴 **不得把 W6 说成"防止把标准画低"的保证**，它只是把最粗暴的那一档挡在门外。
    fact_terms = _paper_fact_terms(paper_analysis)
    if fact_terms:
        raw_criteria = plan.get("success_criteria")
        criteria = raw_criteria.strip() if isinstance(raw_criteria, str) else ""
        # 空串照报：空标准是最该被用户看到的一种，不能因为"没内容所以没法判"就沉默。
        lowered = criteria.lower()
        if not criteria or not any(term.lower() in lowered for term in fact_terms):
            warnings.append({"rule": "W6", "message": _W6_MESSAGE})

    # ── W7：大样本 / 训练类步骤没声明「这一步大概要跑多久」（S8-12，架构 sp8 §19.5）──
    # 判据（纯字符串、零 IO）：该步 **command** 命中 `_TRAINING_KEYWORDS`
    #   ∧ 该步 `estimated_minutes` **缺失 / 空 / 非数字** ⇒ 报一条 W7。
    #
    # 🔴 三条边界（AC-S8-27，逐条对应）：
    #   ① **只判"有没有声明"、不判阈值本身**：声明 "45" 分钟也**不报**——阈值是给人眼看
    #      的，W7 只管"你连打算跑多久都没写"（PRD §9.6 U-1 / 架构 §19.5 第 2 条）；
    #   ② **只告警、不阻断审批**：本模块是纯函数，调用方（`ui/pages/plan_review.py`）把
    #      返回列表逐条 `st.warning`，审批按钮的可用性**不读**这个列表（AC-S8-27③）；
    #   ③ **不进判定**：`_decide_conclusion` 与三条封顶一概不读 W7（PRD §4.12.4）。
    #
    # 至多报一条：同一条要求在一份计划里刷 N 遍只会把别的警示挤下去（与 W4/W5 同款）。
    for step in execution_steps:
        if not isinstance(step, dict):
            # 非 dict 步骤（`_coerce_step_list` 容忍纯字符串元素）没有 command 可判。
            continue
        command = str(step.get("command") or "")
        if not _step_hits_training_keywords(command):
            continue
        if _declares_estimated_minutes(step):
            continue
        warnings.append({"rule": "W7", "message": _W7_MESSAGE})
        break

    return warnings
