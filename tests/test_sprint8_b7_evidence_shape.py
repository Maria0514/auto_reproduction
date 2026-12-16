"""S8-15 批次 7（`T-S8-7-3` + `T-S8-7-4`）验收用例：提示词双落点 + 形态门槛 + ③ 按 `key` 取值。

覆盖 `AC-S8-35` 的 ①②④⑤⑥ 与 `CP-7.3-1 ~ 3` / `CP-7.4-1 ~ 10`。

⚠ 本文件是**新增**用例（`T-S8-7-3` / `7-4` 的交付证据），**不改动任何既有用例**：
既有 9 文件 / 16 处旧形态构造的换发是 `T-S8-7-6` 的账；`tests/test_sprint8_ds8_06_07_realrun_fixes.py`
第 128-133 行的静态钉串换发是 `T-S8-7-7` 的账（本任务**不换发**，预期红如实登记）。
零 LLM、零网络、零配额：只碰 `execution` 的两个纯函数与临时目录。
"""

from __future__ import annotations

import ast
import importlib
import inspect
import json
import re
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

execution_module = importlib.import_module("core.nodes.execution")

_verify_evidence = execution_module._verify_evidence
_build_evidence_ledger = execution_module._build_evidence_ledger
_decide_conclusion = execution_module._decide_conclusion
_evidence_key = execution_module._evidence_key
_EVIDENCE_ITEM_SCHEMA = execution_module._EVIDENCE_ITEM_SCHEMA

_EV_REASON_VALUE_NOT_A_NUMBER = execution_module._EV_REASON_VALUE_NOT_A_NUMBER
_EV_REASON_KEY_MISSING = execution_module._EV_REASON_KEY_MISSING
_EV_REASON_KEY_NOT_FOUND = execution_module._EV_REASON_KEY_NOT_FOUND
_EV_REASON_KEY_AMBIGUOUS = execution_module._EV_REASON_KEY_AMBIGUOUS
_EV_REASON_KEY_NOT_APPLICABLE = execution_module._EV_REASON_KEY_NOT_APPLICABLE
_EV_REASON_DERIVED_NOT_EVIDENCE = execution_module._EV_REASON_DERIVED_NOT_EVIDENCE
_EV_REASON_VALUE_NOT_IN_FILE = execution_module._EV_REASON_VALUE_NOT_IN_FILE
_EV_REASON_NOT_FOUND = execution_module._EV_REASON_NOT_FOUND
_EV_REASON_UNREADABLE = execution_module._EV_REASON_UNREADABLE
_EV_REASON_OUT_OF_SCOPE = execution_module._EV_REASON_OUT_OF_SCOPE
_EV_REASON_READ_ERROR = execution_module._EV_REASON_READ_ERROR

_SUMMARY_TEXT = """{
  "A": 0.945,
  "B": 0.111,
  "one_nn_error_exact_theta0": 0.0169532,
  "speedup": 2.9123,
  "reported_exact": 0.017,
  "rows": [{"id": "exact", "error": 0.11}, {"id": "exact", "error": 0.22}],
  "checks": {"quality_at_theta0_5": {"absolute_gap": -0.0010000000000000009}}
}
"""


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """真产物目录（与 11-28 现场同形：全精度数 / 嵌套派生字段 / 多行 CSV / 二进制图）。"""
    root = tmp_path_factory.mktemp("b7_evidence_shape")
    (root / "summary.json").write_text(_SUMMARY_TEXT, encoding="utf-8")
    (root / "rows.csv").write_text(
        "method,error\nbh_theta0.5,0.1\nbh_theta0.5,0.2\n", encoding="utf-8"
    )
    (root / "dup.csv").write_text("error,error\n0.1,0.2\n", encoding="utf-8")
    (root / "notes.txt").write_text("error = 0.017\n", encoding="utf-8")
    (root / "figure.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    (root / "bad.json").write_text('{"a": 1', encoding="utf-8")
    (root / "nonutf8.json").write_bytes(b'{"a": "\xff\xfe"}')
    (root / "big.json").write_bytes(
        b"{" + b" " * (execution_module._EVIDENCE_READ_MAX_BYTES - 2) + b"}"
    )
    (root / "subdir").mkdir()
    return root


def _verify(item: Dict[str, Any], work: Path, extra: List[str] | None = None) -> Tuple[bool, str]:
    return _verify_evidence(item, str(work), extra, None)


def _ledger(report: Dict[str, Any], work: Path) -> Tuple[List[Dict[str, Any]], Dict[Any, str]]:
    return _build_evidence_ledger(report, str(work), [], None)


# ===========================================================================
# T-S8-7-3：提示词两处（两种出处各含 key + 三句硬要求）
# ===========================================================================
def test_cp_7_3_1_both_sources_have_key_and_three_sentences() -> None:
    body = execution_module._EXECUTION_SYSTEM_PROMPT_BODY
    # 产物侧：示例已是三键（path / key / value）。
    assert '"path": 产物文件相对路径, "key": 该文件里的字段名' in body
    assert '"value": 该字段的数值（只放一个）' in body
    # 论文值侧：metric + value，且写明 key 不适用（两侧形态仍不对称是刻意的）。
    assert '"metric": 论文分析里的指标名' in body
    assert "论文值没有产物字段可取" in body
    # 三句硬要求逐字存在（`R-S8-35` 的唯一缓解物）。
    assert "一条证据只放一个数" in body
    assert "必须标 `derived` 并写清" in body
    assert "字段名照抄产物里的原文" in body
    assert "取不到就换产物或降级为叙述，不要凑" in body
    # 三条硬要求落在同一个具名小节下，不是散在正文里。
    assert "- 物证的三条硬要求：" in body


def test_cp_7_3_2_zero_paper_level_dynamic_variables() -> None:
    body = execution_module._EXECUTION_SYSTEM_PROMPT_BODY
    # 零论文级动态变量：arXiv 形状串零命中 / 零 f-string / 零 .format 插值。
    assert re.findall(r"\d{4}\.\d{4,5}", body) == []
    source = Path(inspect.getsourcefile(execution_module)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    assignment = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "_EXECUTION_SYSTEM_PROMPT_BODY"
            for target in node.targets
        ):
            assignment = node.value
            break
    assert isinstance(assignment, ast.Constant) and isinstance(assignment.value, str), (
        "主体必须是纯字符串常量（零 f-string / 零 .format 插值）"
    )
    assert assignment.value == body


def test_cp_7_3_3_value_schema_type_stays_string_or_null() -> None:
    """`value` 的类型不得改成 union（strict 子集理由与 PRD §4.15.3① 同源）。"""
    value_schema = _EVIDENCE_ITEM_SCHEMA["properties"]["value"]
    assert value_schema["type"] == ["string", "null"]
    assert "只放一个" in value_schema["description"]
    # 三个新键都不得进 `required`（本任务只碰主体文本，不改 required）。
    required = _EVIDENCE_ITEM_SCHEMA.get("required") or []
    assert not ({"key", "derived", "inputs"} & set(required))


# ===========================================================================
# T-S8-7-4 / AC-S8-35①：正例不误杀
# ===========================================================================
def test_cp_7_4_1_positive_cases_are_not_overkilled(work: Path) -> None:
    assert _verify(
        {"path": "summary.json", "key": "one_nn_error_exact_theta0", "value": "0.017"}, work
    ) == (True, "")
    # 全精度照抄也过（前缀 ∨ 舍入容差都没被取值器破坏）。
    assert _verify(
        {"path": "summary.json", "key": "one_nn_error_exact_theta0", "value": "0.0169532"}, work
    ) == (True, "")
    # 点分路径（中间字段名不带点）：`absolute_gap` 在产物里**确有**（2026-12-06 订正的事实）。
    # ⚠ 11-28 真产物的中间字段名是 `theta0.5_quality_matches_exact`（带点）⇒ 三原子语法
    #    不支持带点的字段名，两份产物这一点不同；见交付报告 §"与文档不符"。
    assert _verify(
        {
            "path": "summary.json",
            "key": "checks.quality_at_theta0_5.absolute_gap",
            "value": "-0.001",
        },
        work,
    ) == (True, "")
    # 下标与 CSV 列名：取值器两类分支都接进 ③ 之后仍通过。
    assert _verify({"path": "rows.csv", "key": "error[0]", "value": "0.1"}, work) == (True, "")


# ===========================================================================
# T-S8-7-4 / AC-S8-35①-b：key 不存在 ⇒ 不成立（本批唯一的牙）
# ===========================================================================
def test_cp_7_4_2_key_not_found_and_value_mismatch(work: Path) -> None:
    # 主构造：字段 C 不存在，0.945 只在字段 A ⇒ 必须不成立。
    ok, reason = _verify({"path": "summary.json", "key": "C", "value": "0.945"}, work)
    assert ok is False
    assert reason == _EV_REASON_KEY_NOT_FOUND
    # 伴生：字段 B 存在、值是 0.111（0.945 对不上）⇒ 不成立，理由不同。
    ok, reason = _verify({"path": "summary.json", "key": "B", "value": "0.945"}, work)
    assert ok is False
    assert reason == _EV_REASON_VALUE_NOT_IN_FILE
    assert _EV_REASON_KEY_NOT_FOUND != _EV_REASON_VALUE_NOT_IN_FILE


# ===========================================================================
# T-S8-7-4 / AC-S8-35②：打包必灭（理由必须是"不是一个数"）
# ===========================================================================
def test_cp_7_4_3_packed_value_is_not_a_number(work: Path) -> None:
    # 11-28 现场形状：一行里塞多个数（其中 0.017 / 0.016 在真产物里确有）。
    packed = "one_nn_error_exact_theta0=0.017, one_nn_error_bh_theta0.5=0.016, absolute_gap=-0.001"
    ok, reason = _verify({"path": "summary.json", "value": packed}, work)
    assert ok is False
    # 文案逐字（架构 §21.4 第 1 条）。
    assert reason == "这条证据不是一个数：一条证据只能是一个字段里的一个数值"
    assert reason == _EV_REASON_VALUE_NOT_A_NUMBER
    # 把打包串换成"每个数都确实在文件里"的版本 ⇒ 仍不得放行，也不得逐个数展开。
    present = "one_nn_error_exact_theta0=0.0169532, speedup=2.9123, absolute_gap=-0.001"
    text = (work / "summary.json").read_text(encoding="utf-8")
    for token in ("0.0169532", "2.9123"):
        assert token in text
    ok, reason = _verify({"path": "summary.json", "value": present}, work)
    assert ok is False and reason == _EV_REASON_VALUE_NOT_A_NUMBER
    # 百分号 / 单位 / 千分位 / 附加文字 / 多行：统统不是"一个数"。
    for bad in ("12.3%", "1,000", "0.017 (论文 0.020)", "0.017\n0.016", "2.91×"):
        ok, reason = _verify({"path": "summary.json", "key": "B", "value": bad}, work)
        assert ok is False, f"{bad!r} 不应通过"
        assert reason == _EV_REASON_VALUE_NOT_A_NUMBER


# ===========================================================================
# T-S8-7-4 / AC-S8-35④：编造值仍不成立
# ===========================================================================
def test_cp_7_4_4_fabricated_value_is_still_rejected(work: Path) -> None:
    ok, reason = _verify(
        {"path": "summary.json", "key": "one_nn_error_exact_theta0", "value": "0.999"}, work
    )
    assert ok is False
    assert reason == _EV_REASON_VALUE_NOT_IN_FILE


# ===========================================================================
# T-S8-7-4 / AC-S8-35⑤：叙述不进核验
# ===========================================================================
def test_cp_7_4_5_narrative_never_enters_verification(work: Path) -> None:
    # 叙述里出现 0.017，但 value 是编造的 0.999 ⇒ 仍按 value 判不成立。
    ok, reason = _verify(
        {
            "path": "summary.json",
            "key": "one_nn_error_exact_theta0",
            "value": "0.999",
            "source_note": "实际读到 0.017（叙述里的数不算证据）",
        },
        work,
    )
    assert ok is False
    assert reason == _EV_REASON_VALUE_NOT_IN_FILE
    # 叙述不新增台账条目。
    report = {
        "goal_checks": [
            {
                "description": "误差 0.017 与论文报告一致",
                "verdict": "印证上了",
                "evidence": [
                    {
                        "path": "summary.json",
                        "key": "one_nn_error_exact_theta0",
                        "value": "0.999",
                        "source_note": "读到 0.017",
                    }
                ],
            }
        ],
        "evidence": [],
    }
    ledger, index = _ledger(report, work)
    assert len(ledger) == 1 and ledger[0]["ok"] is False
    # 只有叙述、没有证据条目 ⇒ 档位不得因叙述里的数字抬升。
    narrative_only = {
        "conclusion_level": "复现成功",
        "goal_checks": [
            {"description": "误差 0.017 达到论文水平", "verdict": "印证上了", "evidence": []}
        ],
        "evidence": [],
    }
    ledger2, index2 = _ledger(narrative_only, work)
    assert ledger2 == [] and index2 == {}
    conclusion = _decide_conclusion(narrative_only, ledger2, index2, True, None)
    assert conclusion["level"] == "仅代码跑通"
    assert conclusion["goal_checks"][0]["verdict"] == "无法核实"
    # 静态：核验与判档两侧都不读 source_note（永不参与判定）。
    assert "source_note" not in inspect.getsource(_verify_evidence)
    assert "source_note" not in inspect.getsource(_decide_conclusion)


# ===========================================================================
# T-S8-7-4 / AC-S8-35⑥：纯定性物证不倒退（value / key 都为空）
# ===========================================================================
def test_cp_7_4_6_pure_qualitative_evidence_still_passes(work: Path) -> None:
    assert _verify({"path": "figure.png"}, work) == (True, "")
    assert _verify({"path": "figure.png", "key": None, "value": None}, work) == (True, "")
    assert _verify({"path": "notes.txt"}, work) == (True, "")
    # 台账里 value 为 None（无数值物证的正路）。
    ledger, index = _ledger({"evidence": [{"path": "figure.png"}]}, work)
    assert ledger and ledger[0]["value"] is None and ledger[0]["ok"] is True
    assert index


# ===========================================================================
# T-S8-7-2 / AC-S8-35③ + CP-7.2-6③：派生条目**不计数、不误杀**（运行期用例）
# ===========================================================================
def test_cp_7_2_6_derived_evidence_is_not_counted_and_does_not_overkill(work: Path) -> None:
    """`AC-S8-35③`：`derived` 与输入字段的承载 —— 派生条目照常入台账、**不进引用索引**。

    这一条把 `CP-7.2-6` 的两半（"不计入" 与 "不误杀"）从 `T-S8-7-2` 的**取证脚本**
    升级为**常驻用例**：派生条目 `ok=true` 也不参与任何计数，而引用它的逐条结论
    **不会**因此被误杀（`evidence_ids` 只收输入条目）。

    🔴 **改判的诱人错法**：把派生条目放进 `index`（"它也是条证据啊"）⇒ 引用它的
    `all()` 立刻变假 ⇒ 一条**如实标注了派生**的诚实汇报反而掉档 ⇒ 与 `AR-S8-22③`
    的取向（奖励诚实、不奖励隐瞒）正相反。
    """
    inputs = [
        {"path": "summary.json", "key": "A", "value": "0.945"},
        {"path": "summary.json", "key": "B", "value": "0.111"},
    ]
    derived = {
        "path": "summary.json",
        "key": "gap",
        "value": "-0.001",
        "derived": True,
        "inputs": [{"path": "summary.json", "key": "A"},
                   {"path": "summary.json", "key": "B"}],
    }
    report = {
        "conclusion_level": "复现成功",
        "goal_checks": [
            {"description": "两个输入字段各自成立", "verdict": "印证上了",
             "evidence": [inputs[0], inputs[1], derived]},
            {"description": "派生差值与预期一致", "verdict": "印证上了", "evidence": [derived]},
        ],
        "evidence": [inputs[0], inputs[1], derived],
    }
    ledger, index = _ledger(report, work)
    by_id = {record["id"]: record for record in ledger}
    assert [record["id"] for record in ledger] == ["E1", "E2", "E3"]
    # ① 派生条目照常入台账、拿到 id；输入各自成条且各自过验 ⇒ 它自己 `ok=True`。
    assert by_id["E3"]["derived"] is True
    assert by_id["E3"]["ok"] is True
    assert by_id["E3"]["inputs"] == [{"path": "summary.json", "key": "A"},
                                     {"path": "summary.json", "key": "B"}]
    # ② 但**不进引用索引** ⇒ 判档侧眼里根本没有它（"不计数"的结构保证，不是靠过滤）。
    assert index.get(_evidence_key(derived)) is None
    assert "E3" not in set(index.values())
    # ③ 不误杀：一条结论同时引用 [输入1, 输入2, 派生] ⇒ `evidence_ids` 只收前两个、仍判印证上了。
    conclusion = _decide_conclusion(report, ledger, index, True, None)
    first, second = conclusion["goal_checks"][0], conclusion["goal_checks"][1]
    assert first["evidence_ids"] == ["E1", "E2"]
    assert first["verdict"] == "印证上了"
    # 只引用派生条目的那条：拿不到 id ⇒ 无法核实（核不了的东西不能算印证上了）。
    assert second["evidence_ids"] == [] and second["verdict"] == "无法核实"
    assert conclusion["level"] == "复现成功", "支撑物证成立却被封顶③压掉 —— 派生的 ok 被计数了"
    # ④ ③ 的前半：**未标 `derived`** 的派生值按普通产物条目走 ③ ⇒ 不成立（文件里没有这个字段）。
    assert _verify({"path": "summary.json", "key": "gap", "value": "-0.001"}, work) == (
        False, _EV_REASON_KEY_NOT_FOUND,
    )
    # ⑤ 标了 `derived` 但输入**未各自独立成条** ⇒ 不成立 + `DERIVED_NOT_EVIDENCE`（不冒充成立）。
    ledger_only_derived, index_only_derived = _ledger({"evidence": [derived]}, work)
    assert ledger_only_derived[0]["ok"] is False
    assert ledger_only_derived[0]["reason"] == _EV_REASON_DERIVED_NOT_EVIDENCE
    assert index_only_derived == {}


# ===========================================================================
# T-S8-7-4 / CP-7.4-7：门槛位置与理由优先级（②后 ③前，不是函数最前）
# ===========================================================================
def test_cp_7_4_7_gate_sits_after_prior_reasons(work: Path) -> None:
    packed = "0.1, 0.2"
    # ① 文件不存在 ⇒ NOT_FOUND（不是"形态不合法"）。
    ok, reason = _verify({"path": "missing.json", "key": "A", "value": packed}, work)
    assert ok is False and reason == _EV_REASON_NOT_FOUND
    # ② 不可读（目录）⇒ UNREADABLE。
    ok, reason = _verify({"path": "subdir", "value": packed}, work)
    assert ok is False and reason == _EV_REASON_UNREADABLE
    # ③ 越界 ⇒ OUT_OF_SCOPE。
    ok, reason = _verify({"path": "../outside.json", "value": packed}, work)
    assert ok is False and reason == _EV_REASON_OUT_OF_SCOPE
    # ④ 命令提及路径不改变形态检查结果。
    ok, reason = _verify(
        {"path": "summary.json", "key": "A", "value": packed},
        work,
        ["python train.py --out summary.json"],
    )
    assert ok is False and reason == _EV_REASON_VALUE_NOT_A_NUMBER
    ok, reason = _verify({"path": "summary.json", "key": "A", "value": packed}, work)
    assert ok is False and reason == _EV_REASON_VALUE_NOT_A_NUMBER


# ===========================================================================
# T-S8-7-4 / CP-7.4-8：六条 reason 各有触发构造
# ===========================================================================
def test_cp_7_4_8_each_reason_has_a_trigger(work: Path) -> None:
    triggers = {
        "VALUE_NOT_A_NUMBER": (
            _EV_REASON_VALUE_NOT_A_NUMBER,
            {"path": "summary.json", "value": "0.1, 0.2"},
        ),
        "KEY_MISSING": (
            _EV_REASON_KEY_MISSING,
            {"path": "summary.json", "value": "0.017"},
        ),
        "KEY_NOT_FOUND": (
            _EV_REASON_KEY_NOT_FOUND,
            {"path": "summary.json", "key": "C", "value": "0.945"},
        ),
        "KEY_AMBIGUOUS": (
            _EV_REASON_KEY_AMBIGUOUS,
            {"path": "summary.json", "key": "rows[id=exact].error", "value": "0.11"},
        ),
        "KEY_NOT_APPLICABLE": (
            _EV_REASON_KEY_NOT_APPLICABLE,
            {"path": "notes.txt", "key": "error", "value": "0.017"},
        ),
    }
    reasons = set()
    for name, (expected, item) in triggers.items():
        ok, reason = _verify(item, work)
        assert ok is False, name
        assert reason == expected, f"{name}: {reason!r}"
        reasons.add(reason)
    # 第六条：派生缺独立输入（第二遍补算，不进验钞）。
    ledger, _ = _ledger(
        {
            "evidence": [
                {
                    "path": "summary.json",
                    "key": "gap",
                    "value": "-0.001",
                    "derived": True,
                    "inputs": [{"path": "summary.json", "key": "absolute_gap"}],
                }
            ]
        },
        work,
    )
    record = next(r for r in ledger if r["derived"])
    assert record["ok"] is False and record["reason"] == _EV_REASON_DERIVED_NOT_EVIDENCE
    reasons.add(record["reason"])
    # 台账记录仍是 9 键、没有 `reason_kind` / 分类枚举（形态不合法只是一条 reason 字符串）。
    assert set(record) == {
        "id", "path", "key", "value", "source_note", "derived", "inputs", "ok", "reason",
    }
    assert "reason_kind" not in record
    assert "reason_kind" not in _EVIDENCE_ITEM_SCHEMA["properties"]
    # 六条文案逐字（架构 §21.4 第 1 条）。
    assert _EV_REASON_VALUE_NOT_A_NUMBER == "这条证据不是一个数：一条证据只能是一个字段里的一个数值"
    assert _EV_REASON_KEY_MISSING == "没写这个数在产物文件里的字段名，无从按字段去取"
    assert _EV_REASON_KEY_NOT_FOUND == "这个文件里没有这个字段"
    assert _EV_REASON_KEY_AMBIGUOUS == "按这个字段名能对上好几处，认不准是哪一处"
    assert _EV_REASON_KEY_NOT_APPLICABLE == "这类产物没有能被确定性定位的字段，取不到数"
    assert _EV_REASON_DERIVED_NOT_EVIDENCE == (
        "派生值不单独充当证据：要写清它由哪几个字段算出来，那几个字段各自作为一条证据"
    )
    # 五条门槛/取值理由 + 派生理由 = 六条，互不合并。
    assert len(reasons) == 6, reasons
    # 重复列名同样落 KEY_AMBIGUOUS（CSV 分支）。
    ok, reason = _verify({"path": "dup.csv", "key": "error[0]", "value": "0.1"}, work)
    assert ok is False and reason == _EV_REASON_KEY_AMBIGUOUS
    # 零新枚举：理由只是模块级字符串常量。
    for name in (
        "_EV_REASON_VALUE_NOT_A_NUMBER",
        "_EV_REASON_KEY_MISSING",
        "_EV_REASON_KEY_NOT_FOUND",
        "_EV_REASON_KEY_AMBIGUOUS",
        "_EV_REASON_KEY_NOT_APPLICABLE",
        "_EV_REASON_DERIVED_NOT_EVIDENCE",
    ):
        assert isinstance(getattr(execution_module, name), str)


# ===========================================================================
def test_extra_command_path_does_not_veto_legacy_evidence(work: Path) -> None:
    extra = ["python -c \"import os; print(os.path.getmtime('summary.json'))\""]
    item = {"path": "summary.json", "key": "A", "value": "0.945"}
    assert _verify(item, work, extra) == (True, "")
    assert not _verify({**item, "value": "0.123"}, work, extra)[0]


# T-S8-7-4 / CP-7.4-9：签名不变 + 函数体不拆 + 静态审查射程
# ===========================================================================
def _tree_of(func: Any) -> ast.Module:
    return ast.parse(textwrap.dedent(inspect.getsource(func)))


def _has_call_attr(tree: ast.Module, attr: str) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == attr
        for node in ast.walk(tree)
    )


def _has_re_sub(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "sub"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "re"
        for node in ast.walk(tree)
    )


def _has_normalization_literal(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.search(r"\[\^a-z0-9\]", node.value)
        for node in ast.walk(tree)
    )


def test_cp_7_4_9_signature_body_and_static_scan_surface() -> None:
    signature = inspect.signature(_verify_evidence)
    assert list(signature.parameters) == [
        "evidence_item",
        "code_output_dir",
        "extra_commands",
        "baseline_results",
    ]
    assert "形态门槛不单独计数" in (_verify_evidence.__doc__ or "")
    source = inspect.getsource(_verify_evidence)
    # 四项产物检查和两项论文原值检查仍在同一个函数体里。
    for reason_name in (
        "_EV_REASON_NOT_FOUND",
        "_EV_REASON_UNREADABLE",
        "_EV_REASON_VALUE_NOT_IN_FILE",
        "_EV_REASON_OUT_OF_SCOPE",
        "_EV_REASON_METRIC_MISSING",
        "_EV_REASON_VALUE_MISMATCH",
    ):
        assert reason_name in source
    # 🔴 静态审查射程 = 两个函数体的并集（取值器不得被搬出审查面）。
    scan = tuple(execution_module._EVIDENCE_VERIFY_SCAN_FUNCTIONS)
    assert set(scan) == {"_verify_evidence", "_locate_field_value"}
    for name in scan:
        tree = _tree_of(getattr(execution_module, name))
        assert not _has_re_sub(tree), f"{name} 出现归一化模糊匹配 re.sub"
        assert not _has_normalization_literal(tree), f"{name} 出现 [^a-z0-9]"
        # 不得有"拆字符串 / 全文找数 / 形态不对退回旧逻辑"的解析兜底。
        assert not _has_call_attr(tree, "split"), f"{name} 出现 .split(...) 解析兜底"
    # 谓词仍是单点：③ 只调用它、不在本处再实现一遍。
    assert "_value_matches_text(value, field_text)" in source
    assert "Decimal(" not in source
    assert "ROUND_HALF_UP" not in source


# ===========================================================================
# T-S8-7-4 / CP-7.4-10：读不全 / 解不开 ⇒ 不成立 + READ_ERROR
# ===========================================================================
def test_cp_7_4_10_read_errors_are_explicit(work: Path) -> None:
    # ① 疑似截断（>= 2 MB）⇒ READ_ERROR（不是"没这个字段"、也不是"值不对"）。
    ok, reason = _verify({"path": "big.json", "key": "a", "value": "1"}, work)
    assert ok is False and reason == _EV_REASON_READ_ERROR
    # ② 非法 UTF-8。
    ok, reason = _verify({"path": "nonutf8.json", "key": "a", "value": "1"}, work)
    assert ok is False and reason == _EV_REASON_READ_ERROR
    # ③ 坏 JSON —— 不做部分解析。
    ok, reason = _verify({"path": "bad.json", "key": "a", "value": "1"}, work)
    assert ok is False and reason == _EV_REASON_READ_ERROR
    # ③ 坏 CSV：字段长度超过 csv 模块上限 ⇒ 解析器报错，必须 READ_ERROR（不做部分解析）。
    bad_csv = work / "bad.csv"
    bad_csv.write_text("error\n" + "x" * 200_000 + "\n", encoding="utf-8")
    ok, reason = _verify({"path": "bad.csv", "key": "error[0]", "value": "1"}, work)
    assert ok is False and reason == _EV_REASON_READ_ERROR
