"""SP8 per-step reuse. No network, generated experiments or paid models."""
import json
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from core import result_summary as rs
from core.goal_plan import normalize_goals
from core.graph import _route_after_execution
from core.nodes import resumption as reuse
from sandbox.local_venv import SandboxPrepareResult, SandboxRunResult

ex = import_module("core.nodes.execution")
coding = import_module("core.nodes.coding")


def rr(argv, code=0, stderr=""):
    return SandboxRunResult(code, "", stderr, 0, False, False, argv)


def actions(*run):
    return [{"step_index":i,"action":"run" if i in run else "reuse","reason":"checked"} for i in range(5)]


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root/"outputs").mkdir()
    (root/"helper.py").write_text("value=1")
    steps, mapping = [], []
    for i in range(5):
        (root/f"run{i}.py").write_text("import helper" if i==1 else "pass")
        steps.append({"command":f"python run{i}.py","expected_output":"readable by json.load"})
        mapping.append({"step_index":i,"outputs":[f"outputs/v{i}.json"]})
    plan = {"expected_results":normalize_goals([{"description":"ok"}]),"execution_steps":steps}
    s = {"reproduction_plan":plan,"code_output_dir":str(root),"retry_budget_remaining":90,
         "step_outputs":mapping,"_assessment":{"version":1}}
    prep = SandboxPrepareResult(True,"","python","")
    def perform(argv):
        i = int(argv[1][3])
        (root/f"outputs/v{i}.json").write_text(json.dumps({"score":i}))
        return rr(argv)
    def initial(*args):
        runs = [perform(["python", f"run{i}.py"]) for i in range(5)]
        return ex.ExecAgentOutput(prep,runs,2,2,[(i,r.command,0) for i,r in enumerate(runs)])
    def export(*args):
        manifest = root/".s8"/str(exporter.call_count)/"result_summary.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"schema_version":1,"groups":[{"context":{},
            "source":{"path":item["outputs"][0]},
            "metrics":[{"name":"score","key":"score","unit":"n","value":item["step_index"]}]}
            for item in mapping],"issues":[]}))
        return manifest
    execute = Mock(side_effect=initial)
    proposer = Mock(return_value=(actions(1),1))
    exporter = Mock(side_effect=export)
    run = Mock(side_effect=lambda step, python, wd, **kw: ([perform(step["command"].split())], wd))
    monkeypatch.setattr(ex,"_run_execution_agent",execute)
    monkeypatch.setattr(ex,"_persist_round_log",Mock())
    monkeypatch.setattr(ex,"_run_step_subcommands",run)
    monkeypatch.setattr(ex,"prepare_venv",lambda **kw:prep)
    monkeypatch.setattr(reuse,"load_all_secrets",lambda:{})
    monkeypatch.setattr(reuse,"propose",proposer)
    monkeypatch.setattr(rs,"export_results",exporter)
    def step():
        s.update(ex.execution(s))
        return _route_after_execution(s)
    return s,step,root,execute,proposer,exporter,run


def repair(s):
    s.update(_dev_loop_route="retry_coding",fix_loop_count=1)
    s["_assessment"]["repair"] = {"kind":"experiment","detail":"step 1"}


@pytest.mark.parametrize("dependent",[False,True])
def test_selective_rerun(case,dependent):
    s,step,root,agent,judge,exporter,run=case
    if dependent:
        (root/"run4.py").write_text("open('outputs/v1.json')")
    assert step()=="execution"
    first = s["execution_result"]["conclusion"]["run_ledger"]["steps"]
    assert all(r["declared_outputs"]==[f"outputs/v{i}.json"] for i,r in enumerate(first))
    repair(s)
    (root/"helper.py").write_text("value=2")
    judge.return_value = (actions(1,4) if dependent else actions(1),2)
    assert step()=="execution" and s["_dev_loop_route"]=="execute_steps"
    assert not run.called
    assert step()=="execution" and s["_dev_loop_route"]=="assess_results"
    assert agent.call_count==1 and exporter.call_count==2
    assert [c.args[0]["command"] for c in run.call_args_list]==(
        ["python run1.py","python run4.py"] if dependent else ["python run1.py"])
    result=s["execution_result"]
    assert result["step_reconciliation"]["completed"]==5
    latest=result["conclusion"]["run_ledger"]["steps"]
    assert latest[0]["ended_at"]==first[0]["ended_at"] and latest[0]["origin"]=="沿用上轮"
    assert s["retry_budget_remaining"]==86


def test_reject_then_correct_and_recheck_checkpoint(case):
    s,step,root,agent,judge,exporter,run=case
    (root/"run4.py").write_text("open('outputs/v1.json')")
    assert step()=="execution"
    repair(s)
    assert step()=="execution" and s["_dev_loop_route"]=="review_steps"
    assert "v1.json" in s["_assessment"]["conflicts"]
    judge.return_value=(actions(1,4),1)
    assert step()=="execution" and s["_dev_loop_route"]=="execute_steps"
    (root/"outputs/v2.json").write_text("{}")
    assert step()=="execution" and s["_dev_loop_route"]=="review_steps"
    assert "v2.json" in s["_assessment"]["conflicts"]
    assert not run.called and agent.call_count==exporter.call_count==1


def test_changed_indirect_import_cannot_be_reused(case):
    s,step,root,_,judge,_,run=case
    step()
    repair(s)
    (root/"helper.py").write_text("value=2")
    judge.return_value=(actions(3),1)
    step()
    assert "helper.py" in s["_assessment"]["conflicts"] and not run.called


def test_all_reused_without_prepare(case,monkeypatch):
    s,step,root,agent,judge,exporter,run=case
    step()
    s["_dev_loop_route"]="retry_coding"
    judge.return_value=(actions(),1)
    prepare = Mock()
    monkeypatch.setattr(ex,"prepare_venv",prepare)
    assert step()=="execution" and step()=="execution"
    assert not prepare.called and not run.called and agent.call_count==1
    assert exporter.call_count==2 and s["execution_result"]["step_reconciliation"]["completed"]==5


@pytest.mark.parametrize("bad",[[], [{"step_index":0,"outputs":[] }]*5,
    [{"step_index":False,"outputs":[]}], [{"step_index":0,"outputs":["../a"]}],
    [{"step_index":1,"outputs":["C:/x"]}], [{"step_index":8,"outputs":[]} ]])
def test_bad_outputs_before_run(case,bad):
    s,step,_,agent,judge,_,run=case
    s["step_outputs"]=bad
    assert step()=="coding" and s["_assessment"]["repair"]["kind"]=="mapping"
    assert not agent.called and not judge.called and not run.called


def test_exhausted_conflict_never_falls_back(case):
    s,step,root,agent,judge,_,run=case
    step()
    repair(s)
    s["fix_loop_count"]=ex.MAX_FIX_LOOP_COUNT
    judge.return_value=(actions()[:-1],1)
    assert step()=="reporting" and not run.called and agent.call_count==1
    assert "缺少步骤" in str(s["execution_result"]["errors"])


def test_empty_or_relabelled_outputs_cannot_claim_old_success(case):
    s,step,root,_,judge,_,run=case
    assert step()=="execution"
    repair(s)
    s["step_outputs"][2]["outputs"]=[]
    s["step_outputs"][3]["outputs"]=["outputs/v3.json","outputs/other.json"]
    assert step()=="execution" and s["_dev_loop_route"]=="review_steps"
    assert "步骤 2" in s["_assessment"]["conflicts"] and "步骤 3" in s["_assessment"]["conflicts"]
    assert not run.called


def test_no_files_need_new_verification_and_multiple_files_must_all_match(tmp_path):
    steps=[{"command":"python prepare.py"},{"command":"python train.py"}]
    mapping=reuse.outputs(tmp_path,steps,[{"step_index":0,"outputs":[]},
        {"step_index":1,"outputs":["a.json","b.json"]}])
    for path in mapping[1]:
        (tmp_path/path).write_text("{}")
    current=reuse.snapshot(tmp_path,steps,mapping)
    previous={"steps":[dict(r,index=r["step_index"],declared_outputs=r["outputs"],
                     plan_command=r["command"],ok=True) for r in current]}
    with pytest.raises(ValueError,match="无可独立复核"):
        reuse.validate(actions()[:2],current,previous,{})
    assert reuse.validate(actions(0)[:2],current,previous,{})==actions(0)[:2]
    (tmp_path/"b.json").write_text("changed")
    with pytest.raises(ValueError,match="指纹变化"):
        reuse.validate(actions(0)[:2],reuse.snapshot(tmp_path,steps,mapping),previous,{})


def test_two_extract_fixes_keep_experiment_and_ignore_helpers(case):
    s,step,root,agent,judge,exporter,run=case
    export=exporter.side_effect
    exporter.side_effect=ValueError("bad extraction")
    assert step()=="coding"
    (root/"_selftest_extract.py").write_text("pass")
    (root/"outputs/extracted").mkdir()
    (root/"outputs/extracted/index.json").write_text("{}")
    assert step()=="coding"
    (root/"extract_results.py").write_text("pass")
    exporter.side_effect=export
    assert step()=="execution" and s["_dev_loop_route"]=="assess_results"
    assert exporter.call_count==3 and agent.call_count==1 and not judge.called and not run.called


@pytest.mark.parametrize("changed",["helper.py","outputs/v0.json"])
def test_stale_extraction_does_not_restart(case,changed):
    s,step,root,agent,judge,exporter,run=case
    exporter.side_effect=ValueError("bad extraction")
    assert step()=="coding"
    (root/changed).write_text("changed")
    assert step()=="reporting" and not run.called and agent.call_count==exporter.call_count==1
    assert "未重跑实验" in s["execution_result"]["errors"][0]


def test_coding_contract(case,monkeypatch):
    s,_,root,*_=case
    monkeypatch.setattr(coding,"_resolve_code_output_dir",lambda state:str(root))
    assert "step_outputs" in coding.CODING_OUTPUT_SCHEMA["properties"]
    result={"summary":"ok","step_outputs":s["step_outputs"]}
    assert coding._map_coding_result(result,s)["step_outputs"]==s["step_outputs"]
    assert coding._map_coding_result({},s)["step_outputs"]==[]
    s["_assessment"]["repair"]={"kind":"extract"}
    assert "step_outputs" not in coding._map_coding_result({},s)


def test_read_only_decision_has_no_execution_tool(monkeypatch,tmp_path):
    llm=Mock()
    llm.bind_tools.return_value=llm
    llm.invoke.return_value=AIMessage(content="<result>"+json.dumps({"step_actions":actions(0)})+"</result>")
    monkeypatch.setattr(reuse,"resolve_llm_config",lambda *args:{})
    monkeypatch.setattr(reuse,"create_llm",lambda cfg:llm)
    answer,calls=reuse.propose({"reproduction_plan":{"execution_steps":[]},"execution_result":{},
        "llm_config_set":{}},tmp_path,{},[],4)
    assert answer==actions(0) and calls==1
    assert {tool.name for tool in llm.bind_tools.call_args.args[0]}=={"read_code_file","list_dir"}


def test_revoke_after_rerun_writes_another_steps_output(case):
    s,step,root,agent,judge,exporter,run=case
    step()
    repair(s)
    step()
    original = run.side_effect
    def clobber(*args,**kw):
        (root/"outputs/v0.json").write_text("{}")
        return original(*args,**kw)
    run.side_effect=clobber
    assert step()=="execution" and s["_dev_loop_route"]=="review_steps"
    assert not s["execution_result"]["conclusion"]["run_ledger"]["steps"][0]["ok"]
    assert "撤销" in s["_assessment"]["conflicts"] and exporter.call_count==1


def test_no_probe_suppression_for_unrelated_success_or_formal_failure(tmp_path,monkeypatch):
    check = Mock(return_value=rr(["python"],1))
    monkeypatch.setattr(rs,"run_in_venv",check)
    probe = rr(["python","-c","import sklearn"],1,"No module named 'sklearn'")
    unrelated = rr(["python","-c","print(1)"])
    prep = SandboxPrepareResult(True,"","python","")
    agent = ex.ExecAgentOutput(prep,[probe,unrelated],0,0,[(-1,probe.command,1),(-1,unrelated.command,0)])
    steps = [{"command":"python train.py"}]
    assert not reuse.recovered_probes(tmp_path,agent,steps) and not check.called
    agent.step_ledger[1]=(0,["python","train.py"],0)
    agent.run_results[1]=rr(["python","train.py"])
    assert not reuse.recovered_probes(tmp_path,agent,steps) and check.call_count==1
    agent.step_ledger[0]=(0,probe.command,1)
    assert not reuse.recovered_probes(tmp_path,agent,steps) and check.call_count==1


def test_decisions_cannot_override_commands_or_indices(case):
    s,step,root,agent,judge,exporter,run=case
    step()
    repair(s)
    proposal = actions(1)
    proposal[1]["command"]="python run1.py && python run0.py"
    judge.return_value=(proposal,1)
    assert step()=="execution" and step()=="execution"
    assert [call.args[0]["command"] for call in run.call_args_list]==["python run1.py"]
    assert agent.call_count==1


def test_real_graph_checkpoint_before_execution(case):
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from core.state import GlobalState
    s,step,root,agent,judge,exporter,run=case
    step()
    repair(s)
    graph = StateGraph(GlobalState)
    graph.add_node("execution",ex.execution)
    graph.add_edge(START,"execution")
    graph.add_conditional_edges("execution",lambda state:
        "execution" if state["_dev_loop_route"]=="execute_steps" else END)
    app = graph.compile(checkpointer=InMemorySaver(), interrupt_after=["execution"])
    config = {"configurable":{"thread_id":"repair"}}
    assert app.invoke(s,config)["_dev_loop_route"]=="execute_steps" and not run.called
    result = app.invoke(None,config)
    assert result["_dev_loop_route"]=="assess_results"
    assert judge.call_count == agent.call_count == run.call_count == 1
    assert len(result["step_outputs"]) == 5
