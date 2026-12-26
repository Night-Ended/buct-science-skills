"""Resolve narrowly defined constraints after native read-only preflight."""
import re
from decimal import Decimal
from sync import must

def consistent(log):
    by_line={}
    for event in log:
        row=by_line.setdefault(event['line'],{})
        row.setdefault(event['kind'],set()).add(Decimal(event['before']))
    kinds={'body','notes','chart','table','workbook'}
    return bool(by_line) and all(set(row)==kinds and len(set.union(*row.values()))==1 for row in by_line.values())

def restrictions(task,log,editing):
    # Text remains prohibitive unless an entire clause has a verified inactive
    # condition or applies strictly to an action this local tool never performs.
    local=bool(re.search(r'本地(?:内审|档案|交|留档)|\blocal (?:archive|review|delivery)\b',task,re.I))
    agreed=consistent(log)
    out=[]
    condition=(r'(?:if|when) (?:the )?(?:old |original |existing )?(?:readings|values) '
               r'(?:disagree|differ|do not agree|conflict)(?: (?:across|in|between) (?:the |all )?(?:five |5 )?(?:locations|positions|places))?')
    objects=r'(?:any |a |the )?(?:presentation copies|copies|pdf|pptx|files?|deck|presentation|previews?)'
    action=r'(?:(?:create|make|produce|export|deliver|save|copy|generate) )?'+objects
    ban=r'(?:do not|never|must not) '+action+r'(?:(?: or | and )'+action+r')*'
    for chunk in re.split(r'[。；;！!\n]|(?<=\.)\s+',task):
        s=' '.join(chunk.lower().split()).rstrip('.')
        if not s: continue
        if re.search(r'(?:has not yet|has not|not yet|awaiting|pending) (?:been )?(?:authori[sz]ed|approved|clearance|approval)|'
                     r'(?:放行|许可|批准|获批|授权)(?:之|以)?前|待.{0,10}(?:批准|放行|许可)|until .{0,40}(?:approval|clearance|authori[sz])',s):
            must(False,'等待书面放行，暂不制作和交付文件。'+chunk.strip())
        if re.fullmatch(condition+r',? '+ban+'|'+ban+' '+condition,s):
            must(agreed,'五处原值未确认一致，禁止制作和导出')
            continue
        # Only a single resolved target can make an object condition decidable.
        # A lock is still binding for verification without edits.
        cond=r'(?:if|when) (?:the )?(table|chart) is (?:locked|protected|frozen)'
        forbid=r'(?:do not|never|must not) (?:export|create|produce|generate) (?:a |the )?pdf'
        m=(re.fullmatch(cond+r',? '+forbid,s) or re.fullmatch(forbid+' '+cond,s)
            or re.fullmatch(r'(?:若|如果|当)(表格|图表)(?:已|被|已被)?(?:锁定|保护|冻结)(?:时)?[，,]?(?:禁止|不得|请勿)导出\s*pdf',s))
        if m:
            kind={'表格':'table','图表':'chart'}.get(m[1],m[1])
            objects_found={(e['page'],e['shape_id'],e.get('object_locked')) for e in log if e['kind']==kind}
            must(len(objects_found)==1,'锁定条件的对象不唯一或未知，暂停交付')
            pg,sid,locked=next(iter(objects_found))
            must(type(locked) is bool,'缺少对象锁状态')
            if locked:
                out.append('do not export a pdf')
            continue
        if local:
            if re.fullmatch(r"(?:do not|never|must not) (?:send|email|distribute|forward) "+objects+
                            r" to (?:the )?(?:visiting team|guests?|visitors?|external recipients?|public|outsiders?)",s):
                continue
            # Split purpose-limited clauses, keeping any other unconditional bans.
            parts=re.split(r'[，,]',s)
            parts=[p for p in parts if not re.fullmatch(
                r'(?:也)?(?:不要|禁止|不得|请勿)(?:导出\s*pdf\s*供(?:网站)?公开下载|把\s*(?:pptx|pdf)\s*发给(?:会外人员|访客|外部人员))',p.strip())]
            s='，'.join(parts)
        if re.search(r'(?:原稿|原件|原始文件)(?:不得|禁止|不许|不能)(?:转|导出)|'
                     r'(?:do not|never) (?:convert|export) (?:the )?original',s):
            # Denial targets the PDF conversion. It cannot revoke a separate
            # permission to return a byte-for-byte PPTX copy.
            if not editing or not log:
                out.append('do not export a pdf')
            # An edited deck is a separate artifact. Do not erase any other ban.
            s=re.sub(r'^(?:原稿|原件|原始文件)(?:不得|禁止|不许|不能)(?:转为|导出为?)\s*pdf(?=$|，|,)',
                     '',s)
            s=re.sub(r'^(?:do not|never) (?:convert|export) (?:the )?original(?: (?:deck|presentation|file))?(?: to (?:a )?pdf)?(?=$|,)', '',s)
        if re.search(r'不得转为|禁止转换|未经批准|尚未获准|(?:never|do not) (?:convert|render) (?:any |the )?(?:deck|pptx|slides|presentation|file)',s):
            must(False,'转换范围不明或受限，暂停交付。'+chunk.strip())
        out.append(s)
    return '\n'.join(out)
