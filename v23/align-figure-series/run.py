"""已确认空槽的单色透明剪影合成。python run.py spec.json outdir [--icons 母版目录]"""
import argparse
import hashlib
import io
import json
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

from PIL import Image


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"JSON 重复键 {key!r}")
        obj[key] = value
    return obj


def label(value):
    return isinstance(value, str) and value.strip() == value and bool(value)


def file_key(name):
    require(label(name), "路径或图号不能为空")
    key = unicodedata.normalize("NFKC", name).casefold()
    require(label(key) and not key.endswith(".") and not re.search(r'[/\\:*?"<>|\x00-\x1f]', key)
            and not re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", key.split(".")[0]),
            f"不安全的路径段或图号 {name!r}")
    return key


def pixels(root, name, mask, previous, hashes, aliases):
    # 两个根目录只从命令行确定，禁止配置把读取位置指向上层或外部。
    require(label(name), "缺少相对路径")
    names = Path(name).parts
    require(names, "路径不能为空")
    key = "/".join(file_key(part) for part in names)
    require(aliases.setdefault((root, key), name) == name, f"素材路径碰撞 {name}")
    path = (root / name).resolve()
    require(path.is_relative_to(root) and path.is_file(), f"素材缺失或越界 {name}")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(previous.get(name, digest) == digest, f"同名素材已变 {name}，复核后改用新文件名")
    hashes[name] = digest
    with Image.open(io.BytesIO(raw), formats=("PNG",) if mask else ("PNG", "JPEG", "BMP")) as im:
        require(getattr(im, "n_frames", 1) == 1, f"{name} 需要单帧素材")
        require(im.mode in ("1", "L", "LA", "RGB", "RGBA", "P"), f"{name} 不支持 {im.mode}")
        if im.format == "PNG":
            require(raw[24] <= 8, f"{name} 不支持高位深 PNG")
        if mask:
            require("A" in im.getbands() or "transparency" in im.info, f"{name} 需要带透明度的 PNG")
            alpha = im.convert("RGBA").getchannel("A")
            require(alpha.getbbox(), f"{name} 图标全透明")
            return alpha
        return im.convert("RGBA")


def layout(fig, size, roles):
    boxes = []
    counts = fig["counts"]
    require(isinstance(counts, dict) and isinstance(fig["slots"], list), "counts 须为对象，slots 须为数组")
    for name, n in counts.items():
        require(name in roles and type(n) is int and n >= 0, f"非法计数或未知角色 {name!r}")
    for i, slot in enumerate(fig["slots"], 1):
        role, box = slot["role"], slot["box"]
        require(role in roles, f"槽 {i} 未知角色 {role!r}")
        require(isinstance(box, list) and len(box) == 4 and all(type(k) is int for k in box),
                f"槽 {i} 须给出四个整数")
        x, y, r, b = box
        require(0 <= x < r <= size[0] and 0 <= y < b <= size[1], f"槽 {i} 越界或为空")
        for j, (a, c, d, e) in enumerate(boxes, 1):
            require(r <= a or b <= c or x >= d or y >= e, f"槽 {j} 与 {i} 重叠")
        boxes.append(box)
    seen = Counter(s["role"] for s in fig["slots"])
    require(seen == Counter(counts), f"计数不符，要求 {counts}，实际 {dict(seen)}")


def stamp(canvas, box, alpha, color, ink_px):
    x, y, r, b = box
    w, h = r - x, b - y
    ratio = ink_px / max(alpha.size) if ink_px else min(w / alpha.width, h / alpha.height)
    dx, dy = (max(1, int(n * ratio + .5)) for n in alpha.size)
    require(dx <= w and dy <= h, f"槽 {box} 放不下指定的墨迹长边")
    a = alpha.resize((dx, dy), Image.Resampling.BILINEAR)
    require(a.getbbox(), f"槽 {box} 缩放后图案不可见")
    if ink_px:
        require(a.getbbox() == (0, 0, dx, dy), f"槽 {box} 缩小后丢失极淡边缘，需复核母版")
    patch = Image.new("RGBA", a.size, color)
    patch.putalpha(a)
    left, top = x + (w - dx) // 2, y + (h - dy) // 2
    canvas.alpha_composite(patch, (left, top))
    x0, y0, x1, y1 = a.getbbox()
    return [left + x0, top + y0, left + x1, top + y1]


def generate(spec, out, icons=None):
    require(not out.is_symlink() and (not out.exists() or (out.is_dir() and not any(out.iterdir()))),
            "输出目录须不存在或为空，且不能是符号链接")
    data = json.loads(spec.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    roles, figures = data["roles"], data["figures"]
    require(isinstance(roles, dict) and roles and isinstance(figures, list) and figures,
            "需要非空 roles 对象及 figures 数组")
    root = spec.parent.resolve()
    icon_root = icons.resolve() if icons else root
    old = data.get("sha256", {})
    hashes = {"icons": {}, "images": {}}
    fit, target = data.get("fit", "ink"), data.get("ink_px")
    require(fit in ("ink", "canvas"), "fit 须为 ink 或 canvas")
    require(target is None or (type(target) is int and target > 0 and fit == "ink"),
            "ink_px 须为正整数且只适用于 ink 模式")
    assets, legend, aliases = {}, {}, {}
    for key, role in roles.items():
        meaning = role.get("meaning", key)
        require(label(key) and label(meaning) and re.fullmatch(r"#[0-9a-fA-F]{6}", role["color"]),
                f"角色、色义或颜色错误 {key!r}")
        alpha = pixels(icon_root, role["icon"], True, old.get("icons", {}), hashes["icons"], aliases)
        assets[key] = (alpha.crop(alpha.getbbox()) if fit == "ink" else alpha, role["color"])
        legend[key] = {"meaning": meaning, "color": role["color"]}

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".series-") as scratch:
        stage = Path(scratch)
        ids, placed = set(), []
        for fig in figures:
            name = fig["id"]
            token = file_key(name)
            require(token not in ids, f"重复图号 {name!r}")
            ids.add(token)
            canvas = pixels(root, fig["image"], False, old.get("images", {}), hashes["images"], aliases)
            try:
                layout(fig, canvas.size, roles)
                for index, slot in enumerate(fig["slots"], 1):
                    role = slot["role"]
                    ink = stamp(canvas, slot["box"], *assets[role], target)
                    placed.append(dict(figure=name, ordinal=index, role=role,
                                       icon=roles[role]["icon"], slot=slot["box"], ink=ink))
            except ValueError as exc:
                raise ValueError(f"{name} 的 {exc}") from exc
            options = {k: canvas.info[k] for k in ("dpi", "icc_profile") if k in canvas.info}
            with (stage / f"{name}.png").open("xb") as file:
                canvas.save(file, format="PNG", **options)
        style = {"roles": roles, "figures": figures, "fit": fit, "ink_px": target, "legend": legend,
                 "path_root": {"images": "spec_dir", "icons": "--icons" if icons else "spec_dir"},
                 "sha256": hashes, "placements": placed}
        payload = json.dumps(style, ensure_ascii=False, indent=2, allow_nan=False)
        (stage / "style.json").write_text(payload + "\n", encoding="utf-8")
        stage.rename(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("outdir", type=Path)
    parser.add_argument("--icons", type=Path, help="另指定获准的图标根目录，默认与配置同级")
    args = parser.parse_args()
    try:
        generate(args.spec, args.outdir, args.icons)
    except Exception as error:
        sys.exit(f"未交付 | {error}")
