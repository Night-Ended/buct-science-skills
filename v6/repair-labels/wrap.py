"""Soft wraps inside fixed paragraphs. Measure at the current approved face and size."""
import re
import functools

def count_sites(text, pairs):
    """Explicit integer count + word pairs only. Never infer the unit meaning."""
    if not isinstance(pairs,list):
        raise ValueError("count_breaks must be a list")
    result=set()
    for pair in pairs:
        if not isinstance(pair,str) or not re.fullmatch(r"[0-9]+ [A-Za-z]{5,}",pair):
            raise ValueError("supply a complete count and following word")
        matches=list(re.finditer(r"(?<!\S)"+re.escape(pair)+r"(?=\s|$)",text))
        if len(matches)!=1:
            raise ValueError("missing or ambiguous count")
        result.add(matches[0].start()+pair.index(" ")+1)
    return result


def paragraph(text, width, measure, locks, counts=()):
    if len(text)>300 or not text.strip():
        return [text] if not counts and text.strip() and measure(text)<=width else None
    banned=set()
    edges=set()
    def han(ch):return '\u3400'<=ch<='\u9fff'
    for word in locks:
        if not word:
            raise ValueError("empty keep phrase")
        for m in re.finditer("(?="+re.escape(word)+")",text):
            banned.update(range(m.start()+1,m.start()+len(word)))
            # Only consider the OUTSIDE of an explicitly protected scientific string.
            start,end=m.start(),m.start()+len(word)
            if re.search(r"[A-Za-zα-ωΑ-Ω]",word) and not any(han(c) for c in word):
                if start and han(text[start-1]) and (word[0].isalnum() or word[0] in "(["):
                    edges.add(start)
                if end<len(text) and han(text[end]) and (word[-1].isalpha() or word[-1] in ")]⁺⁻" or word[-1].isdigit()):
                    edges.add(end)
    if banned.intersection(counts):
        raise ValueError("count break conflicts with keep")
    if measure(text)<=width:return [text]
    # Numeric quantities, signs, comparisons and units stay together.
    for m in re.finditer(r"(?:[≤≥±−+<>=-]\s*)?\d+(?:[.·,]\d+)*(?:\s*±\s*\d+(?:\.\d+)?)?\s*(?:[%°℃μµΩA-Za-zα-ω0-9²³⁰-⁹₀-₉⁻⁺./−·^]+)?",text):
        banned.update(i for i in range(m.start()+1,m.end()) if i not in counts)
    cuts={0:0,len(text):0}
    extra={}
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
        elif i in edges:
            extra[i]=0.05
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
    # When a legal first pass strands one Chinese character, consider
    # existing protected-phrase edges before accepting the break.
    orphan = ans and any(len(r.strip()) == 1 and han(r.strip()) for r in ans[1])
    if (ans is None or orphan) and extra:
        cuts.update(extra)
        choose.cache_clear()
        alternative=choose(0)
        if ans is None or (alternative and len(alternative[1]) <= len(ans[1])):
            ans=alternative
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
    sites=count_sites(r["text"],r.get("count_breaks",[]))
    result=[]
    offset=0
    for block in r["text"].split("\n"):
        local={p-offset for p in sites if offset<p<offset+len(block)}
        rows=paragraph(block,width,measure,r.get("keep",[]),local)
        offset+=len(block)+1
        if not rows:return None
        if "".join(rows)!=block:raise ValueError("lost text")
        result.append(rows)
    return result
