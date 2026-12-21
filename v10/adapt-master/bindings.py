"""Read-only comparison of numeric categories against a uniquely cited PDF matrix."""
import re,fitz
from decimal import Decimal
from pptx import Presentation
from native import unpack_chart,cells
from evidence import CITE,inside,norm
from caption import review,axis_review,incompatible

def number(v):
 s=norm(str(v))
 if not re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?',s):raise ValueError('not a scalar')
 return Decimal(s)

def fields(obj):
 if obj.has_chart:
  ch=obj.chart
  axis=ch.value_axis.axis_title.text_frame.text if ch.value_axis.has_title else ''
  cols=[(r['tx']['values'][0],r['cat']['values'],r['val']['values'],r['val']['range']) for r in unpack_chart(ch.part)]
 else:
  head,*body=cells(obj);axis=head[0]
  cols=[(s,[r[0]for r in body],[r[j]for r in body],f'column {j+1}')for j,s in enumerate(head[1:],1)]
 return align(axis,cols)

def align(axis,cols):
 rows={};labels=None
 for key,cats,vs,address in cols:
  cats=[norm(str(x))for x in cats];key=norm(key)
  if not key or key in rows or not all(cats) or len(set(cats))!=len(cats)or labels is not None and cats!=labels:raise ValueError('ambiguous labels')
  labels=cats;rows[key]=(dict(zip(cats,map(number,vs),strict=True)),address)
 if not rows or not labels:raise ValueError('empty data')
 return norm(axis),rows,set(labels)

def lines(page):
 groups=[]
 for x,y,r,b,v,*rest in sorted(page.get_text('words'),key=lambda w: (w[1]+w[3],w[0])):
  cy=(y+b)/2
  if not groups or abs(cy-groups[-1][0])>max(2,.32*(b-y)):
   groups.append((cy,[]))
  groups[-1][1].append((x,y,r,b,v))
 return [sorted(line) for _,line in groups]

def phrase(words):
 return norm(' '.join(w[4] for w in words))

def box(words):
 return [round(f(w[k] for w in words),2) for k,f in enumerate([min,min,max,max])]

def headings(line,cols):
 # Require the complete header. A repeated or ambiguous label is not evidence.
 j=len(line);remaining=set(cols);groups=[]
 while remaining:
  options=[(i,phrase(line[i:j])) for i in range(max(1,j-max(len(c.split()) for c in remaining)),j)
           if phrase(line[i:j]) in remaining]
  if len(options)!=1:return
  i,name=options[0]
  groups.insert(0,(name,box(line[i:j])))
  remaining.remove(name)
  j=i
 if j:return phrase(line[:j]),groups,box(line[:j])

def matrix(page,cols,labels):
 data=lines(page);found=[];n=len(cols)
 for i,line in enumerate(data):
  h=headings(line,cols)
  if (not h and n==1 and i>0 and phrase(line) in cols
      and 0<box(line)[1]-box(data[i-1])[3]<55):
   h=phrase(data[i-1]),[(phrase(line),box(line))],box(data[i-1])
  if not h:continue
  axis,heads,corner=h
  body=data[i+1:i+1+len(labels)]
  if len(body)!=len(labels) or {phrase(row[:-n]) for row in body}!=labels:continue
  # Each row has exactly one named category followed by n numeric tokens.
  # Proportional text may shift columns horizontally. Never fit by magnitude.
  expected={};prev=box(line)[3]
  for ri,row in enumerate(body,2):
   name=phrase(row[:-n]);bounds=box(row)
   if bounds[1]-prev>max(54,4*(bounds[3]-bounds[1])):break
   prev=bounds[3]
   for j,((series,hbox),word) in enumerate(zip(heads,row[-n:],strict=True),2):
    if word[0]<line[0][0]-8:raise ValueError('reading outside table')
    expected[name,series]=dict(value=str(number(word[4])),pdf_cell=[ri,j],pdf_bbox=box([word]),column_bbox=hbox,row_bbox=box(row[:-n]))
  else:
   rest=data[i+len(labels)+1:i+len(labels)+2]
   if rest and len(rest[0])>n and (
       abs(rest[0][0][0]-body[-1][0][0])<8 or
       all(min(abs(a[0]-b[0]),abs(a[2]-b[2]))<8 for a,b in zip(rest[0][-n:],body[-1][-n:]))):
    try:
     for w in rest[0][-n:]:number(w[4])
    except ValueError:pass
    else:raise ValueError('possible additional data row')
   found.append((axis,expected,corner))
 if len(found)!=1:raise ValueError('expected one exact matrix on cited page')
 return found[0]

def address(region,index):
 if region.startswith('column '):return f"R{index+2}C{int(region.split()[1])}"
 from openpyxl.utils.cell import range_boundaries,get_column_letter
 sheet,area=region.rsplit('!',1)
 x,y,x1,y1=range_boundaries(area)
 return f"{sheet}!{get_column_letter(x+(index if x1!=x else 0))}{y+(index if y1!=y else 0)}"

def check(root,source,rows):
 issues=[];records=[]
 for i,sl in enumerate(Presentation(source).slides):
  for sh in sl.shapes:
   if not(sh.has_chart or sh.has_table):continue
   loc=f"p.{i+1} {'chart' if sh.has_chart else 'table'} #{sh.shape_id}"
   item=dict(location=loc,cells=[]);issues_here=[]
   try:
    notes=sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else ''
    texts=[notes]+[o.text for o in sl.shapes if o.has_text_frame]
    refs={(m[1],int(m[2])) for text in texts for m in CITE.finditer(text)}
    if not refs and not any(root.rglob('*.[pP][dD][fF]')):
     item.update(state='not applicable',reason='no cited PDF supplied')
     rows[i].setdefault('matrix_check',[]).append(item)
     records.append(item)
     continue
    if len(refs)!=1:raise ValueError('expected a single cited page on this slide')
    file,p=refs.pop()
    if not file.lower().endswith('.pdf')or p<1:raise ValueError('invalid PDF citation')
    loc+=f' vs {file} p.{p}'
    axis,cols,labels=fields(sh)
    paths=[f for f in root.rglob('*') if f.is_file() and f.name==file]
    if len(paths)!=1:raise ValueError('missing or duplicate source filename')
    file=paths[0].relative_to(root).as_posix()
    caption=''
    if sh.has_chart and sh.chart.has_title and sh.chart.chart_title.has_text_frame:
     caption=norm(sh.chart.chart_title.text_frame.text)
    with fitz.open(inside(root,file)) as doc:
     page=doc[p-1]
     if caption:
      refs,problems=review(caption,notes,[(phrase(line),box(line))for line in lines(page)])
      item.update(refs)
      loc+=' '+caption
      issues_here.extend(f'{loc}: {v}' for v in problems)
     item.update(location=loc,source=file,page=p,axis=axis)
     header,expected,corner=matrix(page,cols,labels)
    item.update(header_bbox=corner,expected_header=header)
    warning=axis_review(axis,caption,header)
    if warning:issues_here.append(f'{loc}: {warning}')
    item['unit_review']=warning
    for key,(seq,addr)in cols.items():
     for idx,(cat,v) in enumerate(seq.items()):
      cell=expected[cat,key];want=cell['value'];at=address(addr,idx)
      item['cells'].append(dict(series=key,category=cat,actual=str(v),expected=want,range=addr,address=at,matches=v==Decimal(want),**{k:v for k,v in cell.items() if k!="value"}))
      if v!=Decimal(want):issues_here.append(f'{loc}: {key} / {cat} ({at}) {v} vs {want} [{axis or caption or header}]. Preserve original pending review.')
    item['data_match']=all(cell['matches'] for cell in item['cells'])
    item['state']=('conflict' if not item['data_match'] or item.get('caption_conflict')
                   or incompatible(axis,caption,header) else 'unverified' if issues_here else 'matched')
   except Exception as e:
    item['state']='conflict' if item.get('caption_conflict') else 'unverified'
    issues_here.append(f'{loc}: matrix unverified ({e})')
   item['alerts']=issues_here;issues.extend(issues_here);records.append(item)
   rows[i].setdefault('matrix_check',[]).append(item)
 return records,issues
