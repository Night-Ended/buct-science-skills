"""Read two explicitly delimited lists from an already approved task; never infer order from row order."""
from hashlib import sha256
from pathlib import Path

def directed(task_path, approved_sha, group_edges, pair_edges, sep="、", minus="减"):
    data = Path(task_path).read_bytes()
    if sha256(data).hexdigest() != approved_sha:
        raise ValueError("task.md 与核准版本不一致，先核对补充和撤销条款")
    doc = data.decode("utf-8-sig")
    if not isinstance(sep, str) or not sep or not isinstance(minus, str) or not minus or sep == minus:
        raise ValueError("请指定清单分隔符和不同的方向词")
    def items(edges):
        if not isinstance(edges, (list, tuple)) or len(edges)!=2:
            raise ValueError("每个清单都需原文前后界限")
        left, right = edges
        if not (isinstance(left, str) and isinstance(right,str) and left and right and doc.count(left)==1):
            raise ValueError("左界必须是唯一且非空的原文片段，右界不能为空")
        tail = doc.split(left,1)[1]
        if tail.count(right)!=1:
            raise ValueError("请将右界延长至在左界后的原文中唯一")
        values = [v.strip() for v in tail.split(right,1)[0].split(sep)]
        if not all(values) or len(set(values)) != len(values):
            raise ValueError("空项或重复项，须核对清单范围")
        return values
    groups, words = items(group_edges), items(pair_edges)
    if not 2 <= len(groups) <= 100:
        raise ValueError("仅支持 2 至 100 个明确的文本组名")
    pairs = []
    visited = set()
    for word in words:
        hits = [(a,b) for a in groups for b in groups if a!=b and a+minus+b==word]
        if len(hits)!=1:
            raise ValueError(f"无法在核准组名中唯一拆分 {word!r}，核实完整组名和数量词界限")
        key = frozenset(hits[0])
        if key in visited:
            raise ValueError(f"双侧比较重复：{word!r}")
        visited.add(key)
        pairs.append(list(hits[0]))
    return groups, pairs
