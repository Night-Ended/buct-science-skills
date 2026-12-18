"""Small offline invariants to run before using a new environment. No case files."""
from axis_review import authorization
from evidence import supported

def check():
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
