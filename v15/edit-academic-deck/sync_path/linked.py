"""Other native series that read the exact same input cell in this chart."""
from decimal import Decimal
from openpyxl.utils import range_boundaries
from sync import NS,locate_cells,must,norm,one,chart_label

def target_index(formula,addr,spot):
    must(formula and '!' in formula,spot+' 需核实系列的直接引用')
    name,rng=formula.rsplit('!',1)
    if name.startswith("'"):name=name[1:-1].replace("''","'")
    sheet,cell=addr.rsplit('!',1)
    if sheet.casefold()!=name.casefold():return None
    try:
        x,y,_,_=range_boundaries(cell)
        a,b,c,d=range_boundaries(rng)
        assert all((a,b,c,d)) and c>=a and d>=b and (a==c or b==d)
    except (ValueError,TypeError,AssertionError):
        raise ValueError(spot+' 无法定位系列范围 '+formula)
    if a<=x<=c and b<=y<=d:return x-a+y-b
    return None

def shared_views(root,source,idx,book,sheet,addr,amount,title,category,spot):
    # Title alone is never an editing key. Check a particular source cell,
    # category key, source sheet and current cache before any mutation.
    cat=source.find('c:cat',NS)[0]
    key=locate_cells(book,cat.findtext('c:f',None,NS),idx)[:2]
    for pos,ser in enumerate(root.iterfind('.//c:ser',NS),1):
        if ser is source:continue
        value=ser.find('c:val/c:numRef',NS)
        if value is None:continue
        f=value.findtext('c:f',None,NS)
        at=target_index(f,addr,spot)
        if at is None:continue
        label=f'{spot} 同源系列 {pos} [{at}] {addr}'
        src,cell,val,node=locate_cells(book,f,at)
        must((src,cell)==(sheet,addr) and node is not None and Decimal(val)==Decimal(amount),
             label+' 共用数值格未确认')
        name=ser.find('c:tx/c:strRef',NS)
        if name is not None:
            literal=one(name.findall('c:strCache/c:pt/c:v',NS),label+' 表头').text
            actual=locate_cells(book,name.findtext('c:f',None,NS),0)[2]
            must(norm(literal)==norm(actual),label+' 表头缓存与工作簿不符')
        else:literal=ser.findtext('c:tx/c:v','',NS)
        must(norm(literal)==norm(title),label+' 同格异名或单位不同，需先核实 '+literal)
        keys=one(ser.findall('c:cat/c:strRef',NS)+ser.findall('c:cat/c:numRef',NS),label+' 类别来源')
        keycell=locate_cells(book,keys.findtext('c:f',None,NS),at)
        pts=keys.findall('.//c:pt',NS)
        cats={int(n.get('idx')):n.findtext('c:v','',NS)for n in pts}
        must(len(pts)==len(cats) and keycell[:2]==key and
             norm(keycell[2])==norm(cats.get(at,''))==category,label+' 类别与主系列不一致')
        point=one(value.findall(f'c:numCache/c:pt[@idx="{at}"]/c:v',NS),label+' 缓存点')
        must(Decimal(point.text)==Decimal(amount),label+f' 缓存 {point.text} 与工作簿 {amount} 不符')
        yield label,point,dict(index=at,linked_series=pos,cell=addr,formula=f,
                   categories=[cats[i]for i in sorted(cats)],**chart_label(ser,at,label))
