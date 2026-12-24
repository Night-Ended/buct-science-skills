"""Validate the declared output surface and the files behind its links."""
import hashlib
import json


class Conflict(ValueError):
    def __init__(self, *issues):
        self.issues = list(issues)
        super().__init__(*issues)


def require(ok, message):
    if not ok:
        raise Conflict(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def schema(contract):
    if isinstance(contract, dict) and set(contract) == {"required"}:
        contract = contract["required"]
    if isinstance(contract, list):
        require(all(type(k) is str and k.strip() for k in contract),
                "case.output_contract 必需字段必须是非空字段名")
        return {k: {"required": True} for k in contract}
    require(type(contract) is dict, "case.output_contract 需要字段名列表或逐字段对象")
    for key, spec in contract.items():
        require(key.strip() and isinstance(spec, dict) and type(spec.get("required", True)) is bool,
                f"case.output_contract.{key} 期望字段描述对象与布尔 required")
    return contract


LINKS = {"analysis": "analysis.json", "trace": "trace.json", "report": "report.md",
         "plot": "forest.svg", "reproduce": "reproduce/run.py"}
OWNED = set(LINKS.values()) | {"result.json", "reproduce"}


def check_contract(contract, result, files):
    """Keep exact requested values. Never trust contract-supplied paths for filesystem access."""
    errors = []
    for key, spec in contract.items():
        label = f"case.output_contract.{key}"
        extras = set(spec) - {"required", "type", "value", "enum", "description", "nullable"}
        if extras:
            errors.append(f"{label} 未支持约束 {sorted(extras)}")
        if key not in result:
            if spec.get("required", True):
                errors.append(f"{label} 必需字段尚待映射")
            continue
        val = result[key]
        kind = spec.get("type")
        if "value" in spec and (type(spec["value"]) is not type(val) or val != spec["value"]):
            errors.append(f"{label}.value 要求 {spec['value']!r}，实际 {val!r}")
        if "enum" in spec and (type(spec["enum"]) is not list or val not in spec["enum"]):
            errors.append(f"{label}.enum 实际值 {val!r} 不满足枚举")
        if kind is None or (val is None and spec.get("nullable") is True):
            continue
        tests = {
            "path": key in LINKS and val == LINKS.get(key) and val in files,
            "string": type(val) is str, "str": type(val) is str,
            "list": type(val) is list, "array": type(val) is list,
            "list[str]": type(val) is list and all(type(x) is str for x in val),
            "object": type(val) is dict, "dict": type(val) is dict,
            "int": type(val) is int, "integer": type(val) is int,
            "number": type(val) in (int, float), "boolean": type(val) is bool,
            "null": val is None
        }
        if type(kind) is not str or kind not in tests:
            errors.append(f"{label}.type 未支持类型 {kind!r}")
        elif not tests[kind]:
            errors.append(f"{label}.type 需 {kind!r}，实际 {type(val).__name__} 或文件未生成")
    for k, expected in LINKS.items():
        if result.get(k) is not None and (result[k] != expected or expected not in files):
            errors.append(f"{k} 产物路径不匹配或文件缺失，期望 {expected}")
    return errors


def check_dest(src, dest):
    require(dest != src and src not in dest.parents, "输出目录不能位于输入目录内")
    require(not dest.exists() or dest.is_dir(), "输出路径已存在且不是目录")
    conflicts = sorted(f for f in OWNED if (dest / f).exists() or (dest / f).is_symlink())
    require(not conflicts, f"输出目录已有 {conflicts}。已保留旧件，本次未写入，请指定新目录")


def fingerprint(path):
    require(path.is_file() and not path.is_symlink(), f"找不到常规文件 {path}")
    return digest(path.read_bytes())


def verify_bundle(src, dest, planfile=None):
    """Detect drift against a saved trace, without overwriting the bundle."""
    result = json.loads((dest / "result.json").read_text(encoding="utf8"))
    trace = json.loads((dest / "trace.json").read_text(encoding="utf8"))
    errors = []
    if trace.get('mapping_origin') in ('absent','argument'):
        f=src/'sensitivity.json'
        require(not f.exists()and not f.is_symlink(),'核对后出现额外的 sensitivity.json')
    if trace.get('mapping_origin')=='file':
        require(any(it.get('role')=='condition_mapping' and it.get('file')=='sensitivity.json' for it in trace["sources"]),
                '未绑定条件声明，不能核验')
    for item in trace["sources"]:
        file = item["file"]
        if item.get("role") == "external_plan":
            path = planfile or dest / "reproduce/plan.json"
        else:
            path = src / file
            require(src in path.resolve().parents, f"{file} 超出输入范围")
        if fingerprint(path) != item["sha256"]:
            errors.append(f"原件 {file} SHA-256 已变化")
    for file, expected in trace["outputs_sha256"].items():
        path = dest / file
        require(dest in path.resolve().parents, f"{file} 超出成品目录")
        if fingerprint(path) != expected:
            errors.append(f"成品 {file} SHA-256 已变化")
    if result["status"] != "blocked":
        files = {f for f in LINKS.values() if (dest / f).is_file() and (dest / f).stat().st_size}
        errors.extend(check_contract(trace["contract"], result, files))
    if errors:
        raise Conflict(*errors)
    return {"verified": True, "case_id": result["case_id"], "status": result["status"],
            "sources": len(trace["sources"]), "outputs": len(trace["outputs_sha256"])}
