"""Small offline invariants to run before using a new environment. No case files."""
from axis_review import authorization
from evidence import supported

def check():
    from verify_examples import run
    run()
    from migrate import number_clearance
    en='When the layout has an empty number slot, use the only number field from the master.'
    zh='当版式的页码占位符为空时，允许继承所属母版的唯一动态页码字段。'
    def enabled(t,**kw):
        return number_clearance(t,dict(page_numbers=True,**kw))
    for rule in (en,zh):
        assert enabled(rule,instruction=rule)==rule
        assert not enabled(rule,instruction='Use page numbers.')
        assert not enabled(rule,restrictions=['slide 2'])
        assert not number_clearance(rule,dict(page_numbers=1))
        for extra in ('Do not use it on slide 2.','Only for the appendix.', 'Skip slide 1.',
                      '不可在第二页使用。','仅适用于附录。','禁止继承。',rule):
            assert not enabled(rule+' '+extra)
    assert not enabled('Use live page numbers.')
    for tail in ('Apply this to slide 2 only.', 'Slide 1 must remain unnumbered.',
                 '仅第 2 页可用。', '仅限扉页。', 'Just for the first slide.', 'Except page 3.'):
        assert not enabled(en+' '+tail)
    assert not enabled(zh+'禁止添加页码。')
    assert not enabled('For p. 2:\n'+en)
    assert not enabled('For the closing slide:\n'+en)
    assert not enabled(en, allowed_slides=[2])
    assert not enabled(zh, rules={'allow_master_number':False})
    assert not enabled(en, layouts=[{'lock':True}])
    assert enabled(zh+'不得覆盖已有文字或其他字段。')==zh
    assert not enabled(zh+'适用范围为2-4页。')
    scoped='第 2 页的“数据”版式若页码槽完全为空，允许从所属母版继承唯一动态页码字段。'
    work=dict(page_numbers=True,layouts=['数据','数据','图示'],instruction=scoped)
    assert number_clearance(scoped,work,2)==scoped
    for page in (1,3,0,None):
        assert not number_clearance(scoped,work,page)
    assert not number_clearance(scoped,dict(work,layouts=['数据','其他','图示']),2)
    assert not number_clearance(scoped,dict(work,allowed_slides=[1]),2)
    contradict=scoped+'第 1 至 2 页必须直接沿用各自版式的动态页码字段。'
    assert not number_clearance(contradict,dict(work,instruction=contradict),2)
    from evidence import inset_permission
    def allowed(t,**rules):
        try:
            return inset_permission(t,dict(instruction=t,body_inset_limit_pt=12,**rules))
        except ValueError:
            return False
    line='For split measurements only, allow up to 12 pt extra right inset in body placeholders.'
    ok='Move the slides.\n'+line+'\n'
    assert allowed(ok)==12
    dual=en+'\n'+line
    assert inset_permission(dual,dict(page_numbers=True,instruction=dual,body_inset_limit_pt=12))==12
    for prefix in ('Keep the layout unchanged.', 'All body placeholders must remain unchanged.',
                   'For the closing slide:', 'For slide five:', 'Maintain the layout.', 'For p. 2:'):
        assert not allowed(prefix+'\n'+line)

    assert not allowed(ok,constraints={'allow_inset':False})
    for prefix in ('For slide 2 only:', 'Slide 3:', 'Keep margins unchanged.', 'Except appendix.', '仅限第一页。'):
        assert not allowed(prefix+'\n'+line)
    from planner import reduce_or_change
    spec={'kind':'body'}
    candidate={'slots':{'2':spec}}
    assert reduce_or_change([candidate],0,{}, {'2':dict(action='earlier_break',extra_pt=4)})==0
    assert spec['extra_inset_pt']==4 and 'pt' not in spec
    from pptx import Presentation
    from pptx.util import Inches
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from axis_review import propose
    d=Presentation()
    page=d.slides.add_slide(d.slide_layouts[6])
    data=CategoryChartData()
    data.categories=['P','Q','R']
    data.add_series('Mass',[5,32,43])
    obj=page.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,0,0,Inches(5),Inches(4),data)
    ax=obj.chart.value_axis
    ax.minimum_scale,ax.maximum_scale,ax.major_unit=0,100,10
    ev=dict(minimum=0,maximum=100,tight=['min'],issues=[],value_axis=dict(verified=True))
    scope=dict(axis=True,labels=False)
    assert 'min' in propose(obj,ev,scope)
    ev['resolved_clearance']=dict(gap_pt=5)
    assert not propose(obj,ev,scope) and ev['tight']==['min']
    from legibility import backdrop
    import fitz
    with fitz.open() as doc:
        page=doc.new_page()
        box=fitz.Rect(35,35,180,85)
        page.draw_rect(page.rect,fill=(1,1,1),color=None)
        page.insert_text((50,66),'Title')
        span=dict(bbox=list(box))
        assert backdrop(page,span,(255,255,255))>.42
        page.draw_rect(fitz.Rect(40,40,55,55),fill=(1,0,0),color=None)
        assert backdrop(page,span,(255,255,255)) is None
    print('Scoped number inheritance checks passed.')
    from ticks import parse_number,percent_title
    from decimal import Decimal
    assert parse_number('−2.8%')==Decimal('-0.028') and parse_number('(9.6)')==Decimal('-9.6')
    assert percent_title('Share (%)') and not percent_title('Length (mm)')
    source=['Rates did not change by -12.50 mg/L.']
    assert supported(source[0].replace('-','−'),source)==[1]
    for x in ['12.50 mg/L.', '-12.50 mg/L.', '2.50 mg/L.', 'Rates did not change by -12.50 mg',
              'Rates did change by -12.50 mg/L.',source[0]+' This proves causality.']:
        assert not supported(x,source)
    grant='You may extend the value axis. You may reposition category labels.'
    def policy(t=grant,i=grant,axis=True,labels=True):
        return authorization(dict(allow_axis_expansion=axis,allow_label_reflow=labels,instruction=i),t)
    assert policy()['axis'] and policy()['labels']
    for text in ['Do not alter the coordinate range or label positions.', '不得修改坐标范围和类别位置。','Keep the scale fixed.','Never move the tick labels.']:
        for p in (policy(grant+' '+text),policy(i=text),policy(i=grant+' '+text)):
            assert not p['axis'] and not p['labels'] and p['warnings']
    for bad in ('true',1,0,None,[],{}):
        for p in (policy(axis=bad),policy(labels=bad)):
            assert not p['axis'] and not p['labels'] and p['warnings']
    print('Local source-boundary and chart-permission checks passed.')

if __name__=='__main__':
    if not __debug__:raise RuntimeError('run without -O')
    check()
