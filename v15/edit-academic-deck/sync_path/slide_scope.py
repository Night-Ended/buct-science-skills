"""Resolve object restrictions against the slide tree before any write."""
import re

DENY={'protected_objects','protected_shapes','frozen_objects','frozen_shapes',
      'locked_objects','locked_shapes'}
DELIVERY={'allow_delivery','allow_files','allow_export','allow_copy','no_files','forbid_delivery'}
KNOWN=DENY|DELIVERY|{'allow_notes','edit_pages','frozen'}
# Closed input schema. Metadata does not confer edit permissions.
TEXT={'task','instruction','instructions','description','constraints'}
META={'mode','count','seconds','durations','source_sha256','starting','template','language','audience'}
SUPPORTED=KNOWN|TEXT|META|{'authorized_shapes'}

def check_text(obj,origin):
    for field in TEXT.intersection(obj):
        text=obj[field]
        if not isinstance(text,str):
            raise ValueError(f'{origin}.{field} 内含未解析的结构化条件，先核准授权')
        if re.search(r'(?i)\b(?:authori[zs]ed|permitted|allowed|writable|editable)[ _-]+(?:shapes?|objects?|ids?)\b|'
                     r'\b(?:shapes?|objects?)\s*(?:#|ID\b|[0-9])|(?:仅限|允许|许可|授权)(?:修改|更改)?(?:形状|对象)(?:号|编号|列表|[ #0-9])',text):
            raise ValueError(f'{origin}.{field} 含未核定的文字对象授权，先核实页码和形状编号')

def check_fields(w,manual=False):
    if not isinstance(w,dict):
        raise ValueError('需要唯一工作单对象')
    unknown=set(w)-SUPPORTED
    if unknown:
        raise ValueError('未知字段或授权范围 '+', '.join(sorted(unknown))+'。请先核定权限，不可忽略')
    check_text(w,'workorder')
    for field in ('language','audience','mode','template','starting'):
        if field in w and not isinstance(w[field],str):
            raise ValueError(field+' 应为文字，不接受嵌套权限')
    for field in DELIVERY|{'allow_notes'}:
        if field in w and type(w[field]) is not bool:
            raise ValueError(f'{field} 必须是明确布尔许可')
    for field in DENY|{'edit_pages','frozen','authorized_shapes'}:
        if field not in w:continue
        if not isinstance(w[field],list):
            raise ValueError(f'{field} 需要列表')
        if manual and (field=='authorized_shapes' or (field in DENY and w[field])):
            raise ValueError(f'通用导出未核验 {field}，须逐对象比较原件')

def allowlist(deck,pages,ns,w):
    """A shape ID is local to its slide. Group authority is never inherited."""
    if 'authorized_shapes' not in w:return None
    entries=w['authorized_shapes']
    allowed=set(w['edit_pages'])
    index=objects(deck,pages,ns)
    bound=set()
    if not (all(type(x) is int for x in entries) or all(type(x) is dict for x in entries)):
        raise ValueError('authorized_shapes 须统一使用正整数或页号加形状编号，不能混用')
    for spec in entries:
        name=None
        if type(spec) is int:
            if len(allowed)!=1:
                raise ValueError('多页 authorized_shapes 必须逐个给出 page 和 shape_id')
            page=next(iter(allowed));sid=spec
        else:
            if set(spec)-{'page','shape_id','name'} or not {'page','shape_id'}<=set(spec):
                raise ValueError('authorized_shapes 对象须明确 page 和 shape_id，不可附加未核定条件')
            page,sid=spec['page'],spec['shape_id']
            if 'name' in spec:
                name=spec['name']
                if not isinstance(name,str) or not name.strip():
                    raise ValueError('authorized_shapes 名称须与原稿一致')
        if type(page) is not int or page not in allowed or type(sid) is not int or sid<1:
            raise ValueError(f'authorized_shapes 不明或越出编辑页 P{page} #{sid}')
        key=page,sid
        node=index.get(key)
        if key in bound or node is None or (name is not None and node.get('name')!=name):
            raise ValueError(f'authorized_shapes P{page} #{sid} 重复、不存在或对象名称不符')
        shape=node.getparent().getparent()
        if shape.tag not in ('{'+ns['p']+'}sp','{'+ns['p']+'}graphicFrame') or shape.xpath('ancestor::p:grpSp',namespaces=ns):
            raise ValueError(f'authorized_shapes P{page} #{sid} 组合或复杂对象须逐项核定')
        bound.add(key)
    return bound


def objects(deck,pages,ns):
    result={}
    for page,path in enumerate(pages,1):
        for n in deck[path].xpath('.//p:spTree//p:cNvPr',namespaces=ns):
            # The spTree container itself is not a slide shape.
            if n.getparent().getparent().tag=='{'+ns['p']+'}spTree': continue
            key=page,int(n.get('id'))
            if key in result: raise ValueError(f'P{page} 重复对象号 #{key[1]}')
            result[key]=n
    return result

def resolve_locks(deck,pages,ns,w):
    check_fields(w)
    specs=[(field,item) for field in sorted(DENY) for item in w.get(field,[])]
    if not specs: return {}
    index=objects(deck,pages,ns)
    locks={}
    bare=[]
    for field,item in specs:
        if type(item) is int and item>0:
            bare.append((field,item))
            continue
        if not isinstance(item,dict) or set(item)-{'page','shape_id','id','name'}:
            raise ValueError(f'{field} 对象限制格式未知 {item}')
        p=item.get('page')
        sid=item.get('shape_id',item.get('id'))
        name=item.get('name')
        if (type(p) is not int or not 1<=p<=len(pages) or
            (('shape_id' in item or 'id' in item) and (type(sid) is not int or sid<=0)) or
            ('id' in item and (type(item['id']) is not int or item['id']!=sid)) or
            ('name' in item and (not isinstance(name,str) or not name.strip())) or
            (sid is None and name is None)):
            raise ValueError(f'{field} 对象锁未明确 {item}')
        hits=[k for k,n in index.items() if k[0]==p and (sid is None or k[1]==sid)
              and (name is None or n.get('name')==name)]
        if len(hits)!=1:
            raise ValueError(f'P{p} {field} 受保护对象 #{sid} {name} 定位冲突，匹配 {len(hits)} 个')
        locks[hits[0]]=field
    # A number list paired with a page-specific description indexes that description.
    # Without a page, lock every matching page-local ID, never infer a single page.
    for field,sid in bare:
        if field=='protected_shapes' and any(k[1]==sid and f=='protected_objects' for k,f in locks.items()):
            continue
        hits=[k for k in index if k[1]==sid]
        if not hits: raise ValueError(f'{field} 受保护对象 #{sid} 不存在')
        for k in hits: locks.setdefault(k,field)
    return {key:dict(page=key[0],shape_id=key[1],name=index[key].get('name'),field=field)
            for key,field in locks.items()}

def check_target(page,shape,ns,locks,label,permitted):
    if permitted is not None:
        candidates=shape.xpath('./*/p:cNvPr',namespaces=ns)
        if len(candidates)!=1:
            raise ValueError(label+' authorized_shapes 不能唯一确定原生形状')
        sid=int(candidates[0].get('id'))
        if (page,sid) not in permitted:
            raise ValueError(f'{label} 不在 authorized_shapes 白名单 P{page} #{sid}，不得改写该对象及其底表')
    for n in shape.xpath('./*/p:cNvPr|ancestor::p:grpSp/p:nvGrpSpPr/p:cNvPr',namespaces=ns):
        item=locks.get((page,int(n.get('id'))))
        if item:
            raise ValueError(f"{label} 受保护对象 {item['name']} #{item['shape_id']} "
                             f"命中 {item['field']}，整单禁止写入")
