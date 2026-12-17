"""Collect real visual readings separately, bind them to the exact PNG and recheck scope."""
from pathlib import Path
import json
import sys
import hashlib
from PIL import Image
from contract import parse,digest
from labels import index_rows,changed


def confirm(source,plan,rendered,readings,dest):
    spec=parse(plan)
    seen=parse(readings)
    png=rendered/"figure.png"
    audit=parse(rendered/"labels_check.json")
    if (digest(source)!=audit["source_sha256"] or digest(png)!=audit["figure_sha256"]
            or seen["figure_sha256"]!=audit["figure_sha256"] or digest(plan)!=audit["plan_sha256"]):
        raise ValueError("inputs, output or visual proof changed")
    if not audit["targets_checked"] or seen["language"]!=audit["language"]:
        raise ValueError("confirm language and independent targets")
    before,after=Image.open(source),Image.open(png)
    if before.size!=after.size or before.mode!=after.mode:
        raise ValueError("geometry changed")
    target=index_rows(spec["targets"])
    edits=index_rows(spec["edits"])
    records=index_rows(audit["labels"])
    evidence=index_rows(seen["readings"])
    if not target.keys()==edits.keys()==records.keys()==evidence.keys():
        raise ValueError("missing or extra reading")
    diff=changed(before,after)
    for box in spec.get("protected",[]):
        if diff.crop(box).getbbox():
            raise ValueError("protected content changed")
    for key,item in target.items():
        rec=records[key]
        proof=evidence[key]
        box=item["box"]
        crop=after.crop(box)
        if (rec["box"]!=box or hashlib.sha256(crop.tobytes()).hexdigest()!=rec["crop_sha256"]
                or rec["expected"]!=item["text"]):
            raise ValueError("wrong crop or target")
        if proof["observed"]!=item["text"] or proof.get("clear") is not True:
            raise ValueError("unconfirmed visual reading "+str(key))
        if item.get("delete") is True:
            if proof.get("erased") is not True:
                raise ValueError("explicit visual confirmation of deletion required")
            if changed(crop,Image.new(crop.mode,crop.size,edits[key]["background"])).getbbox():
                raise ValueError("residual ink")
        elif item.get("original")!=item["text"] and not diff.crop(box).getbbox():
            raise ValueError("edit missing")
        diff.paste(0,box)
        rec.update(visual_reading=proof["observed"],status="visually_checked",
                   ocr_disagreement=rec["ocr"] is not None and not rec["exact_ocr"])
    if diff.getbbox() or seen.get("non_targets_intact") is not True:
        raise ValueError("scope review incomplete")
    audit.update(visual_review="recorded",readings_sha256=digest(readings))
    with dest.open("x",encoding="utf-8") as stream:
        json.dump(audit,stream,ensure_ascii=False,indent=2)


if __name__=="__main__":
    if len(sys.argv)!=6:
        raise SystemExit("review.py source.png plan.json rendered_dir readings.json new_audit.json")
    confirm(*map(Path,sys.argv[1:]))
