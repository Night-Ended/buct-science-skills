"""Render the exact target chart first. Treat layout adjustments as reversible trials."""
from pathlib import Path
from math import ceil,floor,isfinite
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib,json,re,traceback
from copy import deepcopy
from pptx import Presentation
from pptx.enum.chart import XL_TICK_LABEL_POSITION as Tick
from native import need,unpack_chart
from deck import review
from evidence import check_print
from guardrails import visual

def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def content_clause(text):
    """Remove a final, unambiguous preservation clause. Keep any preceding restrictions."""
    en=re.search(r'(?:^|[,，:]\s*|\band\s+)(?:preserve|retain|keep|protect|do not (?:alter|change|edit|modify))\s+(.+)$',text)
    if en:
        nouns={'wording','text','texts','words','copy','content','notes','titles','numbers','number','values','value',
               'data','dataset','workbook','workbooks','formula','formulas','unit','units','series','categories',
               'category','records','citations','references','captions'}
        allowed=nouns|{'the','all','every','original','numeric','numerical','source','underlying','and',
                       'including','embedded','hidden','raw','speaker','unchanged','intact','verbatim','existing'}
        words=set(re.sub(r'\bnumber formats?\b','numbers',en[1]).replace(',',' ').replace('&',' ').split())
        if words & nouns and words<=allowed:return text[:en.start()].strip()
    cn=re.search(r'(?:^|[,，:：]|并)(?:保留|保持|保护|不改变|不得修改|禁止修改|不更改|不修改|不要改动)(.+)$',text)
    if cn:
        rest=re.sub(r'原始|原有|全部|所有|原来[的]?|嵌入(?:式)?|不变|原样|完整|逐字|以及|和|及|与|[、,，\s]','',cn[1])
        if re.fullmatch(r'(?:文字|文本|措辞|原文|正文|数据|底表|工作簿|工作表|数值|数字格式|数字|读数|公式|单位|备注|讲稿|图注|标题|引用)+',rest):
            return text[:cn.start()].strip()
    return text

def constraint_paths(order,locks):
    """Only known non-layout fields can be neutral. No nested record grants permission."""
    ordinary={'mode','starting','template','count','seconds','master','brand','footer','page_numbers',
              'replace_samples','replace_template_demo','audience','instruction','strict_contrast','paper',
              'allow_label_reflow','allow_axis_expansion'}
    vectors={'layouts','allowed_layouts','durations','title_ids','title_steps','body_steps','table_steps'}
    wrappers={'constraints','rules','locks','restrictions','policies','permissions','requirements','约束','限制','规则','锁定','嵌套规则'}
    safe=re.compile(r'(?:preserve|keep|retain|lock)_(?:text|wording|data|values|workbooks?|formulas?|notes|units)|'
                    r'(?:保留|保护|锁定)(?:文字|数据|工作簿|备注|数值|公式|单位)')
    def walk(obj,path,root=False):
        if isinstance(obj,list):
            if not obj:yield path
            for i,item in enumerate(obj):
                yield from walk(item,f'{path}[{i}]')
        elif isinstance(obj,dict):
            if not obj and not root:yield path
            for key,val in obj.items():
                name=(path+'.' if path else '')+key
                if root and key in ordinary and not isinstance(val,(list,dict)):continue
                if root and key in vectors and isinstance(val,list) and all(type(x) in (str,int,float) for x in val):continue
                if key in locks and val is False:continue
                if safe.fullmatch(key) and type(val) is bool:continue
                if key in wrappers:
                    yield from walk(val,name)
                else:
                    # Includes unknown keys, page/figure lists and positive or malformed locks.
                    yield name
        else:
            yield path
    return list(walk(order,'',True))

def authorization(order,task):
    """Both texts must grant each requested operation. Unknown clauses never grant."""
    rules={
        'axis':('allow_axis_expansion',r'(?:\b(?:axis|axes|scales?|range|bounds?|limits?|coordinates?|minimum|maximum|domain)\b|轴|坐标|范围|量程|上下限)',
                r'(?:(?:you may|you can|allowed to|please) (?:expand|extend|widen) (?:the )?(?:value |vertical |y[- ]|coordinate )?(?:axis|range|scale)(?: bounds| limits| range)?(?: outward)?(?: to make all data and labels visible)?|(?:允许|可|可以)(?:向外)?(?:扩展|扩大|放宽)(?:数值|纵|坐标|值)?轴(?:范围|上下限)?|允许扩轴)'),
        'labels':('allow_label_reflow',r'(?:\b(?:categor\w*|tick\w*|labels?|positions?)\b|类[别目]|标[签注]|刻度|位置)',
                  r'(?:(?:you may|you can|allowed to|please) (?:move|reposition|relocate) (?:the )?category (?:tick )?labels(?: to (?:avoid overlap|prevent occlusion))?|(?:允许|可以|可)(?:移动|调整)(?:类别|分类|类目)(?:刻度)?标签(?:位置)?(?:以避免重叠)?)')}
    lock={'axis':['lock_axis','preserve_axis','axis_locked','preserve_scale','fixed_axis','lock_bounds','lock_scale'],
          'labels':['lock_labels','preserve_labels','labels_locked','fixed_labels','preserve_category_position']}
    # This operation is deck-wide. Never turn an unresolved scoped grant into a global one.
    # Scan the entire original text before splitting at punctuation (for instance "p. 4").
    import unicodedata
    qualifier=re.compile(
        r"\b(?:only|solely|just|exclusively|except(?:ing|ion|ions)?|excluding|exclude|limited|restrict(?:ed|ion)?|"
        r"unless|apart from|other than|but|however|provided|when|if|subject to|applicab\w*|scope|whereas|"
        r"remaining|elsewhere|otherwise|certain|specific|selected|designated|appendix|section|subset|"
        r"first|second|third|fourth|fifth|last|final|odd|even|previous|following|next|above|below|this|these|those)\b|"
        r"\b(?:pages?|slides?|fig(?:ure)?s?|charts?|plots?|panels?|tables?|pp?)(?![a-z])\s*[.:#-]?\s*(?:\d|[ivxlcdm]+\b|[A-Z]\b)|"
        r"\b(?:on|in|for|from|through|to|within|outside|between)\s+(?:the\s+)?(?:pages?|slides?|charts?|plots?|figures?|panels?)\b|"
        r"\b\d+(?:st|nd|rd|th)\b|#\s*\d|\b(?:s|p)\d+\b|"
        r"仅|只|限于|限定|局限|适用|除外|例外|排除|除非|其余|其他|其它|但|若|前提|当且|特定|"
        r"附录|第\s*[零〇一二三四五六七八九十百两\d]+|[首末奇偶上下本该此各前后\d一二三四五六七八九十两]\s*(?:页|张|幅|图)|"
        r"(?:页|图表?|表格?|幻灯片|章节)\s*[#：:]?\s*(?:\d|[零〇一二三四五六七八九十百两a-z])",re.I)
    active=any(order.get(f[0]) is True for f in rules.values())
    scoped=constraint_paths(order,set(lock['axis']+lock['labels'])) if active else []
    for field,text in [('task',task),('instruction',order.get('instruction'))]:
        if isinstance(text,str) and qualifier.search(unicodedata.normalize('NFKC',text)):
            scoped.append(field)
    result={'warnings':[],'texts':{},'unresolved_scope':scoped}
    if scoped and active:
        result['warnings'].append('Unresolved scope or constraint in '+', '.join(scoped)+
                                  '. Keep native axes and label positions; manually verify scope for each chart.')
    for src,text in [('task',task),('instruction',order.get('instruction'))]:
        grants=set();block=set();issues=[]
        if not isinstance(text,str):text=''
        for raw in re.split(r'[。.!?！？;\n；]+',text):
            t=' '.join(raw.casefold().split())
            if not t:continue
            match=[k for k,(_,_,allow) in rules.items() if re.fullmatch(allow,t)]
            if match:
                grants.update(match)
                continue
            # These restrictions do not forbid moving the labels or expanding outward.
            if re.fullmatch(r'never (?:contract|shrink|narrow)(?: either end| the range)?',t):continue
            t=content_clause(unicodedata.normalize('NFKC',t))
            if not t:continue
            layout=re.search(r'\b(?:layouts?|geometry|placement|formatting|spacing|appearance|design|style)\b|布局|版式|排版|图形外观',t)
            if layout and re.search(r'\b(?:keep|lock(?:ed)?|preserv\w*|protect\w*|unchanged|fixed|retain|original|intact|same|must|no|never|not)\b|保留|原|保持|禁止|不能|不变|一致|固定|锁|不得',t):
                block.update(rules);issues.append(raw.strip());continue
            affects={k for k,(_,scope,_) in rules.items() if re.search(scope,t)}
            if re.search(r'\b(?:no changes?|do not change anything|keep everything|leave everything|without modification|no modifications?|do not edit|forbid|prohibited|locked|unchanged|must not|don.t|do not|never|keep|retain|protect|preserve|fixed|freeze|frozen|lock|immutable|unmodified|not allowed)\b|保留|保持|冻结|禁止|不准|不应|不许|不能|锁定|不变|严禁|不得|不允许|不可|不要|原样|固定|无权|不调整|不改',t):
                if not affects:
                    affects=set(rules)
            if affects:
                block.update(affects);issues.append(raw.strip())
        result['texts'][src]=dict(grants=sorted(grants),blocked=sorted(block),clauses=issues)
    for k,(flag,_,_) in rules.items():
        v=order.get(flag,False)
        requested=v is True
        ok=all(k in r['grants'] and k not in r['blocked'] for r in result['texts'].values())
        veto=not ok or any(order.get(w,False) is not False for w in lock[k])
        result[k]=requested and not veto
        result['veto_'+k]=veto
        if type(v) is not bool or requested and veto:
            result['warnings'].append(flag+': blocked. Require JSON true, affirmative task and instruction, and no conflicting constraints.')
    # A malformed or contradictory permission set cannot authorize a partial edit.
    if result['warnings']:
        result['axis']=result['labels']=False
        result['veto_axis']=result['veto_labels']=True
    return result

def propose(obj,evidence,permissions):
    if not evidence.get('value_axis',{}).get('verified'):return {}
    c=obj.chart
    if len(c.plots)!=1 or 'minimum' not in evidence:return {}
    axes=c._chartSpace.xpath('.//c:valAx')
    if len(axes)!=1 or axes[0].xpath('./c:scaling/c:logBase'):return {}
    changes={}
    if permissions['labels'] and c.category_axis.tick_label_position==Tick.NEXT_TO_AXIS:
        if any(s.startswith(('category label touches bar:','overlapping chart labels:')) for s in evidence['issues']):
            changes['position']=['nextTo','low']
    lo,hi=evidence['minimum'],evidence['maximum']
    tight=set(evidence.get('tight',[]))
    if evidence.get('resolved_clearance'):
        tight.discard('min')
    if permissions['axis'] and lo is not None and hi is not None and lo<hi and (tight or evidence.get('clipped')):
        values=[float(v) for s in c.series for v in s.values if v is not None]
        need(values and all(isfinite(x) for x in values+[lo,hi]),'nonfinite axis input')
        a,b=min(values),max(values)
        span=max(b,hi)-min(a,lo)
        margin=span*.14
        unit=c.value_axis.major_unit or 0
        if a<lo or 'min' in tight:
            lower=floor((a-margin)/unit)*unit if unit else a-margin
            if isfinite(lower) and lower<lo:changes['min']=[lo,lower]
        if b>hi or 'max' in tight:
            upper=ceil((b+margin)/unit)*unit if unit else b+margin
            if isfinite(upper) and upper>hi:changes['max']=[hi,upper]
    return changes

def trial(source,area,audit,report,plots,order,task,config,ev):
    policy=authorization(order,task)
    record=dict(permissions=policy,decision='unchanged',actions=[],reasons=[])
    save(ev/'baseline-visual.json',plots)
    def finish():
        save(ev/'chart-decision.json',record)
    doc=Presentation(source)
    first=(source,area,audit,report,plots,policy['warnings'])
    try:
        edited={};updated=deepcopy(audit)
        for i,(s,check) in enumerate(zip(doc.slides,plots,strict=True)):
            for item in check['charts']:
                obj,=[x for x in s.shapes if x.shape_id==item['id'] and x.has_chart]
                changes=propose(obj,item,policy)
                if not changes:continue
                idx=obj.placeholder_format.idx
                rec,=[r for r in updated['pages'][i]['slots'] if r['idx']==idx and r['kind']=='chart']
                part=obj.chart.part
                key=str(part.partname).lstrip('/')
                need(key not in edited,'shared chart cannot be adjusted independently')
                record['actions'].append(dict(page=i+1,slot=idx,part=key,changes=changes))
                if 'position' in changes:obj.chart.category_axis.tick_label_position=Tick.LOW
                if 'min' in changes:obj.chart.value_axis.minimum_scale=changes['min'][1]
                if 'max' in changes:obj.chart.value_axis.maximum_scale=changes['max'][1]
                rec['label_change']=changes
                edited[key]=part.blob
                rec['chart_sha256']=hashlib.sha256(part.blob).hexdigest()
        if not edited:
            finish()
            return first
        dest=ev/'chart-trial';dest.mkdir()
        candidate=dest/source.name
        with ZipFile(source) as old,ZipFile(candidate,'w',ZIP_DEFLATED) as new:
            for name in old.namelist():
                new.writestr(name,edited[name] if name in edited else old.read(name))
        reopened=Presentation(candidate)
        for step in record['actions']:
            i=step['page']-1
            obj=reopened.slides[i].placeholders[step['slot']]
            g=obj.chart.part
            rec,=[r for r in updated['pages'][i]['slots'] if r['idx']==step['slot']]
            need(unpack_chart(g)==rec['bindings'],'trial bindings differ')
            need(hashlib.sha256(g.chart_workbook.xlsx_part.blob).hexdigest()==rec['workbook'],'trial workbook differs')
            need(hashlib.sha256(g.blob).hexdigest()==rec['chart_sha256'],'trial chart readback')
        updated['output']=hashlib.sha256(candidate.read_bytes()).hexdigest()
        save(dest/'migration.json',updated)
        rendered=review(candidate,dest/'proof')
        pdf=dest/'proof/presentation.pdf'
        bad=check_print(pdf,reopened,config,order)
        save(dest/'issues.json',bad)
        final=visual(reopened,pdf)
        save(dest/'visual.json',final)
        reasons=record['reasons']
        if bad:reasons.append('trial failed print check')
        improved=False
        for p,q,left,right in zip(plots,final,report['slides'],rendered['slides'],strict=True):
            new=set(q['warnings'])-set(p['warnings'])
            reasons.extend(sorted(new))
            if set(p['warnings'])-set(q['warnings']):improved=True
            if any(x not in left['review'] for x in right['review']) or right['edge_words']!=left['edge_words']:
                reasons.append(f"p.{q['page']} new geometry or edge warning")
            for a,b in zip(p['charts'],q['charts'],strict=True):
                if a['id']!=b['id']:reasons.append('chart identity changed')
                if a['issues']!=b['issues'] and any('overlapping chart labels:' in w for w in b['issues']):
                    reasons.append(f"p.{q['page']} collision after adjustment")
        if not improved:reasons.append('no verified improvement')
        if not reasons:
            record['decision']='accepted'
            finish()
            return candidate,dest,updated,rendered,final,[]
    except Exception as exc:
        record['reasons'].append(f'{type(exc).__name__}: {exc}')
        record['traceback']=traceback.format_exc()
    record['decision']='rolled_back'
    finish()
    return first[:-1]+(['Unsafe chart trial rolled back. See evidence/chart-decision.json: '+' | '.join(record['reasons'])],)
