"""Sprint 5 任务 T-S5-2-6（S5-10）：多组指标解析 + env_info 回读修复 + ExecutionResult 构造点补齐。

覆盖 dev-plan 批次 2 任务 T-S5-2-6 自测检查点：
    - CP-2.6-1 固化 fixture 三组解析全对齐（evoskills_smoke / baselines/no_skill /
      baselines/self_generated），组内 pass_rate 等顶层字段收编正确（AC-S5-20 解析部分）；
      并经 execution() 主路径 e2e 断言 metrics_groups 落 ExecutionResult 且 <METRICS>
      主通道语义零改动；
    - CP-2.6-2 容错：损坏 JSON / 非 dict 顶层 / 深层嵌套只收顶层——容忍 + WARNING
      不炸；无 outputs 目录 → {}；str 值脱敏出口自查；
    - CP-2.6-3 env_info 回读：mock prepare ToolMessage 带 env_info → 重建后
      key_packages 非空（AC-S5-20 environment 部分）；失败 ToolMessage 过滤仍生效
      （BUG-S1-03 范式自查）；
    - CP-2.6-4 两构造点（主路径 + work_dir 缺失降级路径）4 新键齐全断言；旧
      checkpoint 快照无新键 .get() 防御读通（R-5/R-6）。

CP-2.6-1 使用测试工程师已固化的 fixture：
    tests/fixtures/regression_2604_01687/code/outputs/**/summary.json
（三文件 md5 已与 workspace/2604.01687 源比对一致；本文件对 fixture 只读消费。）

全离线（mock agent + tmp_path / 固化 fixture），零 API 配额。
"""
# ⟦T-S8-2-12：以下 4 条测试已删除 —— **被测物消失，不是弱化断言**⟧
# 被测函数 `_collect_grouped_metrics` 已在 T-S8-2-10 整体删除（架构 v2.4 §16.6），保留只会变成 AttributeError。


from __future__ import annotations

import importlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from langchain_core.messages import ToolMessage

import config
from core import secrets_store
from core.state import ExecutionMode

execution_module = importlib.import_module("core.nodes.execution")

from core.nodes.execution import execution  # noqa: E402  # 常量走 execution_module（callable 遮蔽陷阱）
from sandbox.local_venv import SandboxPrepareResult, SandboxRunResult  # noqa: E402

ExecAgentOutput = execution_module.ExecAgentOutput

_TOKEN = "ghp_SECRET_t26_token_1234567890"

# 固化 fixture（测试工程师落盘，md5 已验证与 workspace 源一致；只读消费）。
_FIXTURE_WORK_DIR = (
    Path(__file__).parent / "fixtures" / "regression_2604_01687" / "code"
)

# ExecutionResult 契约键集合：sp3 7 键 + sp5 4 新键 = 11，批次 2 删 `metrics` /
# `metrics_groups` 两键、加 `conclusion` 一键 ⇒ **恰 10 键**（与 test_cp_e3_5 对齐）。
# ⟦T-S8-2-12 换发（2026-10-21）：原写 11 键，是 `T-S8-2-8` 之前的账⟧
_EXPECTED_RESULT_KEYS = {
    "success", "logs", "errors", "artifacts",
    "runtime_seconds", "environment_info", "step_reconciliation",
    "budget_truncated", "degraded_credentials", "conclusion",
}


# ---------------------------------------------------------------------------
# fixtures / helpers（沿用 test_sprint4_e3 约定）
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_process_sensitive_set():
    secrets_store._SENSITIVE_VALUES.clear()
    yield
    secrets_store._SENSITIVE_VALUES.clear()


@pytest.fixture(autouse=True)
def secrets_workspace(tmp_path, monkeypatch):
    """`.secrets` / mask 落点隔离到 tmp_path（secrets_store 动态读 config.WORKSPACE_DIR）。"""
    ws = tmp_path / "workspace"
    ws.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", ws)
    return ws


@pytest.fixture(autouse=True)
def _no_artifacts(monkeypatch):
    monkeypatch.setattr(execution_module, "collect_artifacts", lambda *a, **k: [])


def _prep(env_info: Optional[Dict[str, str]] = None) -> SandboxPrepareResult:
    return SandboxPrepareResult(
        success=True, venv_dir="/w/.venv", python_exe="/w/.venv/bin/python", pip_exe="",
        env_info=env_info if env_info is not None else {"python_version": "Python 3.11"},
        install_log="ok", install_failed_packages=[], error=None,
    )


def _run(exit_code: int = 0, stdout: str = "") -> SandboxRunResult:
    return SandboxRunResult(
        exit_code=exit_code, stdout=stdout, stderr="",
        duration_seconds=0.1, timed_out=False,
        output_truncated=False, command=["python", "x.py"],
    )


def _agent_out(
    prep: Optional[SandboxPrepareResult],
    runs: List[SandboxRunResult],
    rounds: int = 2,
) -> ExecAgentOutput:
    return ExecAgentOutput(
        prep=prep, run_results=runs, rounds_used=rounds, llm_calls=rounds,
    )


def _base_state(**overrides: Any) -> Dict[str, Any]:
    state: Dict[str, Any] = {
        "llm_config_set": {"default": {"model": "test"}},
        "code_output_dir": "/tmp/t26-workdir",
        "reproduction_plan": {
            "execution_steps": [{"command": "python x.py"}],
            "environment": {"dependencies": ["numpy"]},
        },
        "paper_analysis": {"metrics": []},
        "execution_mode": ExecutionMode.FULL,
        "node_errors": [],
        "degraded_nodes": [],
        "fix_loop_history": [],
        "fix_loop_count": 0,
        "retry_budget_remaining": 40,
        "_dev_loop_llm_calls": 0,
        "_dev_loop_route": None,
        "execution_result": None,
        "current_step": "coding",
    }
    state.update(overrides)
    return state


def _patch_agent(monkeypatch, out: ExecAgentOutput) -> Dict[str, int]:
    cnt = {"agent": 0}

    def fake_agent(state, work_dir, plan):
        cnt["agent"] += 1
        return out

    monkeypatch.setattr(execution_module, "_run_execution_agent", fake_agent)
    return cnt


def _prep_tool_message(payload: Dict[str, Any], tool_call_id: str = "call-1") -> ToolMessage:
    """按 P6 工具真实序列化纪律构造 prepare_environment ToolMessage。"""
    return ToolMessage(
        content=json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
        name=execution_module._PREPARE_TOOL_NAME,
        tool_call_id=tool_call_id,
    )


# ===========================================================================
# CP-2.6-1 固化 fixture 三组解析全对齐（AC-S5-20 解析部分）
# ===========================================================================




# ⟦T-S8-2-12 删除留痕（2026-10-21）：本函数原在此处，已整体删除 ——
# `test_cp_2_6_1_e2e_metrics_groups_and_main_channel_intact`。
# **被测物消失 ≠ 弱化断言**：它断言「`metrics_groups` 落 ExecutionResult」与
# 「`metrics` 仍来自 stdout 的 `<METRICS>`」两件事，而 **两个键先后被整体删除**
# （`metrics`/`metrics_groups` 在 `T-S8-2-8`，`_collect_grouped_metrics` 扫盘在
# `T-S8-2-10`）⇒ 无物可测、也无"改个键名继续测"的等价物（这是能力回退，
# 如实登记在 `R-S8-20`，不是换发）。
# ⚠ 结果承载的新落点是 `conclusion.result_blocks`（自报块），它由
# `tests/test_sprint8_exec_contract.py` 的 e2/e3/f4 与 `T-S8-2-10b` 的用例守。


# ===========================================================================
# CP-2.6-2 容错：损坏 JSON / 非 dict 顶层 / 深层只收顶层 / 无 outputs 目录
# ===========================================================================








# ===========================================================================
# CP-2.6-3 env_info 回读重建（AC-S5-20 environment 部分 + BUG-S1-03 范式自查）
# ===========================================================================


def test_cp_2_6_3_env_info_rebuilt_key_packages_nonempty():
    """P6 payload 带 env_info → 回读重建后 key_packages 非空（恒空根因修复）。"""
    msgs = [_prep_tool_message({
        "success": True,
        "python_exe": "/w/.venv/bin/python",
        "venv_dir": "/w/.venv",
        "install_failed_packages": [],
        "env_info": {
            "python_version": "Python 3.11.9",
            "key_packages": "numpy==1.26.0, torch==2.3.0",
        },
        "error": None,
    })]
    preps = execution_module._rebuild_prep_results_from_messages(msgs)
    assert len(preps) == 1
    assert preps[0].env_info["key_packages"] == "numpy==1.26.0, torch==2.3.0"
    assert preps[0].env_info["python_version"] == "Python 3.11.9"

    # 回读 prep 经主构造点 → environment_info 随 exec_result 落盘非空（消费面闭环）。
    # ⟦T-S8-2-12 换发（2026-10-21）⟧ 原第 4 个位置实参 `{"accuracy": 0.9}` 传给旧形参
    # `metrics`（已随 `T-S8-2-8` 删除）⇒ 位置整体错位，第 5 个字符串被当成
    # `step_reconciliation` 去做 `dict(...)`，实测 `ValueError: dictionary update
    # sequence element #0 has length 1`。改为关键字传 `work_dir`。
    er = execution_module._build_execution_result(
        preps[0], [_run(exit_code=0)],
        execution_module.ExecutionFeedback(
            execution_module.ErrorCategory.NONE, False, "", "", "",
        ),
        work_dir="/tmp/nonexistent-t26",
    )
    assert er["environment_info"].get("key_packages") == "numpy==1.26.0, torch==2.3.0"


def test_cp_2_6_3_env_info_non_dict_tolerated():
    """env_info 非 dict（畸形 payload）→ 空占位容忍，不炸。"""
    msgs = [_prep_tool_message({
        "success": True, "python_exe": "/py", "venv_dir": "/v",
        "install_failed_packages": [], "env_info": "oops-not-a-dict", "error": None,
    })]
    preps = execution_module._rebuild_prep_results_from_messages(msgs)
    assert len(preps) == 1
    assert preps[0].env_info == {}


def test_cp_2_6_3_failed_tool_message_still_filtered(caplog):
    """BUG-S1-03 范式自查：失败前缀 / tool_error ToolMessage 仍被过滤，
    且存在目标 ToolMessage 但零成功记录时打 WARNING（禁静默吞错）。"""
    msgs = [
        ToolMessage(
            content="Error in prepare_environment: boom",
            name=execution_module._PREPARE_TOOL_NAME, tool_call_id="c1",
        ),
        _prep_tool_message(
            {"tool_error": True, "error": "SandboxCreationError: x", "success": False},
            tool_call_id="c2",
        ),
    ]
    with caplog.at_level(logging.WARNING, logger="core.nodes.execution"):
        preps = execution_module._rebuild_prep_results_from_messages(msgs)
    assert preps == []
    assert any(
        execution_module._PREPARE_TOOL_NAME in r.getMessage()
        for r in caplog.records if r.levelno >= logging.WARNING
    ), "存在目标 ToolMessage 但零成功记录必须 WARNING"


# ===========================================================================
# CP-2.6-4 两构造点 4 新键齐全 + 旧 checkpoint 快照防御读通（R-5/R-6）
# ===========================================================================


def test_cp_2_6_4_main_constructor_all_new_keys(monkeypatch, tmp_path):
    """主构造点（_build_execution_result 经 execution() 主路径）：11 键恰为精确集合。"""
    work_dir = tmp_path / "code"
    work_dir.mkdir()
    _patch_agent(monkeypatch, _agent_out(
        _prep(), [_run(exit_code=0, stdout='<METRICS>{"acc": 0.9}</METRICS>')],
    ))
    out = execution(_base_state(code_output_dir=str(work_dir)))
    er = out["execution_result"]

    assert set(er.keys()) == _EXPECTED_RESULT_KEYS
    assert isinstance(er["step_reconciliation"], dict)
    assert isinstance(er["budget_truncated"], bool)
    # ⟦T-S8-2-12 换发⟧ 原 `er["metrics_groups"] == {}`：键已删 ⇒ 改查 `conclusion`。
    # ⚠ 它**不是空 dict**：`_decide_conclusion` 每回合必产五键（无汇报时档位落
    # 「仅代码跑通」）⇒ 精确断言它的键集合（比原来的 "== {}" 更强，不是放宽）。
    # ⟦2026-11-21 批次 6（`T-S8-6-7`）⟧ `conclusion` 顶层**+1 键 `run_ledger`**（台账
    # 明细视图 + 两个代码指纹子键都在它**内部**，顶层只多这一个键）⇒ 五键 → **六键**；
    # 仍是精确集合相等，**没有换成子集判定、也没有放宽**（只换不弱化）。
    assert set(er["conclusion"]) == {
        "level", "goal_checks", "evidence_ledger",
        "level_evidence_ids", "result_blocks", "run_ledger",
    }
    assert er["degraded_credentials"] == []


def test_cp_2_6_4_degraded_path_all_new_keys(monkeypatch):
    """降级路径构造点（work_dir 缺失，不进 sandbox）：4 新键齐全且为空默认。"""
    cnt = _patch_agent(monkeypatch, _agent_out(_prep(), []))
    out = execution(_base_state(code_output_dir=None))
    er = out["execution_result"]

    assert cnt["agent"] == 0, "降级路径不得进 sandbox agent"
    assert er["success"] is False
    assert set(er.keys()) == _EXPECTED_RESULT_KEYS
    assert er["step_reconciliation"] == {}
    assert er["budget_truncated"] is False
    assert er["conclusion"] == {}
    assert er["degraded_credentials"] == []


def test_cp_2_6_4_old_checkpoint_snapshot_defensive_read(monkeypatch):
    """旧 checkpoint 快照（sp3 7 键，无 sp5 新键）经 guard 命中路径复用：
    .get() 防御读通、不炸、不重算（零 sandbox 调用）、原样透传。"""
    old_snapshot = {
        "success": True, "metrics": {"acc": 0.9}, "logs": "", "errors": [],
        "artifacts": [], "runtime_seconds": 1.0, "environment_info": {},
    }
    cnt = _patch_agent(monkeypatch, _agent_out(_prep(), []))
    out = execution(_base_state(
        _dev_loop_route="await_dev_loop_interrupt",
        execution_result=dict(old_snapshot),
    ))

    assert cnt["agent"] == 0, "guard 命中不得重跑 sandbox"
    er = out["execution_result"]
    assert er == old_snapshot, "旧快照原样复用（guard 路径零重算，不补写新键）"
    # 下游消费口径：新键一律 .get() 防御读，旧快照读得到默认语义。
    assert er.get("metrics_groups") is None
    assert (er.get("metrics_groups") or {}) == {}
    assert bool(er.get("budget_truncated")) is False
    assert list(er.get("degraded_credentials") or []) == []
