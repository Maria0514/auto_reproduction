"""Versioned export protocol. The host never imports generated Python."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping
from uuid import uuid4

from core.goal_plan import baseline_value, text
from core.secrets_store import mask_value
from sandbox.local_venv import run_in_venv

EXPORT_CONTRACT = """必须另外交付根目录 extract_results.py。编排程序在实验完成后单独调用：
python extract_results.py <代码目录绝对路径> <本轮result_summary.json绝对路径>。
脚本只读本次实验保存的原始结果，不训练、不联网、不修改原件、不读取论文预期值补数。
把所有实验组、每次重复、完整曲线和计划外实测指标都保存在 outputs/ 下的 JSON/CSV/TSV。
每个可核对的原始数据文件小于 2000000 字节，必要时按组分片。保存真实实验条件和单位。
原始例 {"runs":[{"k":5,"acc":0.98}]} 对应摘要示例（不要抄例子里的数值）：
{"schema_version":1,"groups":[{"source":{"path":"outputs/eval.json","row":"runs[0]"},
"context":{"k":5},"metrics":[{"name":"acc","value":0.98,"unit":"ratio","key":"acc"}]}],"issues":[]}
path 相对代码目录。单值根对象省略 row。CSV/TSV 的 row 用从零起的 "[0]"。
context 与原字段同名或在 source.context_keys 指定本行内相对路径。指标专有条件置于
attributes，同样需在原始行中可核对。context_keys 和 attribute_keys 同名时省略或给同名键列表，
异名用 {"摘要键":"原始行内路径"}。条件中的 null、布尔值、数组按原始 JSON 类型和顺序保存。
指标 value 可用有限数值或非空数值数组（含矩阵），不舍入、不截断。缺测不要填 0，写入 issues。
按实验条件全量提取，包括维度、耗时、对照组等辅助数据和计划外结果。目标由评测阶段匹配。
图文放在组内 files 数组，项含 path、description。
全量导出实验产生的派生指标（含加速比、误差差值等），即使可从原始测量重算也不能省略。
派生值标 derived=true、formula 和 inputs（同文件内完整原始字段路径列表），原始输入另交指标。
原文件已存派生值时用其真实位置作 key。无需把论文编号、运行参数或同一测量的副本重复导出为指标。
漏提填 issues 数组，项含 path、key、reason。确认漏跑时 reason 为 missing_experiment，
实验命令务必打印跳过的实验组合，detail 逐字引用该行日志。不要因未达标或获批的规模调整报缺失。
大表按组逐行写 JSONL，摘要 parts 数组逐个记录相对摘要目录的 path 和 count，最后原子写入摘要。
修复若指定 extract，只改提取脚本。不要把提取命令混入实验步骤。"""

LIMIT = 2_000_000
Row = dict[str, Any]
Locator = Callable[[bytes, str, str], tuple[str, str]]


def safe_file(root: Path, rel: str) -> Path:
    name = Path(rel)
    if not rel or name.anchor or ".." in name.parts:
        raise ValueError("非法相对路径")
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("文件越界或不可读")
    return path


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(root: Path) -> dict[str, str]:
    """Hash potential result sources, excluding environment and export files."""
    out = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in
                   {"__pycache__", "venv", "node_modules", "exec_logs"} and not (Path(folder)/d).is_symlink()]
        for name in names:
            path = Path(folder) / name
            if name.startswith(".") or path.suffix.lower() not in {
                ".json", ".csv", ".tsv", ".png", ".jpg", ".jpeg", ".svg", ".pdf", ".txt", ".log", ".html"
            }:
                continue
            try:
                rel = path.relative_to(root).as_posix()
                file = safe_file(root, rel)
                if file != path.absolute() or file.stat().st_size > 256 * 1024 * 1024:
                    continue
                out[rel] = f"{file.stat().st_mtime_ns}:{digest(file)}"
            except (OSError, ValueError):
                continue
    return out


def export_results(root: Path, python: str) -> Path:
    script = safe_file(root, "extract_results.py")
    target = root / ".s8" / uuid4().hex
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("摘要目录越界")
    target.mkdir(parents=True, exist_ok=False)
    result = run_in_venv(python, [python, str(script), str(root), str(target / "result_summary.json")], str(root))
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("提取目录越界")
    with (target/"extract.log").open("x", encoding="utf-8") as log:
        log.write(f"exit_code={result.exit_code} timed_out={result.timed_out}\n")
        log.write(clean(result.stdout[-4000:] + "\n" + result.stderr[-4000:]))
    if result.exit_code or result.timed_out:
        reason = "提取超时" if result.timed_out else f"提取退出码 {result.exit_code}"
        raise ValueError(f"{reason} {result.stderr[-800:]}")
    return safe_file(target, "result_summary.json")


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    obj: Row = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"重复字段 {key}")
        obj[key] = value
    return obj


def _load(data: bytes) -> Row:
    if len(data) >= LIMIT:
        raise ValueError("摘要或单行超长，请分片")
    item = json.loads(data.decode("utf-8"), parse_float=Decimal, object_pairs_hook=_unique)
    if not isinstance(item, dict):
        raise ValueError("需要 JSON 对象")
    return item


def _list(obj: Row, key: str) -> list[Any]:
    value = obj.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"{key} 必须为数组")
    return value


def _mapping(keys: Any, values: Row) -> dict[str, str]:
    """A list declares same-name attributes. Only an explicit map can rename them."""
    if isinstance(keys, list):
        if not all(isinstance(k, str) and k.strip() and k in values for k in keys):
            raise ValueError("同名键列表只能包含已提供的条件名，异名字段请使用映射")
        if len(set(keys)) != len(keys):
            raise ValueError("同名键列表中有重复字段")
        return {k: k for k in keys}
    if not isinstance(keys, dict) or not all(text(k) and text(v) for k, v in keys.items()):
        raise ValueError("条件字段路径必须是同名键列表或键名到原始路径的映射")
    return keys


def _same_json(actual: Any, expected: Any) -> bool:
    """Compare JSON values without conflating null, strings, booleans and numbers."""
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_same_json(a, b) for a, b in zip(actual, expected)))
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_same_json(actual[k], v) for k, v in expected.items()))
    if expected is None or isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, str):
        return isinstance(actual, str) and actual == expected
    number = decimal(expected)
    return number is not None and not isinstance(actual, str) and decimal(actual) == number


def _numeric_array(value: Any) -> bool:
    if isinstance(value, list):
        return bool(value) and all(_numeric_array(v) for v in value)
    return not isinstance(value, (str, bool)) and decimal(value) is not None


def _selected_key(fields: Row, key: str) -> str:
    """Resolve a unique JSON row selector to its indexed path, retaining native values."""
    match = re.fullmatch(r"([^=]*)\[([^.\[\]=]+)=([^\[\]]+)\]([^=]*)", key)
    if not match:
        return key
    prefix, field, wanted, rest = match.groups()
    rows = fields.get(prefix)
    if not isinstance(rows, list):
        return key
    hits = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or field not in row:
            continue
        value = row[field]
        if not isinstance(value, (dict, list)) and _scalar_text(value) == wanted:
            hits.append(i)
    if len(hits) > 1:
        raise ValueError(f"{key} 定位失败 (ambiguous)")
    return f"{prefix}[{hits[0]}]{rest}" if hits else key


def _scalar_text(value: Any) -> str:
    return json.dumps(value) if value is None or isinstance(value, bool) else str(value)


class EvidenceReader:
    """Collect a single immutable snapshot. Accept only sources known before export."""

    def __init__(self, root: Path, sources: dict[str, str], extra: list[str],
                 goals: list[Row], locate: Locator):
        self.root = root.resolve()
        self.sources = sources
        # Keep extra and goals for existing callers. Neither scopes raw evidence.
        self.locate = locate
        self.rows: list[Row] = []
        self.issues: list[Row] = []
        self.uncovered: list[Row] = []
        self.used: dict[str, set[str]] = {}
        self.cache: dict[str, bytes] = {}
        self.fields: dict[str, Row] = {}
        self.files: set[str] = set()
        self.invalid: set[str] = set()
        self.by_position: dict[tuple[str, str], Row] = {}

    def _source(self, rel: str, numeric: bool) -> bytes:
        if rel in self.invalid:
            raise ValueError("来源核验失败")
        if rel in self.cache:
            return self.cache[rel]
        path = safe_file(self.root, rel)
        if path.relative_to(self.root).as_posix() != rel or rel not in self.sources:
            raise ValueError("无法确认本轮来源")
        if f"{path.stat().st_mtime_ns}:{digest(path)}" != self.sources[rel]:
            raise ValueError("提取时原始文件已改变")
        self.files.add(rel)
        if not numeric:
            if not path.stat().st_size:
                raise ValueError("空文件")
            return b""
        with path.open("rb") as f:
            raw = f.read(LIMIT)
        if len(raw) >= LIMIT:
            raise ValueError("原始文件超出独立核验上限")
        self.invalid.add(rel)
        self.fields[rel] = _index_fields(raw, path.suffix.lower())
        self.invalid.remove(rel)
        self.cache[rel] = raw
        self.used[rel] = set()
        return raw

    def _field(self, rel: str, row: str, name: str) -> tuple[str, Any]:
        suffix = Path(rel).suffix.lower()
        key = _key(suffix, row, name)
        raw = self._source(rel, True)
        if suffix == ".json" and key not in self.fields[rel]:
            key = _selected_key(self.fields[rel], key)
            if key not in self.fields[rel]:
                raise ValueError(f"{key} 定位失败 (missing)")
        if key in self.fields[rel]:
            status, actual = "ok", self.fields[rel][key]
        else:
            status, actual = self.locate(raw, suffix, key)
        if status != "ok":
            raise ValueError(f"{key} 定位失败 ({status})")
        return key, actual

    def _covered(self, rel: str, key: str, value: Any) -> None:
        if isinstance(value, (list, dict)):
            self.used[rel].update(k for k, v in _nodes(value, key) if not isinstance(v, (list, dict)))
        else:
            self.used[rel].add(key)

    def _conditions(self, rel: str, row: str, context: Row, mapping: Any) -> None:
        paths = _mapping(mapping, context)
        for field, expected in context.items():
            key, actual = self._field(rel, row, paths.get(field, field))
            if Path(rel).suffix.lower() == ".json":
                matches = _same_json(actual, expected)
            elif isinstance(expected, (int, Decimal)) and not isinstance(expected, bool):
                matches = decimal(actual) == decimal(expected)
            else:
                matches = expected is not None and actual == _scalar_text(expected)
            if not matches:
                raise ValueError(f"条件 {field} 不匹配，原始值 {str(actual)[:160]}")
            self._covered(rel, key, actual)

    def _add(self, record: Row) -> None:
        # Raw location identifies one observation. Different labels must never
        # silently turn the same observation into two distinct measurements.
        pos = (record.get("path", ""), record.get("key", ""))
        prev = self.by_position.get(pos)
        if prev and not record.get("derived") and not prev.get("derived"):
            if all(prev.get(k) == record.get(k) for k in
                   ("context", "attributes", "name", "unit", "value", "ok", "reason")):
                return
            prev.update(ok=False, reason="同一原始位置有冲突记录")
            record.update(ok=False, reason="同一原始位置有冲突记录")
        self.by_position[pos] = record
        record["id"] = f"E{len(self.rows)+1}"
        self.rows.append(record)
        if not record["ok"] and not record.get("derived"):
            self.issues.append({k: record[k] for k in ("path", "key", "reason")})

    def _group(self, group: Row) -> None:
        if not isinstance(group, dict):
            raise ValueError("无效实验组")
        source = group.get("source", {})
        ctx = group.get("context")
        if not isinstance(ctx, dict) or not isinstance(source, dict):
            raise ValueError("实验组缺少条件或来源")
        row = text(source.get("row"))
        for channel in ("metrics", "files"):
            for item in _list(group, channel):
                if not isinstance(item, dict):
                    self.issues.append({"reason": "结果不是对象"})
                    continue
                is_file = channel == "files"
                rel = text(item.get("path") if is_file else source.get("path")).replace("\\", "/")
                key = text(item.get("key"))
                rec: Row = {"path": rel, "key": _key(Path(rel).suffix, row, key) if key else "",
                            "context": ctx, "ok": False, "value": None,
                            "name": text(item.get("description" if is_file else "name")),
                            "source_note": text(item.get("description")), "reason": ""}
                try:
                    if not rec["name"]:
                        raise ValueError("缺少指标名或文件说明")
                    if is_file:
                        self._source(rel,False)
                        if ctx:
                            self._conditions(text(source.get("path")), row, ctx, source.get("context_keys",{}))
                        rec["reason"] = "仅核实文件可读，内容须另行判断"
                    else:
                        value = item.get("value")
                        is_array = isinstance(value, list)
                        valid = _numeric_array(value) if is_array else decimal(value) is not None
                        if not key or not text(item.get("unit")) or not valid:
                            raise ValueError("缺少字段、单位、有限数值或非空数值数组")
                        if not isinstance(item.get("attributes",{}),dict):
                            raise ValueError("指标属性必须为对象")
                        rec.update(value=value if is_array else str(value), unit=item["unit"],
                                   attributes=item.get("attributes",{}))
                        if item.get("derived") is True:
                            rec.update(derived=True, inputs=_list(item,"inputs"), formula=text(item.get("formula")),
                                       reason="派生值仅展示，评级须引用原始输入")
                            # A computed-only value has no source cell. Stored comparisons
                            # must still match the file before counting towards coverage.
                            self._source(rel, True)
                            stored_key = _selected_key(self.fields[rel], rec["key"])
                            if stored_key not in self.fields[rel]:
                                self._add(rec)
                                continue
                        rec["key"], actual = self._field(rel, row, key)
                        rec["actual"] = actual if isinstance(actual, list) else _scalar_text(actual)
                        if is_array:
                            if not _same_json(actual, value):
                                raise ValueError(f"数组 {key} 的长度、顺序、形状或元素值不符")
                        elif decimal(actual) != decimal(value):
                            raise ValueError(f"摘要值 {value} 与原始值 {str(actual)[:160]} 不符")
                        self._covered(rel, rec["key"], actual)
                        self._conditions(rel,row,ctx,source.get("context_keys",{}))
                        self._conditions(rel,row,rec["attributes"],item.get("attribute_keys",{}))
                    rec["ok"] = not rec.get("derived")
                except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                    rec["reason"] = str(exc)
                    if rec.get("derived"):
                        self.issues.append({k: rec[k] for k in ("path", "key", "reason")})
                self._add(rec)

    def read(self, manifest: Path, goals: list[Row], baselines: Mapping[str, Any]) -> None:
        for group in groups(manifest, self.issues):
            try:
                self._group(group)
            except (ValueError, TypeError, RecursionError) as exc:
                self.issues.append({"reason": str(exc)})
        for row in self.rows:
            if row.get("derived"):
                inputs = row["inputs"]
                if not inputs or not row["formula"] or not all(
                    isinstance(k,str) and self.by_position.get((row["path"],k),{}).get("ok") for k in inputs
                ):
                    self.issues.append({"path":row["path"],"key":row["key"],"reason":"派生输入未核实"})
        for rel in sorted(self.sources):
            if not rel.startswith("outputs/") and rel not in self.used:
                continue
            listed = rel in self.files
            if rel not in self.used and Path(rel).suffix.lower() in {".json", ".csv", ".tsv"}:
                try:
                    self._source(rel, True)
                except (OSError, ValueError, csv.Error, RecursionError) as exc:
                    self.issues.append({"path":rel,"reason":str(exc)})
                    continue
            keys = {k for k,v in self.fields.get(rel, {}).items() if decimal(v) is not None}
            if not keys:
                if not listed:
                    self.issues.append({"path":rel,"reason":"原始产物未收录"})
                continue
            used = self.used[rel]
            # Unresolved named selectors cannot be compared to positional paths.
            if any("=" in key and key not in self.fields[rel] for key in used):
                self.issues.append({"path":rel,"reason":"选择条件无法独立枚举覆盖范围","warning":True})
                continue
            used = used | {k[:-3] for k in used if k.endswith("[0]")}
            for key in sorted(keys-used):
                self.uncovered.append({"id":f"U{len(self.uncovered)+1}", "path":rel,
                                       "key":key, "value":self.fields[rel][key]})
        baseline_keys = dict.fromkeys(
            key for goal in goals for key in goal["paper_expectation"]["baseline_keys"]
        )
        for name in baseline_keys:
            value = baseline_value(baselines,name)
            ok = decimal(value) is not None
            self.rows.append({"id":f"E{len(self.rows)+1}", "metric":name,
                              "value":str(value) if ok else None,"ok":ok,
                              "reason":"" if ok else "论文指标缺失、重名或非数值"})



def groups(manifest: Path, issues: list[Row]) -> Iterator[Row]:
    with manifest.open("rb") as stream:
        data = _load(stream.read(LIMIT))
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("未知摘要版本")
    if not {"groups", "issues"} <= data.keys():
        raise ValueError("摘要缺少 groups 或 issues")
    for item in _list(data, "issues"):
        if not isinstance(item, dict):
            raise ValueError("issues 条目无效")
        issues.append({k: item[k] for k in ("path", "key", "reason", "context", "detail")
                       if k in item})
    yield from _list(data, "groups")
    seen = {manifest.resolve()}
    for part in _list(data, "parts"):
        try:
            if not isinstance(part, dict) or type(part.get("count")) is not int:
                raise ValueError("分片信息无效")
            path = safe_file(manifest.parent, text(part.get("path")))
            if path in seen or path.suffix.lower() != ".jsonl":
                raise ValueError("分片重复或类型无效")
            seen.add(path)
            count = 0
            with path.open("rb") as f:
                while line := f.readline(LIMIT):
                    count += 1
                    yield _load(line)
            if count != part["count"]:
                raise ValueError(f"{path.name} 实际 {count} 条，清单 {part['count']} 条")
        except (ValueError, OSError) as exc:
            issues.append({"reason": str(exc)})


def decimal(value: Any) -> Decimal | None:
    if isinstance(value, (dict, list, bool)) or value is None:
        return None
    try:
        number = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return number if number.is_finite() else None


def _key(suffix: str, row: str, field: str) -> str:
    if not row:
        return field
    return field + row if suffix in (".csv", ".tsv") else row + "." + field


def _nodes(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    yield path, value
    if isinstance(value, list):
        for i, child in enumerate(value):
            yield from _nodes(child, f"{path}[{i}]")
    elif isinstance(value, dict):
        for k, child in value.items():
            yield from _nodes(child, f"{path}.{k}" if path else k)


def _index_fields(raw: bytes, suffix: str) -> Row:
    """Keep JSON types and references to arrays as well as their indexed elements."""
    if suffix == ".json":
        fields: Row = {}
        for key, value in _nodes(json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique)):
            if key in fields:
                raise ValueError(f"字段位置有歧义 {key}")
            fields[key] = value
        return fields
    if suffix in (".csv", ".tsv"):
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")),
                               delimiter="," if suffix == ".csv" else "\t"))
        if not rows or len(set(rows[0])) != len(rows[0]):
            raise ValueError("缺失或重复表头")
        return {(f"{name}[{i}]" if len(rows)>2 else name):cell for i, row in enumerate(rows[1:])
                for name, cell in zip(rows[0], row, strict=True)}
    return {}


def clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {mask_value(str(k)) or "": clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        return mask_value(value) or ""
    if isinstance(value, Decimal):
        return str(value)
    return value
