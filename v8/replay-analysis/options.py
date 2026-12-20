"""Explicit grouped tables, independent SQL and opt-in secondary checks."""
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean, quantiles
from source import load, numeric_at, location, short_id
from contract import parse


def cited(spec, source, refs):
    if not isinstance(spec, dict) or spec.get("requested") is not True:
        raise ValueError("explicit request and evidence required")
    file, quote = spec.get("source"), spec.get("quote")
    if not isinstance(file,str) or not isinstance(quote,str):
        raise ValueError("missing cited request")
    location = (source / file).resolve()
    if location not in refs or not quote.strip() or quote not in location.read_text(encoding="utf-8-sig"):
        raise ValueError("missing cited request")
    return {"source":file, "quote":quote}


def mirror_issue(fact, mirror, plan, is_missing):
    # Compare typed signatures as multisets. Do not pair rows by input order.
    def index(table, spec):
        result = {}
        for i,row in enumerate(table["mapped"],1):
            y = None if is_missing(row["value"]) else numeric_at(row,i,spec,table["meta"],exact=True)
            group = (type(row["group"]), row["group"])
            result.setdefault((type(row["id"]),row["id"]), []).append(((group,y),i))
        return result
    a,b = index(fact,plan["fact"]),index(mirror,plan["mirror"])
    def describe(role, table, entries, extra, fields):
        spec = plan[role]
        sample = []
        for key,i in entries:
            if fields != ["id"] and not extra[key]:
                continue
            extra[key] -= 1
            row = table["mapped"][i-1]
            ref = location(spec, table["meta"], i, row, fields[0])
            sample.append({k:v for k,v in ref.items() if k in ("record","csv_first_line","locator")})
            if len(sample)==3:
                break
        return dict(file=spec["file"], fields=[spec["columns"][k] for k in fields],
                    count=len(entries), records=sample, omitted=len(entries)-len(sample))
    examples=[];total=0
    for sid in dict.fromkeys([*a,*b]):
        left,right = a.get(sid,[]),b.get(sid,[])
        x,y = (Counter(k for k,i in block) for block in (left,right))
        if x==y:
            continue
        total+=1
        if len(examples)>=3:
            continue
        if not left or not right:
            why,fields="membership",["id"]
        elif len(left)!=len(right):
            why,fields="count",["id"]
        else:
            fields=[key for j,key in enumerate(("group","value"))
                    if Counter(k[j] for k,i in left)!=Counter(k[j] for k,i in right)]
            why="+".join(fields) or "group/value pairing"
            fields=fields or ["group","value"]
        examples.append(dict(sample=short_id(sid[1]), id_type=sid[0].__name__, issue=why,
                             fact=describe("fact",fact,left,x-y,fields),
                             mirror=describe("mirror",mirror,right,y-x,fields)))
    if total:
        details=dict(count=total,examples=examples,omitted=total-len(examples),
                     action="Check the original records, ID types, missing codes, group definitions and units. "
                            "Reconcile both sources with the owner. Do not select, merge or drop records. "
                            "Rerun with approved inputs in a fresh directory.")
        return "mirror mismatch before cleaning "+json.dumps(details,ensure_ascii=False,separators=(",",":"))


def direct_rows(fact, mirror, plan, source, refs, is_missing):
    data = fact["mapped"]
    if mirror:
        issue = mirror_issue(fact,mirror,plan,is_missing)
        if issue:
            raise ValueError(issue)
    remove = plan.get("remove_exact")
    if remove is not None:
        cited(remove,source,refs)
    seen, locators, rows, duplicates, missing = {},set(),[],[],[]
    locator = plan["fact"]["columns"].get("locator")
    for i, (r, raw) in enumerate(zip(data,fact["raw"]),1):
        sid = r["id"]
        if type(sid) not in (str,int) or not str(sid).strip():
            raise ValueError("invalid identifier")
        if locator:
            loc = r["locator"]
            if type(loc) not in (str,int) or not str(loc).strip() or loc in locators:
                raise ValueError("nonunique locator")
            locators.add(loc)
        fingerprint = json.dumps({k:v for k,v in raw.items() if k!=locator}, sort_keys=True, allow_nan=False)
        if sid in seen:
            if remove is None or seen[sid][0] != fingerprint:
                raise ValueError(f"conflicting or unapproved repeated identifier {sid!r} at records {seen[sid][1]}, {i}")
            duplicates.append(dict(id=sid, kept=seen[sid][1], excluded=i, locator=r.get("locator")))
            continue
        seen[sid] = (fingerprint,i)
        old = r["value"]
        if is_missing(old):
            value = None
            missing.append(i)
        else:
            value = numeric_at(r,i,plan["fact"],fact["meta"])
        rows.append(dict(r, value=value, source_record=i, raw=old))
    return rows,dict(n_left=len(data), n_out=len(rows), missing_records=missing, duplicates=duplicates,
                     mirror_checked=bool(mirror), n_observed=len(rows)-len(missing))


def sql_check(query, db, stats):
    raw, meta = load(db,query["sql"],query.get("params",[]))
    if len(raw)!=len(stats) or meta["columns"] != ["category","observed","average"]:
        raise ValueError("check SQL must return all groups in order")
    for x,s in zip(raw,stats):
        a,b = x["average"],s["mean"]
        # Null, zero and nonzero estimates are separate cases at every scale.
        agrees = a is b is None or (type(a) in (int,float) and b is not None and
                                     (a == 0) == (b == 0) and math.isclose(a,b,rel_tol=1e-12,abs_tol=0.0))
        if (type(x["category"])!=type(s["group"]) or x["category"]!=s["group"] or
                type(x["observed"])!=int or x["observed"]!=s["n"] or
                not agrees):
            raise ValueError("SQL cross-check disagrees with grouped data")
    return dict(query=meta,rows=raw)


def secondary(plan, rows, stats, source, refs, db):
    result={}
    if "verify_sql" in plan:
        result["sql"]=sql_check(plan["verify_sql"],db,stats)
    if "sensitivity" in plan:
        evidence=cited(plan["sensitivity"],source,refs)
        groups=[]
        for s in stats:
            observed=[r for r in rows if r["group"]==s["group"] and r["value"] is not None]
            entry=dict(group=s["group"],n=len(observed),mean=s["mean"])
            if len(observed)<4:
                entry.update(status="too few for an IQR screen")
            else:
                q1,_,q3=quantiles([r["value"] for r in observed],method="inclusive")
                lo,hi=q1-1.5*(q3-q1),q3+1.5*(q3-q1)
                retained=[r["value"] for r in observed if lo<=r["value"]<=hi]
                entry.update(status="screened",fences=[lo,hi],n_inside=len(retained),
                             mean_inside=mean(retained) if retained else None,
                             flagged=[r["id"] for r in observed if not lo<=r["value"]<=hi])
            groups.append(entry)
        result["sensitivity"]=dict(evidence=evidence,groups=groups)
    if "inference" in plan:
        case = parse(source/"case.json") if (source/"case.json").is_file() else {}
        scopes = (case,case.get("constraints",{}),plan,plan.get("constraints",{}))
        if any(not isinstance(x,dict) or x.get("allow_inference",True) is not True for x in scopes):
            result["inference"] = dict(status="not estimated",
                                       reason="inference prohibited by task or plan. Remove the conflicting request")
            return result
        spec=plan["inference"]
        evidence=cited(spec,source,refs)
        names=spec["groups"]
        table={s["group"]:s for s in stats}
        if (spec.get("method")!="welch" or len(stats)!=2 or not isinstance(names,list) or len(names)!=2
                or set(names)!=set(table) or any(type(g)!=type(stats[0]["group"]) for g in names)):
            raise ValueError("one prespecified contrast between two named groups required")
        a,b=[table[g] for g in names]
        test=dict(groups=names,method="two-sided Welch",evidence=evidence,n=[a["n"],b["n"]])
        if spec.get("independent") is not True or spec.get("assumptions_reviewed") is not True:
            test.update(status="not estimated",reason="independence or assumptions unconfirmed")
        elif min(a["n"],b["n"])<2 or min(a["sd"],b["sd"])<=0:
            test.update(status="not estimated",reason="insufficient observations or zero variance")
        else:
            from scipy.stats import t
            x,y=[s["sd"]**2/s["n"] for s in (a,b)]
            se=math.sqrt(x+y)
            df=(x+y)**2/(x*x/(a["n"]-1)+y*y/(b["n"]-1))
            delta=a["mean"]-b["mean"]
            half=float(t.ppf(.975,df))*se
            test.update(status="estimated",difference=delta,df=df,ci95=[delta-half,delta+half],
                        p_two_sided=float(2*t.sf(abs(delta/se),df)))
        result["inference"]=test
    return result


def describe_extra(extra):
    lines=["## Additional checks", "", "[Full checks and sources](../analysis/extras.json)"]
    if "sql" in extra:
        lines.append("An independent query on the declared source matched each count and mean.")
    if "sensitivity" in extra:
        lines.append("Inclusive quartiles and 1.5 IQR fences. The primary analysis retains every observed value.")
        for s in extra["sensitivity"]["groups"]:
            g=str(s["group"]).replace("<","&lt;").replace(">","&gt;")
            msg=s["status"]
            if "flagged" in s:
                msg=f"{len(s['flagged'])} flagged. Inside fences n={s['n_inside']}, mean={s['mean_inside']:.6g}."
            lines.append(f"- {g} — {msg}")
    if "inference" in extra:
        t=extra["inference"]
        if "reason" in t:
            lines.append("Welch contrast not estimated. "+t["reason"]+".")
        else:
            import html
            a,b=[html.escape(str(g)) for g in t["groups"]]
            lo,hi=t["ci95"]
            lines.append(f"Independent readings assumed. Welch difference {a} minus {b} = {t['difference']:.6g} "
                         f"(95% CI {lo:.6g} to {hi:.6g}), df={t['df']:.6g}, two-sided p={t['p_two_sided']:.6g}.")
    return lines
