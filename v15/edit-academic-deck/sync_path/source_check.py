"""Recompute simple signed arithmetic means when a ledger and raw data accompany them."""
import csv,io,re
from fractions import Fraction
from decimal import Decimal
from sync import corrections,must
from proof import digest

def decimal_mean(items,places):
    numerator=sum(Fraction(Decimal(v)) for v in items)
    scale=10**places
    num,den=(numerator*scale/len(items)).as_integer_ratio()
    units=(2*abs(num)+den)//(2*den)
    return Decimal(-units if num<0 else units).scaleb(-places)

def corroborate(material,raw,source):
    if 'data' not in material:
        return dict(method='signed correction records',limit='No independent measurement file declared. Check release authority manually.')
    data,ledger=material['data'],material['primary']
    content=source(data).read_bytes();guide=source(ledger).read_bytes()
    rows=list(csv.reader(io.StringIO(content.decode('utf-8-sig'),newline=''),strict=True))
    lines=guide.decode('utf-8-sig').splitlines()
    must(rows and len(set(rows[0]))==len(rows[0]) and all(len(r)==len(rows[0]) for r in rows),
         '原始表列名重复或行不齐')
    evidence=[]
    for r in corrections(raw['corrections']).values():
        why=f"{material['corrections']} row {r['line']} / {r['source']}"
        m=re.fullmatch(re.escape(data)+r'\s+(\S+)\s+rows\s+(\d+)\s*[-–]\s*(\d+)\s+(?:and|&)\s+'+
                       re.escape(ledger)+r'\s+line\s+(\d+)',r['source'])
        must(m and m[1] in rows[0],why+' 需明确原数据文件、列、行段与计算说明行号')
        col=m[1];a,b,line=map(int,m.groups()[1:])
        must(1<=line<=len(lines) and 2<=a<=b<=len(rows),why+' 原始定位越界')
        note=lines[line-1];text=note.casefold()
        must(all(re.search(r'(?<!\w)'+re.escape(v.casefold())+r'(?!\w)',text) for v in (r['metric'],r['condition'])),
             why+' 需将指标和组别绑定至同一出处')
        must(re.findall(r'\bcolumn\s+([\w-]+(?:\.[\w-]+)*)',note,re.I)==[col],why+' 列与说明不一致')
        spans=re.findall(r'\brows?\s+(\d+)\s*(?:to|[-–])\s*(\d+)',text)
        must(len(spans)==1 and int(spans[0][0])==a,why+' 行段起点不符')
        revised=int(spans[0][1])
        previous=re.findall(r'(?:through|ending at|ending with)\s+row\s+(\d+)',text)
        must(len(previous)<=1 and re.search(r'\b(?:arithmetic mean|unweighted mean|divide\b[^.]*\bsum\b[^.]*\bcount)\b',text)
             and not re.search(r'\b(?:median|weighted|exclude|excluding|cancelled|withdrawn|revoked|ignore)\b',text),
             why+' 仅能核准明确的等权均值及唯一行段')
        archive=int(previous[0]) if previous else None
        allowed={revised}
        if archive and r['old']==r['new']:allowed.add(archive)
        must(b in allowed,why+' 原始行段与修订或历史核对范围不符')
        aliases={'°C':['degrees celsius','degree celsius'],'%':['percent'],'°F':['degrees fahrenheit']}
        valid=aliases.get(r['unit'],[])  # spelled-out names only; symbols remain case sensitive
        unit=re.findall(r'\bunit\s*(?:is|:|=)\s*([^.，;]+)',note,re.I)
        must(len(unit)==1 and (unit[0].strip()==r['unit'] or unit[0].strip().casefold() in valid),why+' 请核对量纲 '+r['unit'])
        rounded=re.findall(r'half[- ]up\s+(?:rounding\s+)?to\s+(\w+)\s+decimals?',text)
        must(len(rounded)==1,why+' 需核准精度与舍入方式')
        words='zero one two three four five six seven eight nine'.split()
        places=words.index(rounded[0]) if rounded[0] in words else int(rounded[0])
        must(0<=places<=12,why+' 精度超限')
        checks={}
        for field,end in [('new',b),('old',archive)]:
            if not end: continue
            must(a<=end<=len(rows),why+' 行段超界')
            values=[row[rows[0].index(col)] for row in rows[a-1:end]]
            must(all(re.fullmatch(r'[+-]?\d+(?:\.\d+)?',v)for v in values),why+' 数据缺失或非数字')
            mean=decimal_mean(values,places)
            must(mean==Decimal(r[field]),f"{why} {field} 声明 {r[field]}，{col} rows {a}-{end} 复算 {mean} {r['unit']}，请复核")
            checks[field]=dict(rows=[a,end],n=len(values),mean=str(mean),unit=r['unit'])
        evidence.append(dict(reference=why,column=col,formula='sum / n, half-up',quote=note,checks=checks))
    return dict(method='raw column and ledger',digests={data:digest(content),ledger:digest(guide)},records=evidence)
