"""Fit approved SVG viewports to empty slots without inherited stretch or cropping."""
from copy import deepcopy
import math
from PIL import Image,ImageChops

from evidence import SVG, lookup, static, xy
from uniform import raster, require


def fit(slot, art, gap, center):
    require(type(gap) is int and gap>=0, 'asset inset must be a nonnegative integer')
    require(not len(slot) and not (slot.text or '').strip() and
            set(slot.attrib)<={'id','x','y','width','height','preserveAspectRatio'},'confirm empty static image')
    x,y,w,h=xy(slot,('x','y','width','height'))
    require(center and math.dist((x+w/2,y+h/2),center)<1e-5, 'confirm centered asset')
    require(min(w,h)>gap*2 and all(v.is_integer() for v in [x,y,w,h]),'invalid slot or inset')
    width,height=xy(slot.getparent(),('width','height'))
    require(x>=0 and y>=0 and x+w<=width and y+h<=height,'slot outside canvas')
    static(art)
    root=art.getroot()
    require(root.tag==SVG+'svg' and not any(root.get(k) for k in ('x','y','transform','style')),
            'inspect artwork viewport')
    aw,ah=xy(root,('width','height'))
    if root.get('viewBox'):
        _,_,vw,vh=map(float,root.get('viewBox').replace(',',' ').split())
        require(0<vw<1e6 and 0<vh<1e6,'invalid viewBox')
        if 'width' in root.attrib or 'height' in root.attrib:
            require(min(aw,ah)>0 and math.isclose(aw*vh,ah*vw,rel_tol=1e-7),'viewport ratio conflict')
        aw,ah=vw,vh
    require(min(aw,ah)>0,'missing intrinsic dimensions')
    scale=min((w-2*gap)/aw,(h-2*gap)/ah)
    tw,th=scale*aw,scale*ah
    require(min(tw,th)>=2,'too small to resolve')
    fitted=[x+(w-tw)/2,y+(h-th)/2,tw,th]
    for attr,value in zip(('x','y','width','height'),fitted):
        slot.set(attr,format(value,'.12g'))
    slot.set('preserveAspectRatio','xMidYMid meet')
    return dict(slot=[x,y,w,h],natural=[aw,ah],inset=gap,viewport=fitted)


def inspect(final,png,hits,render):
    with Image.open(png) as image:
        full=image.convert('RGB')
    for item in hits:
        if 'contain' not in item:
            continue
        note=item['contain']
        copy=deepcopy(final)
        obj=lookup(copy,item['id'])
        kept=deepcopy(obj)
        parent=obj.getparent()
        x,y,w,h=xy(obj,('x','y','width','height'))
        require(obj.tag==SVG+'svg' and parent==copy.getroot() and
                all(abs(a-b)<1e-6 for a,b in zip([x,y,w,h],note['viewport'])), 'changed asset geometry')
        parent.remove(obj)
        background=raster(copy,render)
        area=(math.floor(x),math.floor(y),math.ceil(x+w),math.ceil(y+h))
        colors=background.crop(area).getcolors(1)
        require(colors and colors[0][1][3]==255,'asset on non-flat or overlapping area')
        diff=ImageChops.difference(full,background.convert('RGB'))
        ink=diff.getbbox()
        require(ink and max(hi for _,hi in diff.getextrema())>=48,'invisible asset')
        left,top,width,height=note['slot']
        margin=note['inset']
        require(ink[0]>=left+margin and ink[1]>=top+margin and
                ink[2]<=left+width-margin and ink[3]<=top+height-margin,'art outside inset')
        # Moving it to the front must not uncover hidden geometry.
        parent.append(kept)
        require(not ImageChops.difference(full,raster(copy,render).convert('RGB')).getbbox(),
                'obscured artwork')
        note['actual']=ink
