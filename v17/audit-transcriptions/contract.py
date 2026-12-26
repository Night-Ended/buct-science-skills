"""把工单中的可机读条件转成可报告的检查，不执行输入提供的代码。"""
import hashlib
import re
from decimal import Decimal
from pathlib import Path

from audit import FILES
from engine import require


def fields(spec):
    where = "case.json.output_contract"
    if isinstance(spec, dict) and ("required" in spec or "required_fields" in spec):
        names = spec.get("required", spec.get("required_fields"))
        if "properties" in spec:
            require(isinstance(names, list) and isinstance(spec["properties"], dict), where, "未知合同结构")
            props = spec["properties"]
            require(all(isinstance(v, dict) for v in props.values()), where, "properties 需逐字段描述")
            spec = {k: dict(props.get(k, {}), required=k in names)
                    for k in dict.fromkeys([*names, *props])}
        else:
            require(set(spec) <= {"required", "required_fields"}, where, "未识别的合同约束")
            spec = names
    if isinstance(spec, list):
        require(all(isinstance(k, str) and k.strip() for k in spec), where, "需要有效字段名")
        return {k: {"required": True} for k in spec}
    require(isinstance(spec, dict), where, "需要字段名列表或逐字段对象")
    for k, rule in spec.items():
        pos = where + "." + k
        require(k.strip() and isinstance(rule, dict), pos, "需包含字段描述")
        require(type(rule.get("required", True)) is bool, pos, "required 须为布尔值")
        if "type" in rule:
            require(isinstance(rule["type"], str), pos, "type 须为字符串")
    return spec


def type_matches(value, kind):
    kind = kind.lower().strip()
    if kind in ("str", "string", "text", "path", "file", "filepath", "file_path"):
        return isinstance(value, str)
    if kind in ("int", "integer"):
        return type(value) is int
    if kind in ("float", "number"):
        return type(value) in (int, float, Decimal)
    if kind in ("bool", "boolean"):
        return type(value) is bool
    if kind in ("array", "list"):
        return isinstance(value, list)
    if kind in ("object", "dict", "map"):
        return isinstance(value, dict)
    if kind == "null":
        return value is None
    if kind.endswith("[]"):
        return isinstance(value, list) and all(type_matches(v, kind[:-2]) for v in value)
    items = re.fullmatch(r"(?:list|array)\[(.+)\]", kind)
    return bool(items and isinstance(value, list) and all(type_matches(v, items[1]) for v in value))


def validate(spec, result, stage, destination, digest, extra_paths=None):
    """常规文件指针始终检查，只允许指向本次阶段目录内的实际成品。"""
    errors = []
    pointers = {**FILES, **(extra_paths or {})}
    for k, name in pointers.items():
        path = stage / name
        pointer = result.get(k)
        if (pointer not in (name, str(destination / name), str(destination.resolve() / name)) or path.is_symlink() or
                not path.is_file() or digest(path) != result["artifact_sha256"].get(name)):
            errors.append(f"{k} 应指向本次产生且摘要相符的 {name}")
    for k, rule in spec.items():
        pos = "case.json.output_contract." + k
        if k not in result:
            if rule.get("required", True):
                errors.append(pos + " 缺必需字段")
            continue
        constraints = set(rule) - {"required", "type", "value", "description", "description_zh",
                                   "items", "enum", "const", "title"}
        if constraints:
            errors.append(f"{pos} 未核验的约束 {sorted(constraints)}")
        v = result[k]
        kind = rule.get("type")
        if kind and not type_matches(v, kind):
            errors.append(f"{pos} 类型不符或不支持 {kind}")
        if kind is not None and not kind.strip():
            errors.append(pos + " 空类型")
        if kind and kind.lower().strip() in ("path", "file", "filepath", "file_path") and k not in pointers:
            errors.append(pos + " 未对应本批产物")
        if "items" in rule:
            items = rule["items"]
            expected = items.get("type") if isinstance(items, dict) else items
            if (not isinstance(expected, str) or not isinstance(v, list) or
                    any(not type_matches(x, expected) for x in v)):
                errors.append(pos + " 数组元素类型无法满足")
        for name in ("value", "const"):
            if name in rule and (type(v) is not type(rule[name]) or v != rule[name]):
                errors.append(f"{pos}.{name} 与实际交付值不符")
        if "enum" in rule and (not isinstance(rule["enum"], list) or v not in rule["enum"]):
            errors.append(pos + " 不符合枚举")
    return errors


def source_name(entry, where, root, absolute=None):
    """同一清单项的显式路径必须一致。name 仅在没有专用路径字段时用作文件名。"""
    fields = [k for k in ("file", "path", "relative_path") if k in entry]
    if not fields:
        fields = ["filename" if "filename" in entry else "name"]
    resolved = {}
    for key in fields:
        value = entry.get(key)
        require(isinstance(value, str) and value, where, f"缺有效文件名 {key}")
        path = Path(value)
        require(".." not in path.parts, where, "输入路径包含上级目录")
        if path.is_absolute():
            original = str(path)
            if absolute is not None and original in absolute:
                relative = Path(absolute[original])
                require(relative.parts and not relative.is_absolute() and ".." not in relative.parts
                        and path.parts[-len(relative.parts):] == relative.parts, where, "复算原件相对位置不符")
                path = relative
            else:
                require(path.is_relative_to(root), where, "输入文件在输入根目录之外")
                path = path.relative_to(root)
                if absolute is not None:
                    absolute[original] = path.as_posix()
        resolved[key] = path.as_posix()
    require(len(set(resolved.values())) == 1, where, f"路径冲突 {resolved!r}")
    return next(iter(resolved.values()))


def verify_bytes(entry, content, where, name):
    for size in ("size", "size_bytes", "bytes"):
        if size in entry:
            require(type(entry[size]) is int and entry[size] == len(content), f"{where} {name}", "字节数不符")
    for field in ("sha256", "sha256_hex", "digest", "hash", "checksum"):
        if field not in entry:
            continue
        expected = entry[field]
        if isinstance(expected, dict):
            expected = expected.get("sha256")
        require(isinstance(expected, str), where, "摘要须为 SHA-256 字符串")
        expected = expected.strip().lower().removeprefix("sha256:")
        require(re.fullmatch("[a-f0-9]{64}", expected) and
                hashlib.sha256(content).hexdigest() == expected, f"{where} {name}", "SHA-256 不符")


def verify_table(table, index, root, data):
    """直接校验传给 CSV 解析器的同一份字节，避免另选文件或二次取样。"""
    where = f"dictionary.json.tables[{index}]"
    name = source_name(table, where, root)
    require(name == table["file"], where, "表来源须为规范相对路径")
    verify_bytes(table, data, where, name)


HASH_KEYS = {"sha256", "sha256_hex", "digest", "hash", "checksum"}


def verify_sources(case, read, load_json, root, pinned, absolute=None):
    """检查清单列出的每一项，包括没有参与计算的附表。摘要基于原始字节。"""
    checks = []

    def item(entry, where):
        if isinstance(entry, str):
            entry = {"path": entry}
        require(isinstance(entry, dict), where, "清单项须为文件名或对象")
        name = source_name(entry, where, root, absolute)
        verify_bytes(entry, read(name), where, name)
        if HASH_KEYS.intersection(entry):
            pinned.add(name)
        checks.append(name)

    def inspect(entries, where):
        if isinstance(entries, list):
            for i, entry in enumerate(entries):
                item(entry, f"{where}[{i}]")
        elif isinstance(entries, dict):
            if "files" in entries or "inputs" in entries:
                for key in ("files", "inputs"):
                    if key in entries:
                        inspect(entries[key], where + "." + key)
            elif any(k in entries for k in ("path", "file", "name", "filename", "relative_path")):
                item(entries, where)
            else:
                for key, value in entries.items():
                    if isinstance(value, dict):
                        entry = dict(value)
                        if not any(k in entry for k in ("path", "file", "name", "filename", "relative_path")):
                            entry["path"] = key
                    elif isinstance(value, str) and (len(value) == 64 or value.lower().startswith("sha256:")):
                        entry = dict(path=key, sha256=value)
                    elif where.endswith("sha256"):
                        entry = dict(path=key, sha256=value)
                    else:
                        entry = value
                    item(entry, f"{where}[{key!r}]")
        else:
            item(entries, where)

    seen = set()
    for key in ("inputs", "input_files", "files", "input_manifest", "manifest", "input_sha256"):
        if key not in case:
            continue
        entries = case[key]
        if key in ("input_manifest", "manifest") and isinstance(entries, str):
            seen.add(entries)
            entries = load_json(entries)
        inspect(entries, "case.json." + key)
    for filename in ("input_manifest.json", "manifest.json"):
        if filename not in seen and (root / filename).exists():
            inspect(load_json(filename), filename)
    return list(dict.fromkeys(checks))
