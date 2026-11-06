"""T-S5-3-3（S8 批次 3 全面换发）：`_assemble_conclusion` **只取不判** + 四条正交标注。

〔换发留痕〕本文件原守的是"S5-04 两级结论（science / engineering / none）由报告侧
推导"——那套判定在 `T-S8-3-2` / `T-S8-3-3` 已整体删除：档位改由执行环节照计划里
写明的本篇达标线判出、随 `execution_result.conclusion` 一次落盘，报告侧只取、只标、
只呈现。⇒ 本文件的断言**逐条换发到新契约**，守的还是同一件事：**"报告侧不许自己判"**
以及"四条标注的来源与顺序照旧"，并且比原来更强（新增"函数体内零 `level` 赋值"的
静态断言与"不读 `success`"的行为断言）。
"""

from __future__ import annotations

import ast
import copy
import importlib
import inspect
from typing import Any, Dict, List, Optional

import pytest

from core.state import ExecutionMode

# core/nodes/__init__.py 显式 export 同名 callable 会遮蔽子模块（sp1 已知坑 6），
# 必须 importlib 取模块对象。
reporting_module = importlib.import_module("core.nodes.reporting")
_assemble_conclusion = reporting_module._assemble_conclusion
_verify_expected_results = reporting_module._verify_expected_results

VERDICT_MATCH = reporting_module._VERDICT_MATCH
VERDICT_MISMATCH = reporting_module._VERDICT_MISMATCH
VERDICT_UNVERIFIED = reporting_module._VERDICT_UNVERIFIED

LEGACY_NOTE = reporting_module._LEGACY_CONCLUSION_NOTE

FOUR_LEVELS = ("复现成功", "部分复现", "仅代码跑通", "失败")

# 与 tests/fixtures/regression_2604_01687/code/outputs/**/summary.json 固化组名一致
# （旧的"按组名做趋势比较"已被删除，此 fixture 现在只服务**旧快照兼容**那条路径）。
FIXTURE_GROUPS: Dict[str, Dict[str, Any]] = {
    "evoskills_smoke": {"pass_rate": 0.6666666666666666},
    "baselines/no_skill": {"pass_rate": 0.0},
}

GOOD_EXPECTED: List[Dict[str, Any]] = [
    {
        "description": "EvoSkills 组 pass_rate 应高于 no_skill 基线",
        "trend": {"metric": "pass_rate", "greater": "evoskills_smoke",
                  "lesser": "baselines/no_skill"},
    },
    {"description": "纯文本预期，不带趋势结构"},
]

AUDIT_HIT = {
    "clean": False,
    "hits": [{"rule": "hardcoded_score", "file": "x.py", "line": 1, "snippet": "score = 0.96"}],
}
AUDIT_CLEAN = {"clean": True, "hits": []}


# ----------------------------- fixtures / helpers -----------------------------
def _conclusion(level: str = "部分复现", **overrides: Any) -> Dict[str, Any]:
    """新快照的 `execution_result.conclusion`（执行环节落盘形态）。"""
    data: Dict[str, Any] = {
        "level": level,
        "goal_checks": [
            {"description": "EvoSkills 组 pass_rate 高于基线", "verdict": VERDICT_MATCH,
             "evidence_ids": ["E1"]},
            {"description": "mean_score 与论文一致", "verdict": VERDICT_UNVERIFIED,
             "evidence_ids": []},
        ],
        "evidence_ledger": [
            {"id": "E1", "path": "outputs/evoskills_smoke/summary.json", "value": "0.667", "ok": True},
        ],
        "level_evidence_ids": ["E1"],
        "result_blocks": [
            {"title": "主要指标", "note": "", "columns": ["方法", "通过率"],
             "rows": [["EvoSkills", "0.667"]], "evidence_ids": ["E1"], "caveats": []},
        ],
    }
    data.update(overrides)
    return data


def _exec_result(**overrides: Any) -> Dict[str, Any]:
    """ExecutionResult（S8 形态：`metrics` / `metrics_groups` 已删，含 `conclusion`）。"""
    result: Dict[str, Any] = {
        "success": True,
        "logs": "",
        "errors": [],
        "artifacts": [],
        "runtime_seconds": 1.0,
        "environment_info": {},
        "step_reconciliation": {
            "planned": 2,
            "executed": 2,
            "completed": 2,
            "unexecuted_steps": [],
            "extra_commands": [],
            "attribution_unavailable": False,
        },
        "budget_truncated": False,
        "degraded_credentials": [],
        "conclusion": _conclusion(),
    }
    result.update(overrides)
    return result


def _state(
    exec_result: Optional[Dict[str, Any]],
    *,
    expected_results: Any = None,
    simulation_notice: Optional[str] = None,
    scale_reduced: Any = "__missing__",
) -> Dict[str, Any]:
    """最小可用 state（dict 形态，与 t32 同范式）。"""
    if expected_results is None:
        expected_results = copy.deepcopy(GOOD_EXPECTED)
    plan: Dict[str, Any] = {"expected_results": expected_results, "deliverables": []}
    if scale_reduced != "__missing__":
        plan["scale_reduced"] = scale_reduced
    return {
        "execution_mode": ExecutionMode.FULL,
        "paper_meta": {"arxiv_id": "2604.01687", "title": "EvoSkills"},
        "reproduction_plan": plan,
        "execution_result": exec_result,
        "simulation_notice": simulation_notice,
    }


# ===========================================================================
# CP-3.3-1 档位：**只取不判**（AC-S8-06③）
# ===========================================================================
@pytest.mark.parametrize("level", FOUR_LEVELS)
def test_cp_3_3_1_level_is_taken_verbatim_from_conclusion(level: str):
    """四档逐一：`level` 原样取自 `conclusion`，报告侧一个字节都不改。"""
    state = _state(_exec_result(conclusion=_conclusion(level)))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["level"] == level


@pytest.mark.parametrize("success", [True, False])
def test_cp_3_3_1_level_does_not_depend_on_success(success: bool):
    """`success` 与档位解耦：同一份 `conclusion` 下，`success` 怎么变档位都一样。

    旧实现里 `success=False → none`；新契约下 `success` 只是档位的派生值
    （`level ∈ {复现成功, 部分复现}`），**报告侧不读它**。
    """
    state = _state(_exec_result(success=success, conclusion=_conclusion("部分复现")))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["level"] == "部分复现"


def test_cp_3_3_1_missing_conclusion_level_is_empty_not_guessed():
    """缺 `conclusion` / `level` 非 str ⇒ 空串（**不猜档位**，旧实现此时给 "none"）。"""
    assert _assemble_conclusion(_state(_exec_result(conclusion={})),
                                _state(_exec_result(conclusion={}))["execution_result"],
                                None)["level"] == ""
    assert _assemble_conclusion(_state(_exec_result(conclusion={"level": 123})),
                                _state(_exec_result(conclusion={"level": 123}))["execution_result"],
                                None)["level"] == ""
    state = _state(None)
    out = _assemble_conclusion(state, None, None)
    assert out["level"] == ""
    assert out["annotations"] == []


def test_cp_3_3_1_no_level_assignment_in_function_body():
    """AC-S8-06③ 负向静态断言：`_assemble_conclusion` 函数体内**零 `level` 赋值**。

    ⚠ 判据是 `ast` 的赋值语句目标名，不是字符串 grep —— 文档串/注释里出现 `level`
    不算（`P-S8-43` 族口径）。
    """
    tree = ast.parse(inspect.getsource(reporting_module))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_assemble_conclusion")
    offenders = []
    for node in ast.walk(fn):
        targets: List[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        for target in targets:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name) and sub.id == "level":
                    offenders.append(node.lineno)
    assert not offenders, f"函数体内出现 level 赋值（行 {offenders}）——判定必须留在执行环节"


def test_cp_3_3_1_no_science_engineering_none_judgement_left():
    """旧三档判定已删：函数体内不出现 science / engineering / "none" 这三档的条件分支。"""
    src = inspect.getsource(reporting_module._assemble_conclusion)
    for legacy in ('"science"', "'science'", '"engineering"', "'engineering'", '"none"', "'none'"):
        assert legacy not in src


# ===========================================================================
# CP-3.3-2 四条正交标注（模拟 / 凭证降级 / 执行不完整 / 缩小规模）
# ===========================================================================
def test_cp_3_3_2_simulation_from_notice():
    state = _state(_exec_result(), simulation_notice="数据加载部分为模拟实现")
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["annotations"] == ["simulation"]


def test_cp_3_3_2_simulation_not_from_audit_hits():
    """🔴 裁定 2 的核心：**审计命中也算 simulation** 那半句已删（审计改为证据输入）。"""
    state = _state(_exec_result())
    out = _assemble_conclusion(state, state["execution_result"], AUDIT_HIT)
    assert "simulation" not in out["annotations"]


def test_cp_3_3_2_audit_none_means_unaudited_not_hit():
    state = _state(_exec_result())
    assert _assemble_conclusion(state, state["execution_result"], None)["annotations"] == []
    assert _assemble_conclusion(state, state["execution_result"], AUDIT_CLEAN)["annotations"] == []


def test_cp_3_3_2_credential_degraded_from_snapshot():
    state = _state(_exec_result(degraded_credentials=["hf_token"]))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["annotations"] == ["credential_degraded"]


def test_cp_3_3_2_incomplete_from_unexecuted_steps():
    recon = {"planned": 2, "executed": 1, "completed": 1,
             "unexecuted_steps": [{"index": 1, "step_name": "跑评测"}],
             "attribution_unavailable": False}
    state = _state(_exec_result(step_reconciliation=recon))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["annotations"] == ["incomplete_execution"]


def test_cp_3_3_2_incomplete_from_budget_truncated():
    state = _state(_exec_result(budget_truncated=True))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert "incomplete_execution" in out["annotations"]


def test_cp_3_3_2_attribution_unavailable_does_not_trigger():
    """R-2 保守语义：归属不可用 ≠ 未执行 ⇒ 不打 incomplete 标注。"""
    recon = {"planned": 2, "executed": 0, "completed": 0, "unexecuted_steps": [],
             "extra_commands": ["python x.py"], "attribution_unavailable": True}
    state = _state(_exec_result(step_reconciliation=recon))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert "incomplete_execution" not in out["annotations"]


@pytest.mark.parametrize("value,expected", [
    (True, True), (False, False), ("false", False), (0, False), (None, False),
])
def test_cp_3_3_2_scale_reduced_truthiness(value: Any, expected: bool):
    """`scale_reduced` 只在 `is True` 时打标注（字符串 `"false"` 不算）。"""
    state = _state(_exec_result(), scale_reduced=value)
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert ("scale_reduced" in out["annotations"]) is expected


def test_cp_3_3_2_annotations_orthogonal_and_ordered():
    """四条同时命中 ⇒ 顺序固定（simulation → credential → incomplete → scale_reduced）、无重复。"""
    recon = {"planned": 2, "executed": 1, "completed": 1,
             "unexecuted_steps": [{"index": 1, "step_name": "跑评测"}],
             "attribution_unavailable": False}
    state = _state(
        _exec_result(degraded_credentials=["hf_token"], step_reconciliation=recon),
        simulation_notice="部分模拟",
        scale_reduced=True,
    )
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["annotations"] == [
        "simulation", "credential_degraded", "incomplete_execution", "scale_reduced",
    ]
    assert len(out["annotations"]) == len(set(out["annotations"]))


# ===========================================================================
# CP-3.3-3 goal_checks：新快照原样透传 / 旧快照退化为「无法核实」
# ===========================================================================
def test_cp_3_3_3_new_snapshot_checks_passed_through_untouched():
    """新快照：`goal_checks` 原样透传（不重判、不改 verdict、不补 evidence_ids）。"""
    checks = [
        {"description": "A", "verdict": VERDICT_MATCH, "evidence_ids": ["E1"]},
        {"description": "B", "verdict": VERDICT_MISMATCH, "evidence_ids": []},
    ]
    state = _state(_exec_result(conclusion=_conclusion(goal_checks=checks)))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["goal_checks"] == checks


def test_cp_3_3_3_legacy_snapshot_all_unverified_with_note():
    """旧快照（无 `conclusion`）：条目**一律「无法核实」**并附旧版本说明（不假装有结论）。"""
    state = _state(_exec_result(conclusion={}))
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert out["level"] == ""
    assert len(out["goal_checks"]) == len(GOOD_EXPECTED)
    for check in out["goal_checks"]:
        assert check["verdict"] == VERDICT_UNVERIFIED
        assert check["description"].endswith(LEGACY_NOTE)


@pytest.mark.parametrize("legacy", [
    {"knn": 0.9},
    [{"description": "x", "trend": {"metric": "acc", "greater": "a", "lesser": "b"}},
     "纯文本条目", 123, None],
    "not-a-list",
    None,
])
def test_cp_3_3_3_legacy_forms_never_crash(legacy: Any):
    """dict / list / 字符串 / None 四形态：不崩，且凡条目一律「无法核实」。"""
    out = _verify_expected_results(legacy, {"metrics_groups": copy.deepcopy(FIXTURE_GROUPS)})
    assert isinstance(out, list)
    for check in out:
        assert check["verdict"] == VERDICT_UNVERIFIED


def test_cp_3_3_3_legacy_path_does_not_rerun_verification_when_new(monkeypatch):
    """新快照路径**根本不调** `_verify_expected_results`（报告侧不重判）。"""
    calls: List[Any] = []
    monkeypatch.setattr(reporting_module, "_verify_expected_results",
                        lambda *a, **k: calls.append(a) or [])
    state = _state(_exec_result())
    _assemble_conclusion(state, state["execution_result"], None)
    assert calls == []


# ===========================================================================
# CP-3.3-4 纯度 / 确定性 / 签名 / 返回契约
# ===========================================================================
def test_cp_3_3_4_purity_no_llm_in_reporting_module():
    """reporting 不得 import 任何带 LLM 的模块（CP-3.3-4 老红线，本批一字未动）。"""
    banned = ("langchain", "langchain_openai", "openai", "deepxiv_sdk",
              "core.react_base", "core.nodes.execution")
    tree = ast.parse(inspect.getsource(reporting_module))
    imported: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for module in imported:
        assert not any(module == b or module.startswith(b + ".") for b in banned), module


def test_cp_3_3_4_deterministic_same_input_same_output():
    state = _state(_exec_result(), simulation_notice="部分模拟", scale_reduced=True)
    first = _assemble_conclusion(state, state["execution_result"], None)
    second = _assemble_conclusion(state, state["execution_result"], None)
    assert first == second


def test_cp_3_3_4_signature_three_params():
    """签名契约（T-S5-3-2 交接）：`_assemble_conclusion(state, exec_result, audit)`。"""
    params = list(inspect.signature(_assemble_conclusion).parameters.keys())
    assert params == ["state", "exec_result", "audit"]


def test_cp_3_3_4_return_contract_three_keys_plus_payloads():
    """返回契约（`P-S8-70` 口径）：**3 个契约键** + **3 个只读渲染载荷键**。

    旧断言是 `set(keys) == {level, annotations, goal_checks}`；`T-S8-3-6` / `3-6b`
    要求渲染函数"只给 `conclusion` 单参"地回查台账与结果块 ⇒ 三个载荷键必须随
    返回一起给出。**三个契约键的名字与含义一字未变**，这是本条真正守的东西。
    """
    state = _state(_exec_result(), simulation_notice="部分模拟", scale_reduced=True)
    out = _assemble_conclusion(state, state["execution_result"], None)
    assert {"level", "annotations", "goal_checks"} <= set(out)
    assert {"evidence_ledger", "result_blocks", "budget_truncated"} <= set(out)
    assert set(out) == {"level", "annotations", "goal_checks",
                        "evidence_ledger", "result_blocks", "budget_truncated"}
    # 载荷键是**只读透传**：值与执行环节落盘的逐字相同。
    assert out["evidence_ledger"] == state["execution_result"]["conclusion"]["evidence_ledger"]
    assert out["result_blocks"] == state["execution_result"]["conclusion"]["result_blocks"]
    assert out["budget_truncated"] is False
