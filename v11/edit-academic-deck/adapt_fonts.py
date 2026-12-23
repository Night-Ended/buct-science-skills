"""Inspect the actual template and renderer. Never replace a master, theme or Latin face."""
import re,subprocess
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from lxml import etree as etree
from bindings import need
from zipfile import ZipFile

def fonts(path):
    with ZipFile(path) as z:
        themes=[x for x in z.namelist() if re.fullmatch('ppt/theme/theme[0-9]+[.]xml',x)]
        expected=sorted({x.get('typeface')for n in themes for x in etree.fromstring(z.read(n)).iter(qn('a:font'))if x.get('script')=='Hans' and x.get('typeface')})
    proc=subprocess.run(['fc-list',':lang=zh-cn',':','family'],capture_output=True,text=True,timeout=6)
    families={s.strip()for line in proc.stdout.splitlines() for s in line.split(',')}
    need(proc.returncode==0 and any(families),'cannot verify Chinese fonts')
    return dict(theme_hans=expected,unavailable=sorted(set(expected)-families),
                scope='Inherit the target template. Only language metadata is set on new runs. Record actual PDF font names and review substitutions.')

def use_language(slide):
    roots=[slide._element,slide.notes_slide._element]+[x.chart._chartSpace for x in slide.shapes if x.has_chart]
    for root in roots:
        for run in root.iter(qn('a:r')):
            t=run.find(qn('a:t'))
            if t is None or not re.search('[一-龥]',t.text or ''):continue
            props=run.find(qn('a:rPr'))
            if props is None:
                props=OxmlElement('a:rPr')
                run.insert(0,props)
            props.set('lang','zh-CN')
