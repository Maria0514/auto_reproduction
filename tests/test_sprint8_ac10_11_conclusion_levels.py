"""AC-S8-10 / AC-S8-11 的**独立正式用例**（S8 批次 4 补，原先是"靠四档族间接覆盖"）。

原缺口（`docs/sprint8/handoff.md` §3 的 🔶 两行）：
- **AC-S8-10**「部分复现档可达：三条预期印证两条 → 判『部分复现』，**与"一条都没印证"结果不同**」；
- **AC-S8-11**「无对照组的定量论文可达最高档：单组实验、无对照结构、达标线为『与论文报告对上』→ 可判『复现成功』」。

这两条守的是**四档判定的可达性**（治病②③：只有"全对/全错"两档可用），
原先只能在四档族的构造用例里间接看到。本文件把它们立成**独立正式用例**：
前半段用**真的产物文件 + 真的七重验钞**跑一遍 `_build_evidence_ledger` + `_decide_conclusion`，
后半段用**只改一处**的对照构造证明"两条不同的预期会判出不同的档"。

零 LLM、零网络、零配额：只碰 `execution` 的两个纯函数与临时目录。

⟦T-S8-7-6 换发（2026-12-06）⟧ **结论不变，只换构造**：`AC-S8-10` / `AC-S8-11` 的验收
用例原先用旧形态物证 `{path, value}`；新契约下 ③ 按 `key` 取值（`T-S8-7-4`），不写
`key` 会落形态门槛 `KEY_MISSING` ⇒ 正向构造也判「仅代码跑通」，两条 AC 的档位可达性
就测不出来了。8 处物证**逐处补 `key: "top1_acc"`**（指向 `summary.json` 里真实存在的
那个字段）：正向构造仍过验、反向构造仍因"文件不存在"（`NOT_FOUND`）/ "值对不上"
（`VALUE_NOT_IN_FILE`）不成立。**`==` 仍是 `==`，没有任何断言被放宽。**
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

execution_module = importlib.import_module("core.nodes.execution")
_build_evidence_ledger = execution_module._build_evidence_ledger
_decide_conclusion = execution_module._decide_conclusion

LEVEL_SUCCESS = execution_module._LEVEL_SUCCESS
LEVEL_PARTIAL = execution_module._LEVEL_PARTIAL
LEVEL_CODE_ONLY = execution_module._LEVEL_CODE_ONLY

#: 计划"全部步骤都跑完"的对账快照（封顶②不触发）。
RECON_COMPLETE: Dict[str, Any] = {
    "planned": 2,
    "executed": 2,
    "completed": 2,
    "unexecuted_steps": [],
    "extra_commands": [],
    "attribution_unavailable": False,
}


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    """真产物目录：`summary.json` 里写着本次实测值（七重验钞要能读到它）。"""
    work = tmp_path / "code"
    work.mkdir()
    (work / "summary.json").write_text(
        json.dumps({"top1_acc": 0.945, "dataset": "single-group"}), encoding="utf-8",
    )
    return work


def _judge(report: Dict[str, Any], work: Path, baseline: Dict[str, Any]) -> Tuple[Dict[str, Any], list]:
    """跑一次真链：建台账（含七重验钞）→ 四档判定。返回 (conclusion, ledger)。"""
    ledger, index = _build_evidence_ledger(report, str(work), [], baseline)
    conclusion = _decide_conclusion(report, ledger, index, True, RECON_COMPLETE)
    return conclusion, ledger


# ===========================================================================
# AC-S8-10：部分复现档**可达**，且与"一条都没印证"判出**不同**的结果
# ===========================================================================
def test_ac_s8_10_partial_level_is_reachable_when_two_of_three_hold(work_dir: Path) -> None:
    """三条预期印证两条 ⇒ 判**部分复现**（不是"全对才成功、否则失败"的二值）。"""
    report = {
        "conclusion_level": LEVEL_PARTIAL,
        "goal_checks": [
            {"description": "top-1 准确率与论文报告的 94.5% 对上", "verdict": "印证上了",
             "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.945"}]},
            {"description": "单组实验下复现脚本可完整跑通", "verdict": "印证上了",
             "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.945"}]},
            {"description": "在第二个数据集上同样成立", "verdict": "无法核实", "evidence": []},
        ],
        # 支撑**档位本身**的物证（封顶③ 的唯一输入）
        "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.945"}],
    }
    conclusion, ledger = _judge(report, work_dir, {"top1_acc": 0.945})

    assert ledger and ledger[0]["ok"] is True, "前提：真产物文件必须过验钞"
    assert conclusion["level"] == LEVEL_PARTIAL, (
        f"两条预期印证上了却判不出「部分复现」（实得 {conclusion['level']!r}）—— 病② 复发"
    )
    verdicts = [c["verdict"] for c in conclusion["goal_checks"]]
    assert verdicts.count("印证上了") == 2 and verdicts.count("无法核实") == 1


def test_ac_s8_10_no_confirmation_falls_to_code_only_and_differs(work_dir: Path) -> None:
    """对照组：**一条都印证不上** ⇒ 落「仅代码跑通」，且与上一条**判出不同档**。

    只改一处：支撑档位的物证换成一个**不存在的文件**（⇒ 封顶③ 命中）。
    这证明"部分复现"不是"只要 agent 这么说就给"——**物证不成立照样压档**。
    """
    report = {
        "conclusion_level": LEVEL_PARTIAL,
        "goal_checks": [
            {"description": "top-1 准确率与论文报告的 94.5% 对上", "verdict": "无法核实",
             "evidence": []},
            {"description": "单组实验下复现脚本可完整跑通", "verdict": "无法核实", "evidence": []},
            {"description": "在第二个数据集上同样成立", "verdict": "无法核实", "evidence": []},
        ],
        # 反向构造：只换"物证指向的文件"（不存在）⇒ NOT_FOUND ⇒ 封顶③；`key` 仍写真实的
        # 字段名（反向性由"文件不存在"承担，不靠"字段名也不存在"取巧）。
        "evidence": [{"path": "nonexistent/summary.json", "key": "top1_acc", "value": "0.945"}],
    }
    conclusion, ledger = _judge(report, work_dir, {"top1_acc": 0.945})

    assert all(record["ok"] is False for record in ledger), "前提：这份物证应当一条都过不了验钞"
    assert conclusion["level"] == LEVEL_CODE_ONLY, (
        f"物证全不成立却仍判 {conclusion['level']!r} —— 封顶③ 失效"
    )
    assert conclusion["level"] != LEVEL_PARTIAL, "AC-S8-10 要求这两条构造判出**不同**的档"


# ===========================================================================
# AC-S8-11：无对照组的定量论文**可达最高档**
# ===========================================================================
def test_ac_s8_11_single_group_without_control_can_reach_top_level(work_dir: Path) -> None:
    """单组实验、无对照结构、达标线 = "与论文报告值对上" ⇒ 判**复现成功**。

    这是"病③（照着某类论文设计，另一类结构性拿不到高档）"的直接反例：
    判据里**没有"必须与 baseline 比较"这一条**，所以没有对照组的论文也能拿最高档。
    """
    report = {
        "conclusion_level": LEVEL_SUCCESS,
        "goal_checks": [
            {"description": "本次 top-1 准确率 94.5% 与论文报告值一致", "verdict": "印证上了",
             "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.945"}]},
        ],
        # 档位物证：同一个文件、同一个数值（七重验钞逐重通过才会 ok=True）
        "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.945"}],
    }
    conclusion, ledger = _judge(report, work_dir, {"top1_acc": 0.945})

    assert ledger and ledger[0]["ok"] is True
    assert conclusion["level"] == LEVEL_SUCCESS, (
        f"单组无对照的定量论文被判成 {conclusion['level']!r} —— 病③ 复发"
    )
    assert conclusion["goal_checks"][0]["verdict"] == "印证上了"


def test_ac_s8_11_same_paper_loses_top_level_when_value_does_not_match(
    work_dir: Path,
) -> None:
    """对照组：**同一条达标线、只把验收值改坏** ⇒ 物证过不了验钞 ⇒ 封顶③ 压到「仅代码跑通」。

    这一条防的是"AC-S8-11 变成'单组论文一律给最高档'"的假绿：
    可达性必须**有条件**，条件就是物证真的对得上。
    """
    report = {
        "conclusion_level": LEVEL_SUCCESS,
        "goal_checks": [
            {"description": "本次 top-1 准确率 94.5% 与论文报告值一致", "verdict": "印证上了",
             "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.123"}]},
        ],
        "evidence": [{"path": "summary.json", "key": "top1_acc", "value": "0.123"}],
    }
    conclusion, ledger = _judge(report, work_dir, {"top1_acc": 0.945})

    assert all(record["ok"] is False for record in ledger)
    assert conclusion["level"] == LEVEL_CODE_ONLY, (
        f"数值对不上却仍判 {conclusion['level']!r} —— 封顶③ 失效"
    )
