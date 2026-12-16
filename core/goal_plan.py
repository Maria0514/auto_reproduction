"""Approved goal identity and paper references. No model-generated identifiers."""
from __future__ import annotations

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


def baseline_value(baselines: Any, key: str) -> Any:
    if not isinstance(baselines, dict):
        return None
    hits = [v for k, v in baselines.items() if text(k).casefold() == key.strip().casefold()]
    return hits[0] if len(hits) == 1 else None


def structured(plan: Mapping[str, Any]) -> bool:
    goals = plan.get("expected_results")
    return isinstance(goals, list) and any(
        isinstance(g, dict) and g.get("goal_id") and "evaluation_criteria" in g
        for g in goals
    )
