"""Index PDF blocks. Verify a reading plan against physical pages, never OCR alone."""

import hashlib
import json
import math
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import fitz
from contract import parse
import notes


def norm(s):
    return " ".join(s.replace("−", "-").split())


def require(ok, why):
    if not ok:
        raise ValueError(why)


def split_clauses(text):
    # Do not split inside decimal-comma values or grouped thousands.
    return re.split(r"[;。；\n]|(?<!\d)[,，]|[,，](?!\d)|(?<=\.)\s+", text)


def match_effect(quote, claim, effect):
    """One signed estimate per simple clause. Do not infer a contrast from prose."""
    value = Decimal(str(effect["value"]))
    unit = norm(effect["unit"])
    require(value.is_finite() and unit, "effect value/unit")
    for text, key in [(quote, "source_scope"), (claim, "slide_scope")]:
        tag = norm(effect[key])
        require(tag, "missing scope")
        clauses = split_clauses(text)
        hits = [norm(c) for c in clauses if tag in norm(c)]
        require(len(hits) == 1, "ambiguous or missing scope")
        part = re.sub(r"([+\-])\s+(?=\d)", r"\1", hits[0])
        # A different population in between, another estimate, negation or a
        # converted unit requires an explicit separate reading, never a guess.
        label = re.escape(tag)
        if tag[-1].isascii() and tag[-1].isalnum():
            label += r"(?![A-Za-z0-9_])"
        m = re.fullmatch(
            label + r"\s*(?:[:：=]|change|difference|Δ|变化|差值)?\s*"
            r"([+\-]?\d+(?:\.\d+)?)\s*" + re.escape(unit) + r"[.]?",
            part,
        )
        require(m and Decimal(m[1]) == value, "scope, sign, value or unit mismatch")
    if (
        norm(effect["source_scope"]).casefold()
        != norm(effect["slide_scope"]).casefold()
    ):
        require(
            effect.get("scope_equivalence_source", "").strip(),
            "population translation evidence",
        )


def literal(needle, text):
    # Reject partial numbers and a dropped sign at the start of a quote.
    s = norm(needle)
    a = r"(?<![A-Za-z0-9_.+\-])" if s and s[0].isascii() and s[0].isalnum() else ""
    b = r"(?![A-Za-z0-9_]|\.\d)" if s and s[-1].isascii() and s[-1].isalnum() else ""
    if s and s[0].isdigit():
        a += r"(?<!\d[,，])"
    if s and s[-1].isdigit():
        b += r"(?![,，]\d)"
    return bool(s and re.search(a + re.escape(s) + b, norm(text)))


def exhibit(c, blocks):
    """Require repeated label on each continued page and a local data block."""
    x = c["exhibit"]
    label = norm(x["label"])
    require(
        re.fullmatch(
            r"(?i)(?:supplementary )?(?:fig(?:ure)?\.?|table|图|表)\s*S?\d+[a-z]?",
            label,
        ),
        "use a printed exhibit identifier",
    )
    pages = []
    for i, key in enumerate(x["headings"]):
        row = blocks[key]
        title = norm(row["text"])
        require(
            re.match(re.escape(label) + r"(?![A-Za-z0-9]|\.\d)", title),
            "wrong exhibit or supplement",
        )
        tail = title[len(label) :].lstrip(" .:：-(")
        cont = bool(re.match(r"(?i)(?:continued\b|cont\.|续)", tail))
        require(cont == bool(i), "check continuation")
        pages.append(row["page"])
    body = blocks[c["block"]]
    require(
        pages and pages == list(range(pages[0], body["page"] + 1)),
        "nonadjacent exhibit pages",
    )
    head = blocks[x["headings"][-1]]
    top = head["bbox"][1]
    require(top <= body["bbox"][1], "row precedes heading")
    for b in blocks.values():
        if b["page"] == body["page"] and top < b["bbox"][1] <= body["bbox"][1]:
            require(
                not re.match(
                    r"(?i)(?:supplementary )?(?:fig(?:ure)?\.?|table|图|表)\s*S?\d",
                    norm(b["text"]),
                ),
                "intervening exhibit",
            )
    return pages


def validate(doc, blocks):
    pages = doc["slides"]
    require(type(doc["count"]) is int and len(pages) == doc["count"] > 0, "page count")
    total = 0
    for i, s in enumerate(pages, 1):
        require(type(s["page"]) is int and s["page"] == i, "page order")
        t = s["seconds"]
        require(
            type(t) in (int, float) and math.isfinite(t) and t > 0, "positive seconds"
        )
        total += t
        require(s["claims"] or s.get("nonclaim_reason", "").strip(), "empty evidence")
        for c in s["claims"]:
            require("verbatim_block" not in c, "unresolved block selector needs paper_sha256")
            require("page" not in c or (type(c["page"]) is int and
                    c["page"] == blocks[c["block"]]["page"]), "wrong physical claim page")
            text = c["claim"]
            quote = c["quote"]
            require(
                text.strip() and literal(quote, blocks[c["block"]]["text"]),
                f"source p{i}",
            )
            if re.search(r"\d", quote):
                source = blocks[c["block"]]["text"]
                clauses = [
                    norm(t) for t in split_clauses(source)
                ]
                require(
                    norm(quote) == norm(source)
                    or any(
                        norm(quote).removesuffix(".") == clause.removesuffix(".")
                        for clause in clauses
                    ),
                    "read full numeric clause, including sign and qualifiers",
                )
            if "effect" in c:
                require(
                    not re.search(
                        r"[;,，。；\n]|(?<=\.)\s+", text.strip().rstrip("。")
                    ),
                    "split additional claims",
                )
                match_effect(quote, text.rstrip("。"), c["effect"])
            elif re.search(r"\d", text) and norm(text) != norm(quote):
                # Retain a narrow count-only shorthand. Other numerical
                # summaries need an explicit effect or verbatim transcription.
                count = re.fullmatch(r"(?i)n\s*=\s*(\d+)", norm(text))
                require(
                    count
                    and re.fullmatch(
                        r"(?i)(?:sample size was |n\s*=\s*)" + count[1] + r"\.?",
                        norm(quote),
                    ),
                    "numeric paraphrase needs an effect or literal row",
                )
            elif norm(text) != norm(quote) and not re.search(r"\d", text):
                # There is no reliable automatic entailment test for free prose.
                # Require an explicit scope check anchored to the original words.
                reading = c.get("reading", {})
                require(
                    isinstance(reading, dict)
                    and reading.get("basis", "").strip()
                    and literal(reading["basis"], quote)
                    and reading.get("limit", "").strip()
                    and reading.get("reason", "").strip(),
                    "paraphrase requires quoted basis, scope limit and justification",
                )
            if "exhibit" in c:
                exhibit(c, blocks)
            if re.search(r"(?i)\b(?:fig(?:ure)?\.?|table)\s*S?\d|[图表]\s*\d", text):
                require(
                    norm(text) == norm(quote) or "exhibit" in c,
                    "unverified figure reference",
                )
        # Guard against a new number in a title or script without a visible source.
        evidence = [c["claim"] for c in s["claims"]]
        evidence += [c["exhibit"]["label"] for c in s["claims"] if "exhibit" in c]
        if s.get("figure"):
            evidence.append(s["figure"]["label"])
        checked = notes.verify(s,blocks)
        if checked["status"] != "mapped":
            print(f"NOTE SOURCES PENDING on slide {i}. No oral citations assigned.", file=sys.stderr)
            require(not doc.get("require_note_sources"), f"page {i} missing note sources")
        for label in (s.get("title", ""),) if checked["status"]=="mapped" else (s.get("title", ""), s.get("notes", "")):
            notes.check_units(label,evidence,"title or notes")
            for token in re.findall(r"[+\-]?\d+(?:[.,，]\d+)*", norm(label)):
                require(
                    any(literal(token, v) for v in evidence),
                    "number in title or notes lacks anchor",
                )
        if "words_per_minute" in doc:
            words = re.findall(r"[A-Za-z0-9]+(?:'[a-z]+)?|[一-鿿]", s.get("notes", ""))
            require(
                len(words) * 60 <= doc["words_per_minute"] * t,
                "notes exceed speech budget",
            )
    require(
        type(doc["seconds"]) in (float, int)
        and math.isfinite(doc["seconds"])
        and total <= doc["seconds"],
        "time cap",
    )


def extract(pdf, out=None, plan=None, scans=None):
    """Return {physical_page.block: record}. Optional JSON additionally wraps metadata."""
    pdf = Path(pdf)
    if scans:
        require(not scans.is_symlink() and (not scans.exists() or not any(scans.iterdir())),'use empty scan folder')
    if out is not None:
        require(not Path(out).exists() and not Path(out).is_symlink(),'choose a fresh block index')
    blocks, missing = {}, []
    with fitz.open(pdf) as doc:
        for n, p in enumerate(doc, 1):
            rows = p.get_text("blocks", sort=True)
            for x, y, r, b, s, i, kind in rows:
                if kind == 0 and s.strip():
                    blocks[f"{n}.{i}"] = dict(page=n, bbox=[x, y, r, b], text=s)
            if not any(z["page"] == n for z in blocks.values()):
                missing.append(n)
                print("needs visual reading or OCR", n)
                if scans:
                    scans.mkdir(exist_ok=True)
                    img = scans / f"page-{n}.png"
                    with img.open('xb') as f:
                        f.write(p.get_pixmap(matrix=fitz.Matrix(3,3),alpha=False).tobytes('png'))
                    subprocess.run(
                        [
                            "tesseract",
                            str(img),
                            str(img.with_suffix("")),
                            "-l",
                            "eng+chi_sim",
                            "--psm",
                            "6",
                            "tsv",
                        ],
                        timeout=60,
                        check=True,
                    )
    data = dict(
        sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
        blocks=blocks,
        pages_without_text=missing,
    )
    if out is not None:
        with Path(out).open('x',encoding='utf8') as fp:
            json.dump(data,fp,ensure_ascii=False,indent=2)
    if plan:
        validate(parse(plan), blocks)
        print("time and physical text anchors checked; inspect conclusions, graphics and OCR manually", file=sys.stderr)
    return blocks


if __name__ == "__main__":
    args = sys.argv[1:]
    scans = None
    if "--scans" in args:
        i = args.index("--scans")
        scans = Path(args.pop(i + 1))
        args.pop(i)
    extract(*map(Path, args), scans=scans)
