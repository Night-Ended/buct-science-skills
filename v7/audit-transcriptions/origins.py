"""Read declared long tables. Preserve stored text and addresses, never execute formulas."""
import json, re, posixpath, zipfile
from xml.etree import ElementTree as ET
from contract import digest
from packet import resolve, save
from cells import read

def letters(n):
    s=''
    while n:
        n,r=divmod(n-1,26)
        s=chr(65+r)+s
    return s

def csv_rows(path,enc,sep):
    names,rows,lines=read(path,enc,sep)
    for i,(r,span) in enumerate(zip(rows,lines),2):
        yield i,span,{n:dict(address=letters(j)+str(i),raw=r[n],kind='text') for j,n in enumerate(names,1)}

def excel_rows(path,sheet):
    """Restricted OOXML reader for rectangular sheets with header in row 1."""
    with zipfile.ZipFile(path) as book:
        if sum(f.file_size for f in book.infolist())>64*1024**2 or len(set(book.namelist()))!=len(book.namelist()):
            raise ValueError('oversized or ambiguous workbook')
        def xml(name):
            data=book.read(name)
            if b'<!DOCTYPE' in data or b'<!ENTITY' in data:raise ValueError('unexpected XML declarations')
            return ET.fromstring(data)
        def text(e):
            return ''.join(t.text or '' for t in e.findall('{*}t')+e.findall('{*}r/{*}t'))
        def lookup(items, token, label):
            if not token or not token.isascii() or not token.isdecimal() or int(token)>=len(items):
                raise ValueError('invalid '+label)
            return items[int(token)]
        sheets=xml('xl/workbook.xml').find('{*}sheets')
        if sheets is None:raise ValueError('missing sheet list')
        names=[s for s in sheets if s.get('name')==sheet]
        if len(names)!=1:raise ValueError('require one declared sheet '+sheet)
        rid,=[v for k,v in names[0].attrib.items() if k.endswith('}id')]
        links=xml('xl/_rels/workbook.xml.rels')
        rel,=[r for r in links if r.get('Id')==rid and r.get('Type','').endswith('/worksheet') and r.get('TargetMode','Internal')=='Internal']
        if not rel.get('Target'):raise ValueError('missing worksheet target')
        name=posixpath.normpath(posixpath.join('xl',rel.get('Target'))).lstrip('/')
        if not name.startswith('xl/worksheets/'):raise ValueError('unsupported sheet path')
        strings=[text(n) for n in xml('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in book.namelist() else []
        formats={'0':'General','1':'0'}
        styles=['General']
        if 'xl/styles.xml' in book.namelist():
            styles_xml=xml('xl/styles.xml')
            for n in styles_xml.findall('{*}numFmts/{*}numFmt'):formats[n.get('numFmtId')]=n.get('formatCode')
            styles=[formats.get(n.get('numFmtId','0'),'builtin:'+n.get('numFmtId','0')) for n in styles_xml.findall('{*}cellXfs/{*}xf')]
        ws=xml(name)
        if ws.find('{*}mergeCells') is not None:raise ValueError('resolve merged cells in '+sheet)
        head={};prior=0
        sheet_data=ws.find('{*}sheetData')
        if sheet_data is None:raise ValueError('missing data for sheet '+sheet)
        for row in sheet_data:
            i=int(row.get('r',''))
            if i!=prior+1:raise ValueError('noncontiguous sheet rows before '+sheet+'!'+str(i))
            prior=i;items={}
            for cell in row.findall('{*}c'):
                addr=cell.get('r','');m=re.fullmatch('([A-Z]+)([1-9][0-9]*)',addr)
                if not m or int(m[2])!=i or m[1] in items:raise ValueError('bad coordinate '+sheet+'!'+addr)
                typ=cell.get('t','n');v=cell.findtext('{*}v');fx=cell.find('{*}f')
                fmt=lookup(styles,cell.get('s','0'),'style at '+sheet+'!'+addr)
                if fx is not None:
                    if not fx.text or fx.get('t','normal')!='normal':raise ValueError('review shared/array formula '+sheet+'!'+addr)
                    tok=dict(kind='formula',raw='='+fx.text,cache=v,cache_type=typ)
                elif typ=='s':
                    tok=dict(kind='text',raw=lookup(strings,v,'shared string at '+sheet+'!'+addr))
                elif typ=='inlineStr':
                    inline=cell.findall('{*}is')
                    if len(inline)>1 or v is not None:
                        raise ValueError('conflicting inline contents at '+sheet+'!'+addr)
                    # Some exporters omit the is element for an empty text cell.
                    tok=dict(kind='text',raw=text(inline[0]) if inline else '')
                elif typ=='e':tok=dict(kind='excel_error',raw=v or '')
                elif typ=='n' and v is not None:
                    if fmt!='General' and not re.fullmatch('0+(?:[.]0+)?',fmt):raise ValueError('review numeric format '+sheet+'!'+addr+' '+fmt)
                    tok=dict(kind='number',raw=v)
                elif v is None:tok=dict(kind='blank',raw='')
                else:raise ValueError('unsupported Excel type '+sheet+'!'+addr)
                items[m[1]]=dict(tok,address=addr,format=fmt)
            if i==1:
                if not items or any(t['kind']!='text' or not t['raw'].strip() for t in items.values()):raise ValueError('require text headers')
                head={k:t['raw'] for k,t in items.items()}
                if len(set(head.values()))!=len(head):raise ValueError('duplicate columns')
                continue
            if items.keys()-head.keys():raise ValueError('column outside header '+sheet+'!'+str(i))
            yield i,[i,i],{v:items.get(k,dict(address=k+str(i),kind='blank',raw='')) for k,v in head.items()}

def collect(src,out,p):
    cols=p['columns'];value=cols['value'];ref=cols['ref']
    specs=p.get('source_tables')
    if specs is not None and (not isinstance(specs,list) or not specs):raise ValueError('declare input tables in order')
    tables=specs or [dict(file=p['data'])]
    origins=[];rows=[];header=None;seen=set()
    with (out/'origins.jsonl').open('x',encoding='utf8') as log:
        for spec in tables:
            file=spec['file'];path=resolve(src,file);sheet=spec.get('sheet');sha=digest(path)
            if (path,sheet) in seen:raise ValueError('duplicate source table '+file)
            seen.add((path,sheet))
            if path.suffix.lower()=='.xlsx':
                if not sheet:raise ValueError('declare named Excel sheets in source_tables')
                stream=excel_rows(path,sheet)
            else:
                if sheet:raise ValueError('a CSV has no sheet')
                stream=csv_rows(path,spec.get('encoding',p.get('encoding','utf-8-sig')),spec.get('delimiter',p['delimiter']))
            count=0
            for i,span,cells in stream:
                count+=1
                mapping=spec['columns'] if specs else {k:k for k in cells}
                display=spec.get('display',[])
                if set(mapping.values())!=set(cells) or not set(display)<=set(mapping) or (specs and ref in mapping):
                    raise ValueError('account for all source columns and declare display fields '+file)
                roles=[mapping[cols[k]] for k in ('key','metric','value','unit')]
                if p.get('no_note_column'):
                    if cols['note'] in mapping or not specs:
                        raise ValueError('a generated blank annotation needs a distinct name and source mapping')
                else:roles.append(mapping[cols['note']])
                if len(set(roles))!=len(roles) or set(display).intersection(cols[k] for k in ('metric','value','unit','note')):
                    raise ValueError('check distinct input roles and identifier display policy')
                base=dict(file=file,sheet=sheet,source_record=i,lines=span,sha256=sha)
                entry={};row={}
                for name,field in mapping.items():
                    c=cells[field];token=c['raw']
                    if c['kind'] in ('formula','excel_error') and name!=value:
                        raise ValueError('unsafe metadata: '+file+' '+str(sheet)+'!'+c['address'])
                    if name in display and c['kind']=='number' and c['format']!='General':
                        if not re.fullmatch('0+',c['format']) or not re.fullmatch('[0-9]+',token):
                            raise ValueError('unresolved display identifier '+c['address'])
                        token=token.zfill(len(c['format']))
                    row[name]=token
                    entry[name]=dict(base,**c,source_column=field)
                if p.get('no_note_column'):
                    row[cols['note']]=''
                    entry[cols['note']]=dict(base,address=None,kind='not_present',raw='',source_column=None)
                if specs:
                    addr=entry[value]['address']
                    row[ref]='!'.join([file]+([sheet] if sheet else [])+[addr])
                    entry[ref]=dict(base,address=addr,kind='derived_locator',raw=row[ref],source_column=mapping[value])
                if header is None:header=list(row)
                if list(row)!=header:raise ValueError('align mapped columns in a common order')
                for name,detail in entry.items():
                    log.write(json.dumps(dict(detail,record=len(rows)+2,column=name,projected=row[name]),ensure_ascii=False)+'\n')
                rows.append(row);origins.append(entry)
            if not count:raise ValueError('empty source '+file)
    if specs and p['data'] not in {s['file'] for s in tables}:
        fields,flat,_=read(resolve(src,p['data']),p.get('encoding','utf-8-sig'),p['delimiter'])
        if fields!=header or len(rows)!=len(flat):raise ValueError('provided projection differs in shape')
        for i,(a,b) in enumerate(zip(rows,flat),2):
            for name in header:
                if a[name]!=b[name]:raise ValueError(f'projection mismatch record {i} column {name}')
    save(out/'transcribed.json',rows)
    return header,rows,origins
