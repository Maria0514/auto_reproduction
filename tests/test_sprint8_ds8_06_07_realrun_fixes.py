"""`D-S8-06` / `D-S8-07` 回归用例（2026-11-30 Maria 裁定，批次 5 真跑暴露）。

现场（`docs/sprint8/test-reports/2026-11-28_t-s8-5-1-realrun-success.md` §3 / §4）：

- **`D-S8-06`**：agent 报舍入值 `0.017`，`summary.json` 里是全精度 `0.0169532`；第③重原来
  只有前缀匹配 ⇒ 判"没找到那个数" ⇒ 21 条物证全灭 ⇒ 档位被压到「仅代码跑通」。
  **新判据（两条并列，任一成立即可）**：①前缀匹配保留；②按所报小数位把文件里的数
  四舍五入后相等即通过。只吸收舍入，不吸收编造（不得改成相对/绝对误差阈值）。
- **`D-S8-07`**：同一份报告里「已完成 6/6 步」与「其后的计划步骤未执行」并存。
  **新判据**：`budget_truncated=True` 但 `unexecuted_steps` 为空时，`reporting.py` 的两处
  渲染点都必须改说中性表述。

本文件覆盖：①前缀匹配仍过 ②舍入通过 ③编造不过 ④整数 / 负数 / 0.0（+ 百分号照旧）
⑤截断警告两态（有 / 无 unexecuted）。零 LLM、零网络、零配额。
"""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from typing import Any, Dict

import pytest

# core/nodes/__init__.py 显式 export 同名 callable 会遮蔽子模块（sp1 已知坑 6），
# 必须 importlib 取模块对象。
execution_module = importlib.import_module("core.nodes.execution")
reporting_module = importlib.import_module("core.nodes.reporting")

_build_evidence_ledger = execution_module._build_evidence_ledger
_value_matches_text = execution_module._value_matches_text
_EV_REASON_VALUE_NOT_IN_FILE = execution_module._EV_REASON_VALUE_NOT_IN_FILE

_RENDER_NOTICES = reporting_module._render_annotation_notices
_RENDER_RECONCILIATION = reporting_module._render_step_reconciliation


# ===========================================================================
# D-S8-06：第③重 = 前缀匹配 ∨ 舍入容差
# ===========================================================================


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    """真产物目录：数值全精度落盘，与真跑现场同形（`0.0169532` / `2.9123`）。"""
    work = tmp_path / "code"
    work.mkdir()
    (work / "summary.json").write_text(
        "{\n"
        '  "one_nn_error_exact_theta0": 0.0169532,\n'
        '  "speedup": 2.9123,\n'
        '  "rounded_int": 16.6,\n'
        '  "delta": -0.00094,\n'
        '  "rate": "12.3%"\n'
        "}\n",
        encoding="utf-8",
    )
    # 单独一份"科学计数法文本"文件：让 0.0 只能走舍入判据（summary.json 里 0.0169532
    # 本身就以 "0.0" 开头，前缀判据会先命中，测不到舍入这一支）。
    (work / "zero.json").write_text('{"tiny": 4e-05}\n', encoding="utf-8")
    return work


def _record(
    work: Path,
    value: str,
    path: str = "summary.json",
    key: str = "one_nn_error_exact_theta0",
) -> Dict[str, Any]:
    """跑一次真链：`_build_evidence_ledger` → 取第一条物证记录。

    ⟦T-S8-7-6 换发（2026-12-06）⟧ 物证从旧形态 `{path, value}` 换成新形态
    `{path, key, value}`：③ 已改为"按 key 取出该字段再比"（`T-S8-7-4`），不写 key 会
    落形态门槛 `KEY_MISSING`，挡在"前缀 / 舍入"两条判据之前 —— 本文件测的就不是
    `D-S8-06` 了。**结论不变，只改构造**：每条用例仍指着它要验的那个字段。
    """
    report = {
        "goal_checks": [
            {
                "description": "1-NN 误差与论文报告同量级",
                "verdict": "印证上了",
                "evidence": [{"path": path, "key": key, "value": value}],
            }
        ]
    }
    ledger, _ = _build_evidence_ledger(report, str(work), [], None)
    assert ledger, "台账必须至少有一条记录"
    return ledger[0]


def test_d_s8_06_prefix_match_is_preserved(work_dir: Path) -> None:
    """判据①：原有前缀匹配**保留**（`0.016` 匹配 `0.0169532`；`2.91` 匹配 `2.9123`）。

    ⚠ 这两个值都**过不了**舍入判据（3 位舍入后是 `0.017` / `2.912`），所以它们能过
    只可能是前缀匹配仍在生效 —— 这正是"不删旧行为"的守门断言。
    """
    assert _record(work_dir, "0.016")["ok"] is True
    assert _record(work_dir, "2.91", key="speedup")["ok"] is True
    # 百分号：文件里的字段文本就是 "12.3%"（字符串），前端匹配只做字面前缀匹配、不认
    # 百分比语义。⟦T-S8-7-6 换发（2026-12-06）⟧ **改的是构造、不是结论**：新形态门槛要求
    # `value` **恰好是一个数**（`12.3%` 会先落 `VALUE_NOT_A_NUMBER`，那就不再是前缀匹配
    # 的用例）⇒ 报数值部分 `12.3`，文件里仍是 `12.3%` ⇒ 前缀匹配照旧命中。
    assert _record(work_dir, "12.3", key="rate")["ok"] is True


def test_d_s8_06_rounding_tolerance_passes(work_dir: Path) -> None:
    """判据②：按所报小数位四舍五入后相等 ⇒ 通过（真跑现场那条 `0.017` vs `0.0169532`）。"""
    record = _record(work_dir, "0.017")
    assert record["ok"] is True
    assert record["reason"] == ""
    # 单点谓词直接覆盖：舍入到 3 位后精确等于 0.017（Decimal 运算，无浮点尾巴）。
    assert _value_matches_text("0.017", "error = 0.0169532") is True
    # 全精度报告值也不受新判据影响。
    assert _record(work_dir, "0.0169532")["ok"] is True


def test_d_s8_06_fabricated_value_still_fails(work_dir: Path) -> None:
    """判据②只吸收舍入、**不吸收编造**：`0.017` vs `0.05` 仍不成立。"""
    record = _record(work_dir, "0.05")
    assert record["ok"] is False
    assert record["reason"] == _EV_REASON_VALUE_NOT_IN_FILE
    # 紧邻但不在舍入区间内的值同样不成立（0.0169532 → 0.017，不是 0.018）。
    assert _record(work_dir, "0.018")["ok"] is False
    # 大跨度编造（把 0.0169532 报成 0.62）必须继续红。
    assert _record(work_dir, "0.62")["ok"] is False


def test_d_s8_06_integer_negative_and_zero_are_covered(work_dir: Path) -> None:
    """④整数 / 负数 / 0.0：按各自小数位处理，且不退化成"任意数都过"。"""
    assert _record(work_dir, "17", key="rounded_int")["ok"] is True
    # 反例：18 与 17 不相等 ⇒ 不通过（"任意数都过"的守门）。
    assert _record(work_dir, "18", key="rounded_int")["ok"] is False
    # 负数：文件 -0.00094 → 舍入到 3 位 = -0.001 ⇒ 通过。
    assert _record(work_dir, "-0.001", key="delta")["ok"] is True
    # 0.0：文件为科学计数法文本 4e-05（前缀 "0.0" 不在文本里）→ 舍入到 1 位 = 0.0 ⇒ 通过。
    assert _record(work_dir, "0.0", path="zero.json", key="tiny")["ok"] is True
    # 反例：同一个 4e-05 报成 0.5 ⇒ 不通过。
    assert _record(work_dir, "0.5", path="zero.json", key="tiny")["ok"] is False


def test_d_s8_06_predicate_stays_single_point() -> None:
    """新判据只许落在单点谓词里：`_verify_evidence` 只调用、不再实现一遍。

    ⟦T-S8-7-6 换发（2026-12-06）⟧ ③ 换参后（`_value_matches_text(value, text)` →
    `_value_matches_text(value, field_text)`）钉串改成**前缀** `"_value_matches_text(value, "`；
    它守的两条实质不变：①③ 的判定仍只落在单点谓词里（调用形状仍以 `value` 起头）；
    ② `Decimal(` / `ROUND_HALF_UP` 不得出现在本函数体。
    """
    source = inspect.getsource(execution_module._verify_evidence)
    assert "_value_matches_text(value, " in source
    assert "Decimal(" not in source
    assert "ROUND_HALF_UP" not in source


# ===========================================================================
# D-S8-07：截断警告以 unexecuted_steps 非空为条件
# ===========================================================================


def _exec_result(recon: Dict[str, Any], *, budget_truncated: bool = True) -> Dict[str, Any]:
    return {
        "step_reconciliation": recon,
        "budget_truncated": budget_truncated,
        "conclusion": {"annotations": []},
    }


def _render_both(exec_result: Dict[str, Any]) -> str:
    """两个渲染点（声明块 + 步骤对账节）的全文，便于做"全文不得出现"的负向断言。"""
    state = {"execution_result": exec_result}
    declaration = _RENDER_NOTICES(
        state, {"annotations": ["incomplete_execution"]}, None
    )
    reconciliation = _RENDER_RECONCILIATION(exec_result)
    return "\n".join(list(declaration) + list(reconciliation))


def test_d_s8_07_truncation_warning_when_steps_remain() -> None:
    """有 unexecuted：旧文案保留（未全部执行完成 + 其后的计划步骤未执行）。"""
    recon = {
        "planned": 6,
        "executed": 4,
        "completed": 4,
        "unexecuted_steps": [
            {"index": 4, "step_name": "训练 BH-SNE"},
            {"index": 5, "step_name": "评测 1-NN 误差"},
        ],
        "extra_commands": [],
        "attribution_unavailable": False,
    }
    text = _render_both(_exec_result(recon))
    assert "计划步骤未全部执行完成（已完成 4/6 步）" in text
    assert "本次执行因轮次预算耗尽被提前截断，其后的计划步骤未执行。" in text
    assert "**执行被截断**" in text
    # 未执行清单如实列出。
    assert "训练 BH-SNE" in text
    assert "评测 1-NN 误差" in text


def test_d_s8_07_no_false_missing_steps_when_all_executed() -> None:
    """无 unexecuted（6/6 全跑完后预算才耗尽）：不得再出现两句缺步断言。"""
    recon = {
        "planned": 6,
        "executed": 6,
        "completed": 6,
        "unexecuted_steps": [],
        "extra_commands": [],
        "attribution_unavailable": False,
    }
    text = _render_both(_exec_result(recon))
    # 🔴 核心负向断言：这两句在现场里与 6/6 直接打架。
    assert "其后的计划步骤未执行" not in text
    assert "计划步骤未全部执行完成" not in text
    assert "未记录到未执行的计划步骤" not in text
    # 中性表述 + 对账数字同时在场，且两处同一口径。
    assert text.count("本轮轮次预算已耗尽，但计划步骤均已执行完毕。") == 2
    assert "已完成 6/6 步" in text
    assert "未执行的计划步骤：无。" in text
    # 措辞不得暗示成功。
    assert "复现成功" not in text


def test_d_s8_07_attribution_unavailable_not_claimed_complete() -> None:
    """`attribution_unavailable=True` + 空 unexecuted：不得说"计划步骤均已执行完毕"。"""
    recon = {
        "planned": 2,
        "executed": 0,
        "completed": 0,
        "unexecuted_steps": [],
        "extra_commands": ["python run_all.py"],
        "attribution_unavailable": True,
    }
    text = _render_both(_exec_result(recon))
    assert "计划步骤均已执行完毕" not in text
    assert "其后的计划步骤未执行" not in text
    assert text.count("本轮轮次预算已耗尽；本次命令归属不可用，不做未执行步骤统计。") == 2
