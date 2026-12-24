"""Explicit technical replicates. Source records and analysis units have separate ledgers."""
from collections import Counter, defaultdict
from fractions import Fraction
import re
from contract import Conflict, require, digest
from mapping import inside


# The complete quote is retained. Only a separate, unambiguous ban on
# pseudo-replication can coexist with an affirmative instruction to average.
_GUARD = re.compile(
    r"(?:禁止|严禁|不得|不允许|不可)(?:再)?(?:将|把)?(?:同一)?(?:各次|每次|各个)?"
    r"(?:技术|平行|重复|复测|点测|多次|各次)+(?:读数|记录|点|测量|测值|数据)?"
    r"(?:单独|各自|分别|逐一|直接)?(?:(?:拆作|拆成|拆为|当作|视为|算作|作为|当成|计为)"
    r"(?:多个|不同的?|独立的?|多个独立的?)(?:试件|单位|样本|个体|观测|样品|分析单位|观测值)|"
    r"(?:计入|计作|算入|增加)(?:独立)?(?:样本量|样本数|独立单位数|n))")
_BLOCK = re.compile(r"禁|不得|不允|取消|暂停|暂缓|撤回|撤销|作废|若|除非|不取|不做|不可|不准|不能|无需|"
                    r"不应|不再|不予|不作|不求|不算|未获|未批|待批|待审|仅在|方可|之后才|以后才|签字后|签批后|批准后|如经|未准|暂不|否决|尚未|不适用")
_CAP = r"(?:最多|至多|上限(?:为|是|[:：])?|(?:不得|不能|不可|不)(?:超过|大于|高于)|不多于|只允许|仅允许|限于|限|≤|<=)"
_NUMBER = r"[0-9一二两三四五六七八九十]+"
_LIMIT = re.compile(_CAP+r"(?:采集|测量|读取|点测|取样)?"+"("+_NUMBER+r")(次|条|笔|个点|个读数|个测点|个采集点|个复测点|点|(?=[,，、（(]|$))")
_MEASURE = re.compile(r"读数|采集|点测|复测|测量|平行点|测点|测次|技术点|取样|取值")
_ADMIN = re.compile(r"报告|复核|审核|核查|签发|导出|重放|修改|修订|校稿")
_SUBJECT = re.compile(r"(?:每|同一|单|逐|各).{0,12}(?:件|单位|个体|样本|样品|标本|人|片|份|试样|测点|阶段|时点|状态|时期|访视|对象|工件|滤芯|芯片|设备|探头)")
def number(text):
    if text.isascii():
        return int(text) if len(text)<=9 else 0
    digits="一二三四五六七八九"
    text=text.replace("两","二")
    if len(text)==1 and text in digits:
        return digits.index(text)+1
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?",text):
        high,low=text.split("十")
        return (digits.index(high)+1 if high else 1)*10+(digits.index(low)+1 if low else 0)
    return 0

def limits(doc,name,origin):
    for line,body in enumerate(doc.splitlines(),1):
        for quote in re.split("[。；;！？]",body):
            text="".join(quote.split()).translate(str.maketrans("０１２３４５６７８９","0123456789"))
            where=f"{name} 第 {line} 行"
            if re.search(r"(?:暂不|不得|禁止|不允许|不再|撤销|取消|拒绝)(?:原有|上述|技术点|计算|取|求|签发的|进行|算术){0,3}(?:均值|平均|合并许可|推断)|"
                         r"(?:尚未|未获|未收到|等待|待).{0,12}(?:签字|签批|审批|批准|签章)|签字前.*停算|"
                         r"(?:平均|合并|计算|推断)(?:的)?(?:许可|授权)?(?:已)?(?:撤销|作废|取消|撤回)",text):
                raise Conflict(f"{where} 有待核准事项或否定条款，请重新核准复测授权。{quote}")
            # A signed correction cannot silently change a raw value. Never treat a
            # data dictionary listing the missing token as a specific correction.
            if re.search(r"作废|撤销|无效|剔除|排除|不计入|不得参与",text):
                ref=r"(?:[A-Za-z]+[-_]?[0-9][A-Za-z0-9_-]*|[0-9]+[-_][A-Za-z0-9_-]+|(?:"+re.escape(origin)+r"|流水号?|第)[:：#为]?[0-9]+(?:行|号)?)"
                if re.search(ref+r"(?:号|记录|读数|测值)?(?:已|应|为|判为|改为|需)?(?:作废|撤销|无效|剔除|排除|不计入|不得参与)|"
                             r"(?:作废|撤销|剔除|排除)(?:原始|原表|原)?(?:"+re.escape(origin)+r"|流水号?)?[:：]?"+ref,text):
                    raise Conflict(f"{where} 有逐笔更正，先核实原表标记和补采，不得按原数直接计算。{quote}")
            # Only explicit inclusions of all raw observations can clarify
            # the scope. 'valid readings' by itself is never ignored.
            text=re.sub(r"[（(](?:包含|含|包括)(?:有效点|有效值|有效读数)[、,，](?:失读|缺测)(?:[、,，]|及|和)作废[)）]","",text)
            if re.search(r"不设上限|不限次数|不限制次数|无次数上限|无上限",text):
                if _ADMIN.search(text) and not _MEASURE.search(text):continue
                require(not _LIMIT.search(text),f"{where} 次数规定不一致，需先核准")
                yield dict(file=name,line=line,quote=quote,maximum=None,scope="stage")
                continue
            found=list(_LIMIT.finditer(text))
            if not found:
                if _MEASURE.search(text) and re.search(_CAP+r"[0-9零一二两三四五六七八九十百千]+|(?:次数|采集)(?:<|≦|小于|少于)",text):
                    raise Conflict(f"{where} 复测上限未能核清，请确认次数、范围和计数口径")
                continue
            for m in found:
                n=number(m[1])
                before,after=text[:m.start()],text[m.end():]
                tail=re.split(r"[,，]",after)[0]
                local=re.split(r"[,，]",before)[-1]
                if _ADMIN.match(tail) and not _MEASURE.search(tail+local):continue
                if _ADMIN.search(local) and not _MEASURE.search(tail+local):continue
                scoped=_SUBJECT.search(before)
                if not scoped and not _MEASURE.search(text):continue
                total=re.search(r"跨阶段|合计|累计|总共|合起来|两阶段共|两个阶段共",before+tail)
                valid=re.search(r"有效(?:采集|点|测量|读数|测值)",local+tail)
                require(n>0 and scoped and (m[2] or re.search(r"次数|测次|笔数|条数|点数",before))
                        and not re.search(r"若|如需|除非|暂定|建议|例如|仅限|全表|全程|全批|可用|剔除后|不适用|不设|取消|撤销|撤回|不再|(?:不同|分别).{0,6}上限",before+tail)
                        and not re.match(r"可用|合格|成功",tail) and not (total and valid)
                        and not (re.search(r"有效",local+tail) and not valid),
                        f"{where} 上限含义或作用范围不明，核实每个单位同一阶段的原始采集次数")
                if total:
                    require(re.search(r"跨阶段|(?:两|各|所有|全部|不同|多)个?阶段",before+tail),
                            f"{where} 须明确跨阶段口径后再累计")
                yield dict(file=name,line=line,quote=quote,maximum=n,scope="total" if total else "valid" if valid else "stage")

def check_counts(rows,trace,*,classified=False):
    # Count raw events before classification, valid events only when authorized.
    maximum=trace["reading_limit"]["maximum"]
    scope=trace["reading_limit"]["scope"]
    if maximum is None or (scope=="valid")!=classified:
        return []
    if scope=="total" and trace["other_groups"]:
        return ["有计划外组别，无法确认累计次数包含的阶段，须先核对全表。"]
    buckets=defaultdict(list)
    for r in rows:
        if classified and r["v"] is None:
            continue
        buckets[r["key"],None if scope=="total" else r["group"]].append(r["audit"])
    faults=[]
    for (_,group),points in buckets.items():
        if len(points)>maximum:
            faults.append(dict(id=points[0]["id"],group=group,maximum=maximum,count=len(points),
                               origins=[p["origin"] for p in points],records=[p["index"] for p in points],
                               sources=[p["source"] for p in points]))
    trace["over_limit"]=faults
    basis={"valid":"在排除缺测后有效采集","total":"跨阶段累计原始采集","stage":"在排除缺测前"}[scope]
    return [f"单位 {v['id']}，组或阶段 {v['group']!r} {basis}有 {v['count']} 笔，超过上限 {maximum}。"
            f"原始流水 {v['origins']}，位置 {v['sources']}。核对全部采集与签批，不自动删点。"
            for v in faults]

def authorize(src,plan,fields,trace):
    cfg=plan["technical"]
    require(type(cfg) is dict and set(cfg)=={"origin","rule","reviewed","task_quote","dictionary_quote","reviewed_files"}
            and cfg["rule"]=="mean_valid" and cfg["reviewed"] is True,
            "技术复测须核准来源号、单位内均值规则、引文及两份全文的 reviewed_files。旧计划先重读最新版再补摘要")
    require(not trace.get("sensitivity_request") and not trace["influence_requested"],
            "复测模式暂不支持共同条件或暂去诊断，核实范围后分开处理")
    origin=cfg["origin"]
    require(type(origin) is str and origin.strip() and origin not in fields,"独立采集流水列必须存在且与分析列互异")
    pinned=cfg["reviewed_files"]
    require(type(pinned) is dict and set(pinned)=={"task","dictionary"} and
            all(isinstance(v,str) and re.fullmatch("[a-f0-9]{64}",v) for v in pinned.values()),
            "reviewed_files 需有核准时 task 和 dictionary 两份原件的 SHA-256")
    trace["technical_basis"]={}
    documents=[]
    for role in ["task","dictionary"]:
        name=trace["bindings"][role]
        data=inside(src,name).read_bytes()
        require(any(e.get("role")==role and e["sha256"]==digest(data) for e in trace["sources"]),
                f"{name} 内容变化，请重新核准")
        require(digest(data)==pinned[role],
                f"{name} 全文与技术复测核准版本不同。核对更正、补充及撤回条款后重新确认计划，请勿自动更新摘要")
        doc=data.decode("utf-8-sig")
        quote=cfg[role+"_quote"]
        require(type(quote) is str and quote.strip() and doc.count(quote)==1,
                f"{name} 复测规则需唯一逐字引文")
        start=doc.index(quote)
        require((not start or doc[start-1] in "。；\n") and quote.endswith(("。","；")) and
                (role!="dictionary" or origin in quote),f"{name} 须引完整条款，字典引文须含流水列名")
        line=1+doc[:start].count("\n")
        trace["technical_basis"][role]=dict(file=name,sha256=pinned[role],line=line,quote=quote)
        documents.append((doc,name))
    grant=trace["technical_basis"]["task"]
    parts=["".join(p.split()) for p in re.split("[，,。；]",grant["quote"]) if p.strip()]
    words=[s for s in parts if not _GUARD.fullmatch(s)]
    require(any(re.search(r"平均|均值",s) for s in words) and not any(_BLOCK.search(s) for s in words),
            f"{grant['file']} 第 {grant['line']} 行需无条件批准单位内均值，核对否定与限制，请勿截短引文")
    rules=[rule for doc,name in documents for rule in limits(doc,name,origin)]
    unique={(r["maximum"],r["scope"]) for r in rules}
    scope=rules[0]["scope"] if len(unique)==1 else "stage"
    trace["reading_limit"]=dict(scope=scope,evidence=rules,maximum=rules[0]["maximum"] if len(unique)==1 else None)
    require(len(unique)<=1,"采集次数或口径互相冲突，需统一核准。"+"；".join(
        f"{r['file']} 第 {r['line']} 行为 {r['maximum']} 次" for r in rules))

def run(plan,rows,trace,analyze):
    buckets=defaultdict(list)
    for row in rows:
        require(row["audit"]["status"]!="invalid",f"{row['audit']['source']} 非法复测值，请核对后重算")
        buckets[row["key"],row["group"]].append(row)
    units=[];ledger=[]
    for i,((key,g),records) in enumerate(buckets.items(),1):
        valid=[r for r in records if r["v"] is not None]
        value=sum((r["v"] for r in valid),Fraction())/len(valid) if valid else None
        item=dict(index=i,id=records[0]["audit"]["id"],group=g,members=[r["index"]for r in records],
                  contributors=[r["index"]for r in valid],mean_fraction=str(value) if valid else None,
                  status="used" if valid else "missing")
        ledger.append(item)
        units.append(dict(index=i,key=key,group=g,v=value,audit=item))
    trace["units"]=ledger
    view=dict(records=ledger,pairs=[],other_groups=trace["other_groups"])
    analysis=analyze(plan,units,view)
    for pair in view["pairs"]:
        for side in pair["sides"]:
            i=side.pop("record")
            side.update(unit=i,contributors=ledger[i-1]["contributors"] if i else [])
    trace["pairs"]=view["pairs"]
    tally=Counter()
    for u in ledger:
        for idx in u["members"]:
            a=trace["records"][idx-1]
            a["unit_index"]=u["index"]
            if a["status"]=="used":a["status"]=u["status"]
            tally[a["group"],a["status"]]+=1
    for g in analysis["groups"]:
        used=tally[g["group"],"used"];unpaired=tally[g["group"],"unpaired"]
        g.update(readings=dict(total=used+unpaired+tally[g["group"],"missing"],valid=used+unpaired,
                              included=used,missing=tally[g["group"],"missing"],unpaired=unpaired))
    require(sum(s["readings"]["total"]for s in analysis["groups"])==len(rows),"点测行数不守恒")
    trace["log"].append(f"已核准逐单位与组内有效读数等权均值。{len(rows)} 条范围内点测核成 {len(units)} 个单位与组组合")
    return analysis
