"""有限转录入口。只从列明的表、字典和签发页生成可核对的映射。"""
import copy
import csv
import hashlib
import io
import json
import re
from decimal import Decimal, Inexact, localcontext
import errata
from engine import NUMBER, norm, number, records, require

def digest(data):
    return hashlib.sha256(data).hexdigest()

def decimal(s, pos):
    return number(norm(s), pos)

def interval(text, pos):
    pair = re.fullmatch(r"([\[(])\s*([^,，]+)\s*[,，]\s*([^,，]+)\s*([\])])", norm(text))
    require(pair, pos, "需要完整的开闭区间")
    a, lo, hi, b = pair.groups()
    return dict(lower=str(decimal(lo,pos)), upper=str(decimal(hi,pos)), bounds=a+b)

def insert_code(dst, k, label, pos, numeric=False):
    k = str(decimal(k,pos)) if numeric else norm(k)
    require(k not in dst and label and not re.search(r"[,，；;。=]",label), pos, "缺失码定义重复或异常")
    dst[k] = label

def codebook(raw, pos, numeric):
    out = {}
    if raw == "无":
        return out
    for item in re.split("[；;]",raw):
        k,sep,label = item.strip().partition("=")
        require(k and sep, pos, "码表需逐项列原码=含义，确无须明示无")
        insert_code(out, "" if k=="空白" and not numeric else k, label, pos, numeric)
    return out

def from_table(entries, name):
    # 列可换序；未解释的额外列可能携带例外条件，不能略过。
    labels = dict(zip("指标 原单位 目标单位 倍率 偏移 允许范围 文本码 数值码".split(),
                      "metric source target scale offset interval text number".split()))
    for key,role in (("测项","metric"),("源单位","source"),("换算系数","scale"),
                     ("偏移量","offset"),("有效区间","interval"),("文字码","text")):
        labels[key]=role
    header, rules, first = None, {}, {}
    for idx, line in entries:
        pos=f"{name}:{idx}"
        require(line.startswith("|") and line.endswith("|"),pos,"无法解释表外附加规则")
        row=[x.strip()for x in line[1:-1].split("|")]
        if header is None:
            header=[labels.get(k) for k in row]
            require(len(header)==8 and set(header)==set(labels.values()),pos,"字典表头缺项、重复或未支持")
            continue
        require(len(row)==len(header) and all(row),pos,"字典行错列或有空格位")
        if all(re.fullmatch(":?-{3,}:?",v)for v in row):
            require(not rules,pos,"分隔线位置不明")
            continue
        d=dict(zip(header,row))
        m,u=d["metric"],norm(d["source"])
        spec=dict(target=d["target"],**interval(d["interval"],pos))
        require(m not in rules or all(rules[m][k]==v for k,v in spec.items()),pos,"同指标的目标或区间不一致")
        units=rules.setdefault(m,dict(spec,units={}))["units"]
        require(u not in units,pos,f"{m} 的 {u} 重复或矛盾，首次行 {first.get((m,u))}")
        a,b=decimal(d["scale"],pos),decimal(d["offset"],pos)
        require(a>0,pos,"需正倍率")
        units[u]=dict(factor=str(a),offset=str(b),
                      text_codes=codebook(d["text"],pos,False),
                      number_codes=codebook(d["number"],pos,True))
        first[m,u]=idx
    return rules

def from_text(entries,name):
    # 每行一个指标。解析全部句子。无法理解的附加条件不允许静默略去。
    rules={}
    for idx,line in entries:
        pos=f"{name}:{idx}"
        parts=errata.sentences(line)
        h=re.fullmatch(r"(.+?)\s*以\s*(\S+?)\s*计[，,]\s*(?:范围|有效区间|允许范围)\s*(.+)",parts[0] if parts else "")
        require(h and len(parts)>=3,pos,"须有指标、目标单位、区间、单位规则与码表")
        m,target,rng=h.groups()
        require(m not in rules,pos,"重复指标")
        book=dict(target=target,**interval(rng,pos),units={},text_codes={},number_codes={})
        for term in re.split("[，,]",parts[1]):
            f=re.fullmatch(r"\s*(\S+?)\s*(原样|不变|乘以|除以)\s*(\S*)",term)
            require(f,pos,"不能核实单位或倍率")
            unit,op,val=f.groups()
            require(norm(unit) not in book["units"] and bool(val)==(op in ("乘以","除以")),pos,"重复单位或缺倍率")
            with localcontext() as ctx:
                ctx.traps[Inexact]=True
                factor=decimal(val,pos)if val else Decimal(1)
                require(factor>0,pos,"倍率应为正")
                if op=="除以":
                    factor=Decimal(1)/factor
                book["units"][norm(unit)]=[str(factor),"0"]
        coded=False
        for clause in parts[2:]:
            if re.fullmatch(r"只去数值与单位首尾空格(?:、转全角 ASCII)?(?:、数学负号)?(?:、μ 等同 µ)?|只接收十进制和科学记数|限定关系\s*[<>=≤≥、\s]+\s*只换算限值保留方向|非点值不得变成点",clause):
                continue
            for term in re.split("[，,]",clause):
                term=term.strip()
                if term in ("均在换算前判断","换算前判断"):
                    continue
                code=re.fullmatch(r"(\S+?)\s*(?:是)?按数值相等识别的(.+?)码",term)
                if code:
                    insert_code(book["number_codes"],*code.groups(),pos,True)
                else:
                    text=re.fullmatch(r"(\S+?)\s*表示(未测|低于检出|未检出|未报告|未报|未记录|未分析|无记录)",term)
                    require(text,pos,"未解释条款 "+term)
                    k,meaning=text.groups()
                    insert_code(book["text_codes"],""if k=="空白"else k,"未检出"if meaning=="低于检出"else meaning,pos)
                coded=True
        require(coded,pos,"缺少码表")
        rules[m]=book
    return rules

def notes(name, text, raw, table, rows, key, metrics):
    parts=errata.sentences(text)
    require(parts,name,"复核页为空")
    if errata.ABSENT.fullmatch(parts[0]) or parts==["无特别表注"]:
        require(len(parts)==1 or (errata.ABSENT.fullmatch(parts[0]) and len(parts)==2 and
                re.fullmatch(r"按(?:原文|原值|刊载值)(?:核对|处理|清洗)",parts[1])),name,"无勘误说明后仍有附加条件")
        return None
    if errata.HEADER.fullmatch(parts[0]):
        for j,line in enumerate(parts[1:],2):
            require(not re.search("撤[回销]|失效|无效|作废|废止|取消|暂缓|待签|尚未签发",line),
                    f"{name} 第{j}句","有撤销、失效或暂缓声明，需核定生效版本")
        signed=dict(file=name,sha256=digest(raw),reviewed=True,issue=parts[0],entries=[])
        for j,line in enumerate(parts[1:],2):
            if j==len(parts) and re.fullmatch(r"原(?:文|格|值)保留(?:并(?:记录|注明|登记)(?:单号|勘误号|来源))?",line):
                break
            pos=f"{name} 第{j}句"
            require(not errata.BAN.search(line),pos,"有否定、撤销或限制，停止核查签发效力")
            matched=[]
            for r in rows:
                prefix=re.escape(r["source_ref"])+r"\s+"+re.escape(key)+r"\s+"+re.escape(r["source_key"][0])+r"\s+"
                if re.match(r"(?:仅)?"+prefix,line):
                    matched.append(r)
            require(len(matched)==1,pos,"签发原句的页格、键名和原始键无法唯一回查")
            signed["entries"].append(matched[0])
        return signed  # errata.apply 继续独立核对工单、原因、原串、单位与确值
    title=None
    for n,line in enumerate(text.splitlines(),1):
        pos=f"{name}:{n}";line=line.strip()
        if not line:continue
        if line.startswith("# "):
            title=line[2:].strip()
            require(re.fullmatch(r"(?:表注|脚注)\w+|码表勘误",title),pos,"有未核实的条款标题")
            continue
        require(title,pos,"须有明确表注标题")
        if title=="码表勘误":
            a=re.fullmatch(r"本表的\s*(\S+)\s*是\s*(\S+)\s*的误印，按(\S+?)处理。(?:不得把字母 O 和数字 0 在普通读数中互转。)?",line)
            require(a and len(metrics)==1,pos,"别名含义或适用指标不明")
            old,new,label=a.groups();metric=next(iter(metrics.values()))
            books=[metric] if "text_codes" in metric else list(metric["units"].values())
            require(all(b["text_codes"].get(norm(new))==label for b in books),pos,
                    "别名的原码含义不一致，须逐原单位核准")
            for b in books:insert_code(b["text_codes"],old,label,pos)
            continue
        a=re.fullmatch(r"仅(.+?)，"+re.escape(key)+r"\s+(\S+)，原文\s+(\S+?)，(\S+)\s+(?:说明|表示)(?:取双次平均|取两次平均|经复核|实验室复核)，(?:去符号|去标记|剥除)后照收。其余格的同形符号无依据。",line)
        b=re.fullmatch(r"第\s*(.+?)\s*格\s+(\S+)\s+中\s+(\S+)\s+(?:说明|表示)(?:经复核|复测后确认|实验室复核)，(?:去符号|去标记|剥除)后仍保留限定符。",line)
        require(a or b,pos,"注释含未支持的作用范围或附加条件")
        if a:ref,identity,value,mark=a.groups()
        else:ref,value,mark=b.groups();identity=None
        matched=[r for r in rows if " ".join(r["source_ref"].split())==" ".join(ref.split()) and
                 (identity is None or r["source_key"]==[identity])]
        require(len(matched)==1 and matched[0]["raw"]==value,pos,"脚注位置不唯一或原串不符")
        t=matched[0]
        table.setdefault("footnotes",[]).append(dict(kind="annotation",record=t["record"],metric=t["metric"],
              raw=value,marker=mark,evidence=pos+" "+title+" "+line,source_key=t["source_key"],source_ref=t["source_ref"]))
    return None

def bind(args, case, task, read):
    file, book, notice, key, metric, value, unit, ref, op = args.bind
    require(not (args.case or args.order or args.source or args.dictionary or
                 (args.input/"dictionary.json").exists()), "--bind", "请勿混用原件和其他转写或覆盖参数")
    names=["task.md",file,book,notice]+([args.roster[0]] if args.roster else [])
    declared=case.get("input_files")
    require(isinstance(declared,list) and all(isinstance(d,str) for d in declared)
            and len(set(names))==len(names) and sorted(declared)==sorted(names),
            "case.json.input_files","请逐件指定原表、字典、复核页及可选的完整名册，不能遗漏或复用")
    require({p.relative_to(args.input).as_posix() for p in args.input.rglob("*") if p.is_file()}
            ==set(names+["case.json"]),"input","目录另有未声明文件或缺件，请逐件核准")
    require(file.lower().endswith((".csv",".tsv")) and all(n.lower().endswith((".md",".txt"))
            for n in (book,notice)),file,"仅支持 CSV/TSV 原表与 UTF-8 文本附件")
    blobs={n:read(n)for n in ["case.json",*names]}
    quotes={n:blobs[n].decode("utf-8-sig").splitlines() for n in ["task.md",book,notice]}
    entries=[(i,s.strip()) for i,s in enumerate(quotes[book],1)if s.strip()]
    require(entries,book,"字典为空")
    metrics=(from_table if entries[0][1].startswith("|") else from_text)(entries,book)
    roles={key,metric,value,unit,ref}
    require(len(roles)==5 and all(c.strip()for c in roles),file,"五个角色需互异且非空")
    ops={"exact":[],"trim":["trim"],"trim_casefold":["trim","casefold"]}
    require(op in ops and key in task and metric in task,"task.md","须核准键、指标及键处理方式")
    fold=bool(re.search(r"忽略大小写|不区分大小写",task))
    exact=bool(re.search(r"原文精确|原样匹配|逐字匹配",task))
    require(not (fold and exact) and (op=="trim_casefold")==fold and
            (op=="exact")==exact and (op=="exact" or re.search(r"(?:去|删除|去除)首尾空(?:白|格)",task)),
            "task.md","键规范化未明确或与工单矛盾，须核准后另行映射")
    sep="\t" if file.lower().endswith(".tsv")else ","
    text=blobs[file].decode("utf-8-sig")
    records_in=records(text,sep,file)
    header=next(records_in,[])
    require(roles<=set(header) and len(set(header))==len(header),file+"#1","缺列或重名，请核对原表表头")
    rows,lines,examples=[],[],[]
    loc=csv.reader(io.StringIO(text,newline=""),delimiter=sep,strict=True)
    next(loc)
    for idx, row in enumerate(records_in,2):
        pos=f"{file}#{idx}"
        first=loc.line_num+1
        require(row==next(loc) and len(row)==len(header),pos,"原表宽度或跨行记录不一致")
        r=dict(zip(header,row))
        require(r[metric] in metrics,pos,"测项未见于字典，核查列映射、指标及规则")
        if len(examples)<3:
            examples.append(dict(record=idx,cells=row))
        lines.append([first,loc.line_num])
        rows.append(dict(file=file,record=idx,value_column=value,metric=r[metric],source_key=[r[key]],
                         source_ref=r[ref],raw=r[value],raw_unit=r[unit]))
    require(rows,file,"无原始记录")
    require(any(norm(r["raw_unit"]) in metrics[r["metric"]]["units"]for r in rows),
            file,"未找到任何可识别的原单位，请核准值列与单位列或另行查证")
    cols=dict(key=[key],metric=metric,value=value,unit=unit,ref=ref)
    table=dict(file=file,encoding="utf-8-sig",delimiter=sep,columns=cols)
    plan=dict(tables=[table],metrics=metrics)
    signed=notes(notice,"\n".join(quotes[notice]),blobs[notice],table,rows,key,metrics)
    if signed:plan["errata"]=signed
    for m,spec in metrics.items():
        for b in ([spec] if "number_codes"in spec else spec["units"].values()):
            numeric={decimal(x,book) for x in b["number_codes"]}
            for raw in b["text_codes"]:
                require(not NUMBER.fullmatch(raw) or decimal(raw,book) not in numeric,book,
                        f"{m} 同一原单位的 {raw} 同时声明为文本码与数值码，请澄清")
    if args.roster:
        fn,position=args.roster
        require(fn in task and re.search("全部|完整|全量",task) and fn.lower().endswith(".csv"),
                "task.md","需工单明确指定完整 CSV 名册，不能推断应到范围")
        cols["key"]={key:key}
        plan.update(key_schema={key:op},expected_cells=dict(mode="closed",file=fn,
                    sha256=digest(blobs[fn]),columns=dict(key={key:key},metric=metric,ref=position)))
    else:
        plan["key_ops"]=ops[op]
    proof=dict(bind=args.bind,roster=args.roster,quotes=quotes,plan=copy.deepcopy(plan),
               sha256={n:digest(b)for n,b in blobs.items()},header=header,
               unmapped=[c for c in header if c not in roles])
    proof["token"]=digest(json.dumps(proof,sort_keys=True,ensure_ascii=False).encode())
    proof["physical_from_record_2"]=lines
    if args.inspect: proof["sample"]=examples
    return plan,proof

def append_report(path,proof):
    with path.open("a",encoding="utf-8")as f:
        f.write("\n## 原件与人工核定范围\n\n")
        f.write("工单、列角色和未映射列由操作者核准。规则与复核页逐行引自下列文件。"
                "各记录的物理起止行见 result.json 的 transcription.physical_from_record_2，按逻辑记录 2 起顺排。"
                "摘要不证明签发真实性。\n\n")
        for name,lines in list(proof["quotes"].items())[1:]:
            for i,line in enumerate(lines,1):
                f.write(f"    {name}#{i}  {line}\n")
