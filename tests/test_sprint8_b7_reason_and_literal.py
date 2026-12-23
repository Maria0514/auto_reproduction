"""批次 7 收尾两笔的验收用例：**报告侧 reason 可见**（`T-S8-7-5`）+ **取值器整串字面量优先**。

覆盖 `CP-7.5-1 ~ 3` 与 2026-12-06 主控裁定的补丁用例（`_locate_field_value` 的
"整串字面量优先"规则）。

背景（一）：真产物里**字段名自带点**是最常见的形状（`theta0.5_quality_matches_exact` /
`one_nn_error_bh_theta0.5`）。三原子语法里 `.` 是路径分隔符 ⇒ 键名含点时"扁平名"会被
切成两段、"点分路径"又对不上 ⇒ 一件真实存在的物证被判成"这个文件里没有这个字段"。
裁定：先拿**整个 key 当单个字面量字段名**取一次；取到就用（**字面量优先**）；取不到再按
三原子解析；两条都取不到 ⇒ `KEY_NOT_FOUND`。**只这两个候选**，不猜别的形状。

背景（二）：`execution` 早已把 `reason` 定性为"用户可见"，但渲染侧只兑现了一半
（存了、没印）⇒ 用户只看到"未通过核验"，看不到"为什么不成立"。

批次 7 收口（`T-S8-7-7`）：本文件另收**旧形态的两层**用例（`CP-7.7-1` / `CP-7.7-2`，
🔴 **刻意分成两条、互不共用断言**，`R-S8-43`）与**静态审查射程**（`CP-7.7-3`）。

零 LLM、零网络、零配额：只碰两个纯函数与临时目录。
"""

from __future__ import annotations

import ast
import copy
import importlib
import json
import inspect
import shutil
import textwrap
from pathlib import Path
from typing import Any, Dict, List

import pytest

execution_module = importlib.import_module("core.nodes.execution")
reporting_module = importlib.import_module("core.nodes.reporting")
secrets_store = importlib.import_module("core.secrets_store")

_locate_field_value = execution_module._locate_field_value
_verify_evidence = execution_module._verify_evidence
_build_evidence_ledger = execution_module._build_evidence_ledger
_decide_conclusion = execution_module._decide_conclusion

_EV_REASON_KEY_NOT_FOUND = execution_module._EV_REASON_KEY_NOT_FOUND
_EV_REASON_VALUE_NOT_A_NUMBER = execution_module._EV_REASON_VALUE_NOT_A_NUMBER
_EV_REASON_VALUE_NOT_IN_FILE = execution_module._EV_REASON_VALUE_NOT_IN_FILE
_EVIDENCE_NOT_VERIFIED_LABEL = reporting_module._EVIDENCE_NOT_VERIFIED_LABEL
_evidence_cell = reporting_module._evidence_cell
_assemble_conclusion = reporting_module._assemble_conclusion
_render_goal_checks = reporting_module._render_goal_checks
_render_result_blocks = reporting_module._render_result_blocks

#: 11-28 现场的形状：**扁平字段名自带点**（三原子解析会把它切成两段）+ 同名嵌套路径 +
#: 一个"整串字面量"与嵌套路径**同时存在**的键（`a.b`），用来钉"字面量优先"。
_SUMMARY: Dict[str, Any] = {
    "theta0.5_quality_matches_exact": 0.945,
    "one_nn_error_bh_theta0.5": 0.016,
    "a.b": 0.777,                                  # 字面量
    "a": {"b": 0.111},                             # 同名嵌套路径
    "checks": {"theta0.5_quality_matches_exact": {"absolute_gap": -0.001}},
    "plain": 0.5,
    "a..b": 0.888,                                 # 三原子语法不成立的字段名（字面量仍应命中）
    "obj": {"x": 1},                               # 字面量是容器 ⇒ 没有"字段值"
}


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("b7_reason_literal")
    (root / "summary.json").write_text(
        json.dumps(_SUMMARY), encoding="utf-8"
    )
    (root / "metrics.csv").write_text("bh_theta0.5,other\n0.31,1\n", encoding="utf-8")
    return root


# ===========================================================================
# 补丁：`_locate_field_value` 的「整串字面量优先」
# ===========================================================================
def test_literal_key_with_dots_is_found_in_json(work: Path) -> None:
    """点字段名必须能被**整串**命中（改前：扁平名与点分路径都取不到）。"""
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "theta0.5_quality_matches_exact") == (
        "ok", "0.945",
    )
    assert _locate_field_value(raw, ".json", "one_nn_error_bh_theta0.5") == ("ok", "0.016")


def test_literal_key_beats_nested_path(work: Path) -> None:
    """字面量 `"a.b"` 与嵌套 `{a: {b: …}}` 并存 ⇒ **字面量赢**（规则写死、不猜意图）。

    这一条是主控裁定的第二句：**字面量优先**，不是"先试点分、失败再试字面量"。
    """
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "a.b") == ("ok", "0.777")
    # 没有同名字面量、只有嵌套的路径照旧走得通（字面量这一支未命中 ⇒ 落到三原子）。
    assert _locate_field_value(raw, ".json", "obj.x") == ("ok", "1")
    # ⚠ **仍在的边界**（主控补丁不扩这条，`AR-S8-25` 已登记）：三原子的**中间段**仍不支持
    #   带点的字段名 ⇒ `checks.theta0.5_…absolute_gap` 这种路径仍取不到。补丁解决的是
    #   最常见的"整串就是一个带点字段名"，不是给点分路径加转义语法。
    assert _locate_field_value(
        raw, ".json", "checks.theta0.5_quality_matches_exact.absolute_gap"
    ) == ("missing", "")


def test_literal_miss_falls_back_to_three_atom_syntax(work: Path) -> None:
    """字面量取不到 ⇒ 再按三原子解析（`plain` 这种单段字段名两条候选同解）。"""
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "plain") == ("ok", "0.5")


def test_both_candidates_miss_means_key_not_found(work: Path) -> None:
    """两条候选都取不到 ⇒ 仍返回"没这个字段"（`KEY_NOT_FOUND`，**不是**别的理由）。"""
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "no_such_field") == ("missing", "")
    assert _verify_evidence(
        {"path": "summary.json", "key": "no_such_field", "value": "0.945"},
        str(work), [], None,
    ) == (False, _EV_REASON_KEY_NOT_FOUND)


def test_literal_is_tried_before_three_atom_syntax_validation(work: Path) -> None:
    """字面量是**第一个候选**：三原子语法不成立（如 `a..b`）也不影响整串命中。"""
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "a..b") == ("ok", "0.888")


def test_literal_container_is_not_serialized(work: Path) -> None:
    """字面量命中但那一处是对象 ⇒ 没有"字段值"可取（不序列化容器、也不回退瞎猜）。"""
    raw = (work / "summary.json").read_bytes()
    assert _locate_field_value(raw, ".json", "obj") == ("missing", "")
    # 同名字面量不存在时，点分路径仍按三原子走（`obj.x` 没有字面量可命中）。
    assert _locate_field_value(raw, ".json", "obj.x") == ("ok", "1")


def test_csv_column_with_dots_is_found_by_literal(work: Path) -> None:
    """CSV 列名自带点 ⇒ 整串命中（三原子会把它切成两段）。"""
    raw = (work / "metrics.csv").read_bytes()
    assert _locate_field_value(raw, ".csv", "bh_theta0.5") == ("ok", "0.31")


def test_dot_field_name_survives_end_to_end_verification(work: Path) -> None:
    """真链路：11-28 形状的物证（扁平点字段名 + 该字段的值）必须**过验**。"""
    assert _verify_evidence(
        {"path": "summary.json", "key": "theta0.5_quality_matches_exact", "value": "0.945"},
        str(work), [], None,
    ) == (True, "")


# ===========================================================================
# `T-S8-7-5` / CP-7.5-1：`ok` 非真 ⇒ 理由可见；`ok` 为真 ⇒ 不印
# ===========================================================================
def test_cp_7_5_1_reason_is_visible_only_when_not_ok(work: Path) -> None:
    reason = _EV_REASON_KEY_NOT_FOUND
    cell = _evidence_cell(
        ["E1"],
        {"E1": {"path": "summary.json", "value": "0.945", "ok": False, "reason": reason}},
    )
    assert _EVIDENCE_NOT_VERIFIED_LABEL in cell
    assert reason in cell, "`ok` 为假时理由必须印出来（用户第一次能看到为什么不成立）"
    assert cell == "`E1` summary.json = 0.945 ⚠️ 未通过核验：这个文件里没有这个字段"

    # `ok` 为真 ⇒ 既没标注、也没理由（哪怕记录里带着一个非空 reason）。
    ok_cell = _evidence_cell(
        ["E1"],
        {"E1": {"path": "summary.json", "value": "0.945", "ok": True, "reason": "不该出现"}},
    )
    assert _EVIDENCE_NOT_VERIFIED_LABEL not in ok_cell
    assert "不该出现" not in ok_cell


# ===========================================================================
# `T-S8-7-5` / CP-7.5-2：旧台账（reason 缺失 / 空串）不崩、不补空话
# ===========================================================================
def test_cp_7_5_2_old_ledger_without_reason_is_unchanged() -> None:
    # ① 连 `reason` 键都没有（旧快照的形状）。
    no_key = _evidence_cell(
        ["E1"], {"E1": {"path": "summary.json", "value": "0.945", "ok": False}},
    )
    # ② 有键但空串 / 纯空白。
    empty = _evidence_cell(
        ["E1"], {"E1": {"path": "summary.json", "value": "0.945", "ok": False, "reason": ""}},
    )
    blank = _evidence_cell(
        ["E1"], {"E1": {"path": "summary.json", "value": "0.945", "ok": False, "reason": "   "}},
    )
    legacy = "`E1` summary.json = 0.945 ⚠️ 未通过核验"
    assert no_key == legacy and empty == legacy and blank == legacy
    # 不得出现空括号 / 悬空分隔符。
    for cell in (no_key, empty, blank):
        assert "：" not in cell
        assert "（）" not in cell and "()" not in cell
    # 九键齐全但 reason 为空的记录同样不许多印一个冒号。
    assert _evidence_cell(
        ["E1"],
        {"E1": {"id": "E1", "path": "summary.json", "key": "top1_acc", "value": "0.945",
                "source_note": "", "derived": False, "inputs": [], "ok": False, "reason": ""}},
    ) == legacy


# ===========================================================================
# `T-S8-7-5` / CP-7.5-3：无新渲染原语 + 转义与脱敏
# ===========================================================================
#: 批次 8 仅增加双判断渲染与安全文本处理。物证理由仍由 _evidence_cell 统一渲染。
_REPORTING_TOP_FUNCTIONS = [
    "_assemble_conclusion", "_assessment_text", "_budget_truncation_neutral_note", "_credential_purpose_map",
    "_determine_report_form", "_evidence_cell", "_flatten_entries", "_fmt_metric_value",
    "_header", "_is_code_only", "_md_escape_inline", "_parse_error_category",
    "_render_annotation_notices", "_render_assessment", "_render_audit_findings", "_render_code_only",
    "_render_degraded", "_render_environment_lines", "_render_fix_loop_history",
    "_render_full_success", "_render_goal_checks", "_render_node_errors", "_render_report",
    "_render_result_blocks", "_render_step_reconciliation", "_render_success_criteria",
    "_resolve_report_path", "_unexecuted_steps_of", "_verify_expected_results",
    "_workspace_root", "_write_report", "reporting",
]


def test_cp_7_5_3_no_new_render_primitive() -> None:
    """`reporting.py` 顶层函数集合与改前**逐一相同**（新增 0）。"""
    source = Path(inspect.getsourcefile(reporting_module)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    observed = sorted(
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    )
    assert observed == _REPORTING_TOP_FUNCTIONS
    # 理由的追加没有另起一个渲染原语（不新增 `_render_evidence_reason` 之类）。
    assert "_render_evidence_reason" not in source
    # `_evidence_cell` 里也不新增 caveat 来源（`report_caveats` 三来源账不动）。
    cell_source = inspect.getsource(_evidence_cell)
    assert "caveat" not in cell_source.lower()


def test_cp_7_5_3_reason_is_escaped_and_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "b7-reason-secret-do-not-leak"
    monkeypatch.setattr(secrets_store, "_SENSITIVE_VALUES", {secret})

    # 含 `|`：不得破表（转义成 `\|`）。
    pipe_cell = _evidence_cell(
        ["E1"],
        {"E1": {"path": "summary.json", "ok": False, "reason": "取了 a|b 两处"}},
    )
    assert "a\\|b" in pipe_cell
    assert "a|b" not in pipe_cell

    # 含已知敏感值：必须脱敏。
    secret_cell = _evidence_cell(
        ["E1"],
        {"E1": {"path": "summary.json", "ok": False, "reason": f"日志里出现 {secret}"}},
    )
    assert secret not in secret_cell
    assert "****" in secret_cell


# =========================================================================== #
# 批次 7 收口门 · 旧形态**两层分开写**（`CP-7.7-1` / `CP-7.7-2`）
#
# 🔴 **不许合成一条用例**（`R-S8-43` / `MEMORY` §3.11 / dev-plan §12 第 23 条）：
#    第一层的断言对象 = "**新核验**对旧汇报的判定"（全灭 + 理由是哪一条）；
#    第二层的断言对象 = "**旧已落盘结论**的原样呈现"（不重算 / 不重读盘 / 不崩）。
#    合成一条必然写成恒绿或恒红 —— 把"旧汇报喂进去全灭"与"旧台账原样印出来"塞进同一条，
#    任一侧成立都能让整条绿，而那恰好是两条 CP 各自要证的东西。⇒ **两条用例、两套断言、
#    零共用**。⚠ 两层之间唯一的交集是 `EVIDENCE_NOT_VERIFIED_LABEL` 这个常量（那是它们的
#    输出面，不是断言对象）。
# =========================================================================== #

#: 11-28 现场那 21 条的**形态**：`value` 是一整串自由文本（一行里塞多个 `k=v`）、
#: **没有 `key`**。串形取自 `docs/sprint8/test-reports/2026-11-28_t-s8-5-1-realrun-success.md`
#: §3 / §8 引用的原样汇报。⚠ 这些数在真产物里**确实都存在**（下方 `text` 断言即证），
#: 所以"全灭"的成因不是"文件里没这个数"，而是**形态不合规**（`R-S8-36`）。
_LEGACY_SHAPE_REPORT: Dict[str, Any] = {
    "conclusion_level": "复现成功",
    "goal_checks": [
        {
            "description": "1-NN 误差与论文报告一致",
            "verdict": "印证上了",
            "evidence": [
                {
                    "path": "summary.json",
                    "value": (
                        "one_nn_error_bh_theta0.5=0.016, "
                        "theta0.5_quality_matches_exact=0.945, absolute_gap=-0.001"
                    ),
                }
            ],
        },
        {
            "description": "质量指标与精确 θ 一致",
            "verdict": "印证上了",
            "evidence": [{"path": "summary.json", "value": "a.b=0.777, plain=0.5"}],
        },
    ],
    "result_blocks": [
        {
            "title": "误差对比",
            "columns": ["方法", "误差"],
            "rows": [["bh_theta0.5", "0.016"]],
            "evidence": [{"path": "summary.json", "value": "plain=0.5, a..b=0.888"}],
        },
    ],
    "evidence": [
        {"path": "summary.json", "value": "theta0.5_quality_matches_exact=0.945, a.b=0.777"},
        {"path": "summary.json", "value": "absolute_gap=-0.001, plain=0.5"},
    ],
}


def test_cp_7_7_1_legacy_report_through_new_verification_dies_with_readable_reason(
    work: Path,
) -> None:
    """`CP-7.7-1` **第一层**：旧汇报（整串 `value`、无 `key`）过**新核验** ⇒ 全灭 + 理由可读。

    断言的是**新核验的判定**（不是渲染）：每一条 `ok is False`，且理由**逐字**是
    `_EV_REASON_VALUE_NOT_A_NUMBER`（"这条证据不是一个数…"）。

    🔴 **理由必须"变了"才算数**（`CP-7.7-1` 的验红口径）：旧判据下这类条目落的理由是
    `_EV_REASON_VALUE_NOT_IN_FILE`（"在这个文件里没找到它写的那个数"）—— 那句对 11-28
    是**误导**（数其实在文件里）。⇒ 本条**分别断言**"等于新理由"与"不等于旧理由"两句，
    只断言第一句会漏掉"理由没换、只是换了个常量"这种退化。

    ⚠ **不拿"11-28 那串本来就不通过"充当验红**：本条同时钉住"这些数在产物里真的有"与
    "同一条物证按新形态汇报就过"（见下方 positive 对照）⇒ 若形态门槛被删掉（退回全文找数），
    旧汇报会开始通过、或至少理由会翻回 `VALUE_NOT_IN_FILE` ⇒ 本条当场红。

    ⚠ **`R-S8-36` 的"报告里可见"在本报告里就是这条理由本身**：生产码里**没有**一句独立的
    "旧形态证据不再被采信"文案常量（加它要改 `reporting.py`/`execution.py`，超出本任务
    文件边界）；PRD §6 `R-S8-36` 对"可见"的要求是『判不成立时给出**看得懂的理由**，并进
    报告 / 日志』⇒ 下方对**渲染出的回验节**断言理由逐字可见，即为该条的落地形态。
    """
    ledger, index = _build_evidence_ledger(_LEGACY_SHAPE_REPORT, str(work), [], None)

    # ① 全灭：五条旧汇报全部进台账、全部不成立（id 仍按首次出现顺序 E1…E5）。
    assert [record["id"] for record in ledger] == ["E1", "E2", "E3", "E4", "E5"]
    assert all(record["ok"] is False for record in ledger)
    # 旧形态本来就没有 `key`（台账里如实记 None，而不是替它编一个）。
    assert all(record["key"] is None for record in ledger)

    # ② 理由逐字 + **分别**断言"是新的那条"与"不是旧的那条"。
    assert {record["reason"] for record in ledger} == {_EV_REASON_VALUE_NOT_A_NUMBER}
    for record in ledger:
        assert record["reason"] == "这条证据不是一个数：一条证据只能是一个字段里的一个数值"
        assert record["reason"] != _EV_REASON_VALUE_NOT_IN_FILE
    assert _EV_REASON_VALUE_NOT_A_NUMBER != _EV_REASON_VALUE_NOT_IN_FILE

    # ③ 非空虚证明：那些数在产物里**真的有**，且同一条物证换成新形态就**过**。
    text = (work / "summary.json").read_text(encoding="utf-8")
    for token in ("0.945", "0.016", "0.777", "0.5", "0.888", "-0.001"):
        assert token in text, f"{token} 不在真产物里 —— 本用例的‘数确实存在’前提不成立"
    assert _verify_evidence(
        {"path": "summary.json", "key": "theta0.5_quality_matches_exact", "value": "0.945"},
        str(work), [], None,
    ) == (True, "")
    assert _verify_evidence(
        {"path": "summary.json", "key": "a.b", "value": "0.777"}, str(work), [], None
    ) == (True, "")
    # ⇒ 同一批数、同一个文件：旧形态全灭、新形态通过 ⇒ 灭的是**形态**，不是数据。

    # ④ 报告可见（`R-S8-36` 的落地形态）：渲染出的回验节里印着这条理由，且旧理由不再出现。
    conclusion = _decide_conclusion(_LEGACY_SHAPE_REPORT, ledger, index, True, None)
    rendered = "\n".join(_render_goal_checks(conclusion))
    assert _EV_REASON_VALUE_NOT_A_NUMBER in rendered, "报告里看不到'为什么'（理由未对用户可见）"
    assert _EVIDENCE_NOT_VERIFIED_LABEL in rendered
    assert _EV_REASON_VALUE_NOT_IN_FILE not in rendered, (
        "报告里印的还是旧理由 —— 说明理由没换，只是判定换了出口"
    )
    # 全灭的连带如实发生：引用它们的逐条结论落「无法核实」，支撑物证全灭 ⇒ 封顶③。
    assert [check["verdict"] for check in conclusion["goal_checks"]] == ["无法核实", "无法核实"]
    assert conclusion["level"] == "仅代码跑通"


def test_cp_7_7_2_committed_legacy_conclusion_replays_verbatim(
    tmp_path: Path,
) -> None:
    """`CP-7.7-2` **第二层**：旧**已落盘**台账重放 ⇒ 原样呈现 + 不崩 + 不重算 / 不重读盘。

    断言对象是**渲染**（不是核验）：一份**已 commit 的旧 `conclusion`**（含 `ok=false` 的
    旧形态记录、旧理由，以及一条历史 `ok=true` 的旧形态记录）走报告渲染 ⇒

    - **不崩**：渲染不抛异常（旧快照 6 键 / 无 `reason` 键的记录也照旧能印）；
    - **原样呈现**：`ok` 值逐条不变、`evidence_ledger` 逐字节透传；`ok=true` 的旧形态记录
      **不会**被改红（不得追加"其实不成立"）；`ok=false` 的旧记录印的是**落盘时那条理由**，
      **不是**今天重算会得到的新理由；
    - **不重算 / 不重读盘**：把产物目录整个删掉后重放，输出**字节仍一致**；结构性旁证 =
      `reporting` 全文不引用任何核验函数。

    🔴 与 `CP-7.7-1` **零共用断言**（`R-S8-43`）：那边断"新核验全灭 + 理由换新"，这边断
    "旧结论原样不动 + 理由保持旧值"。合成一条会恒绿：重放本来就该原样，全灭本来就该发生。
    """
    artifact_dir = tmp_path / "legacy_code"
    artifact_dir.mkdir()
    (artifact_dir / "summary.json").write_text('{"top1_acc": 0.945}', encoding="utf-8")

    # 已落盘的旧 conclusion（11-28 那一批的形状）：`reason` 是**落盘当时**的值。
    committed: Dict[str, Any] = {
        "level": "仅代码跑通",
        "goal_checks": [
            {
                "description": "1-NN 误差与论文报告一致",
                "verdict": "印证上了",                     # 旧判据下判过「印证上了」
                "evidence_ids": ["E1"],
            },
            {
                "description": "top1 精度达到论文水平",
                "verdict": "无法核实",
                "evidence_ids": ["E2", "E3"],
            },
        ],
        "evidence_ledger": [
            # 历史 `ok=true` 的**旧形态**记录（论文值侧，旧判据的前缀匹配放过了它）。
            {
                "id": "E1", "metric": "1-NN 误差", "value": "0.017",
                "source_note": "", "ok": True, "reason": "",
            },
            # 旧形态 + 旧理由：重放必须**逐字**保持这条，而不是改成今天会算出的
            # `_EV_REASON_VALUE_NOT_A_NUMBER`（那才是"重算"的痕迹）。
            {
                "id": "E2", "path": "summary.json", "value": "top1_acc=0.11",
                "source_note": "", "ok": False,
                "reason": "在这个文件里没找到它写的那个数",
            },
            # 旧快照形状：连 `reason` 键都没有（R-6 防御读）⇒ 不得崩、不得补空话。
            {
                "id": "E3", "path": "summary.json", "value": "top1_acc=0.945, f1=0.81",
                "source_note": "", "ok": False,
            },
        ],
        "result_blocks": [
            {
                "title": "精度对比",
                "columns": ["指标", "数值"],
                "rows": [["top1_acc", "0.945"]],
                "evidence_ids": ["E2"],
            }
        ],
    }
    state: Dict[str, Any] = {
        "execution_result": {"success": True, "conclusion": committed},
        "code_output_dir": str(artifact_dir),
        "workspace_dir": str(tmp_path),
    }
    snapshot = copy.deepcopy(committed)

    def replay() -> str:
        conclusion = _assemble_conclusion(state, state["execution_result"], None)
        # 台账**只读透传**，一件不少、一件不改。
        assert conclusion["evidence_ledger"] == snapshot["evidence_ledger"]
        return "\n".join(_render_goal_checks(conclusion) + _render_result_blocks(conclusion))

    # ── ① 不崩 + 原样呈现 ────────────────────────────────────────────────
    first = replay()
    assert "## 计划目标回验" in first
    # `ok=true` 的旧形态记录：不标"未通过核验"（重放不改红）。
    e1_cell = _evidence_cell(["E1"], {r["id"]: r for r in committed["evidence_ledger"]})
    assert _EVIDENCE_NOT_VERIFIED_LABEL not in e1_cell
    assert "0.017" in e1_cell
    # `ok=false` 的两条：都带标注；E2 的理由**逐字**是落盘时那条。
    # 3 处 = 回验节的 E2 + E3，加结果块的 E2（同一条物证被两处引用照旧各印一次）。
    assert first.count(_EVIDENCE_NOT_VERIFIED_LABEL) == 3
    assert "在这个文件里没找到它写的那个数" in first
    assert _EV_REASON_VALUE_NOT_A_NUMBER not in first, (
        "重放时把旧理由改写成新理由了 —— 那是‘重算’，不是‘原样呈现’"
    )
    # 无 `reason` 键的旧记录：不补空话、不留悬空冒号（`CP-7.5-2` 同款口径）。
    assert "未通过核验：" not in first.replace("未通过核验：在这个文件里没找到它写的那个数", "")

    # ── ② 不重读盘：产物目录整个删掉，重放字节仍一致 ────────────────────────
    shutil.rmtree(artifact_dir)
    assert not artifact_dir.exists()
    second = replay()
    assert second == first, "删掉产物后重放结果变了 —— 渲染侧在重读盘 / 重算"

    # ── ③ `ok` 值逐条不变（渲染不得原地改写入参）────────────────────────────
    assert committed == snapshot
    ok_by_id = {record["id"]: record["ok"] for record in committed["evidence_ledger"]}
    assert ok_by_id == {"E1": True, "E2": False, "E3": False}

    # ── ④ 结构性旁证：渲染侧**没有**核验入口可调（想重算也调不到）─────────────
    # 走 AST 取"真实引用到的名字"，不走字符串包含 —— `reporting.py` 的注释 / docstring
    # 里为了讲清"报告侧不重判"本就**点名**过这些函数（`_decide_conclusion` 等），
    # 用 grep 会把说明文字误当成调用点（本仓 `P-S8-43` 族的同型坑）。
    reporting_tree = ast.parse(
        Path(inspect.getsourcefile(reporting_module)).read_text(encoding="utf-8")
    )
    referenced = {
        node.id for node in ast.walk(reporting_tree) if isinstance(node, ast.Name)
    } | {
        node.attr for node in ast.walk(reporting_tree) if isinstance(node, ast.Attribute)
    }
    for forbidden in ("_verify_evidence", "_build_evidence_ledger", "_locate_field_value",
                      "_value_matches_text", "_decide_conclusion"):
        assert forbidden not in referenced, (
            f"reporting.py 真实引用了 {forbidden} —— 报告侧长出了重算入口"
            "（架构 §5.1 / §5.2 红线）"
        )


# =========================================================================== #
# 批次 7 收口 · `CP-7.7-3` 静态审查射程 = `_verify_evidence ∪ _locate_field_value`
# =========================================================================== #
def _scan_sources() -> Dict[str, str]:
    """两个根函数的源码（射程逐名取自模块级常量，不在测试里另写一份名单）。"""
    return {
        name: inspect.getsource(getattr(execution_module, name))
        for name in tuple(execution_module._EVIDENCE_VERIFY_SCAN_FUNCTIONS)
    }


def _called_module_functions(source: str) -> List[str]:
    """源码里按名调用、且**就是本模块里的函数**的名字（属性调用由别的断言管）。"""
    tree = ast.parse(textwrap.dedent(source))
    names: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            obj = getattr(execution_module, node.func.id, None)
            if inspect.isfunction(obj) and obj.__module__ == execution_module.__name__:
                names.append(node.func.id)
    return names


def test_cp_7_7_3_scan_surface_is_the_union_of_two_function_bodies() -> None:
    """`CP-7.7-3`：扫描面 = `_verify_evidence ∪ _locate_field_value`（**逐名断言**）。

    🔴 **射程本身是被审对象**：`CP-2.5-7`（不读本篇达标线）与 `CP-2.5-12③`（不得归一化
    模糊匹配 / 不得有解析或猜测兜底）都是**对函数体**的静态审查。抽一个取值器出去而不扩
    射程，等于把被审代码搬到审不到的地方 —— 那正是本批 ③ 换参（全文 → 按 `key` 取值）后
    最容易发生的退化。⇒ 射程落成模块级常量，本条按常量**逐名**取源码。

    「**含其内部取值函数**」的落地：取值器 `_locate_field_value` 在射程内，**且**它内部
    分派到的取值函数（JSON / CSV / 三原子 / 标量）必须从它**可达** —— 逐名断"从射程根出发
    能把模块里的 `_locate_*` 全部走一遍"，防止日后新增一个 `_locate_*` 挂在射程外。
    """
    scan = tuple(execution_module._EVIDENCE_VERIFY_SCAN_FUNCTIONS)
    assert scan == ("_verify_evidence", "_locate_field_value"), (
        f"静态审查射程被改了：{scan} —— 缩回只扫 `_verify_evidence` 即等于放过取值器"
    )
    sources = _scan_sources()
    assert set(sources) == {"_verify_evidence", "_locate_field_value"}
    # 核验侧**真的**去调取值器（射程不是把两个无关函数拼在一起）。
    assert "_locate_field_value(" in sources["_verify_evidence"]
    # 谓词仍是单点：射程内只有一处 `_value_matches_text(` 调用，且传入的是**取出来的字段文本**。
    assert sources["_verify_evidence"].count("_value_matches_text(") == 1
    assert "_value_matches_text(value, field_text)" in sources["_verify_evidence"]
    # 全模块**零**"退回全文找数"的旧形态调用（③ 换参的反向守门）。
    module_source = Path(inspect.getsourcefile(execution_module)).read_text(encoding="utf-8")
    assert "_value_matches_text(value, text)" not in module_source, (
        "出现 `_value_matches_text(value, text)` —— 有人把 ③ 改回读全文了（形态门槛的牙被拔掉）"
    )

    # 内部取值函数从射程根**可达**（含 `_locate_*` 全家），逐个点名。
    reachable = set()
    frontier = list(sources)
    while frontier:
        name = frontier.pop()
        if name in reachable:
            continue
        reachable.add(name)
        frontier.extend(_called_module_functions(inspect.getsource(getattr(execution_module, name))))
    locate_family = {name for name in dir(execution_module) if name.startswith("_locate_")}
    assert locate_family <= reachable, (
        f"取值函数落在射程外：{sorted(locate_family - reachable)} —— 它们的变化静态审查看不见"
    )


def test_cp_7_7_3_no_parse_or_guess_fallback_in_scan_surface() -> None:
    """`CP-7.7-3`：射程内**无**「拆字符串 / 全文找数 / 形态不对退回旧逻辑」分支。

    三种退化形态、三条独立断言（都只看**两个函数体**这一个射程）：

    - **拆字符串**：`.split(` / `.partition(` 在射程内零命中（解析语法由 `_locate_split_key`
      的逐字扫描完成，不在射程内被审 —— 见上条的可达性断言）；
    - **归一化模糊匹配**：零 `re.<attr>` 调用、零 `[^a-z0-9]` 归一化字面量；
    - **形态不对退回旧逻辑**：由上一个用例的两条 `_value_matches_text` 断言 + 这里的
      "射程内零 `re`" 共同承担 —— 旧逻辑要成立，必须重新引入全文匹配或正则拆包。
    """
    for name, source in _scan_sources().items():
        tree = ast.parse(textwrap.dedent(source))
        # 拆字符串：走 AST（注释里的 `re.sub` 等字样不得误伤）。
        assert not any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("split", "partition")
            for node in ast.walk(tree)
        ), f"{name} 出现 `.split(...)` / `.partition(...)` —— 解析兜底的入口"
        # 归一化：走 AST 判 `re.xxx(...)`，不用字符串包含（`is_relative_to(` 会撞 "re."）。
        assert not any(
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "re"
            for node in ast.walk(tree)
        ), f"{name} 出现 `re.*` 调用 —— 不得做归一化模糊匹配"
        assert not any(
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "[^a-z0-9]" in node.value
            for node in ast.walk(tree)
        ), f"{name} 出现 `[^a-z0-9]` 归一化字面量"
        # 不读本篇达标线（`CP-2.5-7` 同款）：射程内零 `success_criteria`。
        assert "success_criteria" not in source
