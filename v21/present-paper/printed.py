"""Lift a short, single-header numerical comparison from text on the page."""
import re
import unicodedata
from decimal import Decimal
import fitz
from pptx.util import Pt
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.dml import MSO_THEME_COLOR as Color
from paper import require, norm

NUMBER = re.compile(r"([+\-−]?\d+(?:[.]\d+)?)([%‰A-Za-zµμ]*)$")

def clean(x):
    return ' '.join(unicodedata.normalize('NFKC', x).split())

def read_table(doc, blocks, sel, spoken):
    label, cap, ids = sel['label'], blocks[sel['caption']], sel['blocks']
    require(re.fullmatch(r'(?i)(?:Table|表)\s*S?\d+[A-Za-z]?', label)
            and re.match(re.escape(label)+r'(?![\w]|\.\d)', norm(cap['text'])), 'check printed table label')
    require(isinstance(ids,list) and ids and len(ids)==len(set(ids)), 'select header and all rows')
    require(all(blocks[k]['page']==cap['page'] for k in ids),'use one physical table page')
    page = doc[cap['page']-1]
    area = fitz.Rect(blocks[ids[0]]['bbox'])
    for key in ids[1:]:
        area |= fitz.Rect(blocks[key]['bbox'])
    cb = fitz.Rect(cap['bbox'])
    gap = max(cb.y0-area.y1,area.y0-cb.y1)
    require(-1 <= gap <= 40 and min(cb.x1,area.x1)>max(cb.x0,area.x0),
            'need adjacent caption above or below selected table')
    region = area | cb
    for key,b in blocks.items():
        if key not in ids+[sel['caption']] and b['page']==cap['page'] and b['text'].strip():
            r=fitz.Rect(b['bbox'])
            require((r & region).width*(r & region).height<0.2*r.width*r.height,'intervening content: check '+key)
    words = page.get_text('words',clip=area+(-.3,-.3,.3,.3))
    lines=[]
    for w in sorted(words,key=lambda u:(u[1],u[0])):
        if not lines or abs(w[1]-lines[-1][0][1])>1.7:
            lines.append([])
        lines[-1].append(w)
    for line in lines: line.sort(key=lambda w:w[0])
    head=[clean(x) for x in sel['head']]
    require(2<=len(head)<=6 and 3<=len(lines)<=9 and len(set(head))==len(head)
            and all(head[1:]),'inspect header, duplicate columns or capacity')
    words=lines[0]
    centers=[]
    for name in head:
        n=len(name.split())
        if n:
            cell=words[:n]
            require(clean(' '.join(w[4] for w in cell))==name,'wrong column '+name)
            centers.append((cell[0][0]+cell[-1][2])/2)
            words=words[n:]
    require(not words,'unassigned printed column')
    m=len(head)-1
    columns=centers[-m:]
    cells=[head]; bounds=[]
    for line in lines[1:]:
        require(len(line)>m, 'wrapped or incomplete table row')
        rowname=clean(' '.join(w[4] for w in line[:-m]))
        require(rowname and not any(r[0]==rowname for r in cells[1:]),'ambiguous row')
        require(line[-m-1][2] < line[-m][0] and line[-m-1][2]<columns[0],'overlapping data')
        record=[rowname];boxes=[]
        for j,w in enumerate(line[-m:]):
            mid=(w[0]+w[2])/2
            tol=min([25]+[abs(c-columns[j])*.48 for c in centers if c!=columns[j]])
            require(abs(mid-columns[j])<tol and NUMBER.fullmatch(w[4]),
                    'column alignment or numeric format: '+w[4])
            record.append(w[4]);boxes.append(list(w[:4]))
        cells.append(record);bounds.append(boxes)
    info=dict(page=cap['page'],caption=cap,label=label,blocks=ids,rows=cells,boxes=bounds)
    if 'compare' in sel:
        r1,c1,r2,c2,direction=sel['compare']
        def at(r,c):
            matches=[(i,j) for i,row in enumerate(cells[1:],1)
                     for j,h in enumerate(head[1:],1) if row[0]==r and h==c]
            require(len(matches)==1,'resolve row and column: '+r+' / '+c)
            i,j=matches[0]
            return [i,j],cells[i][j]
        a,x=at(r1,c1);b,y=at(r2,c2)
        require(a!=b and (a[0]==b[0] or a[1]==b[1]),'compare on one shared axis')
        def measurement(v):
            n,u=NUMBER.fullmatch(v).groups()
            return Decimal(n.replace('−','-')),u
        (left,lu),(right,ru)=map(measurement,(x,y))
        require(lu==ru,'different printed units')
        expected='higher' if right>left else 'lower' if right<left else 'equal'
        require(direction==expected,'second reading is '+expected+'; verify meaning and scope')
        tokens=re.findall(r'(?<![\w.+−-])[+−-]?\d+(?:\.\d+)?[%‰A-Za-zµμ]*',spoken)
        require(tokens==[x,y], 'read only the selected pair in order, including trailing zeros and suffix: '+x+' / '+y)
        i=spoken.index(x)
        start=max(spoken.rfind(sep,0,i) for sep in ('. ','。',';','；'))+1
        before=spoken[start:i].lower()
        after=spoken[i+len(x):].split(y)[0].lower() if x!=y else ''
        # Affirmative direction cues adjacent to a measured pair. Never
        # resolve a complex sentence or a change of units from keywords.
        up=r'\b(?:rose|rises?|increased?|increases|grew|higher|up)\b|升至|上升|升高|增加'
        down=r'\b(?:fell|falls?|dropped|drops?|decrease[ds]?|lower|down)\b|降至|下降|降低|减少'
        for expr,sign in [(up,'higher'),(down,'lower')]:
            if re.search(expr,before+' '+after):
                require(sign==expected,'review spoken direction against the selected pair')
        info['comparison']=dict(first=a,second=b,values=[x,y],relation=expected)
    return info

def draw(slide, frame, data):
    rows=data['rows']
    left,top,width,height=frame
    require(height>=Pt(35*len(rows)), 'not enough height for editable comparison')
    sh=slide.shapes.add_table(len(rows),len(rows[0]),left,top,width,height)
    t=sh.table
    sizes=[max(len(v.strip()) for v in col) for col in zip(*rows)]
    weights=[max(11,min(32,sizes[0]))]+[max(10,s)for s in sizes[1:]]
    widths=[int(width*n/sum(weights))for n in weights]
    widths[-1]+=width-sum(widths)
    for col,w in zip(t.columns,widths):col.width=w
    for i,row in enumerate(rows):
        for j,val in enumerate(row):
            c=t.cell(i,j);c.text=val
            c.margin_left=c.margin_right=Pt(6)
            c.margin_top=c.margin_bottom=Pt(1)
            c.vertical_anchor=MSO_ANCHOR.MIDDLE
            c.fill.solid()
            c.fill.fore_color.theme_color=Color.DARK_2 if not i else Color.LIGHT_1
            if i and i%2:
                c.fill.fore_color.theme_color=Color.ACCENT_1
                c.fill.fore_color.brightness=.9
            p=c.text_frame.paragraphs[0]
            p.alignment=PP_ALIGN.CENTER if j else PP_ALIGN.LEFT
            p.font.size=Pt(18 if len(rows)>4 else 21)
            p.font.bold=not i or [i,j] in [data.get('comparison',{}).get(n) for n in ('first','second')]
            p.font.color.theme_color=Color.DARK_2 if i else Color.LIGHT_1
    return sh
