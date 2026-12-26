"""Inspect a fresh case, then use an explicit mapping on the original table."""
import argparse
import re
import csv
import json
import math
import os
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import run as core

FILES = dict(trace="trace.csv", subjects="subjects.csv", stats="stats.json", report="report.md",
             script="replay/table.py", qa="qa.json", figure="figure.png")
def require(test, text):
    if not test:
        raise ValueError(text)

def load(path):
    def unique(pairs):
        require(len(pairs)==len(dict(pairs)), f"{path.name} 重复字段")
        return dict(pairs)
    def number(s):
        n=float(s)
        require(math.isfinite(n) and Decimal(str(n))==Decimal(s), f"{path.name} 核对数值精度")
        return n
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_float=number, parse_constant=number)

def digest(path):
    return core.sha256_file(path)[1]

def attachments(case):
    specs=case["input_files"]
    require(type(specs) is list, "核对 case.json 的 input_files 格式")
    result={}
    for spec in specs:
        row=spec if type(spec) is dict else {"path":spec}
        raw=row.get("path")
        require(word(raw), "input_files 文件名须为非空文本")
        item=raw.removeprefix("/input/")
        require(word(item) and "/" not in item and chr(92) not in item and item not in {".",".."}
                and item not in result, f"input_files 重复或非平级文件名 {raw!r}")
        result[item]=row
    return result

def snapshot(src):
    meta=src/"case.json"
    require(meta.is_file() and not meta.is_symlink(),"需常规文件 case.json")
    case=load(meta)
    specs=attachments(case) if "input_files" in case else None
    if specs is None:
        entries=sorted(src.iterdir())
    else:
        # Restrict access to explicitly named files after canonicalizing the mount.
        entries=[src/k for k in sorted({"case.json","task.md",*specs})]
        missing=[p.name for p in entries if p.is_symlink() or not p.is_file()]
        require(not missing, f"case.json 所列普通原件缺失 {missing}")
    require(all(not p.is_symlink() and p.is_file() for p in entries),"需扁平目录、常规原件")
    hashes={p.name:digest(p) for p in entries}
    for name,row in (specs or {}).items():
        size=row.get("bytes")
        require(("sha256" not in row or row["sha256"]==hashes[name]) and
                ("bytes" not in row or (type(size) is int and size==(src/name).stat().st_size)),
                f"input_files 中 {name!r} 与原件摘要或长度不符")
    return hashes

def is_db(path):
    with path.open("rb") as f:
        return f.read(16)==b"SQLite format 3\x00"

def connect(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db

def schemas(db):
    return {r[1]:[v[1] for v in db.execute("PRAGMA table_info("+core.quote_ident(r[1])+")")]
            for r in db.execute("PRAGMA table_list").fetchall()
            if r[0]=="main" and r[2]=="table" and not r[1].startswith("sqlite_")}

def reader(path,f):
    return csv.reader(f,delimiter="\t" if path.suffix.lower()==".tsv" else ",",strict=True)

def inspect_source(src,case,hashes):
    print(core.json_bytes(dict(case_id=case.get("case_id"),sources=hashes)).decode())
    print("output_contract",case.get("output_contract"))
    if "dictionary.json" in hashes:
        print("dictionary.json",json.dumps(load(src/"dictionary.json"),ensure_ascii=False)[:2500])
    for key in hashes:
        p=src/key
        if is_db(p):
            with closing(connect(p)) as db:
                print(key,json.dumps(schemas(db),ensure_ascii=False))
        elif p.suffix.lower() in (".csv",".tsv"):
            with p.open(encoding="utf-8-sig",newline="") as f:
                it=reader(p,f)
                first=next(it,[])
                print(key,"首行（先核准是否表头）",first,"首行与下一条列数",len(first),len(next(it,[])))
                if len(first)==1 and ";" in first[0] and p.suffix.lower()==".csv":
                    print(key,"首行含分号。仅当原件及书面材料一致确认分号分隔时，在计划中声明 delimiter。")
        elif p.suffix.lower() in (".md",".txt"):
            for i,t in enumerate(p.read_text(encoding="utf-8-sig").splitlines(),1):
                print(key,i,t)

def word(x):
    return type(x)==str and x.strip() and not any(ord(t)<32 for t in x)

def current_wording(name,number,line,checks):
    """Hide only a separately superseded weight clause, never a whole source line.
    Keep separators and the positions of every other clause. A mixed-purpose
    withdrawal cannot cancel a separate veto or silently authorize a new action.
    """
    old={v["clause"] for v in checks if v.get("retired") and v.get("superseded_by")
         and (v["source"],v["line"])==(name,number)}
    if not old:return line
    pieces=re.split(r"([。；;！？!?，,])",line)
    for i in range(0,len(pieces),2):
        part=pieces[i]
        if part.strip() not in old:continue
        if re.search(r"暂停|停止|排序|排名|派单|优先|首组|暂扣|放行|批准|授权|豁免|免于|不参加|排除|"
                     r"例外|不得跳|至少|不得低于|补名|补列|表头|分隔|仅供|仅作|待定|权限|适用范围|"
                     r"approval|eligib|release|exempt|withdraw|rescind",part,re.I):
            raise ValueError(f"{name} 第 {number} 行“{part.strip()[:130]}”含其他控制条件，请分别核准变更范围")
        pieces[i]=" "*len(part)
    return "".join(pieces)


def confirm(src,case,hashes,p,checks):
    require(set(p)=={"case_id","file","fields","sources","unit","missing","basis","evidence"}|
            ({"delimiter","table","identity","row_key","headerless","key_missing","index_name","occasion","priority","state_by"} & set(p)),"逐项核对计划字段，禁止跳过额外约束")
    require(type(p["case_id"])==type(case["case_id"]) and p["case_id"]==case["case_id"],"case_id 已变更")
    keys=hashes.keys() | p["sources"].keys()
    changes=sorted(k for k in keys if hashes.get(k)!=p["sources"].get(k))
    require(not changes,f"材料摘要改变 {changes}，重读任务、原表及字典，核准后另建计划")
    if "input_files" in case:
        require(p["file"] in attachments(case), "核实 input_files 是否完备、指定所用原件")
    require(p["file"] in hashes and p["file"] not in ("task.md","case.json"),"请指定授权源文件")
    require(all(not n.endswith(("-wal","-journal","-shm")) for n in hashes),"需一致的已结清快照")
    require(word(p["unit"]) and p["basis"] in ("subjects","records"), "核准单位与计权层次")
    if "delimiter" in p:
        require(p["delimiter"]==";" and "table" not in p and Path(p["file"]).suffix.lower()==".csv"
                and not is_db(src/p["file"]),"显式分号仅供原始分号 CSV。勿猜分隔符或改动原文")
    fields=p["fields"]
    if "index_name" in p:
        require(not {"table","headerless","row_key"}.intersection(p) and word(p["index_name"])
                and fields.get("id")==p["index_name"],"只可给缺少首列标题的原记录号补名，不移动或新增数据")
    if "occasion" in p:
        require(word(p["occasion"]) and "subject" in fields and p["occasion"] not in fields.values()
                and ("table" not in p or is_db(src/p["file"])) and "identity" not in p,"单表时次须与样本号、行号及其余字段分开核准")
    if "priority" in p:
        require(p["priority"] in ("max_sd","min_sd","max_mean","min_mean"),"请核准所比较的统计量和方向")
    if "headerless" in p:
        header=p["headerless"]
        require("table" not in p and type(header)==list and header and all(word(n) for n in header)
                and len(set(header))==len(header), "无标题输入需给出每一列的名称，按真实顺序排列")
    if "row_key" in p:
        require(p["row_key"]=="position" and "id" not in fields and "serial" not in p.get("identity",{}),
                "物理位置仅用于没有原编号的记录，不能替代已有键")
        fields=dict(fields,id="源记录位置")
    if "key_missing" in p:
        require(type(p["key_missing"])==list and all(x is None or type(x) in (str,int,float) for x in p["key_missing"]),
                "列出原件注明的键列缺失标记")
    require({"id","group","value"}<=fields.keys()<={"id","subject","group","value","state","units"}
            and all(word(x) for x in fields.values()), "检查角色、原始列名及类型")
    if "identity" in p:
        spec=p["identity"]
        require(isinstance(spec,dict) and spec and spec.keys()<={"serial","compound"},
                "核准原行号与复合键组成")
        if "serial" in spec:
            a=spec["serial"]
            require(set(a)=={"field","prefix","width"} and word(a["field"]) and
                    isinstance(a["prefix"],str) and type(a["width"])==int and 1<=a["width"]<=30,
                    "核对编号的原始序号列、前缀和位数")
        if "compound" in spec:
            a=spec["compound"]
            require(set(a)=={"field","separator"} and word(a["field"]) and word(a["separator"])
                    and "subject" in fields, "核准组别与原子码拼接的样本号")
        extra=[v["field"] for v in spec.values()]
        require(not (set(extra)&set(fields.values())) and len(set(extra))==len(extra),"核验附加键的列名")
    require(len(set(fields.values()))==len(fields), "id/subject/group/value/state/units 不得用同一列冒充不同角色")
    require(("subject" in fields)==(p["basis"]=="subjects" or "occasion" in p),"核对计权层次，时次检查还需要独立的样本号")
    require(type(p["missing"])==list and all(x is None or type(x) in (str,int,float) for x in p["missing"]),
            "列出原始类型的缺测值")
    notes=[]
    require("task.md" in p["evidence"],"标明任务的口径依据行")
    for n,indices in p["evidence"].items():
        require(n in hashes and n!=p["file"] and type(indices)==list and indices,"逐件列出依据行")
        text=(src/n).read_text(encoding="utf-8-sig").splitlines()
        if "state_by" in p or "priority" in p:
            # Review all cited documents, also lines outside the short plan excerpt.
            revoke=re.compile(r"撤回|撤销|撤消|取消|废止|作废|失效|重新核准|revok|withdraw|rescind",re.I)
            scope=re.compile(r"放行|暂扣|批准|授权|核准|免于|豁免|逐笔|排名|派单|排序|排除|计权|approval|eligib|release|exempt",re.I)
            for num,clause in enumerate(text,1):
                current=current_wording(n,num,clause,checks)
                if revoke.search(current) and scope.search(current):
                    raise ValueError(f"{n} 第 {num} 行含范围或批准变更，请重新核准再计算")
        for i in indices:
            require(type(i)==int and 1<=i<=len(text) and text[i-1].strip(),f"{n} 行号无效 {i}")
            notes.append(dict(source=n,line=i,quote=text[i-1]))
    if "delimiter" in p:
        declaration=r"(?:分号分隔|以分号作为分隔符|semicolon[ -](?:delimited|separated))"
        name_token=r"(?<![\w.\-/])"+re.escape(p["file"])+r"(?![\w.\-/])"
        scope=[x for x in notes if re.search(name_token,x["quote"]) and re.search(declaration,x["quote"],re.I)]
        veto=r"未|除外|曾用|无效|取消|不是|非分号|禁|撤|作废|不[再可得按采用是以]|切勿|勿用|并非|改为|改用|改成|取消|更正|不适用|逗号分隔|制表符分隔|\b(?:not|no|never|deprecated|changed|obsolete|forbid|withdraw|comma|tab)\b"
        require(len(scope)==1 and len(re.findall(declaration,scope[0]["quote"],re.I))==1
                and not re.search(veto,scope[0]["quote"],re.I),
                "请核对文件名、分号分隔及其同一行的书面依据")
        for name in p["evidence"]:
            for number,line in enumerate((src/name).read_text(encoding="utf-8-sig").splitlines(),1):
                if (name,number)==(scope[0]["source"],scope[0]["line"]):continue
                # A generic grant to convert a working copy does not declare a different dialect.
                other=r"分号|分隔符\s*(?:为|是|[:：=])|逗号分隔|竖线分隔|制表符分隔|delimiter\s*(?:is|[:=])|(?:tab|comma|semicolon)[ -](?:separated|delimited)"
                if re.search(other,line,re.I) or (re.search(veto,line,re.I) and re.search(r"分隔|delimiter",line,re.I) and re.search(r"撤|无效|作废|更正|改为|改用|改成|废止|withdraw|obsolete|invalid",line,re.I)):
                    raise ValueError(f"{name}:{number} 另有分隔说明，核实版本和范围后再做")
    if "index_name" in p:
        label=p["index_name"]
        # Require an explicit supporting line and check for a separate veto in cited documents.
        named=re.compile(r"(?<!\w)"+re.escape(label)+r"(?!\w)")
        require(any(named.search(x["quote"]) and re.search(r"行名|首列|第一列|左侧|左一|row names?|first column",x["quote"],re.I)
                    for x in notes),"列出字典中准许给最左原始行名补名的依据行")
        for doc in p["evidence"]:
            for i,line in enumerate((src/doc).read_text(encoding="utf-8-sig").splitlines(),1):
                veto=r"(?:撤回|撤销|不许|禁止|不得|暂停|取消|不得再|withdraw\w*|do not|forbid\w*)"
                op=r"(?:补列|改列|补名|补表头|改表头|统计|renam\w*|add a header)"
                ended=(r"(?:已(?:经)?|现(?:已)?|正式|被|予以)?(?:撤销|撤回|作废|失效|废止|终止|收回|取消)"
                       r"|不再(?:有效|适用|允许)|(?:was |is |has been )?(?:revoked|withdrawn|cancelled|invalidated)\b")
                # Permission notices can follow the action. Check even text not in the selected lines.
                if re.search(veto+r"[^。；.!?;]{0,22}"+op+r"|"+op+r"[^。；.!?;]{0,22}(?:"+ended+r")",line,re.I):
                    raise ValueError(f"{doc} 第 {i} 行有停止或撤回指示，先核准原件与补列权限")
    if "state_by" in p:
        b=p["state_by"]
        require("occasion" in p and "state" in fields and "row_key" not in p
                and type(b) is dict and set(b) in ({"key","source","line","quote"},{"key","source","line","quote","labels"})
                and type(b["line"]) is int and b["key"]==fields["id"]
                and {k:b[k] for k in ("source","line","quote")} in notes,
                "按流水逐笔处置须有独立主键、用途、对象和时次，核对用途引文")
        if "labels" in b:
            labels=b["labels"]
            require(type(labels) is dict and len(labels)==2 and set(labels.values())=={"hold","use"}
                    and all(word(x) and len(x)<=32 for x in labels),"须为两类原始处置码分别核准去向")
            key=fields["id"]
            require(any(key in a["quote"] and re.search(r"主键|唯一|不可复用",a["quote"])for a in notes),
                    f"请附原件中 {key} 的唯一性说明")
            # Only explicit dictionary clauses covering both decisions.
            for tok,val in labels.items():
                pat=(r"(?:的)?(?:实测值|测量值|记录|读数|数据)?(?:才可使用|计入计算|准予纳入|允许使用)"
                     if val=="use" else r"(?:的)?(?:实测值|测量值|记录|读数|数据)?(?:不进计算|不得纳入|不计入|暂不使用)")
                require(re.search(r"(?:^|[。；;])\s*"+re.escape(tok)+pat+r"(?=[。，；,;]|$)",b["quote"]),
                        f"{b['source']} 第 {b['line']} 行不能核实原码 {tok!r} 对应 {val}")
        else:
            require(all(fields[k] in b["quote"] for k in ("state","id")),"核准含流水列和用途列的依据行")
    return notes

def check_counting_basis(src,basis,docs):
    """Veto conflicts with explicit final-weight clauses. Never select a basis.

    Ignore within-object averaging when assessing the between-object rule.
    A negative rule only forbids its own target. A citation is not permission.
    """
    units={'subjects':{'试样','样本','标本','对象','受试者','个体','样品','试件','单元'},
           'records':{'记录','读数','原行','行','测点','采样记录','测量记录','观测值','数据行','观测','原始记录'}}
    texts={n:(src/n).read_text(encoding='utf-8-sig').splitlines()
           for n in sorted(set(docs)|{'task.md'})if n.lower().endswith(('.md','.txt'))}
    # A repeated entity can have a domain-specific name. Learn that role only
    # from an explicit within-entity summary of its separate measurements.
    relation=re.compile(r'(?:同一|每个|每一|各)([\u4e00-\u9fffA-Za-z0-9_]{1,10}?)(?:内部?的?|的)'
                        r'(?:各次|多次|各个|重复|有效|全部|原始|可用)*(?:读数|测点|记录|观测值|测量值)'
                        r'[^，,。;；]{0,12}?(?:平均|均值)')
    for lines in texts.values():
        for line in lines:
            for obj in relation.findall(line):
                if obj not in units['records'] and obj not in ('组','类别','分组','总体','批次'):
                    units['subjects'].add(obj)
    entity='|'.join(map(re.escape,sorted(set.union(*units.values()),key=lambda s:(-len(s),s))))
    name=r'(?P<target>'+entity+r')'
    action=(r'(?:等权(?:重)?|权重(?:相等|一致|相同)|(?:具有|拥有|赋予|给予)?(?:同等|相同|相等)(?:的)?权重'
            r'|(?:只|仅)?(?:计|算|投|占)(?:作|为)?(?:一|1)(?:票|次|份)|各投一票)')
    pattern=re.compile(name+r'(?:的)?(?:算术)?(?:平均值|均值)?(?:在[^，。；,;]{1,9}内|间|之间)?'
                       r'(?:的|均|各自|都|分别|均应|应|各|对每项指标){0,3}'+action)
    tally=re.compile(r'(?:有效)?(?:n|样本量|分母)(?:为|取|按|统计|数|=|是)(?:各组)?(?:有效|有值|可用)?'+name+r'(?:的)?(?:个数|数|数量)?',re.I)
    distinct=re.compile(r'(?:按|以)?(?:每|逐)(?:条|笔|次|行)(?:有效|原始|可用)?(?:记录|读数|观测|测点)?(?:计权|等权|一票|计一次)')
    negative=re.compile(r'(?:不(?:许|应|得|可|能|允许|要|再|用|按|采用|以|计|是|准)?|禁止|切勿|严禁|勿|并非|无须|无需|而非|而不是|拒绝)')
    warning=re.compile(r'(?:例如|举例|若按|假设|如按|假如|若改|曾按|原先|对照口径|示例|过去|旧版|上期|上一版|备选|供参考)')
    # Only unambiguous, locally delimited deactivations are eligible. A separate
    # positive rule in the task must still exist. Never invert a revoked ban.
    change=r'(?:废止|作废|失效|撤销|撤回|取消|废除)'
    old=r'(?:旧|原)(?:版|有)?(?:的)?(?:说明|规定|条款|规则|要求|口径|指令|批示|约定|方案)'
    turn=re.compile(change)
    uncertain=re.compile(r'是否|尚未|并未|未曾|并非已|未予|没有(?:被)?(?:撤|废|取消)|拟(?:予|将)?|'
                         r'可能|暂缓|暂不|待定|另行(?:核准|确认|批准|授权)|待(?:复核|批准|签发)|'
                         r'如果|如获|若|假如|除非|须经|经.{1,10}(?:同意|批准|签字)后|'
                         r'未生效|不予|并不|不再|有条件|方可|才可|待签|未决|有待')
    label=re.compile(r'计权|等权|权重|投一票|分母|计数口径|上述|前述|本条|上条|前条|该条|上句|前句|此句|'
                     r'本单|本委托|本次委托|整个委托|本次任务|该规定')
    # Exactly one *complete* old directive, with the old status explicitly
    # scoped to that directive. Reject disjunctions and compound version edits.
    ending=r'(?:已(?:经)?|现已)?(?:被|予以)?'+change
    quote=r'[“「"]([^“”「」"]{1,72})[”」"]'
    obsolete=(
        re.compile(r'(.{1,76}?)的'+old+ending),
        re.compile(r'(?:旧版|原版|原规定|旧规定|旧说明)(?:中|要求|所列)?'+quote+r'(?:这|此)?(?:一)?(?:条|项|规定)?'+ending),
        re.compile(r'(?:已|已经)'+change+r'的'+old+r'(?:是|为|指|[:：])'+quote),
        re.compile(r'(?:现|已经|已)?(?:撤销|撤回|废止|取消)'+quote+r'(?:的)?'+old))
    checks=[];retired=[];present=[]
    def stop(where,why):
        raise ValueError(f'{where}，{why}。暂停出图，须核准当前有效的正面计权条款、适用范围及原始键')
    def resolve_old(s,where):
        if len(turn.findall(s))!=1 or uncertain.search(s):
            stop(where,'废止的范围或状态未能确认')
        for frame in obsolete:
            m=frame.fullmatch(s)
            if not m:continue
            text=m[1].strip('“”「」"')
            if (re.search(r'另|其余|部分|仅限|以及|同时|并且|但|或者|改为|现行|生效|和|与|或|、',text)
                or len(negative.findall(text))>1 or len(list(pattern.finditer(text)))>1):
                stop(where,'旧条款包含并列、例外或多重否定')
            if not any(rx.search(text) for rx in (pattern,tally,distinct)):
                stop(where,'无法独立定位被撤销的计权动作')
            return text
        stop(where,'无法确定撤销的是哪一条计权规则')
    for f,lines in texts.items():
        pending=''
        for i,line in enumerate(lines,1):
            for sentence in re.split(r'[。；;！？!?]',line):
                clause=re.sub(r'\s+','',sentence)
                if not clause:continue
                whole=f'{f} 第 {i} 行“{sentence.strip()[:140]}”'
                weighted=any(rx.search(clause)for rx in (pattern,tally,distinct))
                if weighted and (pending or uncertain.search(clause)):
                    stop((pending+'；' if pending else '')+whole,'含条件、待确认或不确定的口径')
                pending=whole if uncertain.search(clause) and clause.endswith(('：',':','，',',')) else ''
                for part in re.split(r'[，,]',sentence):
                    s=re.sub(r'\s+','',part)
                    if not s:continue
                    where=f'{f} 第 {i} 行“{part.strip()[:130]}”'
                    if turn.search(s) and (label.search(s) or any(rx.search(s)for rx in (pattern,tally,distinct))):
                        body=resolve_old(s,where)
                        retired.append(dict(source=f,line=i,clause=part.strip(),retired=True,former=body))
                        continue
                    hits=set()
                    for rx in (pattern,tally,distinct):
                        for m in rx.finditer(s):
                            pre=s[:m.start()]
                            if re.search(r'(?:'+entity+r')(?:内部|内|之内)(?:的)?(?:按|每|各|所有|有效|条|笔|次|原始|可用|给|先|让)*$',pre):
                                continue
                            prefix=re.split(r'而是|改为|改按|但须|只准|仅准|最终|实际按|现按',pre)[-1]
                            negs=negative.findall(prefix)
                            if len(negs)>1 or re.search(r'未(?:曾|予)?(?:禁止|限制|否定)|非不|不得不|不是不',s):
                                stop(where,'含多重否定，不能据此推定许可')
                            if warning.search(pre) or re.search(r'仅作核对|仅供对照|作为反例|仅供参考',s):
                                continue
                            kind='subjects' if m.groupdict().get('target') in units['subjects'] else 'records'
                            neg=bool(negs)
                            hits.add((kind,neg))
                            if (f=='task.md' and rx!=tally and not neg and
                                not re.search(r'旧|曾|过去|原定|原来|示例|备选|建议|原说明|上次|拟|[“”「」"]|供参考|可选|原要求',s)):
                                present.append((i,s,kind))
                    for kind,neg in sorted(hits):
                        checks.append(dict(source=f,line=i,clause=part.strip()[:160],target=kind,prohibited=neg))
    if retired:
        if len({k for _,_,k in present})!=1:
            stop('；'.join(f'{v["source"]} 第 {v["line"]} 行“{v["clause"]}”'for v in retired[:3]),
                 '旧条文不能替代唯一且明确的现行授权')
        for note in retired:
            note['superseded_by']=dict(source='task.md',line=present[0][0],clause=present[0][1],target=present[0][2])
    if basis is None:return checks+retired
    if any((k['target']==basis)==k['prohibited'] for k in checks):
        bad=[k for k in checks if (k['target']==basis)==k['prohibited']]
        rest=[k for k in checks if k not in bad]
        examples='；'.join(f'{v["source"]} 第 {v["line"]} 行“{v["clause"]}”' for v in bad[:3]+rest[:2])
        raise ValueError(f'计权与计划 {basis} 冲突。{examples}。暂停出图，请核实 n 是独立对象数还是有效记录数，检查否定范围及原始键后另行运行')
    return checks+retired

def check_measurement_order(src,p,checks):
    """A veto on contradictory explicit text. Never select a measure from prose."""
    value=p['fields']['value']
    level=p['basis']
    declaration=p.get('priority')
    direction=re.compile(r"(?:按|根据|比较)(?:各(?:组|类|区段|组别))?(?:的)?(?:未舍入的|原始的)?(?:样本)?"
                         r"(标准差|均值|平均值|SD)(?:[（(][^()（）]{1,28}[）)])?\s*(?:值)?\s*"
                         r"(从大到小|降序|最高|最大|从小到大|升序|最低|最小)",re.I)
    weights=re.compile(r"(?:按|每)(?:原始|有效|每个)?(?:个|笔)?"
                       r"(记录|读数|观测值|观测记录|原始记录|单元|样本|试样|个体|对象|受试者)(?:的)?(?:均值)?(?:等权|计一票)")
    field=re.compile(r"(?<![A-Za-z0-9_])"+re.escape(value)+r"(?![A-Za-z0-9_])")
    # Check which level receives equal weight, not just which nouns appear.
    units=re.compile(r"每(?:一)?(?:条|个|次|张|台|支|枚|笔)?(?:有效|可用|合格|通过审核的|放行的)?"
                     r"(?P<unit>试片|片|样品|试件|探头|样本|传感器|对象|测点|扫描记录|扫描|原始读数|测量记录)"
                     r"(?:的)?(?:均值|平均值)?(?:均|各自)?(?:等权|权重相同|权重相等|计一票)")
    for name in p["evidence"]:
        text=(src/name).read_text(encoding="utf-8-sig")
        for i,line in enumerate(text.splitlines(),1):
            where=f"{name} 第 {i} 行"
            live=current_wording(name,i,line,checks)
            if "occasion" in p and "priority" in p:
                for clause in re.split(r"[。，；、;,.!?！？]",live):
                    for mark in units.finditer(clause):
                        unit=mark["unit"]
                        want="records" if unit in ("扫描","扫描记录","测点","原始读数","测量记录") else "subjects"
                        prefix=clause[:mark.start()]
                        negative=re.search(r"(?:禁止|不允许|不应|不可|不能|不要|不得|切勿|勿|不)(?:按|让|将|采用|把)?$",prefix)
                        require(bool(negative)!=(level==want),
                                f"{where} 计权原句“{clause}”与计划 {level} 不符。请核对每票代表的单位后再排名")
            # Continue checking direction, field eligibility and stop orders
            # against the unmodified text, even on a line containing an old rule.
            sep=r"[。；;！!？?\n]"
            for phrase,weight_text in zip(re.split(sep,line),re.split(sep,live),strict=True):
                if not phrase.strip():continue
                for m in direction.finditer(phrase):
                    if not declaration:
                        negative=re.search(r"(?:禁止|不|勿|不要|不可|不得|不能|切勿)$",phrase[:m.start()])
                        if not negative and re.search(r"选|排名|先后|顺序|首组|第一|次席|优先|排序|抽查",line):
                            raise ValueError(f"{where} 指定了“{m[0]}”，请核准 priority 后再出稿")
                        continue
                    order="max" if m[2] in ("从大到小","降序","最高","最大") else "min"
                    measure="sd" if m[1].lower() in ("标准差","sd") else "mean"
                    veto=re.search(r"(?:禁止|不|勿|不要|不可|不得|不能|切勿)$",phrase[:m.start()])
                    require(bool(veto)!=(declaration==order+"_"+measure),
                            f"{where} 的“{m[0]}”与排序计划冲突，请核对指标与方向")
                # Detect named subjects without assuming a domain-specific class of objects.
                entity=re.search(r"按([A-Za-z0-9_\u4e00-\u9fff]{1,10})等权",weight_text)
                if entity:
                    term=entity[1]
                    if (re.search(r"每.{0,3}"+re.escape(term)+r"(?:内|的|分别).{0,40}?(?:平均值|均值)",weight_text)
                            and not re.search(r"不|禁止|无需|取消|撤销",weight_text)):
                        require(level=="subjects",f"{where} 要求先汇总到{term}，请核对分母")
                for m in weights.finditer(weight_text):
                    basis="records" if m[1] in ("记录","读数","观测值","观测记录","原始记录")else"subjects"
                    veto=re.search(r"(?:禁止|不|勿|不要|不可|不得|不能|切勿)$",weight_text[:m.start()])
                    require(bool(veto)!=(level==basis), f"{where} 的“{m[0]}”与计权计划冲突，请核对分母")
                for part in re.split(r"[,，]",phrase):
                    if field.search(part) and re.search(r"(?:只|仅)(?:留作|作|供|用于)(?:原始)?(?:回查|溯源|核对|追溯|标识)",part):
                        raise ValueError(f"{where} 的 {value} 仅供查考，核准读值列")
                    if re.search(r"(?:暂停|停止)(?:本次|所有|全部|一切)?(?:统计|计算|分析|汇总)",part):
                        raise ValueError(f"{where} 含暂停要求，先核准工单状态")


def rows(src,p,padding):
    path=src/p["file"]
    columns=dict(p["fields"])
    columns.update({k:v["field"] for k,v in p.get("identity",{}).items()})
    if "occasion" in p:columns["occasion"]=p["occasion"]
    cols=list(columns.values())
    if is_db(path):
        with closing(connect(path)) as db:
            table=p.get("table")
            tables=schemas(db)
            require(table in tables, f"{path.name} 核准物理表 {table!r}，只读普通表")
            names=tables[table]
            require(set(cols)<=set(names),f"{table} 缺列 {set(cols)-set(names)}")
            key=next((a for a in ["rowid","_rowid_","oid"] if a not in [s.lower() for s in names]),None)
            require(key,"需未被覆盖的行定位键")
            sel=",".join(core.quote_ident(c) for c in cols)
            sql="SELECT "+key+","+sel+" FROM "+core.quote_ident(table)+" ORDER BY "+key
            for seq,*values in db.execute(sql):
                yield f"{table} rowid {seq}",seq,dict(zip(columns,values,strict=True))
    else:
        require("table" not in p and path.suffix.lower() in (".csv",".tsv"),"检查格式和物理表名")
        with path.open(encoding="utf-8-sig",newline="") as f:
            it=csv.reader(f,delimiter=p["delimiter"],strict=True) if "delimiter" in p else reader(path,f)
            names=p["headerless"] if "headerless" in p else next(it,[])
            if "index_name" in p:
                require(names and all(word(x) for x in names) and p["index_name"] not in names,
                        "已有空列、同名列或无标题，不能按缺少最左标题处理")
                names=[p["index_name"],*names]
            require(len(set(names))==len(names) and set(cols)<=set(names),f"{path.name} 表头重复或缺少 {set(cols)-set(names)}")
            if "delimiter" in p and "headerless" not in p:
                require(all(word(x) for x in names),"原表有空列名，请先核准原字段")
            start=it.line_num+1
            empty_start=None
            for row in it:
                pos=f"line {start}-{it.line_num}"
                # An empty CSV row has zero fields. Quoted empties, delimiters
                # and lines containing spaces are data and are validated below.
                if row==[]:
                    if empty_start is None:empty_start=start
                    start=it.line_num+1
                    continue
                require(empty_start is None,f"{path.name} line {empty_start} 表内空行，核准记录边界")
                require(len(names)==len(row),f"{path.name} {pos} 列数不符")
                yield pos,start,{k:row[names.index(c)] for k,c in columns.items()}
                start=it.line_num+1

            if empty_start is not None:
                place=f"{path.name} line {empty_start}-{it.line_num}"
                require('id' in p['fields'] and 'headerless' not in p and 'row_key' not in p
                        and 'index_name' not in p,f"{place} 空行与行标识范围待确认")
                # A reference to empty rows or a format constraint needs a separate review.
                for name in set(p['evidence'])|{'task.md'}:
                    text=(src/name).read_text(encoding="utf-8-sig")
                    require(not re.search(r"空(?:白)?行|空(?:白)?记录|末尾换行|行数必须|逐行计数|blank (?:line|record|row)|empty (?:line|row|record)|trailing newline",text,re.I),
                            f"{place} 请对照 {name} 核准空行或物理行数约束")
                padding.update(file=path.name,first=empty_start,last=it.line_num,count=it.line_num-empty_start+1)

def validate(src,p,padding):
    fields=p["fields"] if "id" in p["fields"] else dict(p["fields"],id="源记录位置")
    key_codes=p.get("key_missing",p["missing"])
    seen={}; types={}; roster={}; result=[]; first={}; order={}
    serials={}; visits={}
    spec=p.get("identity",{})
    for loc,seq,t in rows(src,p,padding):
        if "row_key" in p:
            # Valid only for this precise immutable file snapshot.
            t["id"]=loc
        place=f"{p['file']} {loc} {fields['id']}={t['id']!r}"
        for role in ("id","group","subject"):
            if role not in t:continue
            v=t[role]
            require((type(v)==int or word(v)) and type(v)==types.setdefault(role,type(v))
                    and not core.is_missing(v,key_codes),f"{place} {fields[role]}={v!r} 缺失或键类型不一致")
        i=str(t["id"]);g=str(t["group"]);sub=str(t.get("subject",t["id"]));s=t.get("state","use")
        require(i not in seen,f"{place} 编号已见于 {seen.get(i)}")
        seen[i]=loc
        audit={}
        if "occasion" in p:
            v=t["occasion"]; pair=(sub,v)
            require(word(v) and not core.is_missing(v,key_codes),f"{place} {p['occasion']}={v!r} 时次缺失")
            require(pair not in visits,f"{place} 样本与时次 {pair!r} 重复，首次见 {visits.get(pair)}")
            visits[pair]=loc
            audit["occasion"]=v
        if "serial" in spec:
            cfg=spec["serial"]; raw=t["serial"]; serial=str(raw)
            require(not core.is_missing(raw,key_codes),f"{place} {cfg['field']}={raw!r} 是未分配键，核准原编号后再运行")
            require(type(raw) in (int,str)
                    and re.fullmatch(r"[0-9]+",serial) and len(serial)<=cfg["width"],
                    f"{place} 核对 {cfg['field']}={raw!r} 的位数与类型")
            n=int(serial)
            require(n not in serials,f"{place} {cfg['field']}={raw!r} 重复，首次见 {serials.get(n)}")
            require(type(raw)==types.setdefault("serial",type(raw)),
                    f"{place} {cfg['field']}={raw!r} 原序号类型改变，请核实导出格式")
            expected=cfg["prefix"]+serial.zfill(cfg["width"])
            require(type(t["id"])==str and i==expected,
                    f"{place} {cfg['field']}={raw!r} 与编号不匹配，应回查 {expected!r}")
            serials[n]=loc
            audit.update(serial=serial,serial_type=core.value_type(raw))
        if "compound" in spec:
            cfg=spec["compound"]; raw=t["compound"]; sep=cfg["separator"]
            require((word(raw) or type(raw)==int) and type(raw)==types.setdefault("compound",type(raw))
                    and sep not in str(raw) and sep not in g and type(t["subject"])==str
                    and not core.is_missing(raw,key_codes),f"{place} {cfg['field']}={raw!r} 不能唯一拼接")
            expected=g+sep+str(raw)
            require(sub==expected,f"{place} {fields['subject']}={sub!r} 与 {fields['group']}、{cfg['field']} 不符，应回查 {expected!r}")
            audit.update(compound=str(raw),compound_type=core.value_type(raw))
        if "labels" in p.get("state_by",{}):
            require(word(s) and s in p["state_by"]["labels"],f"{place} 原始处置 {s!r} 无核准映射")
            audit["state_raw"]=s
            s=p["state_by"]["labels"][s]
        require(s in ("use","hold"),f"{place} 用途 {s!r} 未授权")
        require(t.get("units",p["unit"])==p["unit"],f"{place} 单位 {t.get('units')!r} 与 {p['unit']} 不同")
        rec=dict(subject=sub,group=g,state=s)
        prior=roster.setdefault(sub,rec)
        require(prior["group"]==g and ("state_by" in p or prior["state"]==s),
                f"{place} 样本 {sub} 的组或用途与 {first.get(sub)} 不同")
        # Object eligibility is the union of releases, independent of missing values.
        if "state_by" in p and s=="use":
            prior["state"]="use"
        first.setdefault(sub,loc);order[g]=t["group"]
        v=t["value"];missing=core.is_missing(v,p["missing"])
        valid,n,msg=(True,None,"") if missing else core.parse_num(v)
        require(valid,f"{place} {fields['value']}={v!r} {msg}")
        result.append(dict(id=i,**rec,raw=core.raw_text(v),raw_type=core.value_type(v),
            action="hold" if s=="hold" else "missing" if missing else "use",missing=missing,num=n,
            ordinal=seq,loc=loc,**audit,id_type=core.value_type(t["id"]),group_type=core.value_type(t["group"]),
            subject_type=core.value_type(t.get("subject",t["id"])),unit=p["unit"]))
    require(result,"原表无记录，检查原件及查询范围")
    require(len(set(" ".join(g.split()) for g in order))==len(order),"组标识显示相同，请核对分组")
    return result,roster,order



def check_scope(texts, line, basis):
    """Block a direct mismatch with a separate restriction on the counting unit.

    This is a veto for familiar explicit forms. Only the operator can resolve
    references, version, quoted material and the meaning of a scientific unit.
    """
    subject=r"(?:样本|试样|标本|对象|个体|受试者)"
    record=r"(?:原始记录|记录|读数|事件|单笔|逐笔|逐条|观测值)"
    rule=(r"(?:只准|仅准|仅允许|只允许|仅可|只可|限用|仅核准|只核准)"
          r"(?:使用|采用|执行|按|用)?(?:已核准的|获批的)?(?:按|各|每)?"
          r"(?P<unit>"+subject+"|"+record+r")(?:均值|层面|为单位)?(?:等权|计权|汇总|计数)")
    for j,text in enumerate(texts,1):
        for clause in re.split(r"[。；！？;!?]",text):
            for matched in re.finditer(rule,clause):
                unit=matched["unit"]
                permitted="subjects" if re.fullmatch(subject,unit) else "records"
                if permitted!=basis:
                    raise ValueError(f"task.md 第 {line} 行的计权计划与第 {j} 行“{clause}”冲突。"
                                     "确认当期授权与分母，核准前不切换算法、不交图。")

def roster_inputs(src,case,hashes,p,checks):
    require(set(p)=={"roster","case_id","sources","evidence","basis","decision"}
            and p["roster"] is True, "核对名册、计权方式和原文依据")
    expected={key for key,role in core.SOURCES}
    omitted=expected-set(hashes)
    require(not omitted, f"case.json 的 input_files 缺少名册流程所需的 {sorted(omitted)}。请核对本期附件授权。")
    require(set(hashes)==expected and p["sources"]==hashes and p["case_id"]==case["case_id"],
            "名册、任务或原表有变动，请从本次签发材料重新核准")
    dec=p["decision"];line=dec["line"]
    texts=(src/"task.md").read_text(encoding="utf-8-sig").splitlines()
    require(type(line)==int and 1<=line<=len(texts) and line in p["evidence"]["task.md"],
            "请列出本期任务的有效计权依据行")
    # A roster citation must be supported by a live clause, not the retired one.
    texts=[current_wording("task.md",i,t,checks) for i,t in enumerate(texts,1)]
    active=texts[line-1]
    loc=f"task.md 第 {line} 行"
    require(p["basis"] in ("subjects","records") and dec.get("basis")==p["basis"],
            f"{loc} 核实计数分母，明确按有效对象还是按每笔读数等权。")
    quote=dec.get("quote"); count=dec.get("count")
    require(word(quote) and len(quote)>=5 and quote in active and word(count) and count in quote,
            f"{loc} 请同时引用标明对象或读数计数名称及等权规则的本期原文。")
    check_scope(texts,line,p["basis"])
    # Negative instructions about eligibility are not denials of a counting rule.
    uncertain=r"(?:未核准|尚未批准|待签发|待定|未确定|未明确|未获批|已撤销|已作废)"
    subject=r"(?:统计单位|两套方案|计数单位|权重|计权|分母|等权|口径)"
    for j,text in enumerate(texts,1):
        for clause in re.split(r"[。；！？;!?]",text):
            denied=(re.search(subject+r"[^，,]{0,18}"+uncertain,clause) or
                    re.search(uncertain+r"[^，,]{0,8}"+subject,clause))
            if denied or (j==line and re.search(r"以下期为准|本期请执行下一行|仅解释上期",clause)):
                require(False,f"{loc} 与 task.md 第 {j} 行“{clause}”冲突。核准按对象或逐笔读数等权后再算。")
    d=load(src/"dictionary.json")

    issues=[]
    core.validate_dict(d,issues)
    if issues:raise core.Blocked(issues)
    counted=d["id" if p["basis"]=="records" else "subject"]
    require(set(dec)=={"line","basis","count","quote","key"} and dec["key"]==counted,
            f"{loc} 分母与物理键不符。请独立核准读数键 {d['id']} 或对象键 {d['subject']}。")
    cols={k:d[k] for k in ("id","subject","value","units","state","group")}
    # Validate each relation on its own before joining.
    fields={k:d[k] for k in ("id","subject","value","units")}
    require(len(set(fields.values()))==4 and len({d["subject"],d["group"],d["state"]})==3,
            "dictionary.json 名册或读数表的角色列重叠")
    temp=dict(case_id=p["case_id"],sources=hashes,basis="subjects",unit=d["unit"],
              fields=cols,file="data.sqlite",table=d["table"],missing=d["missing"],evidence=p["evidence"])
    temp["fields"]=dict(fields,group="roster/"+d["group"])
    notes=confirm(src,case,hashes,temp,checks)
    rows1,roster,_=core.read_roster(src/"roster.csv",d,issues)
    if issues:raise core.Blocked(issues)
    readings=core.scan_db(src/"data.sqlite",d,roster,issues)
    if issues:raise core.Blocked(issues)
    for idx,r in enumerate(readings,1):
        info=roster[r["subject"]]
        state=info["state"]
        r.update(group=info["group"],state=state,action="hold" if state=="hold" else "missing" if r["missing"] else "use",
                 ordinal=idx,roster_line=info["line"],id_type="text",subject_type="text",group_type="text",unit=d["unit"])
    order={}
    for r in rows1:order.setdefault(r["group"],len(order))
    return dict(p,file="data.sqlite",fields=cols,metric=d["metric"],unit=d["unit"],table=d["table"]),notes,readings,roster,order

def as_observations(readings):
    obs=[];single={}
    for r in readings:
        ident=r["id"]
        single[ident]=dict(subject=ident,group=r["group"],state=r["state"])
        obs.append(dict(r,subject=ident))
    return obs,single


def verify_weights(records,subjects,stats):
    # Recompute via row contributions. No averaging previously rounded points.
    counts=Counter(r["subject"] for r in records if r["action"]=="use")
    totals=defaultdict(Fraction); pooled=defaultdict(list)
    for r in records:
        if r["action"]=="use":
            v=Fraction(r["num"])
            totals[r["subject"]]+=v
            pooled[r["group"]].append(v)
    ns=Counter(s["group"] for s in subjects if counts[s["subject"]])
    mass=defaultdict(Fraction);answer=defaultdict(Fraction);squares=defaultdict(Fraction)
    for r in records:
        g=r["group"]; k=r["subject"]
        wt=Fraction(1,ns[g]*counts[k]) if r["action"]=="use" else Fraction()
        r["weight"]=str(wt)
        mass[g]+=wt
        if wt:answer[g]+=wt*Fraction(r["num"])
    def close(x,f):
        require(x is not None and abs(Fraction(x)-f)<=max(abs(f),Fraction(1,10**310))*Fraction(1,10**40),
                "复算超出允许误差，检查数值精度")
    for s in subjects:
        k=s["subject"]; n=counts[k]
        require(s["n"]==n and (s["mean"] is None)==(n==0),f"样本计数错误 {k}")
        if n:
            q=totals[k]/n
            close(s["mean"],q)
            squares[s["group"]]+=q*q
    comp={}
    for s in stats:
        g=s["group"];n=ns[g]
        require(s["n"]==n and mass[g]==int(n>0) and (s["mean"] is None)==(n==0)
                and (s["sd"] is None)==(n<=1), f"{g} 核对分母、权重和空组")
        if n:close(s["mean"],answer[g])
        if n>1:
            var=(squares[g]-n*answer[g]**2)/(n-1)
            close(Fraction(s["sd"])**2,var)
        m=len(pooled[g]);pool=sum(pooled[g],Fraction())/m if m else None
        comp[g]=dict(variance_exact=str(var) if n>1 else None,readings=m,effective=n,sum_weight=str(mass[g]),mean_exact=str(answer[g]) if n else None,
                     pooled_exact=str(pool) if m else None,
                     difference_exact=str(answer[g]-pool) if m else None)
    require(set(comp)=={s["group"] for s in subjects if s["state"]=="use"},"组遗漏")
    return comp

def display(n, digits=12):
    if n is None:return "未定义"
    if type(n)==str:n=Fraction(n)
    with localcontext() as ctx:
        ctx.prec=digits
        if isinstance(n,Fraction):n=Decimal(n.numerator)/Decimal(n.denominator)
        return core.dec_text(+n)

def report_digits(stats):
    # Use a single monotone rounding rule for every row and its narrative.
    digits=16
    for metric in ("mean","sd"):
        values=sorted({s[metric] for s in stats if s[metric] is not None})
        while True:
            printed=[Decimal(display(v,digits)) for v in values]
            if all(x<y for x,y in zip(printed,printed[1:])):break
            require(digits<core.DEC_MAX_PREC,"统计量无法按当前精度区分，核准报告精度")
            digits=min(digits+4,core.DEC_MAX_PREC)
    return digits

def check_rank_text(src,plan,spec,minimum,allow):
    """Cross-check common explicit minima. A local exception cannot become global."""
    count=re.compile(r"(?:不足|至少(?:要有|有)?|少于|不少于|不低于|最少|低于)\s*([0-9一二两三四五六七八九十百千零〇]+)\s*(?:台|名|个|份|张|支|只|票)(?=\s*(?:有效|合格|平台|探头|样本|对象|独立|设备|仪器|受试|工位|单元))")
    digits="一二三四五六七八九十"
    for doc in plan["evidence"]:
        for num,line in enumerate((src/doc).read_text(encoding="utf-8-sig").splitlines(),1):
            where=f"{doc} 第 {num} 行"
            for m in count.finditer(line):
                token=m[1].replace("两","二")
                n=(int(token) if token.isdecimal() and len(token)<7 else
                   digits.index(token)+1 if len(token)==1 and token in digits else None)
                require(n==minimum,f"{where} 的最低有效数措辞 {m[0]} 与计划 {minimum} 需核对，停止排名")
            if allow:
                own=doc==spec["source"] and num==spec["line"]
                conflict=r"(?:所有|全体|全部|各|每)(?:的)?(?:柜区|轨道|组别|组|轨|区).{0,12}(?:参加|参与|达标|必须|均须|纳入|不得跳|应当|范围内)"
                require(not re.search(conflict,line) and (own or not re.search(r"免于|豁免|例外|另行核准|特批|不适用|另有规定|补充规定|例外条款",line)),
                        f"{where} 另有范围说明，先逐组核准，不得扩大豁免")
    if allow:
        sentence=spec["quote"].strip()
        # Accept a standalone category, never an embedded reference to such a rule.
        subject=r"(?:只有|仅有)?(?:整(?:条|组|批|轨)|全(?:部|数))(?:记录)?(?:都|均)?(?:未放行|暂扣|暂存|未批准)(?:的)?(?:轨道|组别|组|批次|柜区|区域|类别)?"
        grant=r"(?:可|可以)?免于(?:本次|本轮|此次)?(?:比较|排名|排序)(?=\s*(?:$|[。，,；;]))"
        caution=r"不得|不能|取消|作废|撤回|禁止|不予|不再|不可|不免|并非|未获|未采纳|前提|除外|除非|仅限|仅对|只对|若|倘|否则|但|尚未|[?？“”]"
        require(re.match(subject+grant,sentence) and not re.search(caution,sentence),
                f"{spec['source']} 第 {spec['line']} 行无法确认通用豁免。局部或附条件例外不得套给所有组，先逐组核准")


def ranking_scope(src,spec,plan,notes,rows,stats,checks):
    """Validate the analysis universe before using a filtered ranking table."""
    required=2 if plan["priority"].endswith("_sd") else 1
    allow=False;exceptions=set()
    if spec is not None:
        require(type(spec) is dict and set(spec)==({"scope","source","line","quote","minimum"}|({"groups"}if spec.get("scope")=="named"else set()))
                and spec["scope"] in ("all","released","named")
                and type(spec["line"]) is int and type(spec["minimum"]) is int
                and spec["minimum"]>=required,"核准排名范围、阈值和引文，标准差每组至少两票")
        cited={k:spec[k]for k in ("source","line","quote")}
        require(cited in notes,"比较范围的原文或行号不在已核准依据中")
        required=spec["minimum"]
        allow=spec["scope"]=="released"
        if spec["scope"]=="named":
            names=spec["groups"]
            require(type(names) is list and len(names)==1 and word(names[0]) and "labels" in plan.get("state_by",{}),
                    "仅支持一组具名的整组未放行例外，先核准组名和处置字典")
            name=names[0];gcol=plan["fields"]["group"]
            ok=next(k for k,v in plan["state_by"]["labels"].items() if v=="use")
            form=(r"(?:^|[。；;])\s*仅"+re.escape(name+gcol)+r"在(?:没有一笔|无任何|无一笔)"+re.escape(ok)
                  +r"时(?:可|可以)不参加(?:本次|本轮)?(?:遴选|比较|排序|排名)(?=[。；;]|$)")
            require(re.search(form,spec["quote"]) and any(r["group"]==name for r in rows),
                    f"{spec['source']} 第 {spec['line']} 行与组名 {name!r} 或未放行豁免不符")
            for doc in plan["evidence"]:
                for i,txt in enumerate((src/doc).read_text(encoding="utf-8-sig").splitlines(),1):
                    if doc==spec["source"] and i==spec["line"]:continue
                    active=current_wording(doc,i,txt,checks)
                    require(not re.search("不参加|例外|豁免|免于|撤销|补充规定|作废",active),f"{doc} 第 {i} 行另有范围说明，须逐组复核")
            exceptions.add(name)
    check_rank_text(src,plan,spec,required,allow)
    first={};released=Counter();seen={}
    for r in rows:
        g=r["group"]
        first.setdefault(g,r["loc"])
        if r["state"]=="use":released[g]+=1
        if r["action"]=="use":
            seen.setdefault(g,set()).add(r["subject"]if plan["basis"]=="subjects"else r["id"])
    counted={s["group"]:s["n"]for s in stats}
    require(set(counted)==set(released),"可统计组与放行明细不符，停止排序")
    issues=[];omitted=[]
    for g,line in first.items():
        n=len(seen.get(g,()))
        require(n==counted.get(g,0),f"{line} {g!r} 复算有效票数不符")
        if (allow or g in exceptions) and not released[g]:
            omitted.append(g)
        elif n<required:
            if exceptions:
                line="、".join(f"{r['loc']} {r['id']}"for r in rows if r["group"]==g)
            issues.append(f"{line} 组 {g!r} 有效 n={n}，放行 {released[g]} 笔，至少需要 {required} 票")
    require(not issues,"；".join(issues)+"。核准各组比较范围，不得先跳组排名。")
    return dict(minimum=required,omitted=omitted,original=list(first),basis=plan["basis"])


def prioritize(p,comp):
    direction,metric=p["priority"].split("_")
    key="variance_exact" if metric=="sd" else "mean_exact"
    scores={g:Fraction(row[key]) for g,row in comp.items() if row[key] is not None}
    levels=sorted(set(scores.values()),reverse=direction=="max")
    tiers=[[g for g,v in scores.items() if v==x] for x in levels[:2]]
    require(len(scores)==len(comp) and len(scores)>=2,"排序需要至少两组且每组统计量有定义，核准空组或单例的处理")
    first=tiers[0]
    other=tiers[1] if len(tiers)>1 else []
    gap=Fraction() if len(first)>1 else abs(levels[0]-levels[1])
    with localcontext()as ctx:
        ctx.prec=80
        def number(v):return Decimal(v.numerator)/Decimal(v.denominator)
        value=number(gap)
        if metric=="sd" and gap:
            # The rational variance difference avoids subtracting nearly equal rounded roots.
            value/=number(levels[0]).sqrt()+number(levels[1]).sqrt()
        shown=f"{value:.12f}" if not value or value.adjusted()>=-8 else f"{value:.12E}"
    return dict(rule=p["priority"],first=first,second=other if len(first)==1 else [],
                pause=len(first)>1,gap=shown,unit=p["unit"])


def narrative(p,notes,records,subjects,stats,comp,labs,padding,names,universe):
    img=os.path.relpath(names["figure"],Path(names["report"]).parent).replace(os.sep,"/")
    plan_path=str(Path(names["script"]).with_name("plan.json"))
    md=core.md
    digits=report_digits(stats)
    def show(v):return display(v,digits)
    unit=md(p["unit"]);f=p["fields"]
    n=Counter(r["action"]for r in records)
    n_all=sum(s["state"]=="use" and s["n"]==0 for s in subjects)
    count=sum(s["n"]for s in stats)
    pooled=any(v["effective"]!=v["readings"] for v in comp.values())
    source=md(p["file"])+(f" 的 {md(p['table'])} 表" if "table" in p else "")
    ident="编号取本次原件中的物理位置，不能跨快照匹配。" if "row_key" in p else f"原编号列为 {md(f['id'])}。"
    line=[f"# {md(f['value'])}按{md(f['group'])}的分组结果","",
          f"数据取自 {source}，{ident}核查 {len(records)} 条，暂存 {n['hold']} 条，在用缺测 {n['missing']} 条，参与计算 {n['use']} 条。",
          f"共 {len(subjects)} 个样本。有效 {count} 个，全缺的在用样本 {n_all} 个。暂存记录仍核查单位和数值。"]
    if p["basis"]=="records" and "decision" not in p:
        line[-1]=f"分组有效记录合计 {count} 条。不同记录不一定来自独立样本。"
    if "decision" in p:
        line[0]=f"# {md(p['metric'])}按{md(f['group'])}的分组结果"
        line[-1]=f"名册共 {len(subjects)} 个对象，全缺在用对象 {n_all} 个。分组有效 n 按{md(p['decision']['count'])}计，共 {count}。"
    if p["basis"]=="subjects":
        line+=["",f"同一 {md(f['subject'])} 内先对有效读数取算术均值，每组内再对有效样本等权。"
               "组内标准差按样本均值计算。每个有效读数的权重为 1 除以该样本有效读数个数和组内有效样本个数的乘积。"]
    elif "decision" in p:
        line+=["",f"每笔有效读数等权，统计分母是有效{md(p['decision']['count'])}数。样本标准差按读数计算。"
               "对象表另列每个对象的有效条数和均值，仅供溯源。多笔读数可能相关，不能据此推断总体差异。"]
    else:
        line+=["","每个编号对应一条记录。有效记录在组内等权，保留数值相同的不同编号。"]
    heading=md(p.get("decision",{}).get("count","样本" if p["basis"]=="subjects" else "记录"))
    line+=["",f"|{md(f['group'])}|有效读数|有效{heading} n|均值（{unit}）|样本标准差（{unit}）|","|---|---:|---:|---:|---:|"]
    for s in stats:
        g=s["group"]
        line.append(f"|{md(g)}|{comp[g]['readings']}|{s['n']}|{show(s['mean'])}|{show(s['sd'])}|")
    line+=["",f"![分组均值和样本标准差]({img})","",
           f"误差线表示组均值上下各一倍样本标准差，分母为 n−1。有效{heading}数不足 2 时不估标准差。空组无均值。表中数值统一保留至多 {digits} 位有效数字。"]
    if labs["reference"]:
        line+=["",f"纵轴刻度加回基准值 R = {core.dec_text(labs['reference'])}（单位 {unit}）还原读数，图上间距为线性。"]
    for r in labs["subs"]:
        line.append(f"图中 {md(r['shown'])} 对应原标记 {md(r['original'])}。")
    valid=[s for s in stats if s["n"]]
    if len(valid)>1:
        lo=min(valid,key=lambda s:s["mean"]);hi=max(valid,key=lambda s:s["mean"])
        if lo["mean"]==hi["mean"]:line+=["","所有可估组的均值相同。"]
        else:
            line+=["",f"可估组均值从 {md(lo['group'])} 的 {show(lo['mean'])} 到 {md(hi['group'])} 的 {show(hi['mean'])} {unit}。并列时各举一组。"]
            diff=Fraction(comp[hi["group"]]["mean_exact"])-Fraction(comp[lo["group"]]["mean_exact"])
            line.append(f"{md(hi['group'])}高于{md(lo['group'])}，均值相差 {show(diff)} {unit}。差值在舍入前计算。")
    without=[md(s["subject"]) for s in subjects if s["state"]=="use" and s["n"]==0]
    if without:
        noun="对象" if p.get("roster") or "occasion" in p or p["basis"]=="subjects" else "记录"
        examples="、".join(without[:10])
        line+=["",f"在用但没有有效读数的{noun}共 {len(without)} 个，包括 {examples}。完整清单见 {names['subjects']} 中 use 且 n 为 0 的行。"]
    if "headerless" in p:
        line+=["",f"原表无标题行。按字典标记各列，第一条也作为数据。列序见 {plan_path}。"]
    if "identity" in p:
        a=p["identity"]
        if "serial" in a:
            line+=["",f"{names['trace']} 的 serial 取自 {md(a['serial']['field'])}，逐条复核与编号的对应关系。loc 为输入文件中的实际位置。"]
        if "compound" in a:
            line+=["",f"逐条核对 {md(f['group'])} 与 {md(a['compound']['field'])} 拼成的 {md(f['subject'])}。原子码保留在 compound。"]
    if pooled:
        line+=["","## 重复读数对均值的影响","",
               f"以下只用于核对分母。差值取本表均值减逐条等权均值，单位为 {unit}。逐条等权会给读数较多的样本更高权重。","",
               "|组别|逐条等权均值|差值|","|---|---:|---:|"]
        for g,r in comp.items():
            line.append(f"|{md(g)}|{show(r['pooled_exact'])}|{show(r['difference_exact'])}|")
        active=[g for g,r in comp.items() if r["effective"]>0]
        if len(active)>1:
            def ranked(field):
                tiers=defaultdict(list)
                for g in active:
                    tiers[Fraction(comp[g][field])].append(g)
                return [tuple(sorted(tiers[x])) for x in sorted(tiers,reverse=True)]
            def labels(tiers):
                return " ＞ ".join(" ＝ ".join("「"+md(g)+"」" for g in part) for part in tiers)
            chosen=ranked("mean_exact")
            mixed=ranked("pooled_exact")
            verdict="改变" if chosen!=mixed else "不变"
            line+=["",f"仅在均值可估的组中比较。按样本等权为 {labels(chosen)}。"
                   f"若直接混合读数则为 {labels(mixed)}。组间高低和并列关系{verdict}。"
                   "顺序按未舍入值判断，不能作为显著性结论。"]
    line+=["","## 范围与依据","","仅描述当前记录。未插补、未依数值去重或排除极端值，不检验显著性。样本独立性、代表性与缺测机制需另查。",
           "工单和字典的以下行由操作者选定。执行时要另外核实原文与计划一致。",""]
    for t in notes:
        line.append(f"- {md(t['source'])} 第 {t['line']} 行　{md(t['quote'])}")
    if "index_name" in p:
        line+=["",f"仅在内存中为最左侧已有行名补上列名 {md(p['index_name'])}。未改输入，位置仍指原文件。"]
    if "labels" in p.get("state_by",{}):
        labels_txt="、".join(md(key)+" → "+val for key,val in p["state_by"]["labels"].items())
        line+=["","处置字典："+labels_txt+"。原始处置码见追溯表 state_raw。"]
    if "state_by" in p:
        line+=["",f"按 {md(f['id'])} 逐笔核对 {md(f['state'])}。暂存行仍在明细，权重为零，不牵连其他测次。"
               "对象表 use 表示至少一笔放行，hold 表示全部暂存。只有至少一笔有效读数才计为有效对象。"]
    if "occasion" in p:
        line+=["",f"按 {md(f['subject'])} 与 {md(p['occasion'])} 逐条复核唯一性，包括缺测行。"
               "同一对象的不同读数可能相关，不能由此作独立性、显著性或因果推断。",
               "","|组|原有记录|在用缺测|有效读数|有效对象|","|---|---:|---:|---:|---:|"]
        totals=Counter(r["group"]for r in records)
        missing=Counter(r["group"]for r in records if r["action"]=="missing")
        individuals=Counter(x["group"]for x in subjects if x["state"]=="use" and x["n"])
        for s in stats:
            g=s["group"]
            line.append(f"|{md(g)}|{totals[g]}|{missing[g]}|{comp[g]['readings']}|{individuals[g]}|")
    if "priority" in p:
        pick=prioritize(p,comp)
        metric="样本标准差" if pick["rule"].endswith("_sd") else "均值"
        order="从大到小" if pick["rule"].startswith("max_") else "从小到大"
        display_names=lambda key:"、".join("「"+md(g)+"」" for g in pick[key])
        text=f"按{metric}{order}，"
        if pick["pause"]:
            text+=f"{display_names('first')}并列第一，差值为零，暂停派单。"
        else:
            text+=f"首组为{display_names('first')}，次席为{display_names('second')}，{metric}绝对差为 {pick['gap']} {unit}。"
        line[1:1]=["",text+"排序使用未舍入的均值或方差，差值最后才舍入。只作描述性核查。"]
    if universe and universe["omitted"]:
        groups="、".join("「"+md(g)+"」"for g in universe["omitted"])
        line.extend(["",f"{groups} 全组未放行，依核准范围免于比较，原始行和对象仍保留。"])
    if padding:
        line+=["",f"原件 {md(padding['file'])} 末尾第 {padding['first']} 至 {padding['last']} 行"
                    f"共 {padding['count']} 个空行，均无字段。原件和物理行号保留，未作为观测记录。"]
    line+=["",f"逐条读数、动作及精确权重见 {names['trace']}，逐样本见 {names['subjects']}。统计结果见 {names['stats']}。分数形式的复核及原件摘要见 {names['qa']} 与 {plan_path}。",
           f"在同一环境用 python3 -B {names['script']} --input /input --out /app/work/verify 运行。请换用新的空目录。"]
    return "\n".join(line)+"\n"

def process(src,d,case,hashes,p,names):
    original=p
    padding={}
    require(isinstance(original,dict),"计划须为对象")
    if original.get("basis")=="paired":
        from pair import export
        return export(src,d,case,hashes,original,names)
    p=dict(original)
    scope_spec=p.pop("coverage",None)
    if "coverage" in original:
        require("priority" in p and type(scope_spec) is dict and "roster" not in p,
                "比较范围仅用于已核准的单表优先排序")
    label_close=p.pop("label_close_means",False)
    require(type(label_close) is bool,"label_close_means 须为布尔值")
    include_zero=p.pop("include_zero",False)
    require(type(include_zero) is bool,"include_zero 须为布尔值")
    # Validate the manifest before reading any cited documents. All gates
    # share this one decision; raw citations and evidence lines stay intact.
    require(type(p.get("evidence")) is dict and "task.md" in p["evidence"]
            and p["evidence"].keys()<=hashes.keys(),"核对计权依据与授权附件")
    require(p.get("sources")==hashes and p.get("case_id")==case["case_id"],"工单或材料摘要改变，请重新核准")
    docs=set(p["evidence"])|({"dictionary.md"} & hashes.keys())
    basis_checks=check_counting_basis(src,p["basis"],docs)
    registered="roster" in p
    if registered:
        p,notes,rows0,roster,seq=roster_inputs(src,case,hashes,p,basis_checks)
    else:
        notes=confirm(src,case,hashes,p,basis_checks)
        if set(p)&{"index_name","occasion","priority"}:
            check_measurement_order(src,p,basis_checks)
        rows0,roster,seq=validate(src,p,padding)
    precision,err=core.required_precision(rows0)
    require(not err,str(err))
    active=[r for r in rows0 if r["state"]=="use"] if "state_by" in p else rows0
    subjects,stats=core.aggregate(active,list(roster.values()),roster,precision)
    if (registered or "occasion" in p) and p["basis"]=="records":
        obs,single=as_observations(rows0)
        units,stats=core.aggregate(obs,list(single.values()),single,precision)
        comp=verify_weights(obs,units,stats)
        verify_weights(rows0,subjects,core.aggregate(active,list(roster.values()),roster,precision)[1])
        for r,i in zip(rows0,obs,strict=True):
            r["weight"]=i["weight"]
    else:
        comp=verify_weights(rows0,subjects,stats)
    universe=ranking_scope(src,scope_spec,p,notes,rows0,stats,basis_checks) if "priority" in p else None
    require(stats,"没有在用组，保留原件并检查纳入条件")
    if not registered:
        task=(src/"task.md").read_text(encoding="utf-8-sig").splitlines()
        active_task=[current_wording("task.md",i,t,basis_checks) for i,t in enumerate(task,1)]
        check_scope(active_task,p["evidence"]["task.md"][0],p["basis"])
    # Sorting never changes the identity or type of a group.
    numbers=not registered and all(re.fullmatch(r"(?:0|-?[1-9][0-9]{0,39})",g) for g in seq)
    stats.sort(key=lambda s:int(s["group"]) if numbers else seq[s["group"]])
    labels=core.prepare_labels(stats,{"metric":p.get("metric",p["fields"]["value"]),"unit":p["unit"],"category":p["fields"]["group"]})
    if "decision" in p:labels["count"]=p["decision"]["count"]
    labels["label_close_means"]=label_close
    labels["include_zero"]=include_zero
    if include_zero and labels["reference"] is not None:
        labels["reference"]=Decimal(0)
    labels["records"]=p["basis"]=="records"
    exact_values={g["mean_exact"] for g in comp.values() if g["mean_exact"] is not None}
    require(len(exact_values)==len({s["mean"] for s in stats if s["mean"] is not None}),
            "组均值在指定精度下合并，检查数值范围")
    require(len(set(labels["groups"]))==len(stats),"显示标签重名")
    trace=core.TRACE_COLS+["loc","ordinal","id_type","subject_type","group_type","unit","weight"]
    if registered:trace.append("roster_line")
    if "occasion" in p:trace.append("occasion")
    if "labels" in p.get("state_by",{}):trace.append("state_raw")
    for key in ("serial","compound"):
        if key in p.get("identity",{}):trace.extend([key,key+"_type"])
    for path in names.values(): (d/path).parent.mkdir(parents=True,exist_ok=True)
    (d/names["trace"]).write_bytes(core.csv_bytes(trace,[[r[k]for k in trace]for r in rows0]))
    (d/names["subjects"]).write_bytes(core.csv_bytes(core.SUBJECT_COLS,[
        [r["subject"],r["group"],r["state"],r["n"],core.dec_text(r["mean"])]for r in subjects]))
    (d/names["stats"]).write_bytes(core.stats_json_bytes(stats))
    core.make_figure(d/names["figure"],stats,labels)
    (d/names["report"]).write_text(narrative(p,notes,rows0,subjects,stats,comp,labels,padding,names,universe),encoding="utf-8")
    replay=(d/names["script"]).parent
    for name in ("table.py","run.py"):
        (replay/name).write_bytes((Path(__file__).parent/name).read_bytes())
    (replay/"plan.json").write_bytes(core.json_bytes(original))
    with (d/names["trace"]).open(encoding="utf-8",newline="")as f:
        require(list(csv.DictReader(f))==[{k:str(r[k])for k in trace}for r in rows0],"逐行文件回读不符")
    from matplotlib import __version__ as mpl
    from matplotlib.image import imread
    with (d/names["stats"]).open(encoding="utf-8") as fp:
        require(json.load(fp,parse_float=Decimal,parse_int=Decimal)==stats,"组统计文件回读不符")
    with (d/names["subjects"]).open(encoding="utf-8",newline="") as fp:
        saved=list(csv.reader(fp))
        require(saved==[core.SUBJECT_COLS]+[[r["subject"],r["group"],r["state"],str(r["n"]),core.dec_text(r["mean"])] for r in subjects],
                "对象表回读不符")
    require((d/names["report"]).read_text(encoding="utf-8")==narrative(p,notes,rows0,subjects,stats,comp,labels,padding,names,universe),
            "报告内容回读不符")
    pixels=imread(d/names["figure"])
    require(pixels.size and pixels.max()>pixels.min(),"图件无法读回或为空")
    qa=dict(inputs=hashes,rules=original,attribution=notes,precision=precision,
            basis_checks=basis_checks,
            runtime=dict(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,matplotlib=mpl),
            report_digits=report_digits(stats),groups=comp,actions=Counter(r["action"] for r in rows0),
            figure_reference=core.dec_text(labels["reference"]),labels=labels["subs"],
            output={str(t.relative_to(d)):digest(t)for t in sorted(d.rglob("*")) if t.is_file()})
    if label_close:qa["mean_annotations"]=labels["mean_annotations"]
    if padding:qa["trailing_blank_lines"]=padding
    if "priority" in p:
        qa["priority"]=prioritize(p,comp)
        qa["coverage"]=universe
    (d/names["qa"]).write_bytes(core.json_bytes(qa))
    return [f"按工单行号及原件摘要核对计划，计权方式 {p['basis']}。",f"只读载入 {len(rows0)} 条，检查唯一键、单位、类型、缺测及同样本组别和状态。",
            f"对象表 {len(subjects)} 行，{len(stats)} 个在用组。逐行权重回算分组均值，以平方和复核样本方差。",
            "生成图、报告、明细、检查说明和独立重放目录。"]


def output_plan(case,required,issues):
    """Handle the single-table subset of a named contract without guessing field meanings."""
    spec=case.get("output_contract")
    names=FILES.copy()
    def validate_list(keys):
        cid,items=core.validate_case(dict(case,output_contract=keys),issues)
        required.extend(items)
    if not isinstance(spec,dict):
        validate_list(spec)
        return names,names
    require(bool(spec),"空合同，先确认交件")
    rules={}
    for key,row in spec.items():
        require(isinstance(row,dict) and type(row.get("required",True)) is bool,
                f"{key} 需要字段对象和布尔 required")
        if key not in core.SUPPORTED and row.get("required") is False:
            continue
        require(key in core.SUPPORTED,f"未支持的必交字段 {key}")
        require(set(row)<=set(("type","value","enum","required","description")),
                f"{key} 有额外约束，需核准")
        require("enum" not in row or isinstance(row["enum"],list),f"{key} enum 应为列表")
        rules[key]=row
    validate_list(list(rules) or ["case_id"])
    results=names.copy()
    for key,row in rules.items():
        if key not in names:continue
        raw=row.get("value",names[key])
        require(isinstance(raw,str),f"{key} 路径须为字符串")
        text=raw.removeprefix("/app/output/")
        require(all(re.fullmatch(r"[\w-][\w.-]*",atom) and not atom.endswith(".") for atom in text.split("/")),
                f"{key} 路径需为普通相对文件名，或以 /app/output/ 起始")
        require(Path(text).suffix==Path(FILES[key]).suffix,f"{key} 后缀与文件类型不符")
        if key=="script":
            require(Path(text).name=="table.py" and len(Path(text).parts)>=2,
                    "重放主程序应位于子目录且名为 table.py")
        names[key]=text
        results[key]=raw
    import unicodedata
    root=Path(names["script"]).parent
    files=[*names.values(),"result.json",str(root/"run.py"),str(root/"plan.json")]
    paths=[Path(unicodedata.normalize("NFC",q).casefold()) for q in files]
    require(len(set(paths))==len(paths) and not any(p in a.parents for p in paths for a in paths),
            "交付路径重名或文件目录冲突")
    return names,results


def confirm_contract(spec,result):
    if not isinstance(spec,dict):return
    def exact(x,y):
        return json.dumps(x,sort_keys=True,allow_nan=False)==json.dumps(y,sort_keys=True,allow_nan=False)
    for key,row in spec.items():
        if key not in result:
            require(row.get("required") is False,f"缺少 {key}")
            continue
        v=result[key]
        typ={dict:"object",list:"array",str:"string"}.get(type(v))
        require("type" not in row or row["type"]==typ or (key in FILES and row["type"]=="path"),
                f"{key} 类型与交付不符")
        require("enum" not in row or any(exact(v,x)for x in row["enum"]),f"{key} 枚举不符")
        require("value" not in row or exact(v,row["value"]),f"{key} 指定值不符")


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("plan",nargs="?",type=Path)
    ap.add_argument("--input",type=Path,default=Path("/input"))
    ap.add_argument("--out",type=Path,default=Path("/app/output"))
    inspect=ap.add_mutually_exclusive_group()
    inspect.add_argument("--inspect",action="store_true")
    inspect.add_argument("--index",action="store_true")
    opt=ap.parse_args()
    src=opt.input.resolve();dest=opt.out.resolve()
    if opt.index:
        hashes=snapshot(src)
        print(core.json_bytes(dict(case_id=load(src/"case.json").get("case_id"),sources=hashes)).decode())
        return 0
    if opt.inspect:
        hashes=snapshot(src)
        inspect_source(src,load(src/"case.json"),hashes)
        docs={"task.md","dictionary.md"} & hashes.keys()
        print("计权复核。只摘取部分明示条款，请完整核对各附件、否定范围、先后版本与有效条件。")
        try:
            found=check_counting_basis(src,None,docs)
            for a in found:
                if a.get("retired"):
                    print(a["source"],a["line"],"旧条款已废止",a["clause"],"现行原句",a["superseded_by"])
                    continue
                print(a['source'],a['line'],"禁用" if a['prohibited'] else "提及",a['target'],a['clause'])
            if not found:print("未提取到明确的计权条款。查字典或请委托方确认，不得默认逐行或逐对象。")
        except ValueError as err:
            print("先澄清",err)
        skipped=sorted(x.name for x in src.iterdir() if x.name not in hashes)
        if skipped:print("未列入 input_files，未读取",skipped)
        return 0
    require(src!=dest and src not in dest.parents and dest not in src.parents, "输入、输出目录必须分开")
    dest.mkdir(parents=True,exist_ok=True)
    require(not any(dest.iterdir()),"换用新的空输出目录")
    required=[]
    meta=dict(case_id="",sources={},change_log=[],uncertainty=["执行者须核对完整原文和分母。结果仅为描述统计。"])
    try:
        require((src/"case.json").is_file() and not (src/"case.json").is_symlink(),"须有普通 case.json")
        case=load(src/"case.json")
        meta["case_id"]=case.get("case_id","")
        issues=[]
        names,results=output_plan(case,required,issues)
        hashes=meta["sources"]=snapshot(src)
        if issues:raise core.Blocked(issues)
        f=opt.plan or Path(__file__).with_name("plan.json")
        require(f.is_file(),"先运行 --inspect，逐项核准映射，再提供计划路径")
        p=load(f)
        with tempfile.TemporaryDirectory(dir=dest,prefix=".stage-") as tmp:
            d=Path(tmp)
            log=process(src,d,case,hashes,p,names)
            require(snapshot(src)==hashes,"原件运行期间改变")
            result=dict(meta,status="complete",change_log=log,**results)
            if "issues" in required:result["issues"]=[]
            require(set(required)<=result.keys() and all((d/name).is_file() for name in names.values()),
                    "缺少必须产物，请核对合同")
            confirm_contract(case["output_contract"],result)
            (d/"result.json").write_bytes(core.json_bytes(result))
            moved=[]
            try:
                for item in sorted(d.iterdir(),key=lambda x:x.name=="result.json"):
                    target=dest/item.name
                    require(not target.exists(),"输出已改变，请换新目录")
                    os.rename(item,target)
                    moved.append(target)
            except Exception:
                for target in reversed(moved):
                    os.rename(target,d/target.name)
                raise
        return 0
    except Exception as exc:
        issues=exc.issues if isinstance(exc,core.Blocked) else [dict(problem=str(exc),type=type(exc).__name__,
                fix="先按定位核对原件、任务、单位和映射。解决矛盾后另建计划和空输出目录重新运行。")]
        meta.update(status="blocked",issues=issues)
        unavailable=[k for k in required if k not in meta]
        if unavailable:
            meta.update(dict.fromkeys(unavailable))
            meta["uncertainty"].append("以下内容因本次停止执行而不可用，null 不表示观测值或文件路径。"
                                       +"、".join(unavailable))
        (dest/"result.json").write_bytes(core.json_bytes(meta))
        return 1

if __name__=="__main__":
    sys.exit(main())
