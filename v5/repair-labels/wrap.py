"""Soft wraps inside fixed paragraphs. Measure at the current approved face and size."""
import re
import functools

def paragraph(text, width, measure, locks):
    if measure(text)<=width:
        return [text]
    if len(text)>300 or not text.strip():
        return None
    banned=set()
    for word in locks:
        if not word:
            raise ValueError("empty keep phrase")
        for m in re.finditer("(?="+re.escape(word)+")",text):
            banned.update(range(m.start()+1,m.start()+len(word)))
    # Numeric quantities, signs, comparisons and units stay together.
    for m in re.finditer(r"(?:[≤≥±−+<>=-]\s*)?\d+(?:[.·,]\d+)*(?:\s*±\s*\d+(?:\.\d+)?)?\s*(?:[%°℃μµΩA-Za-zα-ω0-9²³⁰-⁹₀-₉⁻⁺./−·^]+)?",text):
        banned.update(range(m.start()+1,m.end()))
    cuts={0:0,len(text):0}
    def han(ch):return '\u3400'<=ch<='\u9fff'
    for i in range(1,len(text)):
        left,right=text[:i],text[i:]
        a,b=left[-1],right[0]
        if i in banned or b.isspace() or b in "。，；：、！？）】,.;:!?)]%°⁺⁻₀₁₂₃₄₅₆₇₈₉":
            continue
        if not left.strip() or left.rstrip()[-1] in "（【([−+±<>≤≥=×÷/^" or b in "−+±<>≤≥=×÷/^":
            continue
        if a.isspace() or a in "、，；。":
            cuts[i]=0
        elif han(a) and han(b):
            cuts[i]=0.02 if right.startswith(("并","且","以及","与","和","保留","根据","采用","计算","经过","进行","满足","通过","符合","有效","不同")) or a in "后前的" else 0.23
    @functools.lru_cache(None)
    def choose(start):
        if start==len(text):return (0,[])
        best=None
        for stop in sorted(cuts):
            if stop<=start:continue
            raw=text[start:stop]
            length=measure(raw.rstrip())
            if not raw.strip() or length>width:continue
            rest=choose(stop)
            if rest is None:continue
            cost=1.5+(1-length/width)**2+cuts[stop]+rest[0]
            if best is None or cost<best[0]:best=(cost,[raw]+rest[1])
        return best
    ans=choose(0)
    return ans[1] if ans else None

def lines_for(r, fonts, choices, width):
    if not isinstance(r.get("keep",[]),list) or any(not isinstance(x,str) or not x or x not in r["text"] for x in r.get("keep",[])):
        raise ValueError("unknown protected phrase")
    @functools.lru_cache(None)
    def measure(s):
        groups=[]
        for ch in s:
            k=next(i for i,(_,have) in enumerate(choices) if ch in have)
            if not groups or groups[-1][0]!=k:groups.append([k,""])
            groups[-1][1]+=ch
        return sum(max(fonts[i].getlength(v),fonts[i].getbbox(v)[2]-fonts[i].getbbox(v)[0]) for i,v in groups)
    result=[]
    for block in r["text"].split("\n"):
        rows=paragraph(block,width,measure,r.get("keep",[]))
        if not rows:return None
        if "".join(rows)!=block:raise ValueError("lost text")
        result.append(rows)
    return result
