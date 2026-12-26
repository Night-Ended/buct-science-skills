"""Conservative recovery for an explicitly requested, single-source percentage audit.

No source is selected by fitting printed numbers. Only one unambiguous binding is
accepted. The caller still has to verify the authenticity of the input manifest.
"""
import csv, re
from pathlib import Path
import contract
from reconcile import require, direction

numbers='zero one two three four five six seven eight nine ten'.split()
def count(n):
    if n.lower() in numbers:return numbers.index(n.lower())
    require(n.isdigit(),'pending','Check the count or decimal precision: '+n)
    return int(n)

def single(items,role):
    require(len(items)==1,'pending','Confirm one '+role+'; found '+str(len(items)))
    return items[0]

def explicit_order(instruction):
    lines=re.split(r'(?<=[.?!])\s+',instruction.strip())
    action=r'(?:recheck|recalculate|recompute|verify)\s+(?:(?:the\s+)?(?:(?:research|reported|full|entire|published|complete|all|every)\s+){0,2}(?:table|columns?|statistics))\s+(?:from|against|using)\s+(?:the\s+)?attached\s+(?:\w+\s+){0,2}(?:records|manifest|csv|archive|data)[.!]?'
    require(not re.search(r"(?i)\b(?:denied|unapproved|restricted|forbidden|refrain|revoked|disallowed|waived|without|prohibited|conditional|unauthori[sz]ed|exempt|except)\b",instruction),
            'permission','Review task restrictions before reading the CSV')
    grants=[line for line in lines if re.fullmatch(action,line,re.I)]
    # A qualifier on output packaging does not grant or retract source permission.
    # Retain any restriction relating to an operation, provenance, scope or condition.
    packaging=r'(?:return|supply|deliver|provide|export)\s+(?:[\w.-]+\.(?:pptx|pdf)(?:\s+and\s+|,\s*|\s+))+only as (?:a )?(?:(?:single|combined|matched|paired|complete)\s+)?(?:set|pair|bundle|package)(?: with (?:page )?previews)?[.]?'
    reviewed=' '.join(s for s in lines if not re.fullmatch(packaging,s,re.I))
    require(len(grants)==1 and not re.search(r'\b(?:no|not|never|only|unless|without|if|ignore|skip|except|withdraw\w*|cancel\w*|forbid\w*|prohibit\w*|restrict\w*|revoke\w*|instead|exclude\w*|limited|avoid|ignore|omit|optional|may|might|should|cannot)\b|n[\x27’]t\b',reviewed,re.I),
            'permission','Need an unconditional task sentence authorizing this full attached-table recalculation')
    return grants[0]

def dictionary(src,listed,fields):
    # Index explicit field definitions, not column position or a candidate result.
    choices=[]
    for name in listed:
        if Path(name).suffix.lower()!='.json':continue
        obj=contract.parse(src/name)
        if not isinstance(obj,dict):continue
        for key,blob in obj.items():
            if not isinstance(blob,str):continue
            defs={}
            for var,desc,unit in re.findall(r'(?m)^\s*([\w.-]+)\s+-\s+([^()\n]+?)\s+\(([^()\n]+)\)\s*$',blob):
                if var in fields:
                    require(var not in defs,'source','Repeated variable definition '+var)
                    defs[var]=(desc.strip().lower(),unit.strip())
            if set(defs)==set(fields):choices.append(dict(path=name,sha256=listed[name],key=key,definitions=defs))
    return single(choices,'unit-bearing data dictionary')

def recover(src,listed,w,table,blocks,plan,proof):
    if 'review' in plan:
        require('confirmation'not in plan,'permission','Do not merge a prior protocol and new confirmation')
        proof['route']='explicit protocol'
        return plan['review']
    proof.update(route='legacy recovery',page=table['page'],number=table['number'])
    direction(w,proof)
    proof['authority']=auth=explicit_order(w['instruction'])
    require(set(plan)<={'order_sha256','source_sha256','request_sha256','layout','slides','confirmation'},
            'permission','Check additional legacy instructions before migration')
    material=contract.parse(src/'material.json')
    require(set(material)<={'primary','data','credit'},'source','Review additional attachments and restrictions')
    data=material.get('data')
    require([n for n in listed if n.lower().endswith('.csv')]==[data] and data,
            'source','Approve one named, manifested CSV before reading')
    require(table['unit']=='%','pending','Only explicitly defined per-observation percentages can migrate')
    text={k:' '.join(b['text'].split()) for k,b in blocks.items()}
    indexed=set(k for slide in plan['slides'] for k in slide['refs'])
    def hits(p):
        return [(k,m)for k,s in text.items()if (m:=re.search(p,s,re.I))]
    def one(p,role):
        k,m=single(hits(p),role)
        require(k in indexed,'pending','The author must confirm '+role+' at '+k)
        return k,m
    source,_=one(r'(?<![\w.-])'+re.escape(Path(data).name)+r'(?![\w.-])','detail source')
    manifest=contract.digest(src/'case.json')
    proof.update(manifest=manifest,article=material['primary'],article_sha256=listed[material['primary']],
                 data=data,data_sha256=listed[data],source_quote=text[source])
    warnings=hits(r'\b(?:corrigendum|erratum|superseded|withdrawn|retracted|deprecated|correction to|instead of)\b')
    require(not warnings,'source','Review possible superseding text '+str([k for k,_ in warnings]))
    with (src/data).open(encoding='utf-8-sig',newline='') as fh:
        fields=next(csv.reader(fh,strict=True),[])
    require(fields and len(fields)==len(set(fields)) and all(re.fullmatch(r'[a-z_]\w*',x,re.I) for x in fields),'source','Check CSV field names')
    proof['fields']=fields
    rounded,prec=one(r'\bround (?:only )?final (?:summaries|statistics)(?: half up)? to (\w+) decimal(?:s| places?)?\b','final rounding instruction')
    require(re.search(r'\b(?:half[ -]up|halves rounded up)\b',text[rounded],re.I),'precision','Confirm rounding rule at '+rounded)
    require(len(hits(r'\bround(?:ed|ing)?\b.*\b(?:decimal|significant)'))==1,'precision','Conflicting precision statements')
    digits=count(prec[1])
    ops=[];statrefs=[]
    for header in table['rows'][0][1:]:
        match=re.fullmatch(r'(Mean|Median|Peak|Maximum|Minimum)\s*\(%\)',header,re.I)
        require(match,'pending','Review statistic and unit for '+header)
        name=match[1].lower()
        rules={'mean':('mean',r'averag|equal \w+ weights'),'median':('median',r'middle|average'),
               'peak':('max',r'largest|larger|highest'),'maximum':('max',r'largest|larger|higher|highest'),'minimum':('min',r'smallest|smaller|lower|lowest')}
        op,definition=rules[name]
        links=[k for k,t in text.items()if k in indexed and re.search(r'\b'+name+r's?\b',t,re.I) and re.search(definition,t,re.I) and not re.search(r'\b(?:not|never|except)\b',t,re.I)]
        # An unspoken auxiliary column may be defined between two cited
        # method paragraphs. Include its unique explicit definition, never
        # an uncited page or an adjacent paper. Record the recovered block.
        adjacent=[]
        for k,t in text.items():
            pg,_,ix=k.partition('.')
            if not ix.isdigit() or k in indexed:continue
            if not all(pg+'.'+str(int(ix)+step) in indexed for step in (-1,1)):continue
            if (re.search(r'^(?:The )?'+name+r'\s+(?:is|uses|denotes|means)\b',t,re.I)
                    and re.search(definition,t,re.I) and not re.search(r'\b(?:not|never|except|different)\b',t,re.I)):
                adjacent.append(k)
        if adjacent:
            extra=single(adjacent,'secondary statistic definition in the cited method')
            proof.setdefault('recovered_between_citations',[]).append(extra)
            links.append(extra)
        require(links,'pending','Confirm the statistical definition of '+header)
        statrefs+=links;ops.append(op)
    names=[r[0]for r in table['rows'][1:]]
    method=dict(factor='percent_per_record',unit='%',scope='all',digits=digits,operators=ops)
    refs=dict(source=[source],statistics=list(dict.fromkeys(statrefs)),precision=[rounded],scope=[],measure=[])
    proof.update(partial_method=method,anchors=refs)
    ratio_lines=hits(r'^(?:divide\b|for each [\w-]+ express\b)|\b(?:divided by|denominator (?:is|was)|numerator (?:is|was))\b')
    require(len(ratio_lines)==1,'denominator','Review competing or missing formula definitions')
    direct=hits(r'^Group [\w ]+ by (\w+)\.')
    if direct:
        scope,axis=single(direct,'group key')
        qty=re.search(r'\binclude (both|\w+) records for each \w+, with equal weight\b',text[scope],re.I)
        require(scope in indexed and qty and axis[1]in fields,'scope','Confirm group sizes and equal weighting at '+scope)
        size=2 if qty[1].lower()=='both' else count(qty[1])
        method.update(axis=axis[1],group='label',records=len(names)*size,sizes=[size]*len(names))
        refs['scope']=[scope]
        measure,m=one(r'^(?:divide (\w+) by (\w+) on each \w+\. multiply by 100 to obtain a percentage\.|for each \w+ express .+ as a percentage of .+\.)$','percentage formula')
        refs['measure']=[measure]
        if m[1]:
            require('confirmation'not in plan,'pending','Do not override explicit formula at '+measure)
            method.update(value=m[1],divisor=m[2])
        else:
            proof['request']=dict(block=measure,page=blocks[measure]['page'],quote=text[measure],fields=[x for x in fields if x!=axis[1]],
                supply={'manifest_sha256':manifest,'block':measure,'value':'<numerator column>','divisor':'<positive denominator column>'})
            if 'confirmation'not in plan:
                require(False,'pending','PDF p.'+str(blocks[measure]['page'])+' block '+measure+': confirm numerator and denominator column names; see request')
            response=plan['confirmation']
            require(isinstance(response,dict)and set(response)==set(proof['request']['supply'])and response.get('manifest_sha256')==manifest and response.get('block')==measure,
                    'stale','Confirmation must identify this exact manifest and method block '+measure)
            method.update(value=response['value'],divisor=response['divisor'])
            proof['confirmation']=response
        require(set(fields)=={method['axis'],method['value'],method['divisor']}and len(fields)==3,'source','Check all three distinct group and measurement fields')
    else:
        require('confirmation'not in plan,'pending','Do not override a dictionary mapping')
        cap,phr=one(r'^table\s+'+re.escape(str(table['number']))+r'\.\s+(.+?) as a (?:share|percentage) of (.+?)\.?$','percentage caption')
        require(blocks[cap]['page']==table['page'] and text[cap]==' '.join(table['caption'].split()),'source','Confirm caption on target page')
        proof['dictionary']=dd=dictionary(src,listed,fields)
        defs=dd['definitions']
        def match(label):
            return single([k for k,(desc,_)in defs.items() if re.search(r'(?:^|\s)'+re.escape(label.lower())+r'$',desc)],'unambiguous variable for '+label)
        first,second=match(phr[1]),match(phr[2])
        require(len(fields)==2 and first!=second and defs[first][1]==defs[second][1],'denominator','Ratio must use two identified variables in the same unit')
        measure,m=one(r'^divide each .+? by (?:its own )?(.+?)\. express that ratio as a percentage\.$','individual ratio')
        require(match(m[1])==second,'denominator','Method and caption disagree on the denominator')
        axis_ref,_=one(r'\b'+re.escape(second)+r'\s+(bands|groups|brackets|intervals)\b','group axis')
        totalref,tot=one(r'\ball (\d+) (?:observations|records|measurements|samples) were used\b','whole sample')
        refs['scope']=[axis_ref,totalref];refs['measure']=[cap,measure]
        bounds=[];sizes=[]
        for name in names:
            b,p=one('^'+re.escape(name)+r' contains (\d+) \w+ (?:below ([\d.]+)|from ([\d.]+) up to but excluding ([\d.]+)|at ([\d.]+) \w+ or more)\b','range of '+name)
            a,z=p[3]or p[5],p[2]or p[4]
            if not bounds:bounds.append(a)
            require(a==bounds[-1],'scope','Non-contiguous boundary at '+name)
            bounds.append(z);sizes.append(int(p[1]));refs['scope'].append(b)
        require(bounds[0]is None and bounds[-1]is None and sum(sizes)==int(tot[1]),'scope','Verify coverage and row counts')
        method.update(group='interval',axis=second,value=first,divisor=second,records=sum(sizes),bounds=bounds,sizes=sizes)
    return dict(authority=auth,recompute=True,manifest_sha256=manifest,source=data,data_sha256=listed[data],
                method=method,headings=table['rows'][0],keys=names,rounding='half_up_once',refs=refs)
