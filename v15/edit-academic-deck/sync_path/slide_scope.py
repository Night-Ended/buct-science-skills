"""Resolve object restrictions against the slide tree before any write."""
import re

DENY={'protected_objects','protected_shapes','frozen_objects','frozen_shapes',
      'locked_objects','locked_shapes'}
DELIVERY={'allow_delivery','allow_files','allow_export','allow_copy','no_files','forbid_delivery'}
KNOWN=DENY|DELIVERY|{'allow_notes','edit_pages','frozen'}
SCOPE=re.compile(r'(?:^|_)(?:protect\w*|lock\w*|frozen|freeze\w*|allow\w*|restrict\w*|'
                 r'permission\w*|immutable|forbid\w*|den(?:y|ied)\w*|editable|writable|'
                 r'exclu[ds]\w*|readonly|read_only|scope|edit|no_edit|no_touch|'
                 r'can_edit|do_not\w*|modifiable|access|authori[sz]ation|acl|'
                 r'(?:may|can|must_not)_(?:modify|write|change)|block(?:ed|list)|whitelist|blacklist|'
                 r'unchangeable|unmodifiable|(?:preserve|fixed|keep|no_changes?)_(?:objects?|shapes?|pages?|notes))'
                 r'(?:_|$)|(?:objects?|shapes?)_(?:only|rules|limits|constraints|policy)|锁|禁止|权限|保护|冻结')

def check_fields(w,manual=False):
    for field in w:
        if field in DELIVERY and type(w[field]) is not bool:
            raise ValueError(f'{field} 必须为明确布尔许可')
        key=re.sub(r'([a-z])([A-Z])',r'\1_\2',field).lower().replace('-','_')
        if field not in KNOWN and SCOPE.search(key):
            raise ValueError(f'未知授权限制 {field}，需明确适用范围')
        if field in DENY:
            if not isinstance(w[field],list):
                raise ValueError(f'{field} 需要对象列表')
            if manual and w[field]:
                raise ValueError(f'通用导出未核验 {field}，须逐对象比较原件')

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

def check_target(page,shape,ns,locks,label):
    for n in shape.xpath('./*/p:cNvPr|ancestor::p:grpSp/p:nvGrpSpPr/p:cNvPr',namespaces=ns):
        item=locks.get((page,int(n.get('id'))))
        if item:
            raise ValueError(f"{label} 受保护对象 {item['name']} #{item['shape_id']} "
                             f"命中 {item['field']}，整单禁止写入")
