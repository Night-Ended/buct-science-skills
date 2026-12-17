"""Check supplied oral references against the actual paper, plan, deck and final map.

No inferred citations. The author still checks the scope and reasoning of paraphrases.
"""
from pathlib import Path
import re
import sys
import tempfile
import json
from contract import parse, digest

def check(ok, why):
    if not ok:
        raise ValueError("notes: " + why)

def check_units(text, sources, where):
    # Direct surface measurements only. Do not infer or convert unspecified units.
    number=r"(?<![0-9.+\-])([+\-]?\d+(?:[.,，]\d+)*)"
    unit=r"(%|‰|°[CF]|[fpnuµμmcdkMGT]?(?:K|g|m|s|V|W|A|N|Pa|J|Hz|mol|L|l|F|C|Bq|Sv|eV)|min|h)"
    boundary=r"(?![A-Za-z0-9_/²³^·])"
    def measures(s):
        s=re.sub(r"([+\-])\s+(?=\d)",r"\1",s.replace("−","-"))
        return set(re.findall(number+r"\s*"+unit+boundary,s))
    hits=measures(text)
    if hits:
        available=set().union(*(measures(x) for x in sources))
        check(hits<=available,where+" number and unit need a joint reference")


def verify(slide, blocks):
    from paper import literal
    text = slide.get("notes", "")
    rows = slide.get("note_sources")
    num = slide["page"]
    if rows is None:
        return dict(status="partial", page=num, missing=text, entries=[])
    check(type(rows) is list and rows, f"page {num} missing citations")
    cursor = 0
    verified = []
    for i,row in enumerate(rows,1):
        where = f"page {num}, fragment {i}"
        check(type(row) is dict, where)
        span = row.get("span")
        check(type(span) is str and span.strip() and span == span.strip(), where+" empty span")
        while cursor < len(text) and text[cursor].isspace():
            cursor += 1
        check(text.startswith(span,cursor), f"{where} gap or stale quote at {cursor}")
        start=cursor
        cursor+=len(span)
        refs=row.get("refs")
        check(type(refs) is list and refs, where+" missing references")
        seen=set()
        sources=[]
        for r in refs:
            check(type(r) is dict and set(r) <= {"block","quote","page"}, where+" reference fields")
            key=r.get("block")
            check(type(key) is str and key in blocks and key not in seen,where+" missing or duplicate block")
            seen.add(key)
            b=blocks[key]
            check("page" not in r or (type(r["page"]) is int and r["page"]==b["page"]),where+" wrong physical page")
            quote=r.get("quote")
            check(type(quote) is str and quote.strip() and quote==b["text"].strip(),where+" require full verbatim source block")
            sources.append(dict(block=key,quote=quote,page=b["page"],bbox=b["bbox"]))
        reason=row.get("reason","")
        direct=len(sources)==1 and span==sources[0]["quote"]
        check(type(reason) is str and (direct or reason.strip()),where+" paraphrase needs rationale")
        for token in re.findall(r"[+\-]?\d+(?:[.,，]\d+)*",span.replace("−","-")):
            check(any(literal(token,v["quote"]) for v in sources),where+" ungrounded number")
        check_units(span,[v["quote"] for v in sources],where)
        verified.append(dict(span=span,start=start,end=cursor,refs=sources,reason=reason,manual_semantics=not direct))
    check(not text[cursor:].strip(),f"page {num} uncovered ending at {cursor}")
    return dict(page=num,status="mapped",entries=verified)

def labels(pdf, checked):
    """Use when the contract takes strings. Preserve the detailed audit separately."""
    check(checked["status"]=="mapped","incomplete oral references")
    return [f"{Path(pdf).name} | notes [{r['start']},{r['end']}) | p. {ref['page']} block {ref['block']} | {ref['quote']}"
            for r in checked["entries"] for ref in r["refs"]]

def audit(pdf, plan, source, result, allow_missing=False):
    from pptx import Presentation
    from paper import extract
    with tempfile.TemporaryDirectory() as td:
        blocks=extract(pdf, Path(td)/"anchor.json", plan)
    pages=parse(plan)["slides"]
    deck=Presentation(str(source))
    data=parse(result)
    rows=data["content_map"]
    check(len(rows)==len(pages)==len(deck.slides),"map size")
    checks=data.get("compliance_checks",{})
    if "source_sha256" in checks:
        check(checks["source_sha256"]==digest(source),"stale deck")
    if "input_sha256" in checks:
        check(checks["input_sha256"].get(pdf.name)==digest(pdf),"stale source paper")
    report=[]
    for s,expected,row in zip(deck.slides,pages,rows):
        item=verify(expected,blocks)
        check(s.has_notes_slide and s.notes_slide.notes_text_frame is not None and
              s.notes_slide.notes_text_frame.text==expected["notes"]==row["notes"]
              and row["page"]==item["page"],"stale notes or page")
        refs=row["sources"]
        check(type(refs) is list and all(type(x) is str for x in refs),"sources must be strings here")
        reported=[x for x in refs if " | notes [" in x]
        if allow_missing and item['status']=='partial':
            check(data.get('status')=='partial' and not reported,"unverified references")
            report.append(item)
            continue
        check(reported==labels(pdf,item),f"page {item['page']} missing, reordered or extra note references")
        report.append(item)
    return dict(paper=digest(pdf),source=digest(source),plan=digest(plan),result=digest(result),pages=report,
                reminder="Review meaning, scope, translations and graphics manually.")

if __name__=="__main__":
    print(json.dumps(audit(*map(Path,sys.argv[1:])),ensure_ascii=False))
