"""Execution transitions for approved numbered goals. Checkpoint before each read-only pass."""
from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from core.nodes.execution import (
    _CODE_FINGERPRINT_EXCLUDE_DIRS, _STEP_ORIGIN_CARRY,
    ErrorCategory, ExecAgentOutput, ExecutionFeedback, _append_fix_record,
    _build_execution_result, _build_run_ledger, _completion_insufficient, _decide_conclusion,
    _locate_field_value, _map_execution_result, _maybe_interrupt_or_return,
    _no_progress_stalled,
)
from core import goal_evaluation as ev
from core import result_summary as rs
from core.errors import SandboxCreationError
from core.result_summary import Row
from core.state import GlobalState

READ_ONLY = {"assess_results", "retry_assessment"}


def _hash(obj: Any) -> str:
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hashlib.sha256(data).hexdigest()


def _identity(state: GlobalState, root: Path, plan: Row) -> str:
    return _hash([str(root), state.get("paper_analysis"), plan])


def _code(root: Path) -> str | None:
    """An export repair may replace the exporter but must not change the experiment."""
    files = {}
    try:
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d.casefold() not in _CODE_FINGERPRINT_EXCLUDE_DIRS
                       and d not in (".s8", "exec_logs") and not (Path(folder)/d).is_symlink()]
            for name in names:
                rel = (Path(folder)/name).relative_to(root).as_posix()
                if rel == "extract_results.py" or Path(name).suffix.lower() not in {
                    ".py", ".yaml", ".yml", ".toml", ".ini", ".json", ".cfg", ".sh", ".txt"
                }:
                    continue
                files[rel] = rs.digest(rs.safe_file(root, rel))
        return _hash(files)
    except (ValueError, OSError):
        return None


def _remaining(state: GlobalState, updates: Row) -> int:
    from core.nodes.execution import MAX_DEV_LOOP_LLM_CALLS

    return min(updates.get("retry_budget_remaining", state.get("retry_budget_remaining", 0)),
               MAX_DEV_LOOP_LLM_CALLS - updates.get("_dev_loop_llm_calls", state.get("_dev_loop_llm_calls", 0)))


def _retry(state: GlobalState, updates: Row, kind: str, detail: Any) -> bool:
    # Use the same live limits as the command repair path, including per-run overrides.
    from core.nodes.execution import DEV_LOOP_MIN_CALLS_PER_ROUND, MAX_FIX_LOOP_COUNT

    packet = updates["_assessment"]
    count = state.get("fix_loop_count", 0) or 0
    hint = {"experiment": "补跑缺少的实验并重新提取", "extract": "只修复 extract_results.py",
            "assessment": "只补交缺失的目标判断"}[kind]
    why = hint + " " + json.dumps(rs.clean(detail), ensure_ascii=False)[:1500]
    category = (ErrorCategory.INCOMPLETE_EXECUTION if kind == "experiment"
                else ErrorCategory.NO_VERIFIABLE_OUTPUT)
    feedback = ExecutionFeedback(category, True, why, hint, "")
    if (count >= MAX_FIX_LOOP_COUNT or _remaining(state, updates) < DEV_LOOP_MIN_CALLS_PER_ROUND
            or _no_progress_stalled(state, feedback)):
        packet["issues"].append({"reason": "修复预算或早停条件已触发，仍有缺项", "detail": why})
        return False
    updates["fix_loop_count"] = count + 1
    updates["fix_loop_history"] = _append_fix_record(state, count + 1, feedback)
    if kind == "assessment":
        updates["_dev_loop_route"] = "retry_assessment"
    else:
        packet["repair"] = {"kind": kind, "detail": why}
        updates["execution_result"]["errors"] = [f"[error_category={category.value}] {why}"]
        updates["_dev_loop_route"] = "retry_coding"
    return True


def _finish(updates: Row, goals: list[Row], rows: list[Row], exit_ok: bool = True) -> Row:
    packet = updates["_assessment"]
    result = updates["execution_result"]
    recon = result["step_reconciliation"]
    checks = packet["checks"]
    ordered = [checks[g["goal_id"]] for g in goals if g["goal_id"] in checks]
    _, stats = ev._ceiling_from_verdicts(ev.aligned(goals, checks))
    overall = packet.get("overall", {})
    ids = overall.get("level_evidence_ids", [])
    blocks = ev.result_blocks(rows)
    used = set(ids)
    for item in ordered:
        for key in ("paper_check", "plan_check"):
            used.update(item[key]["evidence_ids"])
    for block in blocks:
        used.update(block["evidence_ids"])
    ledger = [r for r in rows if r["id"] in used or not r["ok"]]
    conclusion = _decide_conclusion(
        {"conclusion_level": overall["conclusion_level"]} if overall else {},
        ledger, {}, exit_ok, recon,
        assessment={"checks": ordered, "ids": ids, "ceiling": stats},
    )
    gaps = [issue for issue in packet["issues"] if not issue.get("resolved")]
    mismatch = (stats["reason"] == "majority_not_confirmed" and not stats["unverifiable"]
                and conclusion["level"] == "仅代码跑通" and exit_ok and not gaps
                and recon.get("completed", 0) > 0 and not recon.get("attribution_unavailable")
                and not _completion_insufficient(recon) and not result["budget_truncated"]
                and any(r["id"] in ids and r.get("path") and r["ok"] for r in ledger))
    run = result["conclusion"]["run_ledger"]
    run["assessment_issues"] = packet["issues"]
    run["missing_goal_ids"] = ev.pending(goals, checks)
    if overall.get("conclusion_level") == conclusion["level"]:
        run["assessment_summary"] = overall.get("conclusion_reason", "")
    conclusion.update(run_ledger=run, goal_checks_ceiling=stats, result_blocks=blocks,
                      completed_with_mismatch=mismatch)
    result.update(conclusion=conclusion, success=conclusion["level"] in ev.LEVELS[:2])
    packet.pop("repair", None)
    updates["_dev_loop_route"] = None
    return updates


def _export(state: GlobalState, root: Path, goals: list[Row], updates: Row) -> Row:
    packet = updates["_assessment"]
    result = updates["execution_result"]
    packet.pop("repair", None)
    packet.pop("index", None)
    packet["issues"] = [] if goals else [{"reason":"获批方案未列逐项目标", "warning":True}]
    result["errors"] = []
    rows: list[Row] = []
    try:
        manifest = rs.export_results(root, packet["python"])
        reader = rs.EvidenceReader(root, packet["sources"], packet["reconciliation"].get("extra_commands") or [],
                                   goals, _locate_field_value)
        analysis: Any = state.get("paper_analysis") or {}
        reader.read(manifest, goals, analysis.get("baseline_results") or {})
        for issue in rs.clean(reader.issues):
            if issue.get("reason") == "missing_experiment":
                detail = issue.get("detail")
                if not isinstance(detail, str) or not detail.strip() or detail not in result["logs"]:
                    issue.update(reason="未能从运行日志确认漏跑", warning=True)
            packet["issues"].append(issue)
        if not any(r.get("path") and r["ok"] for r in reader.rows):
            packet["issues"].append({"reason":"缺少可核实的本轮结果"})
        index = manifest.with_name("verified_evidence.jsonl")
        with index.open("x", encoding="utf-8") as stream:
            for row in reader.rows:
                stream.write(json.dumps(rs.clean(row), ensure_ascii=False) + "\n")
        packet["index"] = index.relative_to(root).as_posix()
        packet["digest"] = rs.digest(index)
        rows = rs.clean(reader.rows)
        result["artifacts"].extend([str(manifest), str(index)])
        export_log = manifest.with_name("extract.log")
        if export_log.is_file():
            result["artifacts"].append(str(export_log))
    except (OSError, ValueError, TypeError, RuntimeError, SandboxCreationError) as exc:
        packet["issues"].append({"reason": rs.clean(f"提取或核验失败 {exc}")[:800]})
    problems = [x for x in packet["issues"] if not x.get("warning")]
    if problems:
        skipped = any(i.get("reason") == "missing_experiment" for i in problems)
        if _retry(state, updates, "experiment" if skipped else "extract", problems):
            return updates
    if not rows or _remaining(state, updates) <= 0:
        if rows:
            packet["issues"].append({"reason":"只读评测预算已耗尽"})
        return _finish(updates, goals, rows)
    updates["_dev_loop_route"] = "assess_results"
    return updates


def after_run(state: GlobalState, root: Path, plan: Row, agent: ExecAgentOutput,
              before: dict[str,str], recon: Row, feedback: ExecutionFeedback,
              revoked: Any, exit_ok: bool, degraded: list[str]) -> Row:
    from core.nodes.execution import _persist_round_log

    count = state.get("fix_loop_count", 0) or 0
    ledger = _build_run_ledger(plan.get("execution_steps") or [], agent.run_results,
                                 agent.step_ledger, agent.carryover or {}, revoked, str(root), count)
    result = _build_execution_result(agent.prep, agent.run_results, feedback, str(root),
        step_reconciliation=recon, degraded_credentials=degraded, budget_truncated=agent.budget_truncated,
        conclusion={"run_ledger":ledger})
    failed = not exit_ok or feedback.category != ErrorCategory.NONE
    if not failed:
        result["errors"] = []
    updates = _map_execution_result(result, feedback, state, react_rounds_used=agent.rounds_used)
    goals = plan.get("expected_results") or []
    packet: Row = {"version":1, "identity":_identity(state,root,plan), "issues":[], "checks":{},
                   "reconciliation":recon, "audit":rs.clean((agent.report or {}).get("summary", ""))}
    updates["_assessment"] = packet
    if not failed:
        carried = {p for step in ledger["steps"] if step.get("origin") == _STEP_ORIGIN_CARRY
                   for p in step.get("declared_outputs", [])}
        packet["sources"] = {p:v for p,v in rs.inventory(root).items() if before.get(p)!=v or p in carried}
        packet["python"] = agent.prep.python_exe if agent.prep else ""
        packet["code"] = _code(root)
    _persist_round_log(str(root), count, agent.prep, agent.run_results)
    if failed:
        packet["issues"].append({"reason":rs.clean(feedback.summary)})
        _finish(updates, goals, [], exit_ok)
        return _maybe_interrupt_or_return(updates, result, feedback, {**state, **updates}, already_committed=False)
    return _export(state, root, goals, updates)


def resume(state: GlobalState, root: Path, plan: Row) -> Row | None:
    saved = state.get("_assessment") or {}
    read_only = state.get("_dev_loop_route") in READ_ONLY
    if not read_only and saved.get("repair", {}).get("kind") != "extract":
        return None
    packet = deepcopy(saved)
    goals = plan.get("expected_results") or []
    updates: Row = {"_assessment":packet, "execution_result":deepcopy(state["execution_result"]),
                    "current_step":"execution"}
    current = rs.inventory(root)
    valid = packet.get("identity") == _identity(state, root, plan) and all(
        current.get(path)==stamp for path,stamp in packet["sources"].items())
    if not read_only:
        if valid and packet["sources"] and packet["code"] and _code(root)==packet["code"]:
            return _export(state, root, goals, updates)
        return None
    try:
        if not valid:
            raise ValueError("获批计划或原始证据发生变化")
        index = rs.safe_file(root, packet["index"])
        if rs.digest(index) != packet["digest"]:
            raise ValueError("证据索引指纹不一致")
        with index.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
    except (KeyError, OSError, ValueError) as exc:
        packet.update(checks={}, overall={})
        packet["issues"].append({"reason":rs.clean(f"无法恢复本轮证据 {exc}")})
        return _finish(updates, goals, [])
    report, calls = ev.assess(state, goals, packet, rows, min(10, _remaining(state, updates)))
    ev.merge(goals, packet, rows, report)
    feedback = ExecutionFeedback(ErrorCategory.NONE, False, "", "", "")
    updates.update(_map_execution_result(updates["execution_result"], feedback, state, react_rounds_used=calls))
    missing = ev.pending(goals, packet["checks"])
    if missing and _retry(state, updates, "assessment", missing):
        return updates
    return _finish(updates, goals, rows)
