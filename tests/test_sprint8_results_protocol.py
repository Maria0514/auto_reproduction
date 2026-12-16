"""Offline acceptance checks for numbered goals and independent export."""
import json
import os
import venv
from pathlib import Path

import pytest
import sandbox.local_venv as sandbox
from core import result_summary as rs
from core.goal_plan import normalize_goals
from core.nodes.execution import _locate_field_value


def goals():
    return normalize_goals([{
        "goal_id": "invalid", "description": "accuracy",
        "paper_expectation": {"claim": "accuracy", "baseline_keys": ["acc"]},
        "evaluation_criteria": {"comparison": "k=10", "acceptance": "above baseline"},
    }])


def test_numbered_goals():
    goal, = goals()
    assert set(goal) == {"goal_id", "description", "reference", "paper_expectation",
                         "evaluation_criteria", "deviation_note"}
    assert goal["goal_id"] == "G1"
    assert normalize_goals([goal,goal])[1]["goal_id"] == "G2"
    assert rs.baseline_value({"acc": 0, "ACC": 0.9}, "acc") is None
    assert rs.baseline_value({"ACC": 0}, "acc") == 0


def sample(tmp_path: Path):
    out = tmp_path / "outputs"
    out.mkdir()
    raw = out / "data.json"
    raw.write_text('{"runs":[{"k":5,"score":0.986},{"k":10,"score":0.986}]}')
    return {"schema_version": 1, "groups": [
        {"context":{"k":k}, "source":{"path":"outputs/data.json","row":f"runs[{i}]"},
         "metrics":[{"name":"acc","value":0.986,"unit":"ratio","key":"score","goal_ids":["G1"]}]}
        for i,k in enumerate([5,10])
    ],"issues":[]}


def read(root, data):
    file = root/"result_summary.json"
    file.write_text(json.dumps(data))
    reader = rs.EvidenceReader(root,rs.inventory(root),[],goals(),_locate_field_value)
    reader.read(file,goals(),{"acc":0.988})
    return reader


def test_real_export_in_separate_process(tmp_path,monkeypatch):
    # Only the generated fixture runs. No downloads, training or remote models.
    monkeypatch.setattr(sandbox, "WORKSPACE_DIR", tmp_path)
    venv.EnvBuilder(with_pip=False).create(tmp_path/".venv")
    python = tmp_path/".venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    data=sample(tmp_path)
    code = """import json,sys,pathlib
root, target = map(pathlib.Path,sys.argv[1:])
runs=json.loads((root/'outputs/data.json').read_text())['runs']
data=%r
for i,g in enumerate(data['groups']):
    g['metrics'][0]['value']=runs[i]['score']
target.write_text(json.dumps(data))
""" % data
    (tmp_path/"extract_results.py").write_text(code)
    paths=[rs.export_results(tmp_path,str(python)) for _ in range(2)]
    assert paths[0]!=paths[1]
    assert json.loads(paths[1].read_text())==data


def test_equal_values_independent(tmp_path):
    reader=read(tmp_path,sample(tmp_path))
    assert not reader.issues
    assert [r["id"] for r in reader.rows]==["E1","E2","E3"]
    assert all(r["ok"] for r in reader.rows)


@pytest.mark.parametrize("failure",["swap","missing","mismatch","escape","unknown"])
def test_isolate_invalid_record(tmp_path,failure):
    data=sample(tmp_path)
    group=data["groups"][1]
    m=group["metrics"][0]
    if failure=="swap": group["context"]["k"]=5
    if failure=="missing": m["key"]="other"
    if failure=="mismatch": m["value"]=0.98
    if failure=="escape": group["source"]["path"]="../secret.json"
    if failure=="unknown": m["goal_ids"]=["G999"]
    reader=read(tmp_path,data)
    assert reader.rows[0]["ok"]
    assert not reader.rows[1]["ok"] and reader.issues


@pytest.mark.parametrize("suffix,sep",[("csv",","),("tsv","\t")])
def test_tabular_and_shards(tmp_path,suffix,sep):
    data=sample(tmp_path)
    name=f"outputs/table.{suffix}"
    (tmp_path/name).write_text("k,score\n5,0.986\n10,0.986\n".replace(",",sep))
    (tmp_path/"outputs/data.json").unlink()
    for i,g in enumerate(data["groups"]):
        g["source"]={"path":name,"row":f"[{i}]"}
    (tmp_path/"p.jsonl").write_text("\n".join(map(json.dumps,data["groups"])))
    data.update(groups=[],parts=[{"path":"p.jsonl","count":2}])
    assert not read(tmp_path,data).issues
    data["parts"][0]["count"]=3
    assert read(tmp_path,data).issues


def test_unplanned_field_and_stale_file(tmp_path):
    data=sample(tmp_path)
    root=tmp_path/"outputs/data.json"
    root.write_text(root.read_text().replace('"runs":','"runtime":1,"runs":'))
    assert "runtime" in read(tmp_path,data).issues[0]["key"]
    reader=rs.EvidenceReader(tmp_path,rs.inventory(tmp_path),[],goals(),_locate_field_value)
    root.write_text("{}")
    reader.read(tmp_path/"result_summary.json",goals(),{})
    assert not any(r["ok"] for r in reader.rows)


@pytest.mark.parametrize("code,timeout,reason", [(1,False,"退出码"),(0,True,"超时")])
def test_bad_export_never_accepts_old_summary(tmp_path,monkeypatch,code,timeout,reason):
    from types import SimpleNamespace
    (tmp_path/"extract_results.py").write_text("")
    (tmp_path/"result_summary.json").write_text("{}")
    result=SimpleNamespace(exit_code=code,timed_out=timeout,stderr="error",stdout="")
    monkeypatch.setattr(rs,"run_in_venv",lambda *args:result)
    with pytest.raises(ValueError,match=reason):
        rs.export_results(tmp_path,"python")
    assert len(list((tmp_path/".s8").glob("*/extract.log")))==1


def test_half_written_or_absent_manifest(tmp_path):
    with pytest.raises(FileNotFoundError):
        rs.export_results(tmp_path,"python")
    manifest=tmp_path/"result_summary.json"
    manifest.write_text('{"groups":[')
    with pytest.raises(ValueError):
        list(rs.groups(manifest,[]))
    manifest.write_text('{"schema_version":999,"groups":[],"issues":[]}')
    with pytest.raises(ValueError,match="版本"):
        list(rs.groups(manifest,[]))


def test_derived_and_unseen_picture_do_not_supply_a_grade(tmp_path):
    from core import goal_evaluation as ev
    data=sample(tmp_path)
    (tmp_path/"outputs/chart.png").write_bytes(b"test")
    data["groups"].append({"context":{},"files":[
        {"path":"outputs/chart.png","description":"chart","goal_ids":["G1"]}]})
    data["groups"][0]["metrics"].append({
        "name":"mean","value":0.986,"key":"average","unit":"ratio","goal_ids":["G1"],
        "derived":True,"formula":"mean","inputs":["runs[0].score","runs[1].score"]})
    reader=read(tmp_path,data)
    assert not reader.issues
    records={r["id"]:r for r in reader.rows}
    for eid in ("E2","E4"):
        check={"verdict":"达标","reason":"example","evidence_ids":[eid]}
        assert ev.verified(check,goals()[0],records,ev.PLAN)["verdict"]=="无法核实"


def test_conflicting_duplicate_and_attribute(tmp_path):
    from copy import deepcopy
    data=sample(tmp_path)
    first=data["groups"][0]
    duplicate=deepcopy(first)
    duplicate["metrics"][0]["value"]=0.5
    data["groups"].append(duplicate)
    data["groups"][1]["metrics"][0]["attributes"]={"k":5}
    reader=read(tmp_path,data)
    assert all(not r["ok"] for r in reader.rows[:3])
    assert "冲突" in reader.rows[0]["reason"]
    assert "条件" in reader.rows[1]["reason"]
