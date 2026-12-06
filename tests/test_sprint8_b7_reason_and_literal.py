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

零 LLM、零网络、零配额：只碰两个纯函数与临时目录。
"""

from __future__ import annotations

import ast
import importlib
import json
import inspect
from pathlib import Path
from typing import Any, Dict

import pytest

execution_module = importlib.import_module("core.nodes.execution")
reporting_module = importlib.import_module("core.nodes.reporting")
secrets_store = importlib.import_module("core.secrets_store")

_locate_field_value = execution_module._locate_field_value
_verify_evidence = execution_module._verify_evidence

_EV_REASON_KEY_NOT_FOUND = execution_module._EV_REASON_KEY_NOT_FOUND
_EVIDENCE_NOT_VERIFIED_LABEL = reporting_module._EVIDENCE_NOT_VERIFIED_LABEL
_evidence_cell = reporting_module._evidence_cell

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
#: 改前（`git show HEAD:core/nodes/reporting.py`）的顶层函数集合，**逐一相同**。
_REPORTING_TOP_FUNCTIONS = [
    "_assemble_conclusion", "_budget_truncation_neutral_note", "_credential_purpose_map",
    "_determine_report_form", "_evidence_cell", "_flatten_entries", "_fmt_metric_value",
    "_header", "_is_code_only", "_md_escape_inline", "_parse_error_category",
    "_render_annotation_notices", "_render_audit_findings", "_render_code_only",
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
