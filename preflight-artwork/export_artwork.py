"""Run only with a trusted, inspected make_figure module in an isolated workspace."""

from pathlib import Path
import sys
import runpy
import json
import re
import subprocess
import tempfile
import io
import hashlib
import warnings
import math
import matplotlib

matplotlib.use("Agg")
from PIL import Image


def command(*args):
    return subprocess.run(
        list(map(str, args)), check=True, capture_output=True, timeout=50
    ).stdout.decode(errors="replace")


def comp(v):
    return {
        "lzw": "tiff_lzw",
        "none": "raw",
        "uncompressed": "raw",
        "deflate": "tiff_adobe_deflate",
        "zip": "tiff_adobe_deflate",
        "packbits": "packbits",
    }.get(str(v).lower(), str(v).lower())


def mode(v):
    v = str(v).upper()
    return {"GREYSCALE": "L", "GRAYSCALE": "L", "GRAY": "L", "GREY": "L"}.get(v, v)


def run(spec, source, out):
    cfg = json.loads(spec.read_text())
    out.mkdir(parents=True, exist_ok=True)
    used = set()
    checks = {}
    notes = {}

    def get(*keys, default=None):
        for k in keys:
            if k in cfg:
                used.add(k)
                return cfg[k]
        return default

    def log(k, r, m, ok):
        checks[k] = {"required": r, "measured": m, "pass": bool(ok)}

    name = get("file_name")
    if not name or Path(name).name != name:
        raise ValueError("single output filename")
    f = out / name
    if f.is_symlink() or f.resolve() in [spec.resolve(), source.resolve()]:
        raise ValueError("unsafe output")
    ext = f.suffix.lower()[1:].replace("tiff", "tif")
    fmt = str(get("format", "file_format", default=ext)).lower().replace("tiff", "tif")
    if fmt not in ("tif", "pdf", "eps") or fmt != ext:
        raise ValueError("format or extension")
    dpi = float(get("dpi", "resolution_dpi", "resolution", default=300))

    def dimension(key):
        mm = get(key + "_mm")
        if mm is not None:
            return float(mm) / 25.4
        inch = get(key + "_in", key + "_inch", key + "_inches")
        if inch is not None:
            return float(inch)
        v = get(key)
        if v is not None:
            return (
                float(v)
                / {"mm": 25.4, "cm": 2.54, "in": 1, "inch": 1, "pt": 72}[
                    get("unit", "units")
                ]
            )

    sys.path.insert(0, str(source.resolve().parent))
    with matplotlib.rc_context(
        {"pdf.fonttype": 42, "ps.fonttype": 42, "savefig.bbox": None}
    ):
        fig = runpy.run_path(str(source))["make_figure"]()
        dims = [dimension("width"), dimension("height")]
        a, b = fig.get_size_inches()
        w, h = dims
        w = w if w is not None else (h * a / b if h is not None else a)
        h = h if h is not None else w * b / a
        if (
            not all(math.isfinite(x) and x > 0 for x in [w, h, dpi])
            or w * h * dpi**2 > 80000000
        ):
            raise ValueError("inspect render size")
        fig.set_size_inches(w, h)
        transparent = get("transparent", "transparency", default=False)
        if type(transparent) is not bool:
            raise ValueError("map transparency to a boolean")
        opts = dict(dpi=dpi, transparent=transparent, bbox_inches=None)
        if not transparent:
            opts["facecolor"] = "white"
        with warnings.catch_warnings(record=True) as wr:
            warnings.simplefilter("always")
            if fmt == "tif":
                pixels = tuple(round(x * dpi) for x in [w, h])
                fig.set_size_inches(*[(n + 0.001) / dpi for n in pixels])
                buf = io.BytesIO()
                fig.savefig(buf, format="png", **opts)
                buf.seek(0)
                color = mode(
                    get(
                        "color_mode",
                        "mode",
                        "color_space",
                        default="RGBA" if transparent else "RGB",
                    )
                )
                compression = comp(
                    get("compression", "tiff_compression", default="raw")
                )
                im = Image.open(buf)
                if im.size != pixels:
                    raise ValueError("native pixel dimensions")
                if color not in ["RGB", "CMYK", "L", "RGBA"] or (
                    transparent and color != "RGBA"
                ):
                    raise ValueError("check color and alpha specification")
                im.convert(color).save(
                    f, format="TIFF", compression=compression, dpi=(dpi, dpi)
                )
            else:
                fig.savefig(f, format=fmt, **opts)
            issues = sorted(
                set(
                    str(v.message)
                    for v in wr
                    if re.search("glyph|layout|clipp", str(v.message), re.I)
                )
            )
            log("render_warnings", [], issues, not issues)
    import matplotlib.pyplot as plt

    plt.close(fig)
    if fmt == "tif":
        with Image.open(f) as im:
            im.load()
            log("format", "TIFF", im.format, im.format == "TIFF")
            log("pixels", pixels, im.size, pixels == im.size)
            rates = [float(im.tag_v2[k]) for k in [282, 283]]
            unit = im.tag_v2.get(296)
            log(
                "dpi",
                dpi,
                dict(xy=rates, unit=unit),
                unit == 2 and max(abs(x - dpi) for x in rates) < 0.01,
            )
            log("color_mode", color, im.mode, im.mode == color)
            c = comp(im.info.get("compression"))
            log("compression", compression, c, c == compression)
            alpha = "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 255
            log("transparent", transparent, alpha, transparent == alpha)
            measured = [n / d for n, d in zip(im.size, rates)] if unit == 2 else [0, 0]
            thumb = im.convert("RGB")
            tol = 0.501 / dpi
    else:
        import fitz

        with tempfile.TemporaryDirectory() as tmp:
            doc = f
            if fmt == "eps":
                head = f.read_bytes()[:8192]
                log(
                    "format",
                    "EPS",
                    head[:24].decode("ascii", "replace"),
                    "EPSF" in str(head[:40]),
                )
                bb = re.search(
                    rb"^%%HiResBoundingBox:\s*(.+)$", head, re.M
                ) or re.search(rb"^%%BoundingBox:\s*(.+)$", head, re.M)
                left, t, r, u = map(float, bb.group(1).split())
                measured = [(r - left) / 72, (u - t) / 72]
                doc = Path(tmp) / "proof.pdf"
                command(
                    "gs",
                    "-q",
                    "-dSAFER",
                    "-dEPSCrop",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-sDEVICE=pdfwrite",
                    "-sOutputFile=" + str(doc),
                    f,
                )
                notes["eps"] = (
                    "Geometry from original DSC. Font and vector observations from converted proof only."
                )
            with fitz.open(doc) as pdf:
                page = pdf[0]
                if fmt == "pdf":
                    log("format", "PDF", pdf.metadata.get("format"), pdf.is_pdf)
                    measured = [page.rect.width / 72, page.rect.height / 72]
                tol = 0.01 / 72
                log("pages", 1, len(pdf), len(pdf) == 1)
                pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                thumb = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                drawing = page.get_drawings()
                widths = [
                    x["width"]
                    for x in drawing
                    if x.get("color") is not None and x.get("width") is not None
                ]
                notes.update(
                    paths=len(drawing),
                    minimum_stroke=min(widths, default=None),
                    images=len(page.get_images()),
                    fonts=command("pdffonts", doc).splitlines()[2:],
                )
                if fmt == "pdf":
                    images = page.get_image_info()
                    resolution = []
                    for img in images:
                        x1, y1, x2, y2, _, _ = img["transform"]
                        resolution.append(
                            [
                                72 * img["width"] / math.hypot(x1, y1),
                                72 * img["height"] / math.hypot(x2, y2),
                            ]
                        )
                    notes["embedded_dpi"] = resolution
                    for field in ("dpi", "resolution", "resolution_dpi"):
                        if field in cfg and resolution:
                            log(
                                field,
                                cfg[field],
                                resolution,
                                min(min(r) for r in resolution) + 0.05
                                >= float(cfg[field]),
                            )
                    for field in ("transparent", "transparency"):
                        if field in cfg:
                            # Only conclusive when transparency is found. Opaque pixels alone do not exclude blend groups.
                            has_alpha = any(x[1] for x in page.get_images()) or any(
                                (p.get(k) is not None and p[k] < 1)
                                for p in drawing
                                for k in ("fill_opacity", "stroke_opacity")
                            )
                            if has_alpha:
                                log(field, cfg[field], True, cfg[field] is True)
                    embed = get("embed_fonts", "fonts_embedded", "font_embedding")
                    if embed is not None:
                        fonts = page.get_fonts(full=True)
                        embedded = [
                            bool(pdf.extract_font(x[0])[-1]) for x in fonts if x[0] > 0
                        ]
                        log(
                            "embed_fonts",
                            embed,
                            embedded,
                            type(embed) is bool
                            and bool(fonts)
                            and len(embedded) == len(fonts)
                            and all(x == embed for x in embedded),
                        )
                    minimum = get("min_line_width_pt", "min_linewidth_pt")
                    if minimum is not None:
                        log(
                            "min_line_width_pt",
                            minimum,
                            notes["minimum_stroke"],
                            widths and min(widths) + 1e-5 >= float(minimum),
                        )
                    vector = get("require_vector")
                    if vector is not None:
                        content = [
                            path
                            for path in drawing
                            if path.get("items")
                            and (
                                path.get("color") is not None
                                or (
                                    path.get("fill") is not None
                                    and abs(
                                        path["rect"].width * path["rect"].height
                                        - page.rect.width * page.rect.height
                                    )
                                    > 1
                                )
                            )
                        ]
                        log(
                            "require_vector",
                            vector,
                            dict(
                                content_paths=len(content), embedded_images=len(images)
                            ),
                            vector is False
                            or (vector is True and bool(content) and not images),
                        )
        for k in ("dpi", "resolution", "resolution_dpi", "transparent", "transparency"):
            if k in cfg and k not in checks:
                used.discard(k)
    log(
        "nonuniform_render",
        True,
        thumb.getextrema(),
        any(a != b for a, b in thumb.getextrema()),
    )
    mm_tol = get("tolerance_mm", "size_tolerance_mm")
    for key, d, m in zip(("width_mm", "height_mm"), dims, measured):
        if d is not None:
            log(
                key,
                d * 25.4,
                m * 25.4,
                abs(d - m) * 25.4
                <= (float(mm_tol) if mm_tol is not None else tol * 25.4) + 1e-7,
            )
    limit = get("max_file_size_bytes", "max_bytes")
    if limit is not None:
        log(
            "max_file_size_bytes",
            limit,
            f.stat().st_size,
            0 < f.stat().st_size <= int(limit),
        )
    for key in cfg.keys() - used:
        log(key, cfg[key], None, False)
    report = dict(
        file_name=name,
        bytes=f.stat().st_size,
        sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
        checks=checks,
        observations=notes,
        all_pass=all(x["pass"] for x in checks.values()),
    )
    (out / "preflight.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    )
    print(
        "all_pass",
        report["all_pass"],
        "unmet",
        [k for k, x in checks.items() if not x["pass"]],
    )
    return report


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
