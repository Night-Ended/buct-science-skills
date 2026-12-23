"""Change only selected OPC parts. Maintain chart cache and worksheet together."""

import io
import posixpath as posix
import re
from decimal import Decimal
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as E
from openpyxl.utils.cell import get_column_letter, range_boundaries

A = "http://schemas.openxmlformats.org/"
NS = dict(
    p=A + "presentationml/2006/main",
    a=A + "drawingml/2006/main",
    c=A + "drawingml/2006/chart",
    x=A + "spreadsheetml/2006/main",
    r=A + "officeDocument/2006/relationships",
)
RID = "{" + NS["r"] + "}id"


def need(condition, reason):
    if not condition:
        from creation_intake import Review
        raise Review(reason)


def one(seq):
    (item,) = seq
    return item


def xp(e, path):
    return e.xpath(path, namespaces=NS)


class Package:
    def __init__(self, data):
        with ZipFile(io.BytesIO(data)) as z:
            self.files = {n: z.read(n) for n in z.namelist()}
            need(len(self.files) == len(z.namelist()), "duplicate package part")
        self.parts = {}

    def xml(self, key):
        if key not in self.parts:
            self.parts[key] = E.fromstring(
                self.files[key], E.XMLParser(resolve_entities=False, no_network=True)
            )
        return self.parts[key]

    def target(self, part, kind, rid=None):
        d, name = posix.split(part)
        rel = self.xml(posix.join(d, "_rels", name + ".rels"))
        row = one(
            c
            for c in rel
            if c.get("Type").endswith("/" + kind)
            and (rid is None or rid == c.get("Id"))
        )
        need(row.get("TargetMode") != "External", "external data")
        target = posix.normpath(posix.join(d, row.get("Target"))).lstrip("/")
        need(target in self.files, "missing relationship target")
        return target

    def dump(self, edited):
        output = io.BytesIO()
        with ZipFile(output, "w", ZIP_DEFLATED) as z:
            for key, raw in self.files.items():
                if key in edited and key in self.parts:
                    raw = E.tostring(
                        self.parts[key],
                        encoding="UTF-8",
                        xml_declaration=True,
                        standalone=True,
                    )
                z.writestr(key, raw)
        return output.getvalue()


def number(s):
    v = Decimal(str(s))
    need(v.is_finite(), "non-finite value")
    return v


def check_formulas(xl, wk, sheet, addr):
    """Permit only disjoint area aggregates or static scalar arithmetic."""
    tabs = xp(xl.xml(wk), "./x:sheets/x:sheet")
    names = {t.get('name').casefold() for t in tabs}
    cx, cy, _, _ = range_boundaries(addr)
    cell = r"\$?[A-Z]{1,3}\$?[1-9]\d{0,6}"
    area = re.compile(r"(?:SUM|MIN|MAX|COUNT|AVERAGE)\(\s*"
                      r"(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?"
                      rf"({cell}(?::{cell})?)\s*\)", re.I)
    for tab in tabs:
        page = xl.target(wk, 'worksheet', tab.get(RID))
        for f in xp(xl.xml(page), '//x:f'):
            parent = f.getparent()
            loc = tab.get('name') + '!' + str(parent.get('r'))
            need(len(names) == len(tabs) and not xp(xl.xml(wk),'//x:definedName|//x:externalReference')
                 and not any(n.startswith(('xl/tables/', 'xl/externalLinks/')) for n in xl.files),
                 'review workbook references before editing')
            need(not f.attrib and parent.get('t','n') == 'n' and
                 (tab.get('name').casefold(),parent.get('r')) != (sheet.casefold(),addr),
                 'manual formula or calculated target: '+loc)
            number(one(xp(parent,'./x:v')).text)
            formula = (f.text or '').strip()
            aggregate = area.fullmatch(formula)
            if aggregate:
                refs=[aggregate.groups()]
            else:
                direct = re.compile(r"(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?("+cell+")",re.I)
                # Deliberately reject names, range operators, strings, external
                # links, spill/array operators, shared formulas and functions.
                from openpyxl.formula.tokenizer import Tokenizer
                refs=[]
                for token in Tokenizer('='+formula).items:
                    if token.type=='OPERAND' and token.subtype=='RANGE':
                        part=direct.fullmatch(token.value)
                        need(part, 'unresolved reference: '+loc)
                        refs.append(part.groups())
                    elif token.type=='OPERAND' and token.subtype=='NUMBER':
                        number(token.value)
                    else:
                        need((token.type in ('OPERATOR-INFIX','OPERATOR-PREFIX')
                              and token.value in ('+','-','*','/','^'))
                             or token.type=='PAREN', 'unresolved formula: '+loc)
                need(refs, 'unresolved formula: '+loc)
            for quoted,plain,region in refs:
                name=(quoted or plain or tab.get('name')).replace("''","'").casefold()
                left,top,right,bottom = range_boundaries(region.upper())
                need(name in names and 1 <= left <= right <= 16384 and
                     1 <= top <= bottom <= 1048576, 'unresolved area: '+loc)
                # Any transitive dependency has a direct reference somewhere.
                need(name != sheet.casefold() or not (left <= cx <= right and top <= cy <= bottom),
                     'dependent formula: '+loc)


def same_reading(stored, cached, target):
    a,b=number(stored),number(cached)
    if a==b:
        return True
    if target:
        return False
    # A chart cache may use the shortest round-trip decimal and the sheet
    # may serialize the very same binary64 value with 16 significant digits.
    # Reject even a one-ULP change. Do not touch the non-target spelling.
    import math
    val=float(b)
    return (math.isfinite(val) and val==float(a) and
            a==Decimal(format(val,'.16g')) and b==Decimal(str(val)))


def series_values(pkg, part, ref, change, verify=False, *, signed_audit=None):
    key = pkg.target(part, "chart", ref.get(RID))
    graph = pkg.xml(key)
    book = pkg.target(key, "package", one(xp(graph, "./c:externalData")).get(RID))
    need(book.endswith(".xlsx"), "only embedded xlsx")
    ser = xp(graph, "./c:chart/c:plotArea/*/c:ser")
    idx = change["series"]
    need(type(idx) is int and 0 <= idx < len(ser), "series index")
    data = one(xp(ser[idx], "./c:val/c:numRef"))
    formula = one(xp(data, "./c:f")).text
    sheet, span = formula.rsplit("!", 1)
    sheet = sheet.strip("'").replace("''", "'")
    need(
        sheet == change["sheet"]
        and re.fullmatch(r"\$?[A-Z]+\$?\d+(?::\$?[A-Z]+\$?\d+)?", span),
        "wrong sheet or unsupported series formula",
    )
    x, y, X, Y = range_boundaries(span)
    need(x <= X and y <= Y and (x == X or y == Y), "one-dimensional range only")
    points = xp(data, "./c:numCache/c:pt")
    need(
        max(X - x, Y - y) + 1
        == len(points)
        == int(one(xp(data, "./c:numCache/c:ptCount")).get("val")),
        "sparse data",
    )
    index = change["point"]
    need(type(index) is int and 0 <= index < len(points), "point index")
    # One cell must have only one numeric consumer in this chart. A second
    # chart sharing the workbook would otherwise keep its old cache.
    for other in pkg.files:
        if other != key and other.startswith("ppt/charts/") and other.endswith(".xml"):
            for ext in xp(pkg.xml(other), "./c:externalData"):
                need(
                    pkg.target(other, "package", ext.get(RID)) != book,
                    "shared workbook",
                )
    for f in xp(graph, ".//c:f"):
        if f.getparent() == data:
            continue
        name, coords = f.text.rsplit("!", 1)
        if name.strip("'").replace("''", "'") == sheet:
            left, top, right, bottom = range_boundaries(coords)
            cx, cy, _, _ = range_boundaries(change["cell"])
            need(
                not (left <= cx <= right and top <= cy <= bottom),
                "shared chart source cell",
            )
    xl = Package(pkg.files[book])
    wk = "xl/workbook.xml"
    tab = one(t for t in xp(xl.xml(wk), "./x:sheets/x:sheet") if t.get("name") == sheet)
    page = xl.target(wk, "worksheet", tab.get(RID))
    cells = {c.get("r"): c for c in xp(xl.xml(page), "./x:sheetData/x:row/x:c")}
    check_formulas(xl, wk, sheet, change["cell"])
    for j, pt in enumerate(points):
        need(int(pt.get("idx")) == j, "cache order")
        addr = get_column_letter(x + (j if X != x else 0)) + str(
            y + (j if Y != y else 0)
        )
        cell = cells[addr]
        need(cell.get("t", "n") == "n", "numeric cells only")
        value = one(xp(cell, "./x:v"))
        cached = one(xp(pt, "./c:v"))
        # A signed, independently checked reading can disambiguate the
        # shortest round-trip cache and the same Excel 16-digit decimal.
        # No tolerance, rounding, or change to raw patch operations.
        target=j==index
        representational=(target and not verify and signed_audit is not None
                          and number(value.text)!=number(cached.text))
        need(same_reading(value.text,cached.text,target and not representational),
             "stale workbook/cache")
        if target:
            expected=number(change["after" if verify else "before"])
            need(addr==change["cell"] and number(cached.text)==expected,
                 "cell or original value mismatch")
            if representational:
                need(number(value.text)!=0 and change.get('fact'),"unverified correction")
                signed_audit.append(dict(sheet=sheet,cell=addr,record=change['fact'],
                        original_xml=value.text,cache=cached.text,signed=change['before'],
                        binary64=float(value.text).hex()))
            if not verify:
                value.text = cached.text = str(number(change["after"]))
    if not verify:
        pkg.files[book] = xl.dump({page})
    return {key, book}
