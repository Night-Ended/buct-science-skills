"""A checked set of group rows with a single PDF and a source-row index."""
from pathlib import Path
import hashlib,csv,io,math,json
from xml.etree import ElementTree as ET
import fitz
from facets import validate,build,verify_rows,read,check,table,permission

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def prepare(raw,group,value,source_id,main,a):
    meta,summary,series=validate(raw,group,value,main)
    check(isinstance(source_id,str) and source_id and source_id not in (group,value),
          'Map an original row ID, separate from the grouping and measurement fields.')
    ids=[item[source_id] for item in raw]
    check(len(set(map(type,ids)))==1 and all(type(v) in (str,int) and str(v).strip() for v in ids) and
          len(set(map(str,ids)))==len(ids),'Missing or duplicate original row ID.')
    height=meta['box_pt'][3]
    capacity=math.floor((a['max_height_mm']*72/25.4-32)/(height+31))
    check(capacity>=1,'One intact group exceeds the permitted height.')
    count=math.ceil(len(summary)/capacity)
    check(count<=a['max_pages'],f'Requires {count} pages at the original scale. Limit {a["max_pages"]}.')
    ranges=[(k,min(k+capacity,len(summary)),i+1,count)
            for i,k in enumerate(range(0,len(summary),capacity))]
    return meta,summary,ranges

def mapping(raw,source_id,path,spans):
    f=io.StringIO(newline='');w=csv.writer(f)
    w.writerow(['page','panel','group','n','source_id','input_index_1based','value','local_x','svg_x_pt','svg_y_pt'])
    seen=[]
    for a,b,page,count in spans:
        d=path/f'page-{page:02d}'
        points=table(d/'points.csv')
        nodes={z.get('id'):z for z in ET.parse(d/'figure.svg').iter() if z.get('id')}
        for j,(g,n,*_) in enumerate(table(d/'summary.csv')):
            marks=nodes[f'raw{j}'].findall('.//{*}use')
            rows=[item for item in points if item[0]==g]
            check(len(rows)==len(marks)==int(n),'Wrong count in panel.')
            for (_,x,y,idx),m in zip(rows,marks):
                i=int(idx);seen.append(i)
                w.writerow([page,j+1,g,n,raw[i-1][source_id],i,y,x,m.get('x'),m.get('y')])
    check(sorted(seen)==list(range(1,len(raw)+1)),'Row missing or repeated across pages.')
    return f.getvalue().encode('utf8')

def artifacts(path):
    return {str(p.relative_to(path)):digest(p) for p in sorted(path.rglob('*'))
            if p.is_file() and p!=path/'manifest.json'}

def verify_book(raw,group,value,source_id,main,path,*,authorization,task_text,operator_confirmed=False):
    main,path=Path(main),Path(path)
    check(permission(authorization,task_text,operator_confirmed) and
          authorization['layout']=='group_rows_pages','Missing permission for pages.')
    meta,summary,spans=prepare(raw,group,value,source_id,main,authorization)
    manifest=read(path/'manifest.json')
    check(manifest['authorization']==authorization and manifest['source_id']==source_id and
          manifest['task_sha256']==hashlib.sha256(task_text.encode()).hexdigest(),'Task changed.')
    check(manifest['files']==artifacts(path) and digest(main/'summary.csv')==digest(path/'summary.csv'),
          'Changed or missing attachment.')
    check((path/'index.csv').read_bytes()==mapping(raw,source_id,path,spans),'Row mapping changed.')
    check(manifest['ranges']==[list(s) for s in spans],'Page assignment changed.')
    total=bars=0
    with fitz.open(path/'figure.pdf') as pdf:
        check(len(pdf)==len(spans),'Wrong page count.')
        for span,page in zip(spans,pdf):
            a,b,i,count=span
            d=path/f'page-{i:02d}'
            z=verify_rows(raw,group,value,main,d,span=span)
            check(z==read(d/'checked.json') and not z['overlap_pairs'],'Page check failed.')
            check(read(d/'layout.json')['authorization']==authorization,'Wrong authorization.')
            total+=z['points'];bars+=z['intervals']
            check(abs(page.rect.width-meta['size_pt'][0])<.01 and
                  page.rect.height*25.4/72<=authorization['max_height_mm']+.001,'PDF bounds.')
            with fitz.open(d/'figure.pdf') as single:
                check(page.get_pixmap(dpi=96).samples==single[0].get_pixmap(dpi=96).samples,'PDF page differs.')
    check(total==len(raw) and bars==sum(int(z[1])>1 for z in summary),'Wrong denominators.')
    return dict(pages=len(spans),points=total,means=len(summary),intervals=bars,
                overlap_pairs=0,source_map='index.csv',diameter_pt=meta['diameter_pt'])

def _create(raw,group,value,source_id,main,path,a,task_text,confirmed):
    check(permission(a,task_text,confirmed) and a['layout']=='group_rows_pages','No approval for pages.')
    meta,summary,spans=prepare(raw,group,value,source_id,main,a)
    notes=[]
    with fitz.open() as pdf:
        for span in spans:
            start,stop,i,count=span
            d=path/f'page-{i:02d}';d.mkdir()
            build(raw,group,value,main,d,a,span=span)
            with fitz.open(d/'figure.pdf') as page:pdf.insert_pdf(page)
            notes.append(f"Page {i}/{count} — "+', '.join(f"{z[0]} (n={z[1]})" for z in summary[start:stop]))
            if i==1:notes.insert(0,(d/'caption.txt').read_text().split(' Short intervals')[0])
            for x in read(d/'checked.json')['short']:
                notes.append(f"Short interval for {x['group']} [{x['low']}, {x['high']}].")
        pdf.save(path/'figure.pdf',garbage=3,deflate=True)
    (path/'caption.txt').write_text('\n'.join(notes)+'\n')
    (path/'index.csv').write_bytes(mapping(raw,source_id,path,spans))
    (path/'summary.csv').write_bytes((main/'summary.csv').read_bytes())
    manifest=dict(source_id=source_id,authorization=a,ranges=spans,task_sha256=hashlib.sha256(task_text.encode()).hexdigest(),files=artifacts(path))
    (path/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    return verify_book(raw,group,value,source_id,main,path,authorization=a,task_text=task_text,operator_confirmed=confirmed)
