"""Offline acceptance checks for numbered goals and independent export."""
import json
import os
import venv
from pathlib import Path

import pytest
import sandbox.local_venv as sandbox
from core import result_summary as rs
from core.goal_plan import baseline_value, normalize_goals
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
    assert baseline_value({"acc": 0, "ACC": 0.9}, "acc") is None
    assert baseline_value({"ACC": 0}, "acc") == 0
    assert baseline_value({"standard_t-SNE": "定性结果"}, "standard-t-SNE") is None


def sample(tmp_path: Path):
    out = tmp_path / "outputs"
    out.mkdir()
    raw = out / "data.json"
    raw.write_text('{"runs":[{"k":5,"score":0.986},{"k":10,"score":0.986}]}')
    return {"schema_version": 1, "groups": [
        {"context":{"k":k}, "source":{"path":"outputs/data.json","row":f"runs[{i}]"},
         "metrics":[{"name":"acc","value":0.986,"unit":"ratio","key":"score"}]}
        for i,k in enumerate([5,10])
    ],"issues":[]}


def read(root, data):
    file = root/"result_summary.json"
    file.write_text(json.dumps(data))
    reader = rs.EvidenceReader(root,rs.inventory(root),[],goals(),_locate_field_value)
    reader.read(file,goals(),{"acc":0.988})
    return reader


def _array_sample(root):
    source = {"k": 5, "angle": None, "shape": [1000, 2], "finite": True,
              "matrix": [[0.1, 2], [3, 4]], "error": 0.016}
    (root / "outputs").mkdir()
    (root / "outputs/raw.json").write_text(json.dumps({"runs": [source]}))
    group = {
        "source": {"path": "outputs/raw.json", "row": "runs[0]",
                   "context_keys": ["k", "angle"]},
        "context": {"k": 5, "angle": None},
        "metrics": [
            {"name": "error", "value": 0.016, "key": "error", "unit": "ratio",
             "attributes": {"shape": [1000, 2], "finite": True},
             "attribute_keys": ["shape", "finite"]},
            {"name": "matrix", "value": [[0.1, 2], [3, 4]], "key": "matrix",
             "unit": "score"},
        ],
    }
    return {"schema_version": 1, "groups": [group], "issues": []}


@pytest.mark.parametrize("selector", ["runs[0]", "runs[k=5]"])
def test_typed_context_attribute_and_matrix(tmp_path, selector):
    data = _array_sample(tmp_path)
    data["groups"][0]["source"]["row"] = selector
    reader = read(tmp_path, data)
    assert reader.issues == []
    assert all(r["ok"] for r in reader.rows)
    assert reader.rows[0]["context"]["angle"] is None
    assert reader.rows[0]["attributes"]["shape"] == [1000, 2]
    assert reader.rows[1]["value"] == reader.rows[1]["actual"]
    assert "runs[0].matrix[1][1]" in reader.used["outputs/raw.json"]


def test_mapping_alias_and_nested_array(tmp_path):
    data = _array_sample(tmp_path)
    group = data["groups"][0]
    group["source"]["context_keys"] = {"theta": "angle"}
    group["context"] = {"k": 5, "theta": None}
    metric = group["metrics"][0]
    metric["attributes"] = {"dimensions": [1000, 2], "first": [0.1, 2]}
    metric["attribute_keys"] = {"dimensions": "shape", "first": "matrix[0]"}
    assert not read(tmp_path, data).issues


@pytest.mark.parametrize("expected", ["None", "null", "", 0, False, []])
def test_null_never_matches_other_types(tmp_path, expected):
    data = _array_sample(tmp_path)
    data["groups"][0]["context"]["angle"] = expected
    reader = read(tmp_path, data)
    assert not reader.rows[0]["ok"] and "条件 angle" in reader.rows[0]["reason"]


def test_absent_is_not_null(tmp_path):
    data = _array_sample(tmp_path)
    data["groups"][0]["context"]["unrecorded"] = None
    assert "missing" in read(tmp_path, data).rows[0]["reason"]


@pytest.mark.parametrize("keys", [["missing"], ["shape", "shape"], [None], "shape",
                                  {"shape": ["shape"]}, {"shape": ""}])
def test_bad_attribute_mapping_is_isolated(tmp_path, keys):
    data = _array_sample(tmp_path)
    data["groups"][0]["metrics"][0]["attribute_keys"] = keys
    reader = read(tmp_path, data)
    assert not reader.rows[0]["ok"]
    assert reader.rows[0]["reason"].startswith(("同名键列表", "条件字段路径"))
    assert reader.rows[1]["ok"]


def test_boolean_is_not_a_number(tmp_path):
    data = _array_sample(tmp_path)
    data["groups"][0]["metrics"][0]["attributes"]["finite"] = 1
    assert "条件 finite" in read(tmp_path, data).rows[0]["reason"]


def test_ambiguous_selector_never_picks_first_array(tmp_path):
    data = _array_sample(tmp_path)
    data["groups"][0]["source"]["row"] = "runs[k=5]"
    path = tmp_path / "outputs/raw.json"
    original = json.loads(path.read_text())
    original["runs"] *= 2
    path.write_text(json.dumps(original))
    reader = read(tmp_path, data)
    assert all("ambiguous" in r["reason"] for r in reader.rows if r.get("path"))


@pytest.mark.parametrize("shape", [[2, 1000], [1000], [1000, 2, 1], [[1000, 2]], "[1000, 2]"])
def test_array_attribute_order_shape_and_type(tmp_path, shape):
    data = _array_sample(tmp_path)
    data["groups"][0]["metrics"][0]["attributes"]["shape"] = shape
    reader = read(tmp_path, data)
    assert "条件 shape" in reader.rows[0]["reason"]
    assert reader.rows[1]["ok"]


@pytest.mark.parametrize("value", [[0.1, 2, 3, 4], [[0.1, 2], [4, 3]], [[0.1, 2], [3]],
                                   [[0.1, 2], [3, 4.0001]], [[0.1, 2], [3, None]], [],
                                   [[0.1, 2], [3, True]], [[0.1, 2], [3, float("inf")]], None])
def test_array_metric_requires_all_values(tmp_path, value):
    data = _array_sample(tmp_path)
    data["groups"][0]["metrics"][1]["value"] = value
    reader = read(tmp_path, data)
    assert reader.rows[0]["ok"] and not reader.rows[1]["ok"]
    assert "runs[0].matrix[1][1]" in {f["key"] for f in reader.uncovered}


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


def test_legacy_labels_ignored_for_metrics_files_and_duplicates(tmp_path):
    data = sample(tmp_path)
    (tmp_path / "outputs/chart.png").write_bytes(b"test")
    data["groups"].append({"context": {}, "files": [
        {"path": "outputs/chart.png", "description": "chart"}]})
    expected = read(tmp_path, data)
    assert not expected.issues and all(row["ok"] for row in expected.rows)
    assert "goal_ids" not in rs.EXPORT_CONTRACT
    assert all("goal_ids" not in row for row in expected.rows)
    metrics = data["groups"][0]["metrics"]
    metrics.append(dict(metrics[0], goal_ids=["G1"]))
    metrics[0]["goal_ids"] = ["G999"]
    data["groups"][1]["metrics"][0]["goal_ids"] = "malformed"
    data["groups"][2]["files"][0]["goal_ids"] = None
    legacy = read(tmp_path, data)
    assert not legacy.issues and legacy.rows == expected.rows


@pytest.mark.parametrize("failure",["swap","missing","mismatch","escape"])
def test_isolate_invalid_record(tmp_path,failure):
    data=sample(tmp_path)
    group=data["groups"][1]
    m=group["metrics"][0]
    if failure=="swap": group["context"]["k"]=5
    if failure=="missing": m["key"]="other"
    if failure=="mismatch": m["value"]=0.98
    if failure=="escape": group["source"]["path"]="../secret.json"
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


def test_extra_command_path_does_not_veto_export(tmp_path):
    data = sample(tmp_path)
    manifest = tmp_path / "result_summary.json"
    manifest.write_text(json.dumps(data))
    sources = rs.inventory(tmp_path)
    extra = ["python -c \"import os;print(os.path.getmtime('outputs/data.json'))\""]
    reader = rs.EvidenceReader(tmp_path, sources, extra, goals(), _locate_field_value)
    reader.read(manifest, goals(), {})
    assert not reader.issues
    assert [r["ok"] for r in reader.rows if r.get("path")] == [True, True]

    # A changed file still fails fingerprint verification, even with identical numeric values.
    raw = tmp_path / "outputs/data.json"
    raw.write_bytes(raw.read_bytes() + b" ")
    changed = rs.EvidenceReader(tmp_path, sources, extra, goals(), _locate_field_value)
    changed.read(manifest, goals(), {})
    assert not any(r["ok"] for r in changed.rows if r.get("path"))
    assert changed.rows[0]["reason"] == "提取时原始文件已改变"


def test_unplanned_field_and_stale_file(tmp_path):
    data=sample(tmp_path)
    root=tmp_path/"outputs/data.json"
    root.write_text(root.read_text().replace('"runs":','"runtime":1,"runs":'))
    check = read(tmp_path,data)
    assert not check.issues
    assert check.uncovered == [{"id":"U1","path":"outputs/data.json","key":"runtime","value":1}]
    reader=rs.EvidenceReader(tmp_path,rs.inventory(tmp_path),[],goals(),_locate_field_value)
    root.write_text("{}")
    reader.read(tmp_path/"result_summary.json",goals(),{})
    assert not any(r["ok"] for r in reader.rows)


def test_enumerate_all_fields_including_unlisted_numeric_files(tmp_path):
    data = sample(tmp_path)
    (tmp_path/"outputs/extra.json").write_text(json.dumps({"curve":list(range(125))}))
    reader = read(tmp_path, data)
    assert not reader.issues
    assert len(reader.uncovered) == 125 and reader.uncovered[-1]["id"] == "U125"
    assert {f["key"]:f["value"] for f in reader.uncovered} == {f"curve[{i}]":i for i in range(125)}


@pytest.mark.parametrize("value", [1, 2])
def test_stored_derived_value_checked_but_never_gradeable(tmp_path, value):
    data = sample(tmp_path)
    raw = tmp_path / "outputs/data.json"
    raw.write_text(raw.read_text().replace('"runs":', '"ratio":1,"runs":'))
    data["groups"].append({"source":{"path":"outputs/data.json"}, "context":{}, "metrics":[
        {"name":"ratio", "key":"ratio", "value":value, "unit":"ratio", "derived":True,
         "inputs":["runs[0].score","runs[1].score"], "formula":"a/b"}]})
    reader = read(tmp_path, data)
    item = reader.rows[2]
    assert item["derived"] and not item["ok"] and item["actual"] == "1"
    assert bool(reader.issues) == bool(reader.uncovered) == (value != 1)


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
        {"path":"outputs/chart.png","description":"chart"}]})
    data["groups"][0]["metrics"].append({
        "name":"mean","value":0.986,"key":"average","unit":"ratio",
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
