"""python paper.py paper.pdf blocks.json [plan.json]"""

import sys
import json
import fitz
import hashlib
from pathlib import Path


def match_effect(quote, claim, effect):
    """Check literal signed contrasts with a scope marker. Other claims need semantic reading."""
    from decimal import Decimal
    import re

    def norm(t):
        return " ".join(t.replace("−", "-").split())

    value = Decimal(str(effect["value"]))
    if not value.is_finite():
        raise ValueError("nonfinite effect")
    for s, scope, unit in [
        (quote, effect["source_scope"], effect["unit"]),
        (claim, effect["slide_scope"], effect["unit"]),
    ]:
        if not scope.strip() or not unit.strip():
            raise ValueError("missing context")
        line = norm(s)
        tag = norm(scope)
        prefix = r"(?<![A-Za-z0-9_])" if tag[0].isascii() and tag[0].isalnum() else ""
        suffix = r"(?![A-Za-z0-9_])" if tag[-1].isascii() and tag[-1].isalnum() else ""
        token = re.compile(prefix + re.escape(tag) + suffix)
        parts = [x for x in re.split(r"[;,，。；]", line) if token.search(x)]
        if len(parts) != 1:
            raise ValueError("ambiguous or missing scope")
        part = re.sub(r"([+\-])\s+(?=\d)", r"\1", parts[0])
        matches = re.findall(
            r"(?<![\w.+\-])([+\-]?\d+(?:\.\d+)?)\s*" + re.escape(unit) + r"(?![\w/])",
            part,
        )
        if len(matches) != 1 or Decimal(matches[0]) != value:
            raise ValueError("effect, sign or unit mismatch")
    if (
        norm(effect["source_scope"]).casefold()
        != norm(effect["slide_scope"]).casefold()
        and not effect.get("scope_equivalence_source", "").strip()
    ):
        raise ValueError("verify translation of population labels")


def extract(pdf, out, plan=None):
    blocks = {}
    with fitz.open(pdf) as doc:
        for n, p in enumerate(doc, 1):
            for x, y, r, b, s, i, kind in p.get_text("blocks", sort=True):
                if kind == 0 and s.strip():
                    blocks[f"{n}.{i}"] = dict(page=n, bbox=[x, y, r, b], text=s)
            if not any(z["page"] == n for z in blocks.values()):
                print("needs visual reading or OCR", n)
    out.write_text(
        json.dumps(
            dict(sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(), blocks=blocks),
            ensure_ascii=False,
            indent=2,
        )
    )
    if plan:
        doc = json.loads(plan.read_text())
        pages = doc["slides"]
        assert [s["page"] for s in pages] == list(range(1, doc["count"] + 1))
        assert (
            all(s["seconds"] > 0 for s in pages)
            and sum(s["seconds"] for s in pages) <= doc["seconds"]
        )

        def norm(s):
            return "".join(s.split())

        for s in pages:
            if not s["claims"] and not s.get("nonclaim_reason"):
                raise ValueError("empty evidence")
            for c in s["claims"]:
                if (
                    not c["claim"].strip()
                    or not norm(c["quote"])
                    or norm(c["quote"]) not in norm(blocks[c["block"]]["text"])
                ):
                    raise ValueError("unmatched source on page " + str(s["page"]))
                if "effect" in c:
                    match_effect(c["quote"], c["claim"], c["effect"])
                elif any(ch.isdigit() for ch in c["claim"]):
                    print("manual numerical claim review", s["page"], c["block"])
        print(
            "page order, time cap and literal anchors verified; check meaning and graphics visually"
        )
    return blocks


if __name__ == "__main__":
    extract(*map(Path, sys.argv[1:]))
