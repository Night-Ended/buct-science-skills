"""Closed grammar for automatic corrections. Review free-form orders separately."""
import re
from bindings import need


def clauses(text):
    return [s.strip() for s in re.split(r'\.(?=\s|$)|[\n\r]+', text) if s.strip()]


def delivery(text):
    fields = {'slide','slides','notes','preview','previews','editable','presentation',
              'presentation.pptx','presentation.pdf','pdf','pptx','page','pages',
              'claim','sources','source','seconds','notes','changes','uncertainty',
              'result.json','check','checks','exception','exceptions','and','its','with',
              'the','root','fields','precisely','seven','required','actual','files',
              'locations','template','brand','theme','on','each','speaker','time',
              'source','location','chart','captions','citations','a','per','each','of'}
    for s in clauses(text.casefold()):
        if s in ('follow the exact work order','keep original languages','no added claims'):
            continue
        m = re.fullmatch(r'(?:provide|supply|deliver|include|cite|use|keep the template|each content_map row contains)\s+(.+)',s)
        need(m and not set(m[1].replace(',', ' ').split()).difference(fields),
             'review unrecognized delivery or permission clause')


def record_restrictions(text,log):
    for s in clauses(text):
        code = re.fullmatch(r'(?:source record|record id|source id)\s*:\s*(.+)',s,re.I)
        if code:
            need(code[1] == log, 'different record requested')
            continue
        if re.fullmatch(r'use only (?:the |a )?(?:single )?signed (?:correction|erratum)',s,re.I):
            continue
        if re.fullmatch(r'keep (?:the )?reference channel(?: and [\w-]+(?: [\w-]+)?)? intact',s,re.I):
            need(log.casefold() not in s.casefold(), 'requested record must stay intact')
            continue
        if re.fullmatch(r'(?:preserve|retain|keep) (?:all )?other [\w, -]+',s,re.I):
            kept = set(s.casefold().replace(',',' ').split())
            need(kept <= set('retain preserve keep all other wording links hyperlinks citations references data caches formulas styles values and objects cells unchanged'.split()),
                 'review additional protection')
            continue
        if re.fullmatch(r'no recalculation|do not recalculate',s,re.I):
            continue
        if re.fullmatch(r'(?:treat as atomic:\s*)?stop without (?:a )?modified deck if [a-z ,]+',s,re.I):
            terms=set(s.casefold().replace(',',' ').split(' if ',1)[1].split())
            need(terms <= set('any permission is restricted conflicting or uncertain a formula could depend on the change'.split()),
                 'review new abort condition')
            continue
        raise ValueError('unrecognized scope after single-page instruction')


def original_restrictions(text, mode):
    for s in clauses(text.casefold()):
        if mode=='mixed' and re.fullmatch(r'append (?:one|a) limitations? slide(?: from the paper)?(?: in the existing theme)?',s):
            continue
        if s.startswith(('keep all ','preserve all ')):
            terms=set(s.replace(',',' ').split()[2:])
            need(terms <= set('non-target objects same-value references run styles archive master and original page positions other readings cells sheet names order'.split()),
                 'review original protection')
            continue
        delivery(s)


def require_identity(fact, order, material):
    key = fact['log']
    for obj in (order,material):
        for field in ('record_id','source_record','log'):
            need(obj.get(field,key) == key,'conflicting source identifier')
    scope = material.get('scope','')
    for s in clauses(scope):
        entry = re.fullmatch(r'(?:instrument record|source record|source id|record id|log)[: ]+\s*(.+)',s,re.I)
        if entry:
            need(entry[1] == key,'material requests a different instrument record')
        else:
            need(not re.search(r'\b(?:record|source id|log|revoke\w*|cancel\w*|pending|withdraw\w*|deny|denied|forbid\w*|except|permission|do not)\b',s,re.I),
                 'review additional restrictions in material scope')


def explicit_text(order, request):
    # Arbitrary line excerpts are insufficient to authorize numeric edits.
    instruction = order['instruction'].strip()
    need(request.strip()==instruction, 'explicit text instruction must agree with task')
    changes=order['changes']
    if re.fullmatch(r'change only the supplied figure label, preserving data and all notes[.]?', instruction, re.I):
        need(len(changes)==1 and changes[0].get('kind','text')=='text', 'one figure label required')
        e=changes[0]
        old=re.fullmatch(r'(?:Fig[.]|Figure) (\d+)',e['before'])
        new=re.fullmatch(r'(?:Fig[.]|Figure) (\d+)',e['after'])
        need(old and new and old[1]==new[1] and e['evidence']['quote']==f"Use {e['after']} instead of {e['before']}",
             'figure number or authorized direction changed')
        return
    need(len(clauses(instruction))==len(changes),'explicit authorization for every edit')
    for statement,e in zip(clauses(instruction),changes):
        kind=e.get('kind','text')
        address=f"slide {e['page']} " + ('notes' if kind=='notes' else f"{kind} {e['shape']}")
        if kind=='cell':
            address+=f" row {e['cell'][0]} column {e['cell'][1]}"
        need(statement==f"On {address} replace «{e['before']}» with «{e['after']}»",
             'review authorized replacement and location')
