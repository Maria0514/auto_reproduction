"""reporting 节点（S3-05）：纯函数式生成三形态 Markdown 复现报告。

把 ``graph.py`` 中的 ``reporting`` 占位替换为真实节点。**纯读、无 LLM、无
interrupt**：只读全局状态，按形态拼装 Markdown，写入 ``report_path``，返回
``{"report_path": ..., "current_step": "reporting", "honesty_audit": ...}``。

设计要点（架构 §2.4）：
    - ``_determine_report_form``：三形态判定（优先级从上到下）——
        1. ``execution_mode == CODE_ONLY`` → ``"code_only"``；
        2. ``execution_result.success == True`` → ``"full_success"``；
        3. 其余（含 ``execution_result is None`` 但非 code_only / success=False /
           export_code 降级）→ ``"degraded"``。
    - 三形态内容映射（**只读字段，绝不写 state 的任何 list 字段**）：
        - full_success：成功结论卡片 + 指标对比表（baseline/expected vs 复现值，
          仅展示对比、不硬判定达标，Q-S3-01 B 档）+ artifact 清单 + 执行概况；
        - code_only：仅生成代码结论卡片 + 代码位置 + deliverables 清单，无指标章节，
          标注"仅生成代码、未执行"（``execution_result is None`` 时仍产有效报告）；
        - degraded：未成功复现结论卡片 + 降级原因 + node_errors 摘要（解析
          ``[error_category=...]`` 前缀）+ fix_loop_history 修复历程 + 保留代码与
          产物 + user_fix_decision。
    - 报告路径：优先从 ``state["code_output_dir"]`` 推导
      ``Path(code_output_dir).parent / "report.md"``（报告与代码同目录，与 C1
      的 ``workspace_dir/<arxiv_id>/code`` 天然一致）；缺失时回退用 arxiv_id 拼
      ``workspace_dir/<thread>/report.md``。经 ``resolve()+is_relative_to`` 校验。
    - 语言策略（sp2）：叙述用中文，事实层（数据集名 / 指标名 / 仓库 URL / 框架名）
      保留英文。

sp5 渲染改造（T-S5-3-4，S5-04/05/06/10，架构 §7.4/§7.5/§7.6/§7.10）：
    - **四档措辞（`T-S8-3-8`，PRD v4.1）**：结论卡片按 `conclusion.level` 四档输出
      （复现成功 / 部分复现 / 仅代码跑通 / 失败），**判了哪一档只由这四个档名说**；
      三形态骨架不动。旧的两级档名（已在 PRD v4.1 作废）不再出现于任何用户文本。
    - **正交标注声明块（AC-S5-03/11/12）**：conclusion.annotations 非空 → 报告顶部
      "重要声明"节（simulation → notice 原文 + 审计 hits 证据表；credential_degraded
      → 降级凭证清单，purpose 中文说明查 plan.required_credentials；
      incomplete_execution → 截断/缺步声明）。
    - **计划目标回验节（AC-S5-08）**：goal_checks 三态表（印证上了 / 没印证上 /
      无法核实，`T-S8-3-2` 起换发），存在「没印证上 / 无法核实」→ 如实说明论文实验
      结论尚未得到完全验证。
    - **步骤对账节（AC-S5-10）**："已完成 N/M 步" + 未执行清单 + budget_truncated
      截断声明；attribution_unavailable=True 时不做未执行统计、如实列原始命令清单
      （红线：禁"0 步未执行"式误导）。
    - **对比表改造（AC-S5-09/20）**：删"计划 expected"列，只留论文 baseline vs
      本次复现值；metrics_groups 非空时按组展开；旧 dict expected_results 防御容忍。
    - **嵌套降维（AC-S5-20）**：dict/list 指标值逐键行降维渲染（``_flatten_entries``），
      禁 ``str()`` 整塞单元格；执行概况节 key_packages 逐包渲染。

sp7 渲染增量（S7-08，T-S7-5-9，架构 sp7 §18.1.2 落点 7/9 + §18.7(6)）：
    - **第 4 条正交标注 ``scale_reduced``**（``_assemble_conclusion`` **末尾追加**）
      ← ``reproduction_plan.scale_reduced is True``。经既有 ``and not annotations``
      通道**强制不得评为最高档**（AC-S7-38）；``ui/pages/result_report.py`` 复用
      同一判定函数，结论卡片**零改动**自动跟随降档。
    - **声明块第 4 段**「缩小规模复现」：静态文案 ``_SCALE_REDUCED_DECLARATION`` +
      ``local_fit_note`` 原文（非空才附）。声明块在三形态分支**之前**渲染、三形态
      共用 ⇒ 只产代码路径同样带该声明（Maria 裁决 8，``_render_code_only`` 零改动）。
    - **零扰动**：标记为假 / 缺键 / 取值为字符串 ``"false"`` 时，annotations 与报告
      Markdown 与 sp5 基线**字节一致**。

**红线（CP-C2-5，sp5 T-S5-3-2 显式扩展）**：reporting 是终点消费者，只读不改——
返回 dict **仅含** ``report_path``、``current_step`` 和 ``honesty_audit``（S5-03
诚实性审计结果，单值 last-write-wins，架构 §1 / §10.1 R-7），绝不返回 / 覆盖
``node_errors`` / ``degraded_nodes`` / ``fix_loop_history`` 等任何 list 字段
（避免无意覆盖上游累积的列表——红线原意完整保留）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import WORKSPACE_DIR
from core.goal_plan import baseline_display
from core.secrets_store import mask_value
from core.honesty_audit import audit_code_dir
# ★ 完成度分母只有一个取数点（BUG-S7-11-01 / dev-plan §49.2 第 7 条）：判定层
# （execution）与展示层（本模块）共用 core.state 里的 completion_denominator，绝不在此
# 另写一份 planned 读取——两份实现必然漂移出"判定说成功、报告说没跑完"这种自相矛盾的
# 报告（CP-7.9-3 明令为零）。放在 core.state 而非 execution，是为了不破坏本模块的纯度
# 红线（CP-3.3-4：reporting 不得 import 任何带 LLM 的模块）。
from core.state import ExecutionMode, GlobalState, completion_denominator

logger = logging.getLogger(__name__)


NODE_NAME: str = "reporting"


# ---------------------------------------------------------------------------
# 三形态判定（架构 §2.4，优先级从上到下）
# ---------------------------------------------------------------------------


def _determine_report_form(state: GlobalState) -> str:
    """三形态判定（优先级严格从上到下）。

    1. ``execution_mode == CODE_ONLY`` → ``"code_only"``（即便 success=True 也走
       code_only，因为本就未走 execution）；
    2. ``execution_result.success == True`` → ``"full_success"``；
    3. 其余（含 ``execution_result is None`` 但非 code_only、success=False、
       export_code 降级）→ ``"degraded"``。
    """
    if _is_code_only(state):
        return "code_only"
    exec_result = state.get("execution_result")
    if isinstance(exec_result, dict) and exec_result.get("success") is True:
        return "full_success"
    return "degraded"


def _is_code_only(state: GlobalState) -> bool:
    """判定是否 code_only 模式（兼容 Enum 与 str 两种 execution_mode 取值）。"""
    mode = state.get("execution_mode")
    if mode is None:
        return False
    if isinstance(mode, ExecutionMode):
        return mode == ExecutionMode.CODE_ONLY
    return str(mode) == ExecutionMode.CODE_ONLY.value or str(mode) == "code_only"


# ---------------------------------------------------------------------------
# S5-04 结论判定 + 定性目标回验（T-S5-3-3，架构 §7.4 / §7.5）
# 纯确定性函数，零 LLM、零猜测——判定只依赖 state / exec_result / audit 的既有事实。
# ---------------------------------------------------------------------------

# goal_checks 三态字面量（AC-S5-08；不建 Enum，T-S5-3-4 渲染直接复用）。
_VERDICT_MATCH = "印证上了"
_VERDICT_MISMATCH = "没印证上"
_VERDICT_UNVERIFIED = "无法核实"

#: 旧快照（``conclusion`` 缺失 / 旧 checkpoint）渲染时的**必印说明**（S8 起报告侧
#: 不再自行判定，旧记录只能如实标注）——用户可见，进术语守门（T-S8-3-10）。
_LEGACY_CONCLUSION_NOTE: str = "（本次结论来自旧版本记录，未做逐条核实）"


def _verify_expected_results(
    expected_results: Any,
    exec_result: Optional[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """计划定性预期逐条回验 —— **S8 起只服务旧快照兼容读**（架构 §5.4）。

    ``T-S8-3-2`` 之后本函数**不做任何比较**：三个形态分支（dict / list / 其它）
    照旧保留、条目**一律落「无法核实」**，并在描述后附上
    ``_LEGACY_CONCLUSION_NOTE``（"本次结论来自旧版本记录，未做逐条核实"）。

    🔴 **新快照路径根本不调本函数**：逐条结论由执行环节判、物证由系统核
    （``_decide_conclusion``），报告侧只负责呈现（``T-S8-3-3`` 起由
    ``_assemble_conclusion`` 从 ``execution_result.conclusion`` 直接取）。

    🔴 **绝不为了让旧报告好看而在报告侧重新判定** —— 那正是"报告环节不再自行判定
    档位"要禁的（架构 §5.1 / §5.2）。旧快照与新快照的差别**如实印在报告里**。

    ``exec_result`` 形参保留只为兼容既有调用（本函数已不再读它）；旧 checkpoint
    的 ``metrics_groups`` 早已随 ``T-S8-2-8`` 删除，读了也没有意义。
    """
    checks: List[Dict[str, str]] = []

    if isinstance(expected_results, dict):
        # 嵌套值走 `_fmt_metric_value`（dict/list 给"共 N 项，未展开"摘要）——
        # 绝不把 Python repr 整塞进回验表（旧 dict 形态的 `{...}` 会一路印给用户）。
        items: List[Any] = [
            {"description": f"{key} = {_fmt_metric_value(value)}"}
            for key, value in expected_results.items()
        ]
    elif isinstance(expected_results, list):
        items = expected_results
    else:
        return checks

    for entry in items:
        if isinstance(entry, dict):
            description = str(entry.get("description") or "").strip()
        else:
            description = str(entry).strip()
        checks.append({
            "description": f"{description or '（未提供描述）'}{_LEGACY_CONCLUSION_NOTE}",
            "verdict": _VERDICT_UNVERIFIED,
        })
    return checks


def _assemble_conclusion(
    state: GlobalState,
    exec_result: Optional[Dict[str, Any]],
    audit: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """组装报告用的结论三键 —— **只取，不判**（架构 §5.2 / Q-S8-05）。

    返回 ``{"level": str, "annotations": List[str], "goal_checks": [...]}``，
    **结构与改前逐字相同**（``_render_report`` / ``_render_goal_checks`` /
    ``_render_annotation_notices`` 的入参契约零改动，CP-3.3-7）。

    职责**只有三件，一件不多**：
        1. ``level`` / ``goal_checks`` ← ``state["execution_result"]["conclusion"]``
           （``.get()`` 防御读；旧快照没有该键 ⇒ 走下面的兼容分支）；
        2. ``annotations`` ← 既有四条标注逻辑（``simulation`` /
           ``credential_degraded`` / ``incomplete_execution`` / ``scale_reduced``），
           **除「审计命中也算 simulation」那半句外一字不动**；
        3. 组装返回。

    🔴 **本函数内不得出现任何 ``level = ...`` 的条件赋值**（AC-S8-06③，
    ``ast`` 扫赋值语句即可断言）：档位由执行环节照计划里写明的本篇成功标准判出、
    随 ``execution_result`` 一次落盘；报告环节**再判一次就是第二套口径**。

    🔴 **审计命中不再参与标注**（架构 §5.6(B) 裁定 2）：审计从"降档开关"改为
    **证据输入**（进 agent 上下文 + 报告独立成节），⇒ ``simulation`` 恢复为
    "只由 ``simulation_notice`` 触发"的原意。``audit`` 形参**保留但不再使用**，
    是为不动调用方签名（``_render_report`` / ``reporting`` 两处）。

    **旧快照兼容**（R-6 范式）：``conclusion`` 缺失 / 非 dict ⇒ ``level = ""``
    （**不猜档位**）、``goal_checks`` 退回 ``_verify_expected_results`` 的
    旧快照路径（条目一律「无法核实」并附说明）。**不崩、也不假装有结论。**
    """
    result = exec_result if isinstance(exec_result, dict) else {}
    conclusion = result.get("conclusion")
    conclusion = conclusion if isinstance(conclusion, dict) else {}

    # 🔴 档位**只做取值归一化，不做任何判断**：取不到就是空串（不猜、不补默认档）。
    # ⚠ 刻意不给它一个叫 `level` 的局部变量：CP-3.3-4 要能用 `ast` 一眼断言
    # "函数体内不存在任何 `level = ...` 赋值"，留个同名变量会让那条静态门变钝。
    raw_level = conclusion.get("level")

    raw_checks = conclusion.get("goal_checks")
    if isinstance(raw_checks, list):
        # 新快照：执行环节判的三态**原样透传**，报告侧一个字段都不改（不重判、
        # 不改写 verdict、不补 evidence_ids —— 那是 `_decide_conclusion` 的活）。
        goal_checks: List[Any] = list(raw_checks)
    else:
        plan = state.get("reproduction_plan")
        expected_results = plan.get("expected_results") if isinstance(plan, dict) else None
        goal_checks = _verify_expected_results(expected_results, result)

    annotations: List[str] = []

    # ① simulation —— **只由 simulation_notice 触发**（审计命中已不参与，S8-09）。
    notice = state.get("simulation_notice")
    if notice is not None and bool(str(notice).strip()):
        annotations.append("simulation")

    # ② credential_degraded —— 既有逻辑一字不动。
    if result.get("degraded_credentials"):
        annotations.append("credential_degraded")

    # ③ incomplete_execution —— 既有逻辑一字不动（unexecuted_steps ∨ budget_truncated；
    # attribution_unavailable 不触发，R-2 保守语义）。
    reconciliation = result.get("step_reconciliation")
    unexecuted = (
        reconciliation.get("unexecuted_steps")
        if isinstance(reconciliation, dict)
        else None
    )
    if bool(unexecuted) or result.get("budget_truncated") is True:
        annotations.append("incomplete_execution")

    # ④ scale_reduced —— 第 4 条，末尾追加，标记为假时全链路零扰动（AC-S7-38）。
    # ⚠ 它**不再参与降档**（档位不在本函数里定），但保留为标注：
    #   报告顶部仍要如实声明"本次是按缩小后的规模跑的"。
    plan = state.get("reproduction_plan")
    if isinstance(plan, dict) and plan.get("scale_reduced") is True:
        annotations.append("scale_reduced")

    # 〔T-S8-3-6〕第 4 键 `evidence_ledger`：**只读透传**，供 `_render_goal_checks`
    # 按 `evidence_ids` 回查物证路径。⚠ 它与 `CP-3.3-7`"三键逐字相同"的口径冲突，
    # 计划 v1.3 的 `T-S8-3-6` 又要求"签名 `(conclusion)` 单参不变"地回查台账 ⇒
    # 单参里必须带得上台账。已在 dev-plan 如实登记（口径冲突，不是静默改契约）。
    raw_ledger = conclusion.get("evidence_ledger")
    raw_blocks = conclusion.get("result_blocks")
    assessment: Dict[str, Any] = {}
    if isinstance(conclusion.get("goal_checks_ceiling"), dict):
        assessment = {
            "goal_checks_ceiling": conclusion["goal_checks_ceiling"],
            "completed_with_mismatch": conclusion.get("completed_with_mismatch") is True,
            "approved_goals": plan.get("expected_results") or [] if isinstance(plan, dict) else [],
            "run_ledger": conclusion.get("run_ledger") or {},
            "level_evidence_ids": conclusion.get("level_evidence_ids") or [],
        }
    return {
        **assessment,
        "level": raw_level if isinstance(raw_level, str) else "",
        "annotations": annotations,
        "goal_checks": goal_checks,
        # ── 以下三个键是**渲染载荷**（只读透传，不参与判定）─────────────────
        # `evidence_ledger` 供回验表 / 结果块按 id 回查物证（T-S8-3-6）；
        # `result_blocks` 是结果的**唯一载体**（T-S8-3-6b）；
        # `budget_truncated` 让结果节能在"截断"时说一句"结果可能不完整"（同任务）。
        "evidence_ledger": list(raw_ledger) if isinstance(raw_ledger, list) else [],
        "result_blocks": list(raw_blocks) if isinstance(raw_blocks, list) else [],
        "budget_truncated": result.get("budget_truncated") is True,
    }


def _workspace_root(state: GlobalState) -> Path:
    """取本次任务的 workspace 根（state.workspace_dir 优先，回退 config.WORKSPACE_DIR）。"""
    workspace = state.get("workspace_dir") or str(WORKSPACE_DIR)
    return Path(workspace)


def _resolve_report_path(state: GlobalState) -> str:
    """解析报告落盘绝对路径并校验落在 workspace 下。

    优先级：
        1. 从 ``state["code_output_dir"]`` 推导 ``Path(code_output_dir).parent /
           "report.md"`` —— 报告与代码同目录（C1 把代码写到
           ``workspace_dir/<arxiv_id>/code``，故报告落
           ``workspace_dir/<arxiv_id>/report.md``，天然对齐，不另起目录段命名）；
        2. ``code_output_dir`` 缺失时回退 ``workspace_dir/<thread>/report.md``，
           ``<thread>`` 取 paper_meta.arxiv_id（缺失回退 "task"），与 C1
           ``_resolve_code_output_dir`` 的 thread 代理一致。

    路径经 ``resolve() + is_relative_to`` 校验（基准为 state 优先的 workspace 根，
    与 C1 ``_resolve_code_output_dir`` 一致）；越界时退回到 workspace 根下的
    ``<thread>/report.md`` 安全落点（绝不越界写）。
    """
    workspace = _workspace_root(state)
    # 校验基准与退回落点统一用 state 优先的 workspace 根（与 C1 _resolve_code_output_dir
    # 一致），避免自定义 workspace_dir 时「校验用模块级、退回用 state」基准错配（DEV-C2-01）。
    workspace_resolved = workspace.resolve()

    code_output_dir = state.get("code_output_dir")
    candidate: Optional[Path] = None
    if code_output_dir:
        candidate = Path(code_output_dir).parent / "report.md"
    else:
        thread = ""
        paper_meta = state.get("paper_meta") or {}
        if isinstance(paper_meta, dict):
            thread = str(paper_meta.get("arxiv_id") or "").strip()
        thread = thread or "task"
        candidate = workspace / thread / "report.md"

    resolved = candidate.resolve()
    if not (resolved == workspace_resolved or resolved.is_relative_to(workspace_resolved)):
        # 越界（如 code_output_dir 被构造到 workspace 外）→ 退回 workspace 下安全落点。
        thread = ""
        paper_meta = state.get("paper_meta") or {}
        if isinstance(paper_meta, dict):
            thread = str(paper_meta.get("arxiv_id") or "").strip()
        thread = thread or "task"
        safe = (workspace / thread / "report.md").resolve()
        logger.warning(
            "[%s] report_path 候选 %s 越界 workspace，退回安全落点 %s",
            NODE_NAME, resolved, safe,
        )
        resolved = safe

    return str(resolved)


def _write_report(state: GlobalState, markdown: str) -> str:
    """把 Markdown 写到校验后的 report_path（父目录幂等创建）。"""
    report_path = _resolve_report_path(state)
    path = Path(report_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
    except OSError as exc:  # noqa: BLE001 — 写失败不应炸节点
        logger.warning("[%s] 报告写入失败 %s: %s", NODE_NAME, report_path, exc)
    return report_path


# ---------------------------------------------------------------------------
# 渲染辅助
# ---------------------------------------------------------------------------


def _md_escape_inline(value: Any) -> str:
    """把单元格值转成单行字符串（管道符转义，避免破坏 Markdown 表格）。"""
    if value is None:
        return "—"
    text = str(value)
    text = text.replace("\n", " ").replace("|", "\\|")
    return text or "—"


def _fmt_metric_value(value: Any) -> str:
    """格式化**标量**指标值（数值保留可读精度，其它原样字符串化）。

    sp5 T-S5-3-4（AC-S5-20 嵌套降维）：dict / list 不再 ``str()`` 整塞单元格——
    正常路径应先经 ``_flatten_entries`` 逐键降维成标量行；此处仅作防御兜底，
    返回条目数摘要而非巨型 repr。
    """
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{value:.4g}"
    if isinstance(value, (dict, list)):
        kind = "嵌套映射" if isinstance(value, dict) else "嵌套列表"
        return f"（{kind}，共 {len(value)} 项，未展开）"
    return _md_escape_inline(value)


#: 嵌套降维最大深度（超过后以省略占位，防病态深嵌套撑爆表格）。
_NEST_MAX_DEPTH: int = 4
#: 标量列表内联展示的最大项数（超过截断并标注总数）。
_LIST_INLINE_MAX: int = 12


def _flatten_entries(label: str, value: Any, depth: int = 0) -> List[tuple]:
    """把嵌套 dict / list 值降维成 ``(标签, 标量值)`` 行序列（AC-S5-20）。

    - dict → 逐键行，标签用 ``.`` 级联（``main_comparison.EvoSkills``）；
    - 纯标量 list → 内联逗号串（截断到 ``_LIST_INLINE_MAX`` 项）；
    - 含嵌套的 list → ``label[i]`` 逐项展开；
    - 深度超过 ``_NEST_MAX_DEPTH`` → 省略占位（绝不 ``str()`` 整塞）。
    """
    if isinstance(value, dict):
        if not value:
            return [(label, "（空映射）")]
        if depth >= _NEST_MAX_DEPTH:
            return [(label, "（嵌套过深，已省略）")]
        rows: List[tuple] = []
        for key in value.keys():
            rows.extend(_flatten_entries(f"{label}.{key}", value[key], depth + 1))
        return rows
    if isinstance(value, list):
        if not value:
            return [(label, "（空列表）")]
        if all(not isinstance(item, (dict, list)) for item in value):
            joined = ", ".join(_fmt_metric_value(item) for item in value[:_LIST_INLINE_MAX])
            if len(value) > _LIST_INLINE_MAX:
                joined += f" …（共 {len(value)} 项）"
            return [(label, joined)]
        if depth >= _NEST_MAX_DEPTH:
            return [(label, "（嵌套过深，已省略）")]
        rows = []
        for i, item in enumerate(value):
            rows.extend(_flatten_entries(f"{label}[{i}]", item, depth + 1))
        return rows
    return [(label, value)]


def _parse_error_category(error_message: str) -> Optional[str]:
    """从 node_errors 的 error_message 解析 ``[error_category=...]`` 前缀（§2.3.2）。"""
    if not isinstance(error_message, str):
        return None
    marker = "[error_category="
    idx = error_message.find(marker)
    if idx == -1:
        return None
    start = idx + len(marker)
    end = error_message.find("]", start)
    if end == -1:
        return None
    return error_message[start:end].strip() or None


def _header(state: GlobalState, form: str) -> List[str]:
    """报告头部（标题 + 元信息），事实层（arxiv_id / title）保留英文/原文。"""
    paper_meta = state.get("paper_meta") or {}
    arxiv_id = ""
    title = ""
    if isinstance(paper_meta, dict):
        arxiv_id = str(paper_meta.get("arxiv_id") or "").strip()
        title = str(paper_meta.get("title") or "").strip()

    lines: List[str] = []
    heading = title or arxiv_id or "论文复现报告"
    lines.append(f"# 论文复现报告：{heading}")
    lines.append("")
    if arxiv_id:
        lines.append(f"- arXiv ID: `{arxiv_id}`")
    if title:
        lines.append(f"- 论文标题（Title）: {title}")
    lines.append(f"- 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    # `T-S8-3-8`：不再把内部键（`full_success` / `code_only` / `degraded`）印给用户。
    # ⚠ 刻意**不 import `ui.term_map`**（那会造成 core → ui 反向依赖）：改用本模块内的
    # 结构描述映射表，三条文案已进术语守门（`T-S8-3-10`）。⇒ "两处描述同一件事"的
    # 轻微重复是知情的（`P-S8-3` / `R-S8-24`），换来分层不被打破。
    lines.append(f"- 报告形态：{_REPORT_FORM_STRUCTURE.get(form, '未识别的报告形态')}")
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# S5-04/06 声明块 + 回验节 + 对账节渲染（T-S5-3-4）
# 报告是用户可读文本：内部枚举值不裸露正文，一律配通俗中文说明。
# ---------------------------------------------------------------------------

#: 审计规则内部值 → 用户可读中文说明（架构 §7.3 三规则字面量）。
_AUDIT_RULE_LABELS: Dict[str, str] = {
    "answer_leakage": "答案泄漏（非评估代码直接读取答案字段）",
    "hardcoded_score": "硬编码分数（评分结果由字面量写死）",
    "constant_outcome": "常量结局（评估函数恒返回常量）",
}

#: S7-08 缩小规模复现声明（架构 sp7 §18.1.2 落点 9）。**静态中文常量，受 S7-08 新术语
#: 守门按名 import 覆盖**（`tests/test_s708_user_text_guard.py`）——通俗中文、零内部
#: 字段名/英文缩写；改动此文案须同步守门。
_SCALE_REDUCED_DECLARATION: str = (
    "> ⚠️ **本次复现是按这台机器实际跑得动的规模缩小后做的**：可能换用了更小的模型、"
    "只取了部分数据、或减少了实验组数量。因此这里得到的数字**不能用来支持或否定"
    "论文按原始规模做出的实验结论**，只能说明这套代码在缩小规模下确实跑得通。"
)

#: 缩规模适配说明的引出语（模型自述原文的前导句，同受新术语守门覆盖）。
_SCALE_REDUCED_NOTE_LEAD: str = "本次是怎么缩的、这台机器够不够（计划阶段的说明原文）："

#: S7-11（T-S7-7-7）："代码跑通"的判定口径说明，直达用户。
#: 两处订正（dev-plan §49.2 第 9 条 (a)）：
#:   ①**去掉"（B 档）"** —— 内部分档术语裸露给用户，违反
#:     docs/product-design-specification.md:479 的红线；它一直没被守门扫到，只是因为
#:     此前是内联 f-string、不在受控常量清单内（S7-06 同款失效模式）⇒ 顺手提为具名
#:     常量并登记进 tests/test_s708_user_text_guard.py 的 _GUARDED_CONSTANTS；
#:   ②**补第三个条件** —— S7-11 起"计划里的步骤全部跑完"进入 success 判定，
#:     不改这句会出现文档与实现不符（原句只写了退出码与指标两条）。
#: "指标对比表仅供参考、不做硬性判定"那半句**逐字保留**。
_SUCCESS_CRITERIA_NOTE: str = (
    "判定口径：**档位由执行环节照计划里写明的**本篇成功标准**判出**，系统逐条核验它交出的"
    "物证能否对上；三条客观封顶（命令跑挂 / 计划步骤没跑完 / 支撑物证一条都不成立）"
    "只在它报高时往下压。本报告只如实呈现判据与物证，**不另行判定、也不写死阈值**。"
)


def _credential_purpose_map(state: GlobalState) -> Dict[str, str]:
    """从 plan.required_credentials 建 purpose_key → purpose 中文说明映射（S5-01）。

    畸形条目（非 dict / 缺键）防御跳过；查不到的 purpose_key 由调用方降级展示原值。
    """
    plan = state.get("reproduction_plan")
    creds = plan.get("required_credentials") if isinstance(plan, dict) else None
    mapping: Dict[str, str] = {}
    if not isinstance(creds, list):
        return mapping
    for item in creds:
        if not isinstance(item, dict):
            continue
        key = str(item.get("purpose_key") or "").strip()
        purpose = str(item.get("purpose") or "").strip()
        if key and purpose and key not in mapping:
            mapping[key] = purpose
    return mapping


#: 声明块导语（`T-S8-3-4` 改写）：**旧文写「结论口径已据此降档」，而档位已不在报告
#: 侧产生** ⇒ 那句是假话。现文如实说明"本节只知情、不改判"。用户可见 ⇒ 进术语守门。
_ANNOTATION_NOTICES_LEAD: str = (
    "> 本次复现存在以下需要如实告知的事实。**这些事实不改变结论档位**"
    "（档位由执行环节按你批准过的计划标准判出，见「复现结论」节）。"
)

#: 四档档名（`T-S8-3-8`）：与 `core/nodes/execution._LEVEL_*` **逐字相同**。
#: ⚠ 本模块**不 import execution**（那是带 LLM 的重模块，会破"reporting 纯读、零 LLM"
#: 的既有红线与页面启动开销）⇒ 四个字面量在此各写一份；两处走散的防线是
#: `T-S8-3-10` 的交叉断言（报告侧四档字面量 == execution._LEVELS）。
_LEVEL_SUCCESS: str = "复现成功"
_LEVEL_PARTIAL: str = "部分复现"
_LEVEL_CODE_ONLY: str = "仅代码跑通"
_LEVEL_FAILED: str = "失败"

#: 四档的「复现结论」横幅（`T-S8-3-8`，Maria 拍板 2：**结论一律由四档来说**）。
#: 旧的两级档名已作废（PRD v4.1），本 Sprint 起只认四档。
_LEVEL_BANNER_SUCCESS: str = (
    "> ✅ **复现成功**：代码在隔离环境里跑通，并且计划里写明的**本篇成功标准**经执行环节"
    "逐条判断、物证经系统核验，核心结论得到印证。"
)
_LEVEL_BANNER_PARTIAL: str = (
    "> ☑️ **部分复现**：代码跑通、也交出了结果，但本篇成功标准只被**部分印证**——"
    "未印证或无法核实的条目见下方「计划目标回验」。"
)
_LEVEL_BANNER_CODE_ONLY: str = (
    "> ⚠️ **仅代码跑通**：代码跑通了，但没交出让本篇成功标准成立的结果"
    "（细节见下方回验与结果节）。系统保留了已生成的代码与产物供人工接管。"
)
_LEVEL_BANNER_FAILED: str = (
    "> ❌ **失败**：本次未能完成端到端复现，系统保留了已生成的代码与产物供人工接管。"
)
_LEVEL_BANNER_LEGACY: str = (
    "> 本次报告未包含结论档位（记录来自旧版本，按新口径**不重新判定**）。"
)

#: 报告形态的**纯结构描述**（`T-S8-3-8`，替代头部直接印内部键）。
#: 🔴 三条只描述"这份报告长什么样"，**不带结论意味**（判了哪一档由四档文案说）。
_FORM_STRUCTURE_FULL_SUCCESS: str = "完整流程报告（代码已执行）"
_FORM_STRUCTURE_CODE_ONLY: str = "仅代码报告（未执行）"
_FORM_STRUCTURE_DEGRADED: str = "含失败环节的流程报告"
_REPORT_FORM_STRUCTURE: Dict[str, str] = {
    "full_success": _FORM_STRUCTURE_FULL_SUCCESS,
    "code_only": _FORM_STRUCTURE_CODE_ONLY,
    "degraded": _FORM_STRUCTURE_DEGRADED,
}

#: 结果节标题 / 核验边界导语（`T-S8-3-6b`）。用户可见 ⇒ 进术语守门。
#: 🔴 导语是 `AR-S8-09` 的硬要求，**不得省略、不得软化**：验钞验的是台账里的物证，
#: 不是块里每一个单元格 —— agent 完全可以在块里印 0.61、同时放一条 0.62 的合法物证。
_RESULT_BLOCKS_HEADING: str = "## 复现结果（由执行环节汇报）"
_RESULT_BLOCKS_VERIFY_LEAD: str = (
    "> 下表由执行环节汇报，系统核验的是它标注的来源文件与逐条结论的物证，"
    "**未逐格核对表内每一个数字**。"
)

#: 块级说明的引出语（截断 / 结构不合法 / 对齐修正，均由收编侧写入块级 caveats）。
_RESULT_BLOCKS_CAVEAT_LEAD: str = "> 关于下面这些结果，执行环节另有几处需要说明："

#: 预算截断的说明（与块级 caveats 不同的来源，写在结果节之前）。
_RESULT_BLOCKS_BUDGET_CAVEAT: str = (
    "> ⚠️ **本次执行因轮次预算耗尽被提前截断**：下面汇报的结果可能不完整。"
)

#: 块内物证引用的小标签。
_RESULT_BLOCK_EVIDENCE_LABEL: str = "物证"

#: 「计划目标回验」节的导语与小节文案（`T-S8-3-6` 换发）。用户可见 ⇒ 进术语守门。
#: 🔴 旧文写「回验为确定性比较，仅依据本次执行解析出的指标，绝不猜测」—— **判者已
#: 换成执行环节**（S8-08），报告侧只呈现、只核物证。
_GOAL_CHECKS_LEAD: str = (
    "> 对照复现计划的预期结果逐条回验（三态："
    f"{_VERDICT_MATCH} / {_VERDICT_MISMATCH} / {_VERDICT_UNVERIFIED}）。"
    "逐条结论由执行环节判断并交出物证，系统核验物证真伪；**本节只做呈现，不做判定**。"
)

#: 回验小结（`T-S8-3-6` 换发）：旧文写「不作最高档级别的宣告」——
#: 档名已作废，且报告侧**不再宣告档位**。
_GOAL_CHECKS_SUMMARY_NOTE: str = (
    "> ⚠️ 回验存在「没印证上」或「无法核实」的条目：论文的实验结论尚未得到完全验证。"
)

#: 物证单元格里对"未通过核验"的显著标注（`T-S8-3-6`，架构 §5.9 第 9 条）。
_EVIDENCE_NOT_VERIFIED_LABEL: str = "⚠️ 未通过核验"

#: 回验表头（三列：预期 / 三态 / 物证）。
_GOAL_CHECKS_TABLE_HEAD: str = "| 计划预期 | 回验结果 | 物证 |"

#: 「代码写法核查」节标题 —— **中性档**，不得用"⚠️ 重要声明"那一档
#: （`CP-3.4-5` 负向断言的对象）。用户可见 ⇒ 进术语守门。
_AUDIT_FINDINGS_HEADING: str = "## 代码写法核查（供参考）"

#: 该节导语：三要点写死 —— **不影响档位**、**命中不等于造假**、**正当写法也会命中**。
#: 🔴 措辞不得暗示"这是作弊"（PRD §4.9.2 第③条）：漏改会让用户看到一份
#: "说自己作弊、却又判了复现成功"的自相矛盾报告。
_AUDIT_FINDINGS_LEAD: str = (
    "> 以下是系统在复现代码里扫描到的若干写法，**供你结合上下文判断**：\n"
    "> - **命中不等于造假**：把论文报告值写进代码做对照，是复现的正当写法，"
    "同样会命中本项；\n"
    "> - 本节只是把发现如实摆出来，**不影响本次结论档位**。"
)


def _unexecuted_steps_of(exec_result: Any) -> List[Any]:
    """取「未执行的计划步骤」清单；缺数据 / 畸形一律归空列表（D-S8-07 单点读取）。

    两个渲染点（「执行不完整」声明块 / 「步骤对账」节）都从这里读同一个事实，避免
    "一处按 unexecuted 判、另一处按 budget_truncated 判"再次分化。
    """
    result = exec_result if isinstance(exec_result, dict) else {}
    recon = result.get("step_reconciliation")
    if not isinstance(recon, dict):
        return []
    raw = recon.get("unexecuted_steps")
    return list(raw) if isinstance(raw, list) else []


def _budget_truncation_neutral_note(exec_result: Any) -> str:
    """``budget_truncated=True`` 但**没有**未执行步骤时的中性表述（D-S8-07）。

    🔴 Maria 2026-11-30 裁定：截断警告以 `unexecuted_steps` 非空为条件。预算耗尽发生在
    "计划步骤全部跑完之后"时，**不得**再说"计划步骤未全部执行完成 / 其后的计划步骤未
    执行"——那两句会与「步骤对账」节的 6/6 直接打架（同一份报告给出两个相反结论）。

    措辞纪律：**不暗示成功**（"预算用完"是事实，"计划步骤均已执行完毕"只陈述缺步清单为
    空这一事实），也**不与对账数字打架**（本句不另算 N/M，数字一律由对账节说）。
    """
    result = exec_result if isinstance(exec_result, dict) else {}
    recon = result.get("step_reconciliation")
    recon = recon if isinstance(recon, dict) else {}
    if recon.get("attribution_unavailable") is True:
        # R-2 保守语义：无法归属 ≠ 未执行，禁止把空清单说成"都已执行完毕"。
        return "本轮轮次预算已耗尽；本次命令归属不可用，不做未执行步骤统计。"
    if "unexecuted_steps" in recon:
        return "本轮轮次预算已耗尽，但计划步骤均已执行完毕。"
    # 旧快照 / 畸形对账缺 `unexecuted_steps` 键：只能说"未记录到"，不能替它断言"已执行完毕"。
    return "本轮轮次预算已耗尽；本次未记录到未执行的计划步骤。"


def _render_annotation_notices(
    state: GlobalState,
    conclusion: Dict[str, Any],
    audit: Optional[Dict[str, Any]],
) -> List[str]:
    """正交标注声明块：任一标注 → 报告顶部显著声明（AC-S5-03 第③落点 / AC-S5-11/12）。

    数据源（架构 §7.4，**S8 裁定 2 之后**）：simulation ← 只由
    ``state["simulation_notice"]`` 原文触发（**审计 hits 已移出本节**，见
    `_render_audit_findings`）；credential_degraded ←
    ``exec_result["degraded_credentials"]``（purpose 中文说明查 plan）；
    incomplete_execution ← ``exec_result["step_reconciliation"]`` + ``budget_truncated``。

    S7-08 第 4 段（架构 sp7 §18.1.2 落点 9）：scale_reduced ←
    ``reproduction_plan["local_fit_note"]``（非空则原样附上，缺键 ≡ ""）。
    ``annotations`` 为空时本函数早退返回 ``[]`` ⇒ 标记为假时报告字节零扰动。

    ⚠ ``audit`` 形参**保留但不再使用**（签名零改动）；审计内容改由
    ``_render_audit_findings`` 独立成节渲染。
    """
    annotations = list((conclusion or {}).get("annotations") or [])
    if not annotations:
        return []
    exec_result = state.get("execution_result")
    result = exec_result if isinstance(exec_result, dict) else {}

    lines: List[str] = []
    lines.append("## ⚠️ 重要声明")
    lines.append("")
    lines.append(_ANNOTATION_NOTICES_LEAD)
    lines.append("")

    if "simulation" in annotations:
        lines.append("### 模拟/未验证内容")
        lines.append("")
        lines.append("> ⚠️ **模拟/未验证**：本次生成的代码包含模拟实现或未经证实的内容，"
                     "相关产出不能作为论文实验结论的依据。")
        lines.append("")
        notice = state.get("simulation_notice")
        if notice is not None and str(notice).strip():
            lines.append("代码生成阶段的自述声明（原文）：")
            lines.append("")
            for raw in str(notice).splitlines():
                lines.append(f"> {raw}")
            lines.append("")
        # 〔T-S8-3-4〕审计 hits 已从本节**移出**，独立成「代码写法核查」节
        # （`_render_audit_findings`）：裁定 2 —— 审计从"降档开关"改为"证据输入"。
        # 本节只留代码生成阶段的自述原文。

    if "credential_degraded" in annotations:
        lines.append("### 凭证降级")
        lines.append("")
        lines.append("> ⚠️ 用户已显式选择在缺失以下凭证的情况下降级执行，"
                     "相关环节可能以模拟或跳过方式实现：")
        lines.append("")
        purpose_map = _credential_purpose_map(state)
        for purpose_key in result.get("degraded_credentials") or []:
            key = str(purpose_key)
            purpose = purpose_map.get(key)
            if purpose:
                lines.append(f"- {_md_escape_inline(purpose)}（`{_md_escape_inline(key)}`）")
            else:
                lines.append(f"- `{_md_escape_inline(key)}`")
        lines.append("")

    if "incomplete_execution" in annotations:
        lines.append("### 执行不完整")
        lines.append("")
        recon = result.get("step_reconciliation")
        # 分母与判定层同口径（可执行步数；旧快照回落原始步数）——BUG-S7-11-01。
        planned = completion_denominator(recon)
        completed = recon.get("completed") if isinstance(recon, dict) else None
        unexecuted = _unexecuted_steps_of(result)
        truncated = result.get("budget_truncated") is True
        # 🔴 D-S8-07：只有**确实有未执行的计划步骤**（或根本没截断）时才说"未全部执行
        # 完成"。`budget_truncated` 单独为真而 unexecuted 为空（如 6/6 全跑完后预算才
        # 耗尽）时，这句会与对账节的 6/6 打架 ⇒ 只留下面那一句中性表述。
        if truncated and not unexecuted:
            lines.append(f"> {_budget_truncation_neutral_note(result)}")
        else:
            if isinstance(planned, int) and isinstance(completed, int):
                lines.append(f"> ⚠️ 计划步骤未全部执行完成（已完成 {completed}/{planned} 步），"
                             "详见\"步骤对账\"节。")
            else:
                lines.append("> ⚠️ 计划步骤未全部执行完成，详见\"步骤对账\"节。")
            if truncated:
                lines.append(">")
                lines.append("> 本次执行因轮次预算耗尽被提前截断，其后的计划步骤未执行。")
        lines.append("")

    # S7-08 第 4 段（末尾追加，架构 sp7 §18.1.2 落点 9）：本函数在 ``_render_report``
    # 中位于三形态分支**之前**、三形态共用 ⇒ 只产代码路径也自动带该声明
    # （Maria 裁决 8，`_render_code_only` 零改动，§40 P-14）；**不得按三形态各写一遍**。
    if "scale_reduced" in annotations:
        lines.append("### 缩小规模复现")
        lines.append("")
        lines.append(_SCALE_REDUCED_DECLARATION)
        lines.append("")
        plan = state.get("reproduction_plan")
        fit_note = plan.get("local_fit_note") if isinstance(plan, dict) else None
        if fit_note is not None and str(fit_note).strip():
            lines.append(_SCALE_REDUCED_NOTE_LEAD)
            lines.append("")
            for raw in str(fit_note).splitlines():
                lines.append(f"> {raw}")
            lines.append("")

    return lines


def _render_audit_findings(audit: Optional[Dict[str, Any]]) -> List[str]:
    """「代码写法核查」独立成节（S8-09 裁定 2 的报告侧形态，`T-S8-3-4`）。

    审计不再是"降档开关"，而是**证据输入**：命中进 agent 上下文（`T-S8-3-7`）+
    在报告里单独一节如实摆出来。节内三句措辞是硬要求（见 `_AUDIT_FINDINGS_LEAD`）：
    不影响档位 / 命中不等于造假 / 正当写法也会命中。

    ``hits`` 为空或 ``audit`` 为 ``None`` ⇒ 返回 ``[]``（与
    `_render_annotation_notices` 的零扰动早退同款：无命中时报告字节零扰动）。
    """
    hits = audit.get("hits") if isinstance(audit, dict) else None
    if not hits:
        return []

    lines: List[str] = []
    lines.append(_AUDIT_FINDINGS_HEADING)
    lines.append("")
    lines.append(_AUDIT_FINDINGS_LEAD)
    lines.append("")
    lines.append("| 命中规则 | 文件 | 行号 | 证据片段（已脱敏） |")
    lines.append("|---|---|---|---|")
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        rule = str(hit.get("rule") or "").strip()
        label = _AUDIT_RULE_LABELS.get(rule)
        if label:
            rule_cell = f"{label}（`{rule}`）"
        elif rule:
            rule_cell = f"`{_md_escape_inline(rule)}`"
        else:
            rule_cell = "—"
        lines.append(
            f"| {rule_cell} "
            f"| `{_md_escape_inline(hit.get('file'))}` "
            f"| {_md_escape_inline(hit.get('line'))} "
            f"| {_md_escape_inline(hit.get('snippet'))} |"
        )
    lines.append("")
    return lines


#: 成功标准节标题 / 导语（`T-S8-3-5`）。用户可见 ⇒ 进术语守门（`T-S8-3-10`）。
#: 🔴 导语必须说明**这份标准来自用户审核批准过的复现计划**；**不得**写成
#: "系统认为 / 系统判定标准" —— 那是把用户批准过的东西说成系统的，既不实、
#: 又卸了责任链（架构 §5.7）。
_SUCCESS_CRITERIA_HEADING: str = "## 本次复现采用的成功标准"
_SUCCESS_CRITERIA_LEAD: str = (
    "> 下面这段是**你审核批准过的复现计划**里写明的成功标准，按原文照登："
    "不改写、不摘要、不截断。"
)


def _render_success_criteria(state: GlobalState) -> List[str]:
    """报告展示本篇成功标准（架构 §5.7，`T-S8-3-5`）。

    数据源 ``reproduction_plan["success_criteria"]``，**空 / 缺失 / 非字符串**
    ⇒ 返回 ``[]``（整节不渲染，旧报告字节零扰动）。

    🔴 **原文照登**：不摘要、不截断、不改写、不加省略号。它是**用户批准过的原文**，
    任何二次加工都等于篡改判定依据。超长时逐行放进 Markdown 引用块。

    🔴 **本函数不解析达标线**：不做条件分支 / 不提取阈值 / 不判断"是否达标" ——
    `CP-3.5-5` 用 `ast` 静态断言这一点。它**也不进 `_assemble_conclusion`**：
    那是"报告侧不判定"的物理边界。
    """
    plan = state.get("reproduction_plan")
    criteria = plan.get("success_criteria") if isinstance(plan, dict) else None
    if not isinstance(criteria, str) or not criteria.strip():
        return []

    lines: List[str] = []
    lines.append(_SUCCESS_CRITERIA_HEADING)
    lines.append("")
    lines.append(_SUCCESS_CRITERIA_LEAD)
    lines.append("")
    for raw in criteria.splitlines():
        lines.append(f"> {raw}")
    lines.append("")
    return lines


def _evidence_cell(evidence_ids: Any, by_id: Dict[str, Dict[str, Any]]) -> str:
    """把 ``evidence_ids`` 渲染成物证单元格（`T-S8-3-6`，架构 §5.9 第 9 条）。

    - 逐 id 回查台账：`path`（产物文件位置）或 `metric`（论文指标名）+ 数值；
    - **台账记录 ``ok`` 为假** ⇒ 追加显著标注 `_EVIDENCE_NOT_VERIFIED_LABEL`，
      并**追加该条的 `reason`**（`T-S8-7-5`：理由首次对用户可见，PRD §4.15.5③）；
    - id 在台账里**查不到** ⇒ 如实写"台账里没有这条"（**不猜、不省略**）；
    - 没有物证 ⇒ "—"（诚实的空，而不是编一条）。
    """
    if not isinstance(evidence_ids, list) or not evidence_ids:
        return "—"
    cells: List[str] = []
    for eid in evidence_ids:
        key = str(eid)
        record = by_id.get(key)
        if record is None:
            cells.append(f"`{_md_escape_inline(key)}`（台账里没有这条）")
            continue
        source = record.get("path") or record.get("metric") or ""
        value = record.get("value")
        label = f"`{_md_escape_inline(key)}`"
        if "baseline_key" in record:
            text = f"{label} {_assessment_text(record['baseline_key'] or source)}"
            if value is not None:
                text += f" · {_assessment_text(baseline_display(value))}"
        else:
            text = f"{label} {_md_escape_inline(source)}"
            if value is not None and str(value) != "":
                text += f" = {_md_escape_inline(value)}"
        if record.get("ok") is not True:
            text += f" {_EVIDENCE_NOT_VERIFIED_LABEL}"
            # 🔴 理由首次对用户可见（`T-S8-7-5`）：`execution` 早已把 `reason` 定性为
            # "用户可见"，渲染侧原来只兑现了一半（存了、没印）⇒ 用户只看到"未通过核验"，
            # 看不到"为什么不成立"。这里把它补上，措辞中性、不指责（reason 文案本身
            # 说的是"无从核对"，不是"你在造假"）。
            # 🔴 旧台账（9 键齐全但 `reason` 缺失 / 空串）⇒ **不追加**，不得印出空括号；
            # 取用 `.get(...)` 而非下标：旧快照没有这个键也不能崩（沿 `R-6` 范式）。
            # 🔴 转义与脱敏照旧（`AC-S8-20⑦`）：`|` 破表由 `_md_escape_inline` 挡，
            # 已知敏感值由 `mask_value` 挡。`mask_value` 取**函数内局部导入**：
            # 本任务的文件边界只允许改 `_evidence_cell` 这一处（不动模块顶部 import）。
            from core.secrets_store import mask_value

            reason = record.get("reason")
            if isinstance(reason, str) and reason.strip():
                text += f"：{_md_escape_inline(mask_value(reason))}"
        cells.append(text)
    return "<br>".join(cells)


def _render_result_blocks(conclusion: Dict[str, Any]) -> List[str]:
    """按执行环节汇报的 ``result_blocks`` 渲染结果节（架构 §16.5①，`T-S8-3-6b`）。

    **只做三件事**：行内转义、拼装、印 caveats。**零判断、零裁剪、零排序、
    零默认值** —— 分几块、几列、列叫什么、行怎么排，**全部由 agent 决定**，
    代码只负责照着印（收编的六道处置已在 `_collect_result_blocks` 做完）。

    🔴 **四条渲染纪律**（可静态断言，AC-S8-19②）：
        1. **按数组顺序**渲染，**体内不调用任何排序函数**；
        2. 体内**没有任何写死的表头字符串 / 结果分节标题**（列名一律取自块数据，
           本节标题取自 `_RESULT_BLOCKS_HEADING` 常量）；
        3. **入参只有 `conclusion`** —— 不读全局状态、不读执行结果对象、不读论文
           分析里的基准值字典（一读，就会有人再拼一列"论文报告值"，预设表头当场
           复发）。⚠ 本节刻意**不把这些标识符写进注释/文档串**：`CP-3.6b-2` 的
           静态断言若按字符串 grep 写，会被自己文档里的名字打红（`P-S8-43` 族）；
        4. **空块早退返 `[]`**，不印空标题。

    caveats 三来源**都印在结果节之前**：块级 caveats（疑似截断 / 结构不合法 / 对齐
    修正，收编侧写入）、`budget_truncated`，以及导语里的**核验边界**（`AR-S8-09`）。
    """
    blocks = (conclusion or {}).get("result_blocks")
    if not isinstance(blocks, list) or not blocks:
        return []

    lines: List[str] = []
    lines.append(_RESULT_BLOCKS_HEADING)
    lines.append("")

    # ── caveats 先行（三来源：块级说明 / 预算截断 / 核验边界）──────────────
    block_caveats: List[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for caveat in block.get("caveats") or []:
            text = str(caveat).strip()
            if text and text not in block_caveats:
                block_caveats.append(text)
    if block_caveats:
        lines.append(_RESULT_BLOCKS_CAVEAT_LEAD)
        lines.append(">")
        for caveat in block_caveats:
            lines.append(f"> - {caveat}")
        lines.append("")
    if (conclusion or {}).get("budget_truncated") is True:
        lines.append(_RESULT_BLOCKS_BUDGET_CAVEAT)
        lines.append("")
    lines.append(_RESULT_BLOCKS_VERIFY_LEAD)
    lines.append("")

    ledger = (conclusion or {}).get("evidence_ledger")
    by_id: Dict[str, Dict[str, Any]] = {}
    if isinstance(ledger, list):
        for record in ledger:
            if isinstance(record, dict) and record.get("id"):
                by_id[str(record["id"])] = record

    # ── 逐块渲染（数组顺序，**不排序**）──────────────────────────────────
    for block in blocks:
        if not isinstance(block, dict):
            continue
        title = str(block.get("title") or "").strip()
        lines.append(f"#### {_md_escape_inline(title)}")
        lines.append("")

        note = block.get("note")
        if isinstance(note, str) and note.strip():
            for raw in note.splitlines():
                lines.append(f"> {raw}")
            lines.append("")

        columns = block.get("columns") or []
        rows = block.get("rows") or []
        if isinstance(columns, list) and columns:
            lines.append("| " + " | ".join(_md_escape_inline(c) for c in columns) + " |")
            lines.append("|" + "---|" * len(columns))
            for row in rows:
                cells = row if isinstance(row, list) else [row]
                lines.append(
                    "| " + " | ".join(_md_escape_inline(c) for c in cells) + " |"
                )
            lines.append("")
        else:
            # 结构不合法 / 纯文本块（收编侧已降级为单列文本）：按原文引用展示。
            for row in rows:
                cells = row if isinstance(row, list) else [row]
                for cell in cells:
                    lines.append(f"> {_md_escape_inline(cell)}")
                lines.append("")

        evidence_ids = block.get("evidence_ids")
        if isinstance(evidence_ids, list) and evidence_ids:
            lines.append(
                f"- {_RESULT_BLOCK_EVIDENCE_LABEL}：{_evidence_cell(evidence_ids, by_id)}"
            )
            lines.append("")

    return lines


_MISMATCH_NOTE = "实验完成，多数目标未达到获批方案的要求"
_MISSING_GOAL_NOTE = "缺少评测结果，本项目标按无法核实计入统计。"


def _assessment_text(value: Any) -> str:
    text = _md_escape_inline(mask_value(str(value or "")))
    return (text.replace("\r", " ").replace("<", "&lt;").replace(">", "&gt;")
            .replace("[", "&#91;").replace("]", "&#93;").replace("`", "&#96;"))


def _render_assessment(conclusion: Dict[str, Any]) -> List[str]:
    stats = conclusion["goal_checks_ceiling"]
    run = conclusion.get("run_ledger") or {}
    checks = {c["goal_id"]: c for c in conclusion["goal_checks"] if isinstance(c, dict) and c.get("goal_id")}
    ledger = {r["id"]: r for r in conclusion["evidence_ledger"] if isinstance(r, dict) and r.get("id")}
    fmt = _assessment_text
    lines = ["## 计划目标回验", "", "仅按获批方案评级。论文对照用于说明原结论在本次条件下能否得到印证。", ""]
    if stats.get("evaluated"):
        lines.extend([
            f"获批 **{stats['total']}** 项，达标 **{stats['confirmed']}** 项，"
            f"未达标 **{stats['not_confirmed']}** 项，无法核实 **{stats['unverifiable']}** 项。",
            f"按目标统计，最高可评为 **{fmt(stats['ceiling'])}**。未达标严格超过全部目标的一半时，"
            "最高为「仅代码跑通」。恰好一半时最高为「部分复现」。缺评计入无法核实。",
        ])
    else:
        lines.append("获批方案未列逐项目标，本轮不按目标数量限制评级。")
    lines.extend(["", "最终档位同时受执行状态、步骤完成情况、总体证据和执行评测建议限制。",
                  "总体证据 " + _evidence_cell(conclusion.get("level_evidence_ids"), ledger), ""])
    if run.get("assessment_summary"):
        lines.extend([fmt(run["assessment_summary"]), ""])
    for goal in conclusion.get("approved_goals") or []:
        gid = goal["goal_id"]
        item = checks.get(gid)
        criteria = goal["evaluation_criteria"]
        lines.extend([f"### {fmt(gid)} · {fmt(goal['description'])}", "",
                      f"- 论文预期　{fmt(goal['paper_expectation']['claim'])}（{fmt(goal.get('reference'))}）",
                      f"- 比较条件　{fmt(criteria['comparison'])}",
                      f"- 达标标准　{fmt(criteria['acceptance'])}"])
        if goal.get("deviation_note"):
            lines.append(f"- 方案调整　{fmt(goal['deviation_note'])}")
        if not item:
            lines.extend(["- " + _MISSING_GOAL_NOTE, ""])
            continue
        lines.extend(["", "| 对照 | 判断 | 理由 | 证据 |", "|---|---|---|---|"])
        for key, label in (("plan_check","获批方案"),("paper_check","原论文")):
            check = item[key]
            evidence = _evidence_cell(check["evidence_ids"], ledger)
            lines.append(f"| {label} | {fmt(check['verdict'])} | {fmt(check['reason'])} | {evidence} |")
        lines.extend(["", "实测差异　" + fmt(item.get("discrepancy")), ""])
    if run.get("assessment_issues"):
        lines.extend(["### 核验范围与缺项", ""])
        for issue in run["assessment_issues"]:
            lines.append("- " + " · ".join(fmt(issue[k]) for k in ("path", "key", "reason", "detail")
                                           if issue.get(k)))
        lines.append("")
    return lines


def _render_goal_checks(conclusion: Dict[str, Any]) -> List[str]:
    """"计划目标回验"节：goal_checks 三态表（AC-S5-08）。

    存在「没印证上 / 无法核实」→ 如实说明论文实验结论尚未得到完全验证；
    三态字面量复用模块常量（``_VERDICT_MATCH/_VERDICT_MISMATCH/_VERDICT_UNVERIFIED``），
    与执行环节 ``EXECUTION_OUTPUT_SCHEMA`` 的 ``verdict.enum`` 同源（CP-3.2-6）。
    """
    if "goal_checks_ceiling" in (conclusion or {}):
        return _render_assessment(conclusion)
    checks = (conclusion or {}).get("goal_checks") or []
    lines: List[str] = []
    lines.append("## 计划目标回验")
    lines.append("")
    if not checks:
        lines.append("（复现计划未提供可回验的预期结果，无回验条目。）")
        lines.append("")
        return lines

    lines.append(_GOAL_CHECKS_LEAD)
    lines.append("")
    lines.append(_GOAL_CHECKS_TABLE_HEAD)
    lines.append("|---|---|---|")
    ledger = (conclusion or {}).get("evidence_ledger")
    by_id: Dict[str, Dict[str, Any]] = {}
    if isinstance(ledger, list):
        for record in ledger:
            if isinstance(record, dict) and record.get("id"):
                by_id[str(record["id"])] = record
    icons = {
        _VERDICT_MATCH: "✅",
        _VERDICT_MISMATCH: "❌",
        _VERDICT_UNVERIFIED: "⚠️",
    }
    verdicts: List[str] = []
    for check in checks:
        if not isinstance(check, dict):
            continue
        desc = str(check.get("description") or "").strip() or "（未提供描述）"
        verdict = str(check.get("verdict") or _VERDICT_UNVERIFIED)
        verdicts.append(verdict)
        evidence_cell = _evidence_cell(check.get("evidence_ids"), by_id)
        lines.append(
            f"| {_md_escape_inline(desc)} | {icons.get(verdict, '⚠️')} {verdict} "
            f"| {evidence_cell} |"
        )
    lines.append("")
    if verdicts and all(v == _VERDICT_MATCH for v in verdicts):
        lines.append("回验小结：全部条目都已印证上计划预期。")
    else:
        lines.append(_GOAL_CHECKS_SUMMARY_NOTE)
    lines.append("")
    return lines


#: 台账二值归属里「沿用上轮」的字面量（`AC-S8-30①`）。**权威定义在
#: `core/nodes/execution._STEP_ORIGIN_CARRY`**；⚠ 本模块**不 import execution**（带 LLM 的
#: 重模块，会破"reporting 纯读、零 LLM"红线，同上方四档字面量的处置）⇒ 这里保留同值副本；
#: 两处走散的防线是 `T-S8-6-7` 自测里的**跨模块等值断言**（不一致 ⇒ 报告把沿用步全看成
#: "本轮执行"、沿用清单恒"无"）。本常量是**数据字面量**、不直接印给用户 ⇒ 不进术语守门。
_STEP_ORIGIN_CARRY: str = "沿用上轮"


def _render_step_reconciliation(exec_result: Any) -> List[str]:
    """"步骤对账"节（AC-S5-10 渲染部分 + AC-S5-12 截断声明）。

    - 正常归属："已完成 N/M 步" + 未执行步骤清单 + 计划外命令清单；
    - ``attribution_unavailable=True``（R-2 保守语义，unexecuted_steps 恒空）：
      **不做**"已完成 N/M / 未执行步骤"统计（无法归属 ≠ 未执行，也 ≠ 已执行），
      如实展示 ``extra_commands`` 原始命令清单——红线：禁"0 步未执行"式误导；
    - ``budget_truncated=True`` → 截断显式声明；
    - 旧 checkpoint 快照（无对账数据且未截断，R-6）→ 整节省略，不崩。

    `T-S8-6-7`（`M-4`）：在同一节里补两块**只读**披露，不新增渲染原语、不新增交互：
      1. 「已完成 N/M 步，**其中沿用 K 步**」——`K` 与台账里「沿用上轮」的条数**同源**，
         **不**从 `result_blocks` / `goal_checks` 另算（同一事实只从一个地方读）；
      2. **一行代码指纹说明** + 沿用清单（步骤名 + 该步完成时点；无沿用 ⇒ 显式"无"）。
    🔴 **不按"上轮 / 本轮"叙述**（M-4）：报告不摊内部轮次账，只说"结论基于哪份代码的产物，
    本轮代码指纹是什么，其中几步未重跑"。⇒ 本段里**不得**出现"上轮"（台账归属字面量
    "沿用上轮"是内部数据值，不进报告正文）、也不得出现"上轮跑的 / 本轮跑的"这类对比叙述。
    🔴 **旧快照兼容**（`CP-6.7-5`）：`run_ledger` 缺失 ⇒ 第 2 块**整段跳过**（不补"无"——
    "无沿用"是一个需要证据的事实，没有台账就没有这个证据），不崩；台账在但缺
    `code_fingerprint` ⇒ 按"未知"渲染并如实写"该轮未记录代码指纹"，**不伪造值**。
    """
    result = exec_result if isinstance(exec_result, dict) else {}
    recon = result.get("step_reconciliation")
    recon = recon if isinstance(recon, dict) and recon else None
    budget_truncated = result.get("budget_truncated") is True
    if recon is None and not budget_truncated:
        return []

    # 台账是**唯一**数据源（`AC-S8-30` / 架构 §19.1 报告披露落点）：沿用条数与清单、
    # 两个代码指纹全部从 `conclusion.run_ledger` 读，不从结果块或回验节另取。
    conclusion = result.get("conclusion")
    conclusion = conclusion if isinstance(conclusion, dict) else {}
    ledger = conclusion.get("run_ledger")
    ledger = ledger if isinstance(ledger, dict) else None
    raw_steps = ledger.get("steps") if ledger is not None else None
    raw_steps = raw_steps if isinstance(raw_steps, list) else []
    carried = [
        rec for rec in raw_steps
        if isinstance(rec, dict) and rec.get("origin") == _STEP_ORIGIN_CARRY
    ]

    lines: List[str] = []
    lines.append("## 步骤对账")
    lines.append("")
    if recon is not None:
        planned = recon.get("planned")
        # 分母与判定层同口径（BUG-S7-11-01）：planned 只用于"计划共 N 步"的陈述，
        # "已完成 N/M" 的 M 一律取可执行步数，否则会出现"判定成功却显示 1/2 步"。
        denominator = completion_denominator(recon)
        executed = recon.get("executed")
        completed = recon.get("completed")
        if recon.get("attribution_unavailable") is True:
            if isinstance(planned, int):
                lines.append(f"- 计划步骤数：{planned}")
                lines.append("")
            lines.append("> ⚠️ **命令归属不可用**：本次实际执行的命令无法与计划步骤"
                         "一一对应，因此不做\"已完成步数\"与\"未执行步骤\"统计"
                         "（无法归属不等于未执行，也不等于已执行）。"
                         "以下如实列出本次真实执行的原始命令清单：")
            lines.append("")
            extra = recon.get("extra_commands") or []
            if extra:
                for cmd in extra:
                    lines.append(f"- `{_md_escape_inline(cmd)}`")
            else:
                lines.append("- （无命令记录）")
            lines.append("")
        else:
            if isinstance(planned, int) and isinstance(completed, int) \
                    and denominator is not None:
                executed_note = (
                    f"，可归属执行 {executed} 步" if isinstance(executed, int) else ""
                )
                # 计划里含"没有可执行命令"的步骤（如"人工查看图表"）时显式说明它们
                # 为什么不在分母里，避免用户看到 M 与"计划 N 步"对不上而生疑。
                skipped_note = (
                    f"，其中 {planned - denominator} 步没有可执行的命令、不计入完成度"
                    if planned > denominator else ""
                )
                # `AC-S8-30②` / `CP-6.7-3`：K 与台账「沿用上轮」的条数**同源**（同一次读），
                # 且必须与"已完成 N/M"**同处**印出。上轮台账缺失时不印这个数（无从得知，
                # 印 0 就是把"不知道"伪装成"没有"）。
                carried_note = (
                    f"，其中沿用 {len(carried)} 步" if ledger is not None else ""
                )
                lines.append(
                    f"- 已完成 {completed}/{denominator} 步{carried_note}"
                    f"（计划 {planned} 步{skipped_note}{executed_note}；"
                    "\"已完成\"= 该步归属的全部命令均成功退出）。"
                )
            unexecuted = recon.get("unexecuted_steps") or []
            if unexecuted:
                lines.append("- 未执行的计划步骤：")
                for step in unexecuted:
                    if isinstance(step, dict):
                        idx = step.get("index")
                        name = str(step.get("step_name") or "").strip() or "（未命名步骤）"
                        no = idx + 1 if isinstance(idx, int) else "?"
                        lines.append(f"    - 第 {no} 步：{_md_escape_inline(name)}")
                    else:
                        lines.append(f"    - {_md_escape_inline(step)}")
            else:
                lines.append("- 未执行的计划步骤：无。")
            extra = recon.get("extra_commands") or []
            if extra:
                lines.append("- 计划外命令（真实执行过、但未归属到任何计划步骤）：")
                for cmd in extra:
                    lines.append(f"    - `{_md_escape_inline(cmd)}`")
            lines.append("")
    # ── 沿用披露 + 代码指纹（`T-S8-6-7` / M-4）──────────────────────────────────
    # 只在**台账存在**时渲染：旧 checkpoint 没有 `run_ledger` ⇒ 整段跳过（`CP-6.7-5`），
    # 不补"无"、不补空话。台账在但缺 `code_fingerprint` ⇒ 按"未知"渲染，不伪造（`CP-6.7-3`）。
    if ledger is not None:
        now_fp = ledger.get("code_fingerprint")
        now_fp = now_fp.strip() if isinstance(now_fp, str) and now_fp.strip() else None
        artifacts_fp = ledger.get("artifacts_code_fingerprint")
        artifacts_fp = (
            artifacts_fp.strip()
            if isinstance(artifacts_fp, str) and artifacts_fp.strip() else None
        )
        # 没有沿用步 ⇒ 全部产物都是本轮跑出来的 ⇒ 产物对应的代码版本就是本轮这版。
        # （这一条推导只在"没有沿用步"时成立；有沿用步而台账没记 ⇒ 未知，绝不顶替。）
        if not carried and artifacts_fp is None:
            artifacts_fp = now_fp
        if now_fp is None:
            lines.append(
                "> 📌 代码指纹：未知（该轮未记录代码指纹）——"
                "本次报告无法说明这些产物对应哪一版代码。"
            )
        elif artifacts_fp is None:
            lines.append(
                f"> 📌 沿用的产物出自未记录代码指纹的版本；本轮代码指纹 `{now_fp}`，"
                f"其中 **{len(carried)} 步未重跑**。"
            )
        elif artifacts_fp != now_fp:
            lines.append(
                f"> 📌 结论基于代码指纹 `{artifacts_fp}` 的产物；本轮代码指纹 `{now_fp}`，"
                f"其中 **{len(carried)} 步未重跑**。"
            )
        else:
            lines.append(
                f"> 📌 结论基于代码指纹 `{artifacts_fp}` 的产物；本轮代码指纹 `{now_fp}`。"
            )
        if carried:
            lines.append("- 沿用的步骤（这些步骤没有重跑，产物沿用）：")
            for rec in carried:
                idx = rec.get("index")
                no = idx + 1 if isinstance(idx, int) and not isinstance(idx, bool) else "?"
                name = str(rec.get("step_name") or "").strip() or "（未命名步骤）"
                ended_at = rec.get("ended_at")
                when = "未记录"
                if isinstance(ended_at, (int, float)) and not isinstance(ended_at, bool) \
                        and ended_at > 0:
                    try:
                        when = datetime.fromtimestamp(float(ended_at)).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        )
                    except (OverflowError, OSError, ValueError):
                        when = "未记录"
                lines.append(
                    f"    - 第 {no} 步：{_md_escape_inline(name)}（完成时点 {when}）"
                )
        else:
            # `AC-S8-30②` 硬要求：没有沿用时必须**显式写"无"**，不得静默省略。
            lines.append("- 沿用的步骤：无。")
        lines.append("")
    if budget_truncated:
        # 🔴 D-S8-07：只有**确实有未执行的计划步骤**时才说"其后的计划步骤未执行"。
        # 预算在计划步骤全部跑完之后才耗尽时，上面刚印过"已完成 6/6 步 / 未执行：无"，
        # 再说"其后步骤未执行"就是同一份报告里两个相反结论。
        if _unexecuted_steps_of(result):
            lines.append("> ⚠️ **执行被截断**：本次执行因轮次预算耗尽被提前结束，"
                         "其后的计划步骤未执行。")
        else:
            lines.append(f"> ⚠️ {_budget_truncation_neutral_note(result)}")
        lines.append("")
    return lines


# ---------------------------------------------------------------------------
# 三形态渲染
# ---------------------------------------------------------------------------


def _render_full_success(state: GlobalState, conclusion: Dict[str, Any]) -> List[str]:
    """full_success：两级结论卡片 + 回验节 + 对账节 + 指标对比 + artifact + 执行概况。

    `T-S8-3-8`（四档换发）：结论卡片按 conclusion.level 四档之一输出，
    **判了哪一档只由档名说**（复现成功 / 部分复现 / 仅代码跑通 / 失败），
    engineering 报告全文不得出现"复现成功"字样。
    """
    lines: List[str] = []
    exec_result = state.get("execution_result") or {}
    level = (conclusion or {}).get("level")

    # 结论卡片（`T-S8-3-8`：四档换发，档位一律由四档文案说）
    lines.append("## 复现结论")
    lines.append("")
    if "goal_checks_ceiling" in conclusion:
        lines.append(f"> **{_assessment_text(level)}**（按获批方案判定）")
        if conclusion.get("completed_with_mismatch"):
            lines.append("> " + _MISMATCH_NOTE)
    elif level == _LEVEL_SUCCESS:
        lines.append(_LEVEL_BANNER_SUCCESS)
    elif level == _LEVEL_PARTIAL:
        lines.append(_LEVEL_BANNER_PARTIAL)
    elif level == _LEVEL_CODE_ONLY:
        lines.append(_LEVEL_BANNER_CODE_ONLY)
    elif level == _LEVEL_FAILED:
        lines.append(_LEVEL_BANNER_FAILED)
    else:
        lines.append(_LEVEL_BANNER_LEGACY)
    if "goal_checks_ceiling" not in conclusion:
        lines.append(">")
        lines.append(f"> {_SUCCESS_CRITERIA_NOTE}")
    lines.append("")

    # 本篇成功标准（T-S8-3-5，架构 §5.7）：**紧接档位之后、回验之前** ——
    # 阅读顺序必须是"判了哪一档 → 按什么标准判的 → 逐条对照"；放到回验之后
    # 就成了事后解释。
    lines.extend(_render_success_criteria(state))

    # 计划目标回验（AC-S5-08）+ 步骤对账（AC-S5-10）
    lines.extend(_render_goal_checks(conclusion))
    lines.extend(_render_step_reconciliation(exec_result))

    # 结果块（T-S8-3-6b，原位替换已删除的「指标对比表」）：块是结果的唯一载体，
    # 分块/分列/列名全部由执行环节决定，报告侧照着印。
    lines.extend(_render_result_blocks(conclusion))

    # artifact 清单
    artifacts = exec_result.get("artifacts") or []
    lines.append("## 产物清单（Artifacts）")
    lines.append("")
    if artifacts:
        for art in artifacts:
            lines.append(f"- `{_md_escape_inline(art)}`")
    else:
        lines.append("- （本次执行未收集到产物文件）")
    lines.append("")

    # 执行概况（runtime / env）
    lines.append("## 执行概况")
    lines.append("")
    runtime = exec_result.get("runtime_seconds")
    if runtime is not None:
        lines.append(f"- 执行总耗时（runtime）: {_fmt_metric_value(runtime)} 秒")
    lines.extend(_render_environment_lines(exec_result.get("environment_info")))
    code_dir = state.get("code_output_dir")
    if code_dir:
        lines.append(f"- 代码位置（code_output_dir）: `{_md_escape_inline(code_dir)}`")
    lines.append("")
    return lines


def _render_environment_lines(env_info: Any) -> List[str]:
    """执行概况的环境信息行（S5-10：key_packages 逐包渲染 + 嵌套值降维）。"""
    lines: List[str] = []
    if not isinstance(env_info, dict) or not env_info:
        return lines
    lines.append("- 环境信息（environment）:")
    for key, value in sorted(env_info.items(), key=lambda kv: str(kv[0])):
        k = str(key)
        if k == "key_packages":
            pkgs = [p.strip() for p in str(value or "").split(",") if p.strip()]
            if pkgs:
                lines.append("    - 关键依赖包（key_packages）:")
                for pkg in pkgs:
                    lines.append(f"        - `{_md_escape_inline(pkg)}`")
            else:
                lines.append("    - 关键依赖包（key_packages）: —")
        elif isinstance(value, (dict, list)):
            for label, leaf in _flatten_entries(k, value):
                lines.append(f"    - `{_md_escape_inline(label)}`: {_fmt_metric_value(leaf)}")
        else:
            lines.append(f"    - `{_md_escape_inline(k)}`: {_md_escape_inline(value)}")
    return lines


def _render_code_only(state: GlobalState) -> List[str]:
    """code_only：仅生成代码结论卡片 + 代码位置 + deliverables，无指标章节。"""
    lines: List[str] = []
    lines.append("## 复现结论")
    lines.append("")
    lines.append("> 📦 **仅生成代码、未执行**：本次运行处于 code_only 模式，"
                 "系统仅生成复现代码，未在沙箱中实际执行，因此无执行指标。")
    lines.append("")

    # 代码位置
    lines.append("## 代码位置")
    lines.append("")
    code_dir = state.get("code_output_dir")
    if code_dir:
        lines.append(f"- 代码目录（code_output_dir）: `{_md_escape_inline(code_dir)}`")
    else:
        lines.append("- （未记录代码目录 code_output_dir）")
    lines.append("")

    # deliverables 清单
    plan = state.get("reproduction_plan") or {}
    deliverables = plan.get("deliverables") if isinstance(plan, dict) else []
    deliverables = deliverables or []
    lines.append("## 交付物清单（Deliverables）")
    lines.append("")
    if deliverables:
        for d in deliverables:
            lines.append(f"- {_md_escape_inline(d)}")
    else:
        lines.append("- （复现计划未列出 deliverables）")
    lines.append("")
    return lines


def _render_degraded(state: GlobalState, conclusion: Dict[str, Any]) -> List[str]:
    """degraded：未成功结论 + 回验/对账节 + 降级原因 + node_errors + 修复历程 + 保留代码。

    sp5 T-S5-3-4：回验节与对账节插在结论卡片之后、"降级原因"之前（降级路径同样
    需要"计划走到哪一步/预期是否验证"的诚实呈现；置于"修复历程"之前也避免扰动
    既有表格行数断言）。
    """
    lines: List[str] = []
    level = (conclusion or {}).get("level")
    lines.append("## 复现结论")
    lines.append("")
    if level == _LEVEL_CODE_ONLY:
        lines.append(_LEVEL_BANNER_CODE_ONLY)
    elif level == _LEVEL_FAILED:
        lines.append(_LEVEL_BANNER_FAILED)
    else:
        lines.append(_LEVEL_BANNER_LEGACY)
    lines.append("")

    # 本篇成功标准（T-S8-3-5）：降级路径同样要印 —— "按什么标准判的"在最需要
    # 对照的那一档尤其重要。
    lines.extend(_render_success_criteria(state))

    # 计划目标回验 + 步骤对账（S5-04/06，降级路径同样渲染）
    lines.extend(_render_goal_checks(conclusion))
    lines.extend(_render_step_reconciliation(state.get("execution_result")))

    # 结果块（T-S8-3-6b，**degraded 必补的一处**）：四档派生的成功布尔里
    # 「仅代码跑通」→ success=False → degraded，而那一档恰恰是"命令跑通了、
    # 产物可能真写出来了、只是没达标"⇒ 块是用户看到结果的唯一通道，缺本节
    # 等于在最需要它的形态里整节消失（架构 §5.8）。
    lines.extend(_render_result_blocks(conclusion))

    # 降级原因 + 降级节点
    degraded_nodes = state.get("degraded_nodes") or []
    lines.append("## 降级原因")
    lines.append("")
    if degraded_nodes:
        lines.append("- 降级节点（degraded_nodes）: "
                     + ", ".join(f"`{_md_escape_inline(n)}`" for n in degraded_nodes))
    else:
        lines.append("- 降级节点（degraded_nodes）: （无显式降级节点记录）")
    exec_result = state.get("execution_result")
    if isinstance(exec_result, dict):
        errs = exec_result.get("errors") or []
        if errs:
            lines.append("- 执行错误摘要（execution_result.errors）:")
            for e in errs:
                lines.append(f"    - {_md_escape_inline(e)}")
    user_decision = state.get("user_fix_decision")
    if user_decision:
        lines.append(f"- 用户处置决策（user_fix_decision）: `{_md_escape_inline(user_decision)}`")
    lines.append("")

    # node_errors 摘要（解析 [error_category=...] 前缀）
    lines.extend(_render_node_errors(state))

    # fix_loop_history 修复历程
    lines.extend(_render_fix_loop_history(state))

    # 保留的代码与产物
    lines.append("## 保留的代码与产物")
    lines.append("")
    code_dir = state.get("code_output_dir")
    if code_dir:
        lines.append(f"- 代码目录（code_output_dir）: `{_md_escape_inline(code_dir)}`")
    else:
        lines.append("- （未记录代码目录 code_output_dir）")
    if isinstance(exec_result, dict):
        artifacts = exec_result.get("artifacts") or []
        if artifacts:
            lines.append("- 已保留产物（artifacts）:")
            for art in artifacts:
                lines.append(f"    - `{_md_escape_inline(art)}`")
    lines.append("")
    return lines


def _render_node_errors(state: GlobalState) -> List[str]:
    """node_errors 摘要表（解析 error_category 细分类前缀）。"""
    lines: List[str] = []
    node_errors = state.get("node_errors") or []
    lines.append("## 节点错误摘要（Node Errors）")
    lines.append("")
    if not node_errors:
        lines.append("（无 node_errors 记录。）")
        lines.append("")
        return lines

    lines.append("| 节点 | 错误类型 | 错误分类 (error_category) | 摘要 |")
    lines.append("|---|---|---|---|")
    for err in node_errors:
        if not isinstance(err, dict):
            continue
        node_name = err.get("node_name", "")
        error_type = err.get("error_type", "")
        message = err.get("error_message", "")
        category = _parse_error_category(message) or "—"
        lines.append(
            f"| `{_md_escape_inline(node_name)}` "
            f"| `{_md_escape_inline(error_type)}` "
            f"| `{_md_escape_inline(category)}` "
            f"| {_md_escape_inline(message)} |"
        )
    lines.append("")
    return lines


def _render_fix_loop_history(state: GlobalState) -> List[str]:
    """fix_loop_history 修复历程（修复几轮、每轮什么错、什么策略）。"""
    lines: List[str] = []
    history = state.get("fix_loop_history") or []
    fix_count = state.get("fix_loop_count", 0) or 0
    lines.append("## 修复历程（Fix Loop History）")
    lines.append("")
    if not history:
        lines.append(f"- 累计修复回合数（fix_loop_count）: {fix_count}")
        lines.append("- （无逐轮修复记录 fix_loop_history。）")
        lines.append("")
        return lines

    lines.append(f"共经历 {len(history)} 轮自动修复（fix_loop_count = {fix_count}）：")
    lines.append("")
    lines.append("| 轮次 | 错误分类 (error_category) | 错误摘要 | 修复策略 |")
    lines.append("|---|---|---|---|")
    for rec in history:
        if not isinstance(rec, dict):
            continue
        round_no = rec.get("round_number", "")
        category = rec.get("error_category", "")
        summary = rec.get("error_summary", "")
        strategy = rec.get("fix_strategy", "")
        lines.append(
            f"| {_md_escape_inline(round_no)} "
            f"| `{_md_escape_inline(category)}` "
            f"| {_md_escape_inline(summary)} "
            f"| {_md_escape_inline(strategy)} |"
        )
    lines.append("")
    return lines


def _render_report(
    state: GlobalState,
    form: str,
    conclusion: Optional[Dict[str, Any]] = None,
    audit: Optional[Dict[str, Any]] = None,
) -> str:
    """按形态拼装完整 Markdown（sp5 T-S5-3-4：显式消费 conclusion + audit）。

    ``conclusion`` / ``audit`` 由 ``reporting()`` 入口显式传入（不塞 state）；
    两参带默认值以兼容既有 2 参调用（sp3 e3_reinforce 交叉验证用例）——判定为
    纯确定性函数，缺省时安全重算（audit 缺省 None = 未审计，不触发 simulation）。
    """
    if conclusion is None:
        conclusion = _assemble_conclusion(state, state.get("execution_result"), audit)
    lines: List[str] = []
    mismatch = form == "degraded" and conclusion.get("completed_with_mismatch") is True
    lines.extend(_header(state, "full_success" if mismatch else form))
    # 正交标注声明块：任一标注 → 报告顶部显著声明（AC-S5-11，三形态一致）。
    lines.extend(_render_annotation_notices(state, conclusion, audit))
    # 审计发现独立成节（裁定 2：证据输入，不影响档位）。无命中 ⇒ 零扰动早退。
    lines.extend(_render_audit_findings(audit))
    if form == "full_success" or mismatch:
        lines.extend(_render_full_success(state, conclusion))
    elif form == "code_only":
        lines.extend(_render_code_only(state))
    else:  # degraded
        lines.extend(_render_degraded(state, conclusion))
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# 节点入口（纯读，仅返回 report_path + current_step + honesty_audit；CP-C2-5 红线）
# ---------------------------------------------------------------------------


def reporting(state: GlobalState) -> dict:
    """步骤 7：生成三形态 Markdown 复现报告（纯函数式，无 LLM、无 interrupt）。

    **CP-C2-5 红线（sp5 T-S5-3-2 显式扩展）**：reporting 是终点消费者，只读不改
    ——返回 dict **仅含** ``report_path``、``current_step`` 和 ``honesty_audit``
    （单值 last-write-wins），绝不返回 / 覆盖 ``node_errors`` /
    ``degraded_nodes`` / ``fix_loop_history`` 等任何 list 字段。

    **诚实性审计（S5-03，架构 §1）**：入口处、``_determine_report_form`` 之前对
    最终 ``code_output_dir`` 调用 ``audit_code_dir`` **恰好一次**（修复循环收敛后
    审计最终代码）。判空契约在 reporting 侧：``code_output_dir`` 缺失 / None /
    空串 → ``honesty_audit=None``（未审计语义），不调用；目录不存在等异常路径由
    ``audit_code_dir`` 自身容忍（WARNING + 空结果），命中绝不阻断报告生成。

    **结论组装（S5-04 → S8 批次 3 换发）**：审计之后、三形态判定之前调用
    ``_assemble_conclusion``（纯确定性，零 LLM）**只取不判** —— 档位与逐条结论
    来自执行环节落盘的 ``execution_result.conclusion``，本节点另加四条正交标注；
    conclusion 经 ``_render_report`` 显式参数消费，**不进返回契约**。
    """
    code_output_dir = state.get("code_output_dir")
    honesty_audit: Optional[Dict[str, Any]] = (
        audit_code_dir(code_output_dir) if code_output_dir else None
    )

    # 批次 3（T-S8-3-3）：结论**只组装不判定** —— 档位/逐条结论取自执行环节落盘的
    # `conclusion`，本节点只补四条正交标注。紧随审计之后、三形态判定之前算好
    # （纯确定性；conclusion 为报告内消费，经 _render_report 显式参数传递，不进返回契约）。
    exec_result = state.get("execution_result")
    conclusion = _assemble_conclusion(state, exec_result, honesty_audit)

    form = _determine_report_form(state)
    markdown = _render_report(state, form, conclusion, honesty_audit)
    report_path = _write_report(state, markdown)
    audit_summary = "skipped" if honesty_audit is None else (
        "clean" if honesty_audit.get("clean")
        else f"{len(honesty_audit.get('hits') or [])} hits"
    )
    logger.info(
        "[%s] 报告生成: form=%s audit=%s conclusion=%s annotations=[%s] -> %s",
        NODE_NAME, form, audit_summary, conclusion["level"],
        ",".join(conclusion["annotations"]), report_path,
    )
    return {
        "report_path": report_path,
        "current_step": NODE_NAME,
        "honesty_audit": honesty_audit,
    }
