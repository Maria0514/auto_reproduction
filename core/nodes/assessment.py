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
    _extract_command_str, _locate_field_value, _map_execution_result, _maybe_interrupt_or_return,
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
    from core.nodes.execution import DEV_LOOP_MIN_CALLS_PER_ROUND, MAX_FIX_LOOP_COUNT, NO_METRICS_EARLY_STOP_ROUNDS

    packet = updates["_assessment"]
    count = state.get("fix_loop_count", 0) or 0
    hint = {"experiment": "补跑缺少的实验并重新提取", "extract": "只修复 extract_results.py",
            "mapping": "只补正 step_outputs 完整映射，不运行实验",
            "assessment": "只补交缺失的目标判断或字段核对"}[kind]
    why = hint + " " + json.dumps(rs.clean(detail), ensure_ascii=False)[:1500]
    category = (ErrorCategory.INCOMPLETE_EXECUTION if kind == "experiment"
                else ErrorCategory.NO_VERIFIABLE_OUTPUT)
    feedback = ExecutionFeedback(category, True, why, hint, "")
    # Switching from a repaired extractor to assessment is progress. Keep the
    # global limits, but count consecutive no-progress attempts within a stage.
    recent = (state.get("fix_loop_history") or [])[-NO_METRICS_EARLY_STOP_ROUNDS:]
    stalled = _no_progress_stalled(state, feedback) and all(r.get("fix_strategy")==hint for r in recent)
    if count >= MAX_FIX_LOOP_COUNT or _remaining(state, updates) < DEV_LOOP_MIN_CALLS_PER_ROUND or stalled:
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
    if coverage := packet.get("coverage"):
        remaining = coverage["count"] - sum(len(g["field_ids"]) for g in coverage["reviews"])
        if remaining:
            packet["issues"].append({"reason":f"仍有 {remaining} 个原始数值字段未完成核对",
                                     "path":coverage["index"], "warning":True})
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
    if coverage:
        run["coverage_review"] = coverage["reviews"]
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
    # Evidence numbers can change even when only the extractor was repaired.
    packet.pop("coverage", None)
    packet.pop("overall", None)
    packet["checks"] = {}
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
        if not reader.uncovered and not any(r.get("path") and r["ok"] for r in reader.rows):
            packet["issues"].append({"reason":"缺少可核实的本轮结果"})
        if reader.uncovered:
            pending_index = manifest.with_name("uncovered_fields.jsonl")
            with pending_index.open("x", encoding="utf-8") as stream:
                for field in reader.uncovered:
                    stream.write(json.dumps(rs.clean(field), ensure_ascii=False) + "\n")
            packet["coverage"] = {"index":pending_index.relative_to(root).as_posix(),
                                  "digest":rs.digest(pending_index), "count":len(reader.uncovered),
                                  "reviews":[]}
            result["artifacts"].append(str(pending_index))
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
    if (not rows and not packet.get("coverage")) or _remaining(state, updates) <= 0:
        if rows or packet.get("coverage"):
            packet["issues"].append({"reason":"只读评测预算已耗尽"})
        return _finish(updates, goals, rows)
    updates["_dev_loop_route"] = "assess_results"
    return updates


def _halt(state: GlobalState, updates: Row, detail: str) -> Row:
    """No implicit fallback to a full run if an experiment cannot be reused safely."""
    packet = updates["_assessment"]
    message = rs.clean(detail)[:1500]
    packet.setdefault("issues", []).append({"reason":message})
    packet.update(checks={}, overall={})
    result = updates["execution_result"]
    result.update(success=False, errors=[message])
    packet.pop("actions", None)
    plan = state.get("reproduction_plan")
    goals = (plan.get("expected_results") or []) if plan else []
    return _finish(updates, goals, [], False)


def prepare_run(state: GlobalState, root: Path, plan: Row) -> Row | tuple[dict[int,list[str]], ExecAgentOutput | None]:
    """Validate the submission, then checkpoint a read-only decision before running anything."""
    from core.nodes import resumption as reuse
    from core.nodes.execution import MAX_FIX_LOOP_COUNT

    steps = plan.get("execution_steps") or []
    packet: Row = deepcopy(state.get("_assessment") or {})
    packet.setdefault("issues", [])
    result: Row = deepcopy(dict(state.get("execution_result") or {}) or {
        "success":False, "logs":"", "errors":[], "artifacts":[], "runtime_seconds":0,
        "environment_info":{}, "step_reconciliation":{}, "budget_truncated":False,
        "degraded_credentials":[], "conclusion":{"run_ledger":{"steps":[]}},
    })
    updates: Row = {"_assessment":packet,"execution_result":result,"current_step":"execution"}
    try:
        mapping = reuse.outputs(root, steps, state.get("step_outputs"))
    except (ValueError, OSError, RuntimeError) as exc:
        if _retry(state, updates, "mapping", str(exc)):
            return updates
        return _halt(state, updates, str(exc))
    previous = ((result.get("conclusion") or {}).get("run_ledger") or {})
    if not packet.get("identity"):
        return mapping, None  # First run of this approved plan.
    if packet["identity"] != _identity(state, root, plan):
        return _halt(state, updates, "任务或获批计划发生变化，已停止沿用")
    current = reuse.snapshot(root, steps, mapping)
    submitted = packet.get("actions") if state.get("_dev_loop_route") == "execute_steps" else None
    if submitted is None:
        limit = min(8, _remaining(state, updates))
        if limit < 1:
            return _halt(state, updates, "续跑判断预算不足，未启动实验")
        actions, calls = reuse.propose(state, root, previous, current, limit)
        updates["retry_budget_remaining"] = max(0,state.get("retry_budget_remaining",0)-calls)
        updates["_dev_loop_llm_calls"] = state.get("_dev_loop_llm_calls",0)+calls
    else:
        actions = submitted
    try:
        approved = reuse.validate(actions, current, previous, packet.get("repair",{}))
        if submitted is not None and packet.get("decision_stamp") != _hash(current):
            raise ValueError("续跑方案核验后文件发生变化，请重新判断")
    except ValueError as exc:
        packet.pop("actions", None)
        packet["conflicts"] = rs.clean(str(exc))[:1500]
        count = state.get("fix_loop_count",0) or 0
        if count >= MAX_FIX_LOOP_COUNT or _remaining(state,updates) < 1:
            return _halt(state, updates, "续跑核验未通过，已停止。"+packet["conflicts"])
        updates.update(fix_loop_count=count+1, _dev_loop_route="review_steps")
        return updates
    if submitted is None:
        packet.update(actions=approved, decision_stamp=_hash(current))
        updates["_dev_loop_route"] = "execute_steps"
        return updates
    return mapping, reuse.run(state, root, plan, previous, approved)


def experiment_stamp(root: Path, plan: Row, state: GlobalState) -> str | None:
    if "step_outputs" not in state:
        return _code(root)
    from core.nodes import resumption as reuse
    steps = plan.get("execution_steps") or []
    try:
        mapping = reuse.outputs(root, steps, state["step_outputs"])
        return _hash(reuse.snapshot(root, steps, mapping))
    except (OSError, ValueError, RuntimeError):
        return None


def after_run(state: GlobalState, root: Path, plan: Row, agent: ExecAgentOutput,
              before: dict[str,str], recon: Row, feedback: ExecutionFeedback,
              revoked: Any, exit_ok: bool, degraded: list[str]) -> Row:
    from core.nodes.execution import _persist_round_log

    count = state.get("fix_loop_count", 0) or 0
    ledger = _build_run_ledger(plan.get("execution_steps") or [], agent.run_results,
                                 agent.step_ledger, agent.carryover or {}, revoked, str(root), count)
    if "step_outputs" in state:
        from core.nodes import resumption as reuse
        steps = plan.get("execution_steps") or []
        for step in ledger["steps"]:
            original = steps[step["index"]]
            step["inputs"] = reuse.inputs(root, original, step["declared_outputs"])
            step["plan_command"] = rs.clean(_extract_command_str(original))
            if step["fingerprint"]["missing"]:
                step["ok"] = False
        if state.get("_dev_loop_route") == "execute_steps":
            ledger["step_actions"] = (state.get("_assessment") or {}).get("actions",[])
    if agent.carryover.get("recovered"):
        ledger["recovered_probes"] = agent.carryover["recovered"]
        ledger["recovery_reason"] = "环境探测失败后正式步骤成功，已在同一解释器重新验证导入"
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
    packet["python"] = agent.prep.python_exe if agent.prep else ""
    if not failed:
        carried = {p for step in ledger["steps"] if step.get("origin") == _STEP_ORIGIN_CARRY
                   for p in step.get("declared_outputs", [])}
        packet["sources"] = {p:v for p,v in rs.inventory(root).items() if before.get(p)!=v or p in carried}
        packet["code"] = experiment_stamp(root,plan,state)
    _persist_round_log(str(root), count, agent.prep, agent.run_results)
    if revoked and "step_outputs" in state and all(r.exit_code == 0 for r in agent.run_results):
        from core.nodes.execution import MAX_FIX_LOOP_COUNT
        packet["conflicts"] = f"结算时撤销沿用 {revoked}"
        if count >= MAX_FIX_LOOP_COUNT or _remaining(state, updates) < 1:
            return _halt(state, updates, packet["conflicts"])
        updates.update(fix_loop_count=count+1, _dev_loop_route="review_steps")
        return updates
    if failed:
        packet["issues"].append({"reason":rs.clean(feedback.summary)})
        _finish(updates, goals, [], exit_ok)
        return _maybe_interrupt_or_return(updates, result, feedback, {**state, **updates}, already_committed=False)
    return _export(state, root, goals, updates)


def _pending_fields(root: Path, coverage: Row) -> list[Row]:
    if not coverage:
        return []
    index = rs.safe_file(root, coverage["index"])
    if rs.digest(index) != coverage["digest"]:
        raise ValueError("待核对字段索引指纹不一致")
    done = {i for group in coverage["reviews"] for i in group["field_ids"]}
    with index.open(encoding="utf-8") as stream:
        return [f for line in stream if (f := json.loads(line))["id"] not in done]


def _review_coverage(packet: Row, fields: list[Row], report: Row) -> list[Row]:
    """Resolve model IDs to host-owned locations before requesting any code change."""
    by_id = {f["id"]:f for f in fields}
    omissions = []
    for group in ev.review_fields(fields, report):
        packet["coverage"]["reviews"].append(group)
        if group["status"] in ("元数据", "重复"):
            continue
        paths: dict[str, list[str]] = {}
        for i in group["field_ids"]:
            field = by_id[i]
            paths.setdefault(field["path"], []).append(field["key"])
        for path, keys in paths.items():
            issue = {"path":path, "key":keys, "reason":"确认漏提实验结果" if group["status"] == "漏提"
                     else "无法确认字段是否属于实验结果", "detail":group["reason"]}
            packet["issues"].append(issue)
            if group["status"] == "漏提":
                omissions.append(issue)
    return omissions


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
        if valid and packet["sources"] and packet["code"] and experiment_stamp(root,plan,state)==packet["code"]:
            return _export(state, root, goals, updates)
        return _halt(state, updates, "提取修复时计划、实验输入或原始产物已失效，已停止，未重跑实验")
    try:
        if not valid:
            raise ValueError("获批计划或原始证据发生变化")
        index = rs.safe_file(root, packet["index"])
        if rs.digest(index) != packet["digest"]:
            raise ValueError("证据索引指纹不一致")
        with index.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        # Old indexes can contain extractor-supplied labels. Keep the signed file intact.
        for row in rows:
            row.pop("goal_ids", None)
        fields = _pending_fields(root, packet.get("coverage", {}))
    except (KeyError, OSError, ValueError) as exc:
        packet.update(checks={}, overall={})
        packet["issues"].append({"reason":rs.clean(f"无法恢复本轮证据 {exc}")})
        return _finish(updates, goals, [])
    report, calls = ev.assess(state, goals, packet, rows, min(10, _remaining(state, updates)),
                              uncovered=fields)
    ev.merge(goals, packet, rows, report)
    feedback = ExecutionFeedback(ErrorCategory.NONE, False, "", "", "")
    updates.update(_map_execution_result(updates["execution_result"], feedback, state, react_rounds_used=calls))
    omitted = _review_coverage(packet, fields, report)
    if omitted and _retry(state, updates, "extract", omitted):
        packet["repair"]["fields"] = omitted
        return updates
    missing = ev.pending(goals, packet["checks"])
    reviewed = {i for group in packet.get("coverage", {}).get("reviews", []) for i in group["field_ids"]}
    unreviewed = [f["id"] for f in fields if f["id"] not in reviewed]
    if (missing or unreviewed) and _retry(state, updates, "assessment",
                                         {"goals":missing, "fields":unreviewed}):
        return updates
    return _finish(updates, goals, rows)
