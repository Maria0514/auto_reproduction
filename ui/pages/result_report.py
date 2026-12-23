"""S3-10 Streamlit 页面 5：结果报告页（Sprint 3 任务 E3）。

架构参考：sprint3/architecture.md §2.6.3 / PRD §2.10 页面 5。
dev-plan：sprint3/dev-plan.md 任务 E3（CP-E3-1~4，L601-621）。

页面职责（架构 §2.6.3 / PRD §2.10）::

    纯只读终态页：``poll_state`` 读 ``report_path`` → 读该 Markdown 文件 →
    ``st.markdown`` 完整渲染。在 Markdown 全文之上额外提供结构化区块：
        - 顶部结论卡片（三形态骨架不动；full_success 按 `conclusion.level` **四档**
          措辞，`T-S8-3-8` 起与报告正文同口径——"判了哪一档"只由四个档名说）；
        - 结果块（``conclusion.result_blocks``，`T-S8-3-9` 起替代旧的指标对比表：
          分块 / 分列 / 列名全部由执行环节决定，本页照着渲染）；
        - artifact 清单（``execution_result.artifacts``，可定位）；
        - 修复历程（``fix_loop_history`` 逐轮）；
        - 代码位置（``code_output_dir``）+ deliverables（``reproduction_plan.deliverables``）。
    底部「返回输入页开启新任务」出口（沿用 sp2 终止后出口范式：切 input 页 +
    解除提交锁 ``_input_submitted``，使输入页控件恢复可交互）。

页面入口约定（沿用 sp2 D3/D4/D5 先例）::

    主名 ``render``，模块级别名 ``render_result_report_page = render``，
    ``__all__ = ["render", "render_result_report_page"]``。app.py ``_PAGE_MAP`` 已按
    ("ui.pages.result_report", "render_result_report_page") 预留（E1 接入，
    current_page == config.STREAMLIT_PAGE_REPORT）。

三形态判定契约（与 C2 reporting 对齐，**不臆造**）::

    直接复用 ``core.nodes.reporting._determine_report_form``（reporting.py 是写
    ``report_path`` 的权威源，UI 形态卡片必须与报告正文同一判定，避免两份不一致结论）：
        1. execution_mode == CODE_ONLY → "code_only"（仅生成代码）；
        2. execution_result.success is True → "full_success"（复现成功）；
        3. 其余（含 execution_result is None / success=False / export_code 降级）→ "degraded"。

F5 限制（沿用 sp2 §2.10 边界）::

    页面刷新（F5）后 session_state 丢失但 SqliteSaver 保留状态——**不提供从已有
    thread_id 恢复入口**（归 v1.x），与 sp2 input/progress/review 三页行为一致。

防御式编码：state / report_path / 各嵌套字段一律 .get(...) 取默认空值，绝不让
KeyError / NoneType subscript 崩页面。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

from config import STREAMLIT_PAGE_INPUT
# 复用 reporting 节点的三形态判定 + 两级结论判定（reporting.py 仅 import config +
# core.state，轻量，不拉起 LLM / langchain 重链路）——形态卡片与报告正文同一判定，
# 杜绝两份不一致结论（sp5 T-S5-3-5：full_success 卡片按 conclusion.level 两级措辞）。
from core.nodes.reporting import (
    _assemble_conclusion, _determine_report_form, _render_goal_checks, _MISMATCH_NOTE,
)
# S5-09 术语治理（T-S5-3-5）：内部枚举经 humanize 转用户可读中文再渲染。
from ui.term_map import humanize

logger = logging.getLogger(__name__)

__all__ = ["render", "render_result_report_page"]


# session_state 键约定（与 sp2 app.py / paper_input / analysis_progress 一致）。
_KEY_THREAD_ID = "thread_id"
_KEY_CURRENT_PAGE = "current_page"
# 输入页提交锁（paper_input._KEY_SUBMITTED）——返回输入页时必须解锁，否则输入页
# 控件仍 disabled=submitted（与 analysis_progress._reset_to_input_page 同款）。
_KEY_INPUT_SUBMITTED = "_input_submitted"


# 结论卡片文案 / 配色（mock 风格：原生 HTML div 写死十六进制，避开 shadcn
# iframe Tailwind tree-shake 坑，与 plan_review / analysis_progress 同范式）。
# (标题, 描述, 背景, 边框, 文字色)。
#
# `T-S8-3-8` 四档换发（与 reporting 报告正文同口径）：三形态骨架不动，
# full_success 拆两张卡，分别对应前两档；后两档落在 degraded 形态上——
#     复现成功            → full_success_science；
#     部分复现            → full_success_engineering；
#     仅代码跑通 / 失败   → 由 degraded 卡承载（判了哪一档以报告正文为准）。
#: 结果页空态文案（`T-S8-3-9` 换发）：旧文把"没有可对比指标"归因于**两个已被删除的
#: 字段为空**，那句话既假、又掩盖了真因（结果块没汇报）⇒ 换成只陈述事实的一句。
_NO_RESULT_BLOCKS_NOTE: str = "本次执行未汇报可展示的结果块。"

#: 结果页的核验边界说明（与 `core/nodes/reporting._RESULT_BLOCKS_VERIFY_LEAD`
#: 逐字同口径；两处描述同一件事是知情的重复 —— `ui` 可以读 `core`，但这里刻意不
#: 复用它，因为页面侧要能独立断言"这句没被软化"）。
_RESULT_BLOCKS_VERIFY_LEAD: str = (
    "下表由执行环节汇报，系统核验的是它标注的来源文件与逐条结论的物证，"
    "**未逐格核对表内每一个数字**。"
)

_FORM_CARD_SPEC: Dict[str, Tuple[str, str, str, str, str]] = {
    "full_success_science": (
        "✅ 复现成功",
        "代码在隔离环境里跑通，计划里写明的本篇成功标准经执行环节逐条判断、"
        "物证经系统核验，核心结论得到印证。逐条结论与物证见报告全文。",
        "#dcfce7",
        "#16a34a",
        "#166534",
    ),
    "full_success_engineering": (
        "☑️ 部分复现",
        "代码跑通、也交出了结果，但本篇成功标准只被部分印证"
        "（未印证或无法核实的条目见报告全文「计划目标回验」节）。",
        "#dcfce7",
        "#16a34a",
        "#166534",
    ),
    "code_only": (
        "📦 仅生成代码",
        "本次运行处于「仅生成代码」模式，系统仅生成复现代码，未在沙箱中实际执行，因此无执行指标。",
        "#eff6ff",
        "#2563eb",
        "#1e40af",
    ),
    "degraded": (
        "⚠️ 含失败环节的流程报告",
        "这份报告里存在没能跑完、或结果不完整的环节，系统保留了已生成的代码与产物供人工接管。"
        "具体判了哪一档，以报告正文「复现结论」节为准。",
        "#fef2f2",
        "#dc2626",
        "#991b1b",
    ),
}


# 四档结论的档名（与 `core/nodes/execution.py::_LEVEL_*` 逐字相同；报告侧不 import
# execution —— 那是带 LLM 的重模块，会破 `reporting` 的纯度红线与页面启动开销）。
_LEVEL_SUCCESS = "复现成功"
_LEVEL_PARTIAL = "部分复现"


def _conclusion_card_key(form: str, state: Dict) -> str:
    """三形态 → 卡片 spec key（纯函数，模块级可直测）。

    full_success 按执行环节判出的四档再分卡（``T-S8-3-3`` 起由两级改四档）：
        - 「复现成功」→ ``full_success_science``；
        - 「部分复现」→ ``full_success_engineering``（**与上一档不同的卡**）；
        - 档位缺失 / 旧快照 / 其它取值 → ``full_success_engineering``（保守：不冒充分）。
    🔴 **两条不许再落到同一张卡**（CP-3.3-3：静默降级是本项目最危险的形态 ——
    不报错、只是把人看的东西悄悄换掉）。其余形态原样透传，未知形态兜底 degraded。

    ⚠ 卡片**文案**本身的四档换发在 `T-S8-3-8` / `T-S8-3-9`；本函数只负责"分到哪张卡"。
    """
    state = state or {}
    if form != "full_success":
        return form if form in _FORM_CARD_SPEC else "degraded"
    conclusion = _assemble_conclusion(
        state, state.get("execution_result"), state.get("honesty_audit")
    )
    level = (conclusion or {}).get("level")
    if level == _LEVEL_SUCCESS:
        return "full_success_science"
    if level == _LEVEL_PARTIAL:
        return "full_success_engineering"
    return "full_success_engineering"


# =========================================================================== #
# 纯函数内核（模块级，可 import 直测；逻辑层断言优先，与 sp2 范式一致）
# =========================================================================== #
def _load_report_markdown(report_path: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """读取 report_path 指向的 Markdown 文件，返回 (markdown | None, error | None)。

    防御式：report_path 为空 / 文件不存在 / 读失败均不抛，转为可读错误文案，由
    render 层 st.warning / st.error 兜底（不崩页）。
    """
    if not report_path:
        return None, "报告路径尚未生成（report_path 为空）。"
    try:
        path = Path(report_path)
    except (TypeError, ValueError) as exc:  # noqa: BLE001 — 非法路径不应炸页
        return None, f"报告路径非法：{exc}"
    if not path.exists():
        return None, f"报告文件不存在：{report_path}"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:  # noqa: BLE001 — 读失败/编码错均仅降级提示（BUG-S3-E3-01）
        logger.warning("[result_report] 读取报告失败 %s: %s", report_path, exc)
        return None, f"报告文件读取失败：{exc}"
    return text, None


def _result_blocks(conclusion: Dict[str, Any]) -> List[Dict[str, Any]]:
    """取结论里的结果块列表（`T-S8-3-9`）：**只筛掉非 dict，不排序、不改写**。"""
    blocks = (conclusion or {}).get("result_blocks")
    if not isinstance(blocks, list):
        return []
    return [block for block in blocks if isinstance(block, dict)]


def _block_rows(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把一块的 ``columns`` / ``rows`` 转成 ``st.table`` 能吃的行字典。

    🔴 **列名一律取自块数据**（`CP-3.9-3/4`：本函数体内不排序、不写死任何表头）。
    ``columns`` 为空（收编侧降级的纯文本块）⇒ 返回空列表，由渲染层按原文逐行展示。
    """
    columns = block.get("columns") or []
    rows = block.get("rows") or []
    if not isinstance(columns, list) or not columns:
        return []
    table: List[Dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        cells = row if isinstance(row, list) else [row]
        table.append({
            str(column): (cells[idx] if idx < len(cells) else "")
            for idx, column in enumerate(columns)
        })
    return table


def _fix_loop_rows(state: Dict) -> List[Dict[str, Any]]:
    """构造修复历程逐轮表行（fix_loop_history，每轮：轮次 / 分类 / 摘要 / 策略）。

    防御式：history 为 None / 非 list / 元素非 dict 均跳过，不抛。
    """
    state = state or {}
    history = state.get("fix_loop_history") or []
    rows: List[Dict[str, Any]] = []
    for rec in history:
        if not isinstance(rec, dict):
            continue
        # S5-09：error_category 内部枚举经 humanize 转中文（空值保持空串不经表）；
        # fix_strategy 为自由中文文本（fix_hint 写入源），本就通俗，原样保留。
        category = rec.get("error_category", "")
        rows.append(
            {
                "轮次": rec.get("round_number", ""),
                "错误分类 (error_category)": (
                    humanize("error_category", category) if category else ""
                ),
                "错误摘要": rec.get("error_summary", ""),
                "修复策略": rec.get("fix_strategy", ""),
            }
        )
    return rows


def _artifact_list(state: Dict) -> List[str]:
    """取 execution_result.artifacts（产物路径清单，可定位）。防御式：缺失返回空列表。"""
    state = state or {}
    exec_result = state.get("execution_result") or {}
    if not isinstance(exec_result, dict):
        return []
    artifacts = exec_result.get("artifacts") or []
    return [str(a) for a in artifacts if a]


def _deliverables_list(state: Dict) -> List[str]:
    """取 reproduction_plan.deliverables（交付物清单）。防御式：缺失返回空列表。"""
    state = state or {}
    plan = state.get("reproduction_plan") or {}
    if not isinstance(plan, dict):
        return []
    deliverables = plan.get("deliverables") or []
    return [str(d) for d in deliverables if d]


def _degradation_reasons(state: Dict) -> Dict[str, Any]:
    """汇总降级原因（degraded_nodes / execution_result.errors / user_fix_decision）。

    返回 dict（render 层据此展示降级原因区块）；防御式 .get，缺失给空值。
    """
    state = state or {}
    exec_result = state.get("execution_result")
    errors: List[str] = []
    if isinstance(exec_result, dict):
        errors = [str(e) for e in (exec_result.get("errors") or []) if e]
    return {
        "degraded_nodes": [str(n) for n in (state.get("degraded_nodes") or [])],
        "execution_errors": errors,
        "user_fix_decision": state.get("user_fix_decision"),
    }


# =========================================================================== #
# 私有渲染区块
# =========================================================================== #
def _get_controller():
    """从 session_state 取 D2 GraphController 单例（与 app.py::_get_controller 一致）。"""
    from app import _get_controller as _app_get_controller

    return _app_get_controller()


def _reset_to_input_page() -> None:
    """切回输入页并解除提交锁，使输入页控件恢复可交互（与 sp2 analysis_progress 同款）。

    「返回输入页开启新任务」唯一出口：把「切页 + 解锁」绑成一个动作，杜绝「切页但漏解锁
    → 输入页 disabled=submitted 全控件冻结」的不对称 BUG（sp2 analysis_progress 已踩过）。
    调用方负责随后 st.rerun()。
    """
    st.session_state[_KEY_CURRENT_PAGE] = STREAMLIT_PAGE_INPUT
    # 清掉输入页提交锁（paper_input._KEY_SUBMITTED = "_input_submitted"），否则回到输入页
    # 时 arxiv 输入框 / 搜索框 / 各按钮仍 disabled=submitted。
    st.session_state[_KEY_INPUT_SUBMITTED] = False
    # 复现已结束：thread_id 仅承载「当前任务」语义，开启新任务前清空，避免本页 / 其它页
    # 在新任务尚未发起前误读到旧 thread 的终态（与 sp2「不提供 thread_id 恢复入口」一致）。
    st.session_state[_KEY_THREAD_ID] = None


def _render_conclusion_card(form: str, state: Dict) -> None:
    """渲染顶部结论卡片（HTML div 写死十六进制，AppTest 看不到 iframe 故用原生 HTML）。

    sp5 T-S5-3-5：full_success 经 ``_conclusion_card_key`` 按 conclusion.level
    两级分卡（与报告正文同判定同措辞）；code_only / degraded 卡片不变。
    """
    saved = (state.get("execution_result") or {}).get("conclusion") or {}
    if form != "code_only" and isinstance(saved, dict) and "goal_checks_ceiling" in saved:
        st.subheader(f"复现结论 · {saved.get('level', '待评测')}")
        if saved.get("completed_with_mismatch"):
            st.warning(_MISMATCH_NOTE)
        st.caption("按获批方案评级，原论文对照单独列示。")
        return
    card_key = _conclusion_card_key(form, state)
    title, desc, bg, border, color = _FORM_CARD_SPEC.get(
        card_key, _FORM_CARD_SPEC["degraded"]
    )
    # 关键文案同时落到 st.markdown（AppTest 可见纯文本）+ HTML 卡片（视觉）。
    st.markdown(f"### {title}")
    st.markdown(
        f"<div style='background:{bg}; border:1px solid {border};"
        f" border-left:4px solid {border}; color:{color}; border-radius:10px;"
        f" padding:16px 18px; margin:8px 0 16px 0; font-size:14px;'>"
        f"<strong>{title}</strong><br/>{desc}</div>",
        unsafe_allow_html=True,
    )


def _render_metrics_section(state: Dict) -> None:
    """渲染执行环节汇报的**结果块**（`T-S8-3-9`，替代旧的"指标对比表"）。

    逐块：标题 → 可选说明 → ``st.table`` → 可选 caveats，**按数组顺序、不排序**。
    🔴 **不兜底回退到旧的两个指标键**（它们本 Sprint 已删，`AC-S8-20②`）；
    本函数里也**不许换个名字把旧格子重建回来**。⚠ 与 `CP-3.6b-2` 同样的口径问题：
    这里刻意**不把两个已删键名写进文档串**，否则按字符串 grep 写的静态断言会把
    自己的说明打成红（`P-S8-43` 族）。
    """
    st.markdown("### 📊 复现结果")
    conclusion = _assemble_conclusion(
        state, state.get("execution_result"), state.get("honesty_audit")
    )
    if "goal_checks_ceiling" in conclusion:
        st.markdown("\n".join(_render_goal_checks(conclusion)))
    blocks = _result_blocks(conclusion)
    if not blocks:
        st.caption(_NO_RESULT_BLOCKS_NOTE)
        return
    st.caption(_RESULT_BLOCKS_VERIFY_LEAD)
    for block in blocks:
        title = str(block.get("title") or "").strip()
        if title:
            st.markdown(f"#### {title}")
        note = block.get("note")
        if isinstance(note, str) and note.strip():
            st.caption(note)
        table = _block_rows(block)
        if table:
            st.table(table)
        else:
            for row in block.get("rows") or []:
                cells = row if isinstance(row, list) else [row]
                for cell in cells:
                    st.markdown(f"> {cell}")
        for caveat in block.get("caveats") or []:
            st.caption(caveat)


def _render_artifacts_section(state: Dict) -> None:
    """渲染 artifact 清单（execution_result.artifacts，可定位）。"""
    st.markdown("### 📦 产物清单（Artifacts）")
    artifacts = _artifact_list(state)
    if not artifacts:
        st.caption("本次执行未收集到产物文件。")
        return
    for art in artifacts:
        st.markdown(f"- `{art}`")


def _render_fix_history_section(state: Dict) -> None:
    """渲染修复历程（fix_loop_history 逐轮）。"""
    st.markdown("### 🔧 修复历程（Fix Loop History）")
    fix_count = state.get("fix_loop_count", 0) or 0
    rows = _fix_loop_rows(state)
    if not rows:
        st.caption(f"累计修复回合数（fix_loop_count）：{fix_count}；无逐轮修复记录。")
        return
    st.caption(f"共经历 {len(rows)} 轮自动修复（fix_loop_count = {fix_count}）：")
    st.table(rows)


def _render_code_and_deliverables_section(state: Dict) -> None:
    """渲染代码位置（code_output_dir）+ 交付物清单（deliverables）。"""
    st.markdown("### 📁 代码位置与交付物")
    code_dir = state.get("code_output_dir")
    if code_dir:
        st.markdown(f"- 代码目录（code_output_dir）：`{code_dir}`")
    else:
        st.markdown("- 代码目录（code_output_dir）：（未记录）")

    deliverables = _deliverables_list(state)
    if deliverables:
        st.markdown("**交付物（Deliverables）**")
        for d in deliverables:
            st.markdown(f"- {d}")
    else:
        st.caption("复现计划未列出 deliverables。")


def _render_artifact_paths_section(state: Dict) -> None:
    """S5-11 产物路径只读展示区（T-S5-3-6 / AC-S5-21，architecture §7.11）。

    ``st.code`` 自带一键复制按钮（零新组件、零新依赖）。防御式 ``.get``：字段缺失
    渲染占位 caption，不炸页面。只读展示——不做打开目录 / 导出打包 / 文件浏览器
    （PRD 非目标），零 state 变更。
    """
    state = state or {}
    st.markdown("### 📋 产物路径（可复制）")
    code_dir = state.get("code_output_dir")
    if code_dir:
        st.caption("代码目录（code_output_dir）")
        st.code(str(code_dir))
    else:
        st.caption("代码目录（code_output_dir）：（未记录）")
    report_path = state.get("report_path")
    if report_path:
        st.caption("报告文件（report_path）")
        st.code(str(report_path))
    else:
        st.caption("报告文件（report_path）：（未记录）")


def _render_degradation_section(state: Dict) -> None:
    """渲染降级原因区块（degraded 形态专属：降级节点 / 执行错误 / 用户处置决策）。"""
    st.markdown("### ⚠️ 降级原因")
    reasons = _degradation_reasons(state)

    degraded_nodes = reasons["degraded_nodes"]
    if degraded_nodes:
        # S5-09：节点名中文化 + 括注内部名（与既有"中文（内部标识）"口径一致）。
        st.markdown(
            "- 降级节点（degraded_nodes）："
            + ", ".join(f"{humanize('node', n)}（{n}）" for n in degraded_nodes)
        )
    else:
        st.markdown("- 降级节点（degraded_nodes）：（无显式降级节点记录）")

    errors = reasons["execution_errors"]
    if errors:
        st.markdown("- 执行错误摘要（execution_result.errors）：")
        for e in errors:
            st.markdown(f"    - {e}")

    decision = reasons["user_fix_decision"]
    if decision:
        # S5-09：决策值经 humanize 转中文（terminate/revise_plan/export_code）。
        st.markdown(
            f"- 用户处置决策（user_fix_decision）：{humanize('user_fix_decision', decision)}"
        )


def _render_full_report_markdown(report_path: Optional[str]) -> None:
    """读 report_path → st.markdown 完整渲染报告全文（CP-E3-1 核心契约）。"""
    st.markdown("### 📄 复现报告全文")
    markdown, err = _load_report_markdown(report_path)
    if markdown is None:
        st.warning(err)
        return
    with st.container(border=True):
        st.markdown(markdown)


def _render_back_to_input_button(key: str = "btn_report_new_task") -> None:
    """「返回输入页开启新任务」出口（沿用 sp2 终止后出口范式）。"""
    st.divider()
    if st.button("🚀 返回输入页开启新任务", key=key, use_container_width=True):
        _reset_to_input_page()
        st.rerun()


# =========================================================================== #
# 页面主入口
# =========================================================================== #
def render() -> None:
    """页面主入口（结果报告页，纯只读终态）。

    渲染顺序：标题 → 三形态结论卡片 → 指标对比表 → artifact 清单 → 修复历程 →
    代码位置 + deliverables →（degraded 形态额外）降级原因 → 报告 Markdown 全文 →
    「返回输入页开启新任务」出口。

    无 thread_id / state / report_path 时均防御式降级提示并提供出口，不崩、不死页
    （F5 后 session_state 丢失即此路径——沿用 sp2 限制，不提供 thread_id 恢复入口）。
    """
    st.title("论文自动复现 — 复现报告")

    thread_id = st.session_state.get(_KEY_THREAD_ID)
    if not thread_id:
        # 无 thread_id（F5 丢 session_state / 未发起任务）→ 占位提示 + 出口，不死页。
        st.info(
            "尚未有可展示的复现任务（刷新页面会丢失会话状态）。"
            "请返回输入页开启新任务。"
        )
        _render_back_to_input_button(key="btn_report_no_task_back")
        return

    controller = _get_controller()
    state = controller.poll_state(thread_id) or {}

    report_path = state.get("report_path")

    # --- 顶部结论卡片（三形态骨架 + full_success 两级，与 reporting 同一判定）---
    form = _determine_report_form(state)
    _render_conclusion_card(form, state)

    # --- 降级原因（degraded 形态专属，置于结论卡片之后醒目展示）---
    saved = (state.get("execution_result") or {}).get("conclusion") or {}
    if form == "degraded" and not (isinstance(saved, dict) and saved.get("completed_with_mismatch")):
        _render_degradation_section(state)
        st.divider()

    # --- 指标对比表：full_success 展示（B 档并列不判定）；code_only 无指标章节 ---
    if form != "code_only":
        _render_metrics_section(state)
        st.divider()

    # --- artifact 清单（full_success / degraded 均展示保留产物）---
    if form != "code_only":
        _render_artifacts_section(state)
        st.divider()

    # --- 修复历程（逐轮）---
    _render_fix_history_section(state)
    st.divider()

    # --- 代码位置 + deliverables（三形态均展示）---
    _render_code_and_deliverables_section(state)
    st.divider()

    # --- S5-11 产物路径只读展示（T-S5-3-6 / AC-S5-21：st.code 一键复制）---
    _render_artifact_paths_section(state)
    st.divider()

    # --- 报告 Markdown 全文（CP-E3-1 核心契约：读 report_path → st.markdown 渲染）---
    _render_full_report_markdown(report_path)

    # --- 「返回输入页开启新任务」出口 ---
    _render_back_to_input_button(key="btn_report_new_task")


# app.py _PAGE_MAP 期望 render_result_report_page（E1 已按此名预留 dispatch）。
render_result_report_page = render
