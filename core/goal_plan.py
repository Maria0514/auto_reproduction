"""Approved goal identity and paper references. No model-generated identifiers."""
from __future__ import annotations

import json
import math
from typing import Any, Mapping


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize_goals(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    goals = []
    for i, item in enumerate(items, 1):
        paper = item.get("paper_expectation")
        criteria = item.get("evaluation_criteria")
        desc = text(item.get("description"))
        refs = paper.get("baseline_keys") if isinstance(paper, dict) else []
        claim = paper.get("claim") if isinstance(paper, dict) else paper
        criteria = criteria if isinstance(criteria, dict) else {}
        goals.append({
            "goal_id": f"G{i}", "description": desc,
            "reference": text(item.get("reference")) or None,
            "paper_expectation": {
                "claim": text(claim) or desc,
                "baseline_keys": list(dict.fromkeys(text(k) for k in refs if text(k)))
                if isinstance(refs, list) else [],
            },
            "evaluation_criteria": {
                "comparison": text(criteria.get("comparison")),
                "acceptance": text(criteria.get("acceptance")),
            },
            "deviation_note": text(item.get("deviation_note")) or None,
        })
    return goals


def _has_content(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_has_content(v) for v in value)
    if isinstance(value, dict):
        # Source metadata alone is not a paper result. Older keyed tables
        # without a "value" wrapper are also valid analysis snapshots.
        if "value" in value:
            return _has_content(value["value"])
        return any(_has_content(v) for k,v in value.items() if k not in ("source","conditions","quote"))
    return value is not None and not (isinstance(value, float) and not math.isfinite(value))


def baseline_entry(baselines: Any, key: str) -> tuple[str, Any, str]:
    """Resolve a unique saved record without interpreting the paper's claims."""
    wanted = text(key).casefold()
    if not isinstance(baselines, dict) or not wanted:
        return "", None, "论文分析中未找到该基准"
    hits = [k for k in baselines if text(k).casefold() == wanted]
    if not hits:
        return "", None, "论文分析中未找到该基准"
    if len(hits) > 1:
        return "", None, "论文分析中存在重名基准"
    value = baselines[hits[0]]
    if not _has_content(value):
        return hits[0], None, "论文基准内容为空"
    return hits[0], value, ""


def baseline_value(baselines: Any, key: str) -> Any:
    return baseline_entry(baselines, key)[1]


def baseline_display(value: Any) -> str:
    """Use the same human-readable citation on the approval page and in the report."""
    if not isinstance(value, (dict, list)):
        return str(value)
    labels = {"value":"论文结果", "conditions":"条件", "source":"出处", "quote":"原文"}
    if isinstance(value, dict) and "value" in value:
        return " · ".join(f"{labels.get(k,k)}　{baseline_display(v)}"
                          for k,v in value.items() if v is not None and v != "")
    return json.dumps(value, ensure_ascii=False, default=str)


def structured(plan: Mapping[str, Any]) -> bool:
    goals = plan.get("expected_results")
    return isinstance(goals, list) and any(
        isinstance(g, dict) and g.get("goal_id") and "evaluation_criteria" in g
        for g in goals
    )
