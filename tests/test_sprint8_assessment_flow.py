"""Offline protocol tests that cross the execution checkpoint boundaries."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from core import goal_evaluation as ev, result_summary as rs
from core.goal_plan import normalize_goals
from core.graph import _route_after_execution
from importlib import import_module

report = import_module("core.nodes.reporting")
ex = import_module("core.nodes.execution")
from sandbox.local_venv import SandboxPrepareResult, SandboxRunResult


@pytest.mark.parametrize("verdicts,expected", [
    ([],None), (["达标"],"复现成功"), (["达标","无法核实"],"部分复现"),
    (["未达标","达标"],"部分复现"), (["未达标"]*2+["达标"],"仅代码跑通"),
    (["未达标"]+["无法核实"]*4,"部分复现"),
])
def test_strict_threshold(verdicts,expected):
    level,stats = ev._ceiling_from_verdicts(verdicts)
    assert len(stats)==7 and level==expected
    assert stats["total"]==len(verdicts) and stats["evaluated"]==bool(verdicts)


def verdict(gid,plan="达标",paper="没印证上",ids=None):
    return {"goal_id":gid, "plan_check":{"verdict":plan,"reason":"按小样本判定","evidence_ids":ids or ["E1"]},
            "paper_check":{"verdict":paper,"reason":"原规模未验证","evidence_ids":["E1"]},
            "discrepancy":"样本范围不同"}


def response(*checks,level="复现成功",ids=("E1",)):
    return {"conclusion_level":level,"conclusion_reason":"按获批方案",
            "goal_checks":list(checks),"level_evidence_ids":list(ids)},1


@pytest.fixture
def flow(tmp_path,monkeypatch):
    goals=normalize_goals([{"description":"结果"+str(i),
        "evaluation_criteria":{"comparison":"样本内","acceptance":"提升"}} for i in (1,2)])
    plan={"expected_results":goals,"execution_steps":[{"command":"python run.py","step_name":"eval"}]}
    state={"reproduction_plan":plan,"code_output_dir":str(tmp_path),"retry_budget_remaining":60}
    cmd=["python","run.py"]
    def experiment(*args):
        raw=tmp_path/"outputs"/"r.json"
        raw.parent.mkdir(exist_ok=True)
        raw.write_text('{"score":0.8}')
        return ex.ExecAgentOutput(SandboxPrepareResult(True,"","python",""),
            [SandboxRunResult(0,"","",1,False,False,cmd)],2,2,[(0,cmd,0)])
    def export(*args):
        file=tmp_path/".s8"/str(exporter.call_count)/"result_summary.json"
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({"schema_version":1,"issues":[],"groups":[
            {"context":{},"source":{"path":"outputs/r.json"},
             "metrics":[{"key":"score","name":"score","unit":"ratio","value":0.8}]}]}))
        return file
    runner,exporter,judge=Mock(side_effect=experiment),Mock(side_effect=export),Mock()
    monkeypatch.setattr(ex,"_run_execution_agent",runner)
    monkeypatch.setattr(rs,"export_results",exporter)
    monkeypatch.setattr(ev,"assess",judge)
    monkeypatch.setattr(ex,"_persist_round_log",Mock())
    def step():
        state.update(ex.execution(state))
        return _route_after_execution(state)
    return state,step,runner,exporter,judge


def test_shared_evidence_on_legacy_checkpoint(flow):
    s, step, runner, exporter, judge = flow
    assert step() == "execution"
    packet = s["_assessment"]
    index = Path(s["code_output_dir"]) / packet["index"]
    row = json.loads(index.read_text(encoding="utf-8"))
    assert "goal_ids" not in row
    index.write_text(json.dumps(dict(row, goal_ids=["G1"])) + "\n", encoding="utf-8")
    packet["digest"] = rs.digest(index)
    judge.return_value = response(verdict("G1"), verdict("G2"))
    assert step() == "reporting"
    assert judge.call_args.args[3] == [row]
    assert rs.digest(index) == packet["digest"]
    checks = s["execution_result"]["conclusion"]["goal_checks"]
    assert [(c["goal_id"], c["plan_check"]["verdict"]) for c in checks] == [
        ("G1", "达标"), ("G2", "达标")]
    assert runner.call_count == exporter.call_count == 1


def test_checkpoint_roundtrip_and_mismatch(flow):
    s,step,runner,exporter,judge=flow
    judge.side_effect=[response(verdict("G2","未达标")),
                       response(verdict("G1","未达标"),verdict("G2"))]
    assert step()=="execution" and s["_dev_loop_route"]=="assess_results"
    assert step()=="execution" and s["_dev_loop_route"]=="retry_assessment"
    assert s["fix_loop_count"]==1
    # Do not permit an unsolicited replacement to change a confirmed judgment.
    assert step()=="reporting"
    assert runner.call_count==exporter.call_count==1
    assert s["retry_budget_remaining"]==56
    result=s["execution_result"]
    c=result["conclusion"]
    assert c["goal_checks_ceiling"]["not_confirmed"]==2
    assert c["level"]=="仅代码跑通" and not result["success"]
    assert [g["goal_id"] for g in c["goal_checks"]]==["G1","G2"]


@pytest.mark.parametrize("plan,paper,level",[
    ("未达标","印证上了","仅代码跑通"),("达标","没印证上","复现成功"),
    ("达标","无法核实","复现成功"),("无法核实","印证上了","部分复现"),
])
def test_plan_only_report(flow,plan,paper,level):
    s,step,_,_,judge=flow
    judge.return_value=response(*(verdict(gid,plan,paper) for gid in ("G1","G2")))
    assert step()=="execution"
    assert step()=="reporting"
    result=s["execution_result"]
    c=result["conclusion"]
    assert c["level"]==level and not result["errors"] and not s["node_errors"]
    assert c["completed_with_mismatch"]==(plan=="未达标")
    md=report._render_report(s,report._determine_report_form(s),None)
    assert plan in md and paper in md and "样本范围不同" in md
    if plan=="未达标":
        assert ev.MISMATCH in md and "含失败环节" not in md


def test_single_experiment_survives_probe_two_export_fixes_and_reassessment(flow,monkeypatch):
    s,step,runner,exporter,judge = flow
    root = Path(s["code_output_dir"])
    s["reproduction_plan"]["execution_steps"][0]["expected_output"] = "outputs/r.json 可由 json.load 解析"
    s["step_outputs"] = [{"step_index":0,"outputs":["outputs/r.json"]}]
    (root/"run.py").write_text("pass")
    original = runner.side_effect
    def probed(*args):
        agent = original(*args)
        probe = ["python","-c","import sklearn; print(sklearn.__version__)"]
        install = ["python","-m","pip","install","scikit-learn"]
        agent.run_results[:0] = [
            SandboxRunResult(1,"","ModuleNotFoundError: No module named 'sklearn'",0,False,False,probe),
            SandboxRunResult(0,"","",0,False,False,install)]
        agent.step_ledger[:0] = [(-1,probe,1),(-1,install,0)]
        return agent
    runner.side_effect = probed
    recheck = Mock(return_value=SandboxRunResult(0,"","",0,False,False,["python","-I","-c","import sklearn"]))
    monkeypatch.setattr(rs,"run_in_venv",recheck)
    valid = exporter.side_effect
    exporter.side_effect = ValueError("修复提取")
    assert step()=="coding" and s["_assessment"]["repair"]["kind"]=="extract"
    assert "ModuleNotFoundError" in s["execution_result"]["logs"]
    assert recheck.call_args.args[1] == ["python","-I","-c","import sklearn"]
    (root/"outputs/extracted").mkdir()
    (root/"outputs/extracted/intermediate.json").write_text('{"copy":0.8}')
    assert step()=="coding"
    (root/"_selftest_extract.py").write_text("pass")
    exporter.side_effect = valid
    judge.side_effect = [response(verdict("G1")),response(verdict("G2"))]
    assert step()=="execution" and step()=="execution" and step()=="reporting"
    assert runner.call_count==1 and exporter.call_count==3 and judge.call_count==2
    ledger = s["execution_result"]["conclusion"]["run_ledger"]
    assert ledger["steps"][0]["declared_outputs"] == ["outputs/r.json"]
    assert ledger["recovered_probes"] == [0]
    assert s["execution_result"]["conclusion"]["level"] == "复现成功"


def test_repair_export_only(flow):
    s,step,runner,exporter,judge=flow
    valid=exporter.side_effect
    exporter.side_effect=ValueError("缺少字段")
    assert step()=="coding"
    assert s["_assessment"]["repair"]["kind"]=="extract"
    exporter.side_effect=valid
    assert step()=="execution"
    assert exporter.call_count==2 and runner.call_count==1
    judge.return_value=response(verdict("G1"),verdict("G2"))
    assert step()=="reporting"


def _extra_output(flow, **values):
    s, _, runner, _, _ = flow
    experiment = runner.side_effect
    def run(*args):
        agent = experiment(*args)
        raw = Path(s["code_output_dir"]) / "outputs/r.json"
        raw.write_text(json.dumps({"score":0.8, **values}))
        return agent
    runner.side_effect = run


def _reviewed(*groups, plan="达标"):
    result, calls = response(verdict("G1",plan), verdict("G2",plan))
    result["coverage_review"] = [{"field_ids":ids,"status":status,"reason":why}
                                 for ids,status,why in groups]
    return result,calls


def test_metadata_duplicate_or_unclear_never_return_to_coding(flow):
    s, step, runner, exporter, judge = flow
    _extra_output(flow, arxiv_id="1301.3342", score_copy=0.8, unknown=22)
    judge.return_value = _reviewed((["U1"],"元数据","论文编号"),
                                   (["U2"],"重复","与 score 同一测量"),
                                   (["U3"],"无法确认","无说明"))
    assert step() == "execution" and step() == "reporting"
    assert [f["key"] for f in judge.call_args.kwargs["uncovered"]] == ["arxiv_id","score_copy","unknown"]
    run = s["execution_result"]["conclusion"]["run_ledger"]
    assert len(run["coverage_review"]) == 3
    assert [i["key"] for i in run["assessment_issues"]] == [["unknown"]]
    assert runner.call_count == exporter.call_count == 1 and not s.get("fix_loop_count")


def test_only_confirmed_omission_repairs_export_and_replaces_prior_verdict(flow):
    s, step, runner, exporter, judge = flow
    _extra_output(flow, arxiv_id="1301.3342", double=1.6)
    judge.return_value = _reviewed((["U1"],"元数据","论文编号"),
                                   (["U2"],"漏提","已保存派生指标"), plan="未达标")
    assert step() == "execution" and step() == "coding"
    repair = s["_assessment"]["repair"]
    assert repair["kind"] == "extract"
    assert repair["fields"] == [{"path":"outputs/r.json","key":["double"],
                                  "reason":"确认漏提实验结果","detail":"已保存派生指标"}]
    original = exporter.side_effect
    def fixed(*args):
        path = original(*args)
        data = json.loads(path.read_text())
        data["groups"][0]["metrics"].append({"key":"double","value":1.6,"unit":"ratio",
            "name":"double","derived":True,"formula":"score*2","inputs":["score"]})
        path.write_text(json.dumps(data))
        return path
    exporter.side_effect = fixed
    judge.return_value = _reviewed((["U1"],"元数据","论文编号"))
    assert step() == "execution" and not s["_assessment"]["checks"]
    assert step() == "reporting"
    assert [f["key"] for f in judge.call_args.kwargs["uncovered"]] == ["arxiv_id"]
    assert s["execution_result"]["conclusion"]["level"] == "复现成功"
    assert runner.call_count == 1 and exporter.call_count == judge.call_count == 2


def test_unknown_conflicting_and_missing_field_reviews_only_request_reassessment(flow):
    s, step, runner, exporter, judge = flow
    _extra_output(flow, a=1,b=2,c=3)
    judge.return_value = _reviewed((["U1","U999"],"漏提","指标"),(["U1","U2"],"元数据","配置"),
                                   (["U3"],"漏提",""))
    assert step() == "execution" and step() == "execution"
    assert s["_dev_loop_route"] == "retry_assessment"
    judge.return_value = _reviewed((["U1","U3"],"元数据","参数"),plan="未达标")
    assert step() == "reporting"
    assert [r["id"] for r in judge.call_args.kwargs["uncovered"]] == ["U1","U3"]
    assert s["execution_result"]["conclusion"]["level"] == "复现成功"
    assert runner.call_count == exporter.call_count == 1


def test_coverage_snapshot_tampering_never_reaches_judge(flow):
    s, step, _, _, judge = flow
    _extra_output(flow, a=1)
    assert step() == "execution"
    path = Path(s["code_output_dir"]) / s["_assessment"]["coverage"]["index"]
    path.write_text("{}")
    assert step() == "reporting" and not judge.called
    assert "指纹不一致" in str(s["execution_result"]["conclusion"]["run_ledger"]["assessment_issues"])


def test_coverage_budget_exhaustion_reports_pending_without_repair(flow):
    s, step, _, _, judge = flow
    _extra_output(flow, a=1)
    s["fix_loop_count"] = ex.MAX_FIX_LOOP_COUNT
    judge.return_value = response(verdict("G1"), verdict("G2"))
    assert step() == "execution" and step() == "reporting"
    issues = s["execution_result"]["conclusion"]["run_ledger"]["assessment_issues"]
    assert any("1 个原始数值字段未完成核对" in i["reason"] for i in issues)


def test_exhaustion_and_missing(flow):
    s,step,_,_,judge=flow
    s["fix_loop_count"]=ex.MAX_FIX_LOOP_COUNT
    judge.return_value=response(verdict("G1","未达标"))
    assert step()=="execution" and step()=="reporting"
    c=s["execution_result"]["conclusion"]
    assert c["level"]=="部分复现"
    assert c["goal_checks_ceiling"]["unverifiable"]==1
    assert c["run_ledger"]["missing_goal_ids"]==["G2"] and len(c["goal_checks"])==1


def test_tamper_does_not_reexecute(flow,tmp_path):
    s,step,runner,exporter,judge=flow
    assert step()=="execution"
    (tmp_path/"outputs"/"r.json").write_text("{}")
    assert step()=="reporting"
    assert runner.call_count==exporter.call_count==1 and not judge.called
    assert s["execution_result"]["conclusion"]["level"]=="仅代码跑通"


@pytest.mark.parametrize("count,failed,missing,level",[
    (5,0,0,"复现成功"),(5,3,0,"仅代码跑通"),(5,2,0,"部分复现"),
    (4,2,0,"部分复现"),(5,0,5,"部分复现"),(5,2,3,"部分复现"),
    (5,0,1,"部分复现"),(0,0,0,"复现成功"),
])
def test_full_denominator_and_ui(flow,monkeypatch,count,failed,missing,level):
    s,step,_,_,judge=flow
    s["_assessment"]={"version":1}
    s["fix_loop_count"]=ex.MAX_FIX_LOOP_COUNT
    plan=s["reproduction_plan"]
    goals=normalize_goals(plan["expected_results"][:1]*count)
    plan["expected_results"]=goals
    judge.return_value=response(*(verdict(g["goal_id"],"未达标" if i<failed else "达标")
                                  for i,g in enumerate(goals[:count-missing])))
    assert step()=="execution" and step()=="reporting"
    c=s["execution_result"]["conclusion"]
    assert c["level"]==level
    assert c["goal_checks_ceiling"]["total"]==count
    assert c["goal_checks_ceiling"]["unverifiable"]==missing
    page=import_module("ui.pages.result_report")
    st=Mock()
    monkeypatch.setattr(page,"st",st)
    page._render_conclusion_card(report._determine_report_form(s),s)
    page._render_metrics_section(s)
    output=str(st.mock_calls)
    assert level in output and "旧版本" not in output
    assert ("缺少评测结果" in output)==bool(missing)
    if c["completed_with_mismatch"]:
        assert ev.MISMATCH in output and "含失败环节" not in output
    if not count:
        assert "未列逐项目标" in output


def test_skipped_experiment(flow):
    s,step,runner,exporter,judge=flow
    experiment=runner.side_effect
    def partial(*args):
        agent=experiment(*args)
        agent.run_results[0].stdout="skipped coil20"
        return agent
    runner.side_effect=partial
    original=exporter.side_effect
    def skipped(*args):
        file=original(*args)
        manifest=json.loads(file.read_text())
        manifest["issues"]=[{"reason":"missing_experiment","detail":"skipped coil20"}]
        file.write_text(json.dumps(manifest))
        return file
    exporter.side_effect=skipped
    assert step()=="coding" and s["_assessment"]["repair"]["kind"]=="experiment"
    assert "coil20" in s["execution_result"]["errors"][0]
    exporter.side_effect=original
    assert step()=="execution" and runner.call_count==2 and not judge.called


@pytest.mark.parametrize("level,ids,expected",[
    ("失败",["E1"],"失败"),("仅代码跑通",["E1"],"仅代码跑通"),
    ("复现成功",["unknown"],"仅代码跑通"),("复现成功",[],"仅代码跑通")])
def test_lower_level_and_no_overall(flow,level,ids,expected):
    s,step,_,_,judge=flow
    judge.return_value=response(verdict("G1"),verdict("G2"),level=level,ids=ids)
    assert step()=="execution" and step()=="reporting"
    assert s["execution_result"]["conclusion"]["level"]==expected


def test_last_round_can_fill_gap(flow):
    s,step,runner,exporter,judge=flow
    s["fix_loop_count"]=ex.MAX_FIX_LOOP_COUNT-1
    judge.side_effect=[response(verdict("G1"),verdict("G1"),verdict("G2"),verdict("G9")),
                       response(verdict("G1"))]
    assert step()=="execution" and step()=="execution"
    assert s["fix_loop_count"]==ex.MAX_FIX_LOOP_COUNT
    assert list(s["_assessment"]["checks"])==["G2"]
    assert step()=="reporting"
    assert s["execution_result"]["conclusion"]["level"]=="复现成功"
    assert runner.call_count==exporter.call_count==1


def test_only_one_call_remaining_after_run(flow):
    s,step,_,_,judge=flow
    s["retry_budget_remaining"]=3
    judge.return_value=response()
    assert step()=="execution" and step()=="reporting"
    assert judge.call_args.args[-1]==1
    assert s["retry_budget_remaining"]==0 and not s.get("fix_loop_count")


def test_readonly_react_without_network(monkeypatch):
    from langchain_core.messages import AIMessage
    llm=Mock()
    llm.bind_tools.return_value=llm
    answer=response(verdict("G1"))[0]
    llm.invoke.side_effect=[
        AIMessage(content="",tool_calls=[{"id":"read","name":"read_evidence","args":{"evidence_id":"E37"}}]),
        AIMessage(content="<result>"+json.dumps(answer)+"</result>"),
    ]
    monkeypatch.setattr(ev,"create_llm",lambda cfg:llm)
    monkeypatch.setattr(ev,"resolve_llm_config",lambda *args:{})
    data={"checks":{},"issues":[],"reconciliation":{}}
    paper = {"id":"E37","metric":"quality","baseline_key":"quality","ok":True,
             "value":{"value":"质量基本不变","source":"图 3"}}
    rows = [{"id":f"E{i}"} for i in range(1,37)] + [paper]
    out,calls=ev.assess({"llm_config_set":{},"reproduction_plan":{}},[{"goal_id":"G1"}],
                        data,rows,5)
    assert out==answer and calls==2, data["issues"]
    context = json.loads(llm.invoke.call_args_list[0].args[0][1].content)
    assert paper not in context["evidence"]["records"]
    assert context["paper_references"] == [{"id":"E37","metric":"quality"}]
    assert json.loads(llm.invoke.call_args_list[1].args[0][-1].content)["records"] == [paper]
    assert [t.name for t in llm.bind_tools.call_args.args[0]]==["read_evidence"]
    reader, = llm.bind_tools.call_args.args[0]
    assert set(reader.args) == {"offset", "evidence_id", "conditions"}
    assert json.loads(reader.invoke({"evidence_id":"E1"}))["records"] == [{"id":"E1"}]


def test_readonly_review_only_accepts_visible_fields(monkeypatch):
    from langchain_core.messages import AIMessage
    llm = Mock()
    llm.bind_tools.return_value = llm
    answer = _reviewed((["U1","U61","U121"],"漏提","未导出"))[0]
    llm.invoke.side_effect = [
        AIMessage(content="",tool_calls=[{"id":"page","name":"read_uncovered","args":{"offset":60}}]),
        AIMessage(content="<result>"+json.dumps(answer)+"</result>"),
    ]
    monkeypatch.setattr(ev,"create_llm",lambda cfg:llm)
    monkeypatch.setattr(ev,"resolve_llm_config",lambda *args:{})
    fields = [{"id":f"U{i}","path":"outputs/a.json","key":str(i),"value":i} for i in range(1,122)]
    data = {"checks":{},"issues":[],"reconciliation":{}}
    out,calls = ev.assess({"llm_config_set":{},"reproduction_plan":{}}, [],data,[],5,uncovered=fields)
    assert calls == 2 and not data["issues"]
    assert ev.review_fields(fields,out)[0]["field_ids"] == ["U1","U61"]
    assert [t.name for t in llm.bind_tools.call_args.args[0]] == ["read_evidence","read_uncovered"]


def test_legacy_missing_and_explicit_empty():
    s={"reproduction_plan":{"expected_results":[{"description":"one"}]}}
    for legacy in ({},{"goal_checks":None}):
        assert len(report._assemble_conclusion(s,{"conclusion":legacy},None)["goal_checks"])==1
    assert not report._assemble_conclusion(s,{"conclusion":{"goal_checks":[]}},None)["goal_checks"]


def test_actual_graph_checkpoint_reenters_read_only(flow):
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from core.state import GlobalState
    s,_,runner,exporter,judge=flow
    judge.side_effect=[response(verdict("G1")),response(verdict("G2"))]
    graph=StateGraph(GlobalState)
    graph.add_node("execution",ex.execution)
    graph.add_edge(START,"execution")
    graph.add_conditional_edges("execution",_route_after_execution,
                                {"execution":"execution","reporting":END})
    app=graph.compile(checkpointer=InMemorySaver(),interrupt_after=["execution"])
    cfg={"configurable":{"thread_id":"sp8-checkpoint"}}
    initial=app.invoke(s,cfg)
    assert initial["_dev_loop_route"]=="assess_results"
    assert app.invoke(None,cfg)["_dev_loop_route"]=="retry_assessment"
    final=app.invoke(None,cfg)
    assert final["execution_result"]["conclusion"]["level"]=="复现成功"
    assert not app.get_state(cfg).next and final["fix_loop_count"]==1
    assert runner.call_count==exporter.call_count==1 and judge.call_count==2


def test_failure_is_still_repairable(flow):
    s,step,runner,exporter,judge=flow
    original=runner.side_effect
    def fail(*args):
        agent=original(*args)
        agent.run_results[0].exit_code=1
        agent.run_results[0].stderr="NameError: foo"
        agent.step_ledger[0]=(0,agent.run_results[0].command,1)
        return agent
    runner.side_effect=fail
    assert step()=="coding"
    assert not exporter.called and not judge.called
    assert s["execution_result"]["conclusion"]["level"]=="失败" and s["node_errors"]


@pytest.mark.parametrize("value",[
    "Average 1-nearest neighbor error about 0.08 across settings.",
    "误差在 1% 至 3% 之间", "增加角度未明显降低质量", [0.01, 0.03], 0,
    {"value":"耗时近似线性增长","conditions":"固定维度","source":"图 3","quote":"linear | trend"},
])
def test_paper_reference_preserves_analysis_and_agent_judgment(flow, value):
    s,step,_,_,judge = flow
    goal = s["reproduction_plan"]["expected_results"][0]
    goal["paper_expectation"]["baseline_keys"] = ["quality"]
    s["paper_analysis"] = {"baseline_results":{"Quality":value}}
    first = verdict("G1",paper="没印证上")
    first["paper_check"]["evidence_ids"] = ["E1","E2"]
    judge.return_value = response(first,verdict("G2"),ids=["E1","E2"])
    assert step()=="execution" and step()=="reporting"
    row = judge.call_args.args[3][-1]
    assert row["ok"] and row["value"] == value and row["baseline_key"]=="Quality"
    conclusion = s["execution_result"]["conclusion"]
    assert conclusion["goal_checks"][0]["paper_check"]["verdict"] == "没印证上"
    assert conclusion["level"] == "复现成功" and conclusion["level_evidence_ids"] == ["E1"]
    md = report._render_report(s,report._determine_report_form(s),None)
    assert "Quality" in md
    if isinstance(value, dict):
        assert all(x in md for x in ("图 3","固定维度","耗时近似线性增长","linear \\| trend"))
    elif isinstance(value, str):
        assert value in md


@pytest.mark.parametrize("baselines,reason",[
    ({"other":"text"},"未找到"), ({"ACC":0,"acc":1},"重名"), ({"acc":" "},"为空"),
    ({"acc":None},"为空"), ({"acc":{"source":"Fig. 3"}},"为空"), ({"acc":[]},"为空")
])
def test_bad_paper_reference_only_limits_paper_check(flow, baselines, reason):
    s,step,runner,exporter,judge = flow
    s["reproduction_plan"]["expected_results"][0]["paper_expectation"]["baseline_keys"] = ["acc"]
    s["paper_analysis"] = {"baseline_results":baselines}
    first = verdict("G1",paper="印证上了")
    first["paper_check"]["evidence_ids"] = ["E1","E2"]
    judge.return_value = response(first,verdict("G2"))
    assert step()=="execution" and step()=="reporting"
    c = s["execution_result"]["conclusion"]
    check = c["goal_checks"][0]
    assert check["paper_check"]["verdict"] == "无法核实" and reason in check["paper_check"]["reason"]
    assert check["plan_check"]["verdict"] == "达标" and c["level"]=="复现成功"
    assert runner.call_count==exporter.call_count==1


def test_independent_verification():
    goal=normalize_goals([{"description":"G","paper_expectation":{"claim":"value","baseline_keys":["acc"]},
                           "evaluation_criteria":{"comparison":"method","acceptance":"trend"}}])[0]
    rows=[{"id":"E1","path":"a","value":"0.2","ok":True},
          {"id":"E2","metric":"acc","value":None,"ok":False}]
    packet={"checks":{},"issues":[]}
    check=verdict("G1",paper="印证上了")
    check["paper_check"]["evidence_ids"].append("E2")
    ev.merge([goal],packet,rows,response(check)[0])
    pair=packet["checks"]["G1"]
    assert pair["plan_check"]["verdict"]=="达标" and pair["paper_check"]["verdict"]=="无法核实"
    check["plan_check"]["evidence_ids"].append("E2")
    packet["checks"]={}
    ev.merge([goal],packet,rows,response(check)[0])
    assert packet["checks"]["G1"]["plan_check"]["verdict"]=="无法核实"
    assert ev.page(rows,evidence_id="E2")["records"]==rows[1:]
    records = {r["id"]:r for r in rows}
    rows[1].update(ok=True, value="0.2", metric="other")
    assert ev.verified(check["paper_check"], goal, records, ev.PAPER)["verdict"] == "无法核实"
    rows[1]["metric"] = "acc"
    assert ev.verified(check["paper_check"], goal, records, ev.PAPER)["verdict"] == "印证上了"
    check["plan_check"]["evidence_ids"] = ["E1", "E999"]
    assert ev.verified(check["plan_check"], goal, records, ev.PLAN)["verdict"] == "无法核实"
