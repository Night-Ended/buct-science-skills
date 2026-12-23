"""Patch selected text, embedded values and slide order without rebuilding a deck."""

import json
import re
from decimal import Decimal
import sys
from pathlib import Path
from pptx import Presentation
from io import BytesIO
from contract import parse, digest
from opc import Package, need, xp, one, RID, series_values

PRES = "ppt/presentation.xml"


def numeric_span(full, start, end):
    if full[start].isdigit() and start:
        need(full[start-1] not in ".+-−/" and not full[start-1].isdigit()
             and not re.search(r"(?:\d[,，eE]|/\s*)$", full[:start]), "partial number or sign")
    if full[end-1].isdigit() and end < len(full):
        need(not full[end].isdigit() and not re.match(r"(?:[.,，]\d|[eE][-+]?\d|/)", full[end:]),
             "partial number")


def change_text(node, change, caption=False):
    para = change["paragraph"]
    need(type(para) is int and para >= 0, "paragraph")
    p = xp(node, "./p:txBody/a:p|./a:txBody/a:p")[para]
    need(not xp(p, "./a:br|./a:fld"), "manual edit required for breaks or fields")
    runs = xp(p, "./a:r/a:t")
    old, new = change["before"], change["after"]
    need(
        isinstance(old, str)
        and old
        and isinstance(new, str)
        and not any(c in new for c in "\r\n\v"),
        "invalid replacement",
    )
    full = "".join(r.text or "" for r in runs)
    if caption:
        from figure_label import rewrite
        rewrite(runs,change)
        return
    if "run" in change:
        idx = change["run"]
        need(type(idx) is int and idx >= 0 and runs[idx].text == old, "original run")
        start = sum(len(r.text or "") for r in runs[:idx])
        numeric_span(full, start, start + len(old))
        runs[idx].text = new
    else:
        start = change.get("start", full.find(old))
        need(
            type(start) is int
            and start >= 0
            and full[start : start + len(old)] == old
            and ("start" in change or full.find(old, start + 1) < 0),
            "missing or ambiguous span",
        )
        end = start + len(old)
        numeric_span(full, start, end)
        pos, remain = 0, new
        for r in runs:
            val = r.text or ""
            stop = pos + len(val)
            if pos < end and stop > start:
                a, b = max(start - pos, 0), min(end - pos, len(val))
                n = len(remain) if stop >= end else b - a
                r.text = val[:a] + remain[:n] + val[b:]
                remain = remain[n:]
            pos = stop
        need(
            "".join(r.text or "" for r in runs) == full[:start] + new + full[end:],
            "span replay",
        )


def linked_values(changes):
    """Conservative conflict check. Explicit fact IDs can span pages."""

    def values(value):
        text = str(value).replace("−", "-")
        return [
            Decimal(n) for n in re.findall(r"[+-]?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?", text)
        ]

    links = {}
    for change in changes:
        before, after = values(change["before"]), values(change["after"])
        label = change.get("fact")
        if label is not None:
            need(isinstance(label, str) and label.strip(), "empty fact id")
            need(len(before) == len(after) == 1, "use a single value per linked edit")
            key = ("fact", label)
        elif len(before) == len(after) == 1:
            key = (change["page"], before[0])
        else:
            continue
        links.setdefault(key, []).append((change.get("kind"), before[0], after[0]))
    for key, items in links.items():
        if key[0] == "fact" or any(kind == "chart" for kind, _, _ in items):
            need(
                len({(a, b) for _, a, b in items}) == 1,
                "contradictory values; verify source and identify independent facts",
            )


def edit(src, changes, out, *, verified_record=False, caption=False):
    need(not (caption and verified_record), "conflicting edit permissions")
    if out.exists():
        raise FileExistsError(out)
    cfg = parse(changes)
    if isinstance(cfg, list):
        cfg = dict(changes=cfg)
    linked_values(cfg["changes"])
    serializations=[]
    pkg = Package(src.read_bytes())
    ids = one(xp(pkg.xml(PRES), "./p:sldIdLst"))
    pages = [pkg.target(PRES, "slide", i.get(RID)) for i in ids]
    count = len(pages)
    need(len(set(pages)) == count, "shared slide part")
    note_parts = []
    for path in pages:
        key = str(Path(path).parent / "_rels" / (Path(path).name + ".rels"))
        if key in pkg.files and any(r.get("Type", "").endswith("/notesSlide") for r in pkg.xml(key)):
            note_parts.append(pkg.target(path, "notesSlide"))
    need(len(note_parts) == len(set(note_parts)), "shared notes part")
    order = cfg.get("order", list(range(1, count + 1)))
    need(
        all(type(i) is int for i in order)
        and sorted(order) == list(range(1, count + 1)),
        "permutation",
    )
    need(cfg.get("source_sha256", digest(src)) == digest(src), "wrong source version")
    need(cfg.get("count", count) == count, "slide count")
    if "seconds" in cfg:
        times = cfg["durations"]
        need(
            len(times) == count
            and all(type(t) is int and t > 0 for t in times)
            and sum(times) <= cfg["seconds"],
            "time",
        )
    need(
        all(type(i) is int and 1 <= i <= count for i in cfg.get("frozen", [])),
        "frozen index",
    )
    edited, seen, charts = set(), set(), []
    text_nodes = {}
    for c in cfg["changes"]:
        i = c["page"]
        need(
            type(i) is int and 1 <= i <= count and i not in cfg.get("frozen", []),
            "page locked or invalid",
        )
        part = pages[i - 1]
        kind = c.get("kind", "text")
        if caption:
            need(kind=="text" and len(cfg["changes"])==1,"unique text label required")
            obj=one(s for s in xp(pkg.xml(part),"./p:cSld/p:spTree//p:sp")
                    if int(one(xp(s,"./p:nvSpPr/p:cNvPr")).get("id"))==c["shape"])
        elif kind == "notes":
            part = pkg.target(part, "notesSlide")
            obj = one(xp(pkg.xml(part), ".//p:sp[p:nvSpPr/p:nvPr/p:ph[@type='body']]"))
        else:
            obj = one(
                s
                for s in xp(
                    pkg.xml(part),
                    "./p:cSld/p:spTree/p:sp|./p:cSld/p:spTree/p:graphicFrame",
                )
                if int(one(xp(s, "./*/p:cNvPr")).get("id")) == c["shape"]
            )
        if kind == "chart":
            ref = one(xp(obj, ".//c:chart"))
            # Reject references shared by other shapes or charts.
            key = pkg.target(part, "chart", ref.get(RID))
            refs = [
                pkg.target(path, "chart", r.get(RID))
                for path in pages
                for r in xp(pkg.xml(path), ".//c:chart")
            ]
            need(refs.count(key) == 1, "shared chart")
            target = (part, c["shape"], "chart", c["series"], c["point"])
            need(target not in seen, "duplicate point")
            seen.add(target)
            edited.update(series_values(pkg, part, ref, c, signed_audit=serializations if verified_record else None))
            charts.append((part, c))
            continue
        if kind == "cell":
            row, col = c["cell"]
            need(min(row, col) >= 0, "table index")
            obj = xp(xp(obj, ".//a:tbl/a:tr")[row], "./a:tc")[col]
        need(kind in ("cell", "notes", "text"), "unsupported object")
        target = (
            part,
            c.get("shape") if kind != "notes" else None,
            tuple(c.get("cell", [])),
            c["paragraph"],
        )
        for old in seen:
            if old[:-1] == target:
                need(
                    "run" in c and old[-1] is not None and c["run"] != old[-1],
                    "repeat paragraph in separate rounds",
                )
        seen.add((*target, c.get("run")))
        change_text(obj, c, caption=caption)
        text_nodes[part] = [n.text or "" for n in xp(pkg.xml(part), ".//a:t")]
        edited.add(part)
    if order != list(range(1, count + 1)):
        prior = list(ids)
        ids[:] = [prior[i - 1] for i in order]
        edited.add(PRES)
    final = pkg.dump(edited)
    check = Package(final)
    actual = [
        check.target(PRES, "slide", el.get(RID))
        for el in one(xp(check.xml(PRES), "./p:sldIdLst"))
    ]
    need(actual == [pages[i - 1] for i in order], "order readback")
    for part, expected in text_nodes.items():
        need(
            [n.text or "" for n in xp(check.xml(part), ".//a:t")] == expected,
            "text readback",
        )
    for part, c in charts:
        obj = one(
            o
            for o in xp(check.xml(part), "./p:cSld/p:spTree/p:graphicFrame")
            if int(one(xp(o, "./*/p:cNvPr")).get("id")) == c["shape"]
        )
        series_values(check, part, one(xp(obj, ".//c:chart")), c, True)
    original = Package(src.read_bytes())
    diff = sorted(k for k in check.files if check.files[k] != original.files[k])
    need(
        set(diff) <= edited and set(check.files) == set(original.files),
        "unrelated parts changed",
    )
    need(len(Presentation(BytesIO(final)).slides) == count, "cannot reopen")
    with out.open("xb") as f:
        f.write(final)
    audit = dict(
        before=digest(src),
        after=digest(out),
        order=order,
        parts=diff,
        changes=cfg["changes"],
    )
    if serializations:
        audit["verified_excel_spellings"]=serializations
    print(json.dumps(audit, ensure_ascii=False))
    return audit


if __name__ == "__main__":
    edit(*map(Path, sys.argv[1:]))
