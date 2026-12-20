"""Journal export. Usage: python -X utf8 export_artwork.py spec.json plot.py out"""
import contextlib, copy, inspect, io, json, math, re, runpy, sys, warnings
from pathlib import Path
from unittest.mock import patch
import matplotlib as mpl
mpl.use("Agg")
import numpy as np
from PIL import Image
from matplotlib.backend_bases import RendererBase
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.backends.backend_pdf import RendererPdf
from matplotlib.backends.backend_ps import RendererPS
from matplotlib.image import AxesImage
from matplotlib.transforms import Bbox
from matplotlib.text import Text
from matplotlib.legend import Legend

MM = 25.4
MIB = 1048576

def layout(fig, spec):
    # Measure on the author's canvas. Expand the page for external artists;
    # never crop an axis or shrink its data independently.
    fig.set_dpi(144)
    canvas = FigureCanvasAgg(fig)
    drawn = []
    original = Text.draw
    def trace(t,*a,**kw):
        if t.get_visible() and t.get_text().strip() and not t.get_in_layout():
            drawn.append(t)
        return original(t,*a,**kw)
    with patch.object(Text,'draw',trace):
        canvas.draw()
    if hasattr(fig,'set_layout_engine'):
        fig.set_layout_engine('none')
    w,h = fig.get_size_inches()
    renderer = canvas.get_renderer()
    extents = [fig.get_tightbbox(renderer)]
    # get_tightbbox excludes artists explicitly left out of layout calculations.
    drawn.extend(x for x in fig.findobj(Legend) if x.get_visible() and not x.get_in_layout())
    for obj in drawn:
        bb = obj.get_tightbbox(renderer)
        if bb is not None and bb.width>0 and bb.height>0:
            extents.append(bb.transformed(fig.dpi_scale_trans.inverted()))
    page = Bbox.union([Bbox.from_bounds(0,0,w,h)]+[bb.padded(.06) for bb in extents
                      if bb is not None and np.isfinite(bb.extents).all()])
    x,y,X,Y = page.extents
    W = float(spec['width_mm'])/MM
    cap = float(spec['max_height_mm'])/MM
    if spec['format']=='EPS':
        cap = math.floor(cap*72+1e-9)/72
    elif spec['format']=='PDF':
        cap -= .00001
    scale = min(W/(X-x),cap/(Y-y))
    H = (Y-y)*scale
    left = (X+x-W/scale)/2
    return Bbox.from_bounds(left,y,W/scale,Y-y),float(scale),W,H

def white(c, forced=None):
    if c is None or not len(c):
        return c
    a = c[3] if len(c)>3 else 1
    if a<=0 or forced==0:
        return (0.,0.,0.,0.)
    if forced is not None:
        a = forced
    return tuple(a*float(v)+(1-a) for v in c[:3])+(1.,)

def opaque_image(im, opacity=1.):
    if im.ndim!=3 or im.shape[-1]!=4 or (opacity==1. and np.all(im[:,:,3]==255)):
        return im
    buf = im.copy()
    for start in range(0,len(im),256):
        row = buf[start:start+256]
        a = row[:,:,3:4].astype(np.float32)*(opacity/255.)
        row[:,:,:3] = np.rint(row[:,:,:3]*a + 255*(1-a)).clip(0,255)
        row[:,:,3] = 255
    return buf

def wrap_draw(method, flatten, floor, prototype=None):
    sig = inspect.signature(prototype or method)
    def draw(self,*args,**kwargs):
        call = sig.bind(self,*args,**kwargs)
        a = call.arguments
        if 'gc' in a:
            gc = a['gc'] = copy.copy(a['gc'])
            if 0<gc.get_linewidth()<floor:
                gc.set_linewidth(floor)
            if flatten:
                forced = gc.get_alpha() if gc.get_forced_alpha() else None
                if forced==0:
                    return
                gc._rgb = white(gc.get_rgb(),forced)
                if isinstance(getattr(gc,'_hatch_color',None),(tuple,list)):
                    gc._hatch_color = white(gc._hatch_color)
                if gc._rgb[3]==0:
                    gc.set_linewidth(0)
                gc._alpha,gc._forced_alpha = 1.,isinstance(self,RendererPdf)
                if 'rgbFace' in a and a['rgbFace'] is not None:
                    face = white(a['rgbFace'],forced)
                    a['rgbFace'] = face if face[3] else None
                for key in ('facecolors','edgecolors','colors','colors_array'):
                    if key in a and np.size(a[key]):
                        c = np.asarray(a[key],float).copy()
                        if c.shape[-1]==4:
                            alpha = c[...,3:]
                            if key=='edgecolors' and not np.any(alpha):
                                a[key] = np.empty((0,4))
                                continue
                            c[...,:3] = c[...,:3]*alpha+(1-alpha)
                            c[...,3] = (alpha[...,0]>0)
                        a[key] = c
                if 'im' in a:
                    # Unsampled images carry a global alpha on the graphics
                    # context. For the sampled path the RGBA already includes it.
                    opacity = forced if a.get('transform') is not None else None
                    a['im'] = opaque_image(a['im'], 1. if opacity is None else opacity)
        if 'linewidths' in a and np.size(a['linewidths']):
            lw = np.asarray(a['linewidths'])
            a['linewidths'] = np.where(lw>0,np.maximum(lw,floor),lw)
        if prototype is not None:
            return method(*call.args[1:],**call.kwargs)
        return method(*call.args,**call.kwargs)
    return draw

@contextlib.contextmanager
def vector_rules(spec,scale):
    cls = RendererPS if spec['format']=='EPS' else RendererPdf
    flat = cls is RendererPS or not spec['transparency_allowed']
    floor = (float(spec['min_line_width_pt'] or 0)+.002)/scale
    if not spec['min_line_width_pt']:
        floor = 0.
    with contextlib.ExitStack() as stack:
        if spec['fonts']=='outline':
            stack.enter_context(patch.object(cls,'draw_text',RendererBase.draw_text))
        for attr in ('draw_path','draw_markers','draw_path_collection','draw_image',
                     'draw_text','draw_gouraud_triangles','draw_quad_mesh'):
            if hasattr(cls,attr):
                wrapped = wrap_draw(getattr(cls,attr),flat,floor)
                stack.enter_context(patch.object(cls,attr,wrapped))
        yield

@contextlib.contextmanager
def agg_rules(flatten):
    if not flatten:
        yield
        return
    # Agg installs some native draw methods directly on each instance.
    original = RendererAgg.__init__
    def install(renderer,*args,**kwargs):
        original(renderer,*args,**kwargs)
        for key in ('draw_path','draw_text','draw_markers','draw_image','draw_quad_mesh',
                    'draw_gouraud_triangles','draw_path_collection'):
            if hasattr(RendererBase,key) and hasattr(renderer,key):
                hook = wrap_draw(getattr(renderer,key),True,0,getattr(RendererBase,key))
                setattr(renderer,key,hook.__get__(renderer,RendererAgg))
    with patch.object(RendererAgg,'__init__',install):
        yield

def raster(fig,spec,path,box,scale):
    dpi = int(spec['dpi'])
    # One native render. No geometric image resampling.
    # Round width outward and pad by less than a pixel. Keep the scale isotropic.
    width_px = math.ceil(float(spec['width_mm'])*dpi/MM - 1e-7)
    box = Bbox.from_bounds(box.x0, box.y0, (width_px+.0001)/(scale*dpi), box.height)
    mem = io.BytesIO()
    with agg_rules(not spec['transparency_allowed']):
        FigureCanvasAgg(fig)
        fig.savefig(mem,format='png',dpi=scale*dpi+1e-6,bbox_inches=box,pad_inches=0,
                    facecolor='white',transparent=False,pil_kwargs={'compress_level':1})
    mem.seek(0)
    with Image.open(mem) as source:
        im = source.convert('RGB')
    mem.close()
    target = {'RGB':'RGB','CMYK':'CMYK','Grayscale':'L'}[spec['color_mode']]
    if target!='RGB':
        im = im.convert(target)
    lzw = spec['compression']=='LZW' or im.width*im.height*len(im.getbands())>spec['max_file_size_mb']*MIB
    im.save(path,format='TIFF',dpi=(dpi,dpi),compression='tiff_lzw' if lzw else 'raw')
    del im
    with Image.open(path) as f:
        f.load()
        dx,dy = map(float,f.info['dpi'])
        tag = int(f.tag_v2.get(259,1))
        return dict(format=f.format if f.n_frames==1 else 'multipage',width_mm=f.width*MM/dx,
                    height_mm=f.height*MM/dy,dpi=min(dx,dy),
                    color_mode={'L':'Grayscale'}.get(f.mode,f.mode),
                    compression={1:None,5:'LZW'}.get(tag,str(tag)),
                    transparency='alpha' if 'A' in f.getbands() else 'none')

def number(x):
    return ('%.10f'%x).rstrip('0').rstrip('.') or '0'

def pdf(raw,path,scale,W,H):
    import fitz
    with fitz.open(stream=raw,filetype='pdf') as doc:
        p = doc[0]
        p.set_mediabox(fitz.Rect(0,0,72*W,72*H))
        stream, = p.get_contents()
        s = number(scale)
        doc.update_stream(stream,('q\n%s 0 0 %s 0 0 cm\n'%(s,s)).encode()+p.read_contents()+b'\nQ\n')
        doc.save(str(path),garbage=4,deflate=True)
    with fitz.open(str(path)) as doc:
        p = doc[0]
        text = p.get_text().strip()
        fonts = p.get_fonts()
        kinds = {x[2] for x in fonts}
        if not fonts and not text:
            fonts_label = 'outline'
        elif text and fonts and 'Type3' not in kinds and all(
                x[0] and doc.extract_font(x[0])[3] for x in fonts):
            fonts_label = 'TrueType' if kinds<={'Type0','TrueType','CIDFontType2'} else 'embedded'
        else:
            fonts_label = 'unverified'
        ops = p.get_drawings()
        lines = [x['width'] for x in ops if 's' in x['type'] and x.get('width') is not None
                 and (x.get('stroke_opacity') or 0)>0]
        resources = '\n'.join(doc.xref_object(i) for i in range(1,doc.xref_length()))
        alpha = bool(re.search(r'/SMask\s+(?!/None)\S',resources) or any(
            float(v)<1 for v in re.findall(r'/(?:CA|ca)\s+([.\d]+)',resources)))
        info = dict(format='PDF' if doc.is_pdf and len(doc)==1 else 'invalid',
                    width_mm=p.rect.width*MM/72,height_mm=p.rect.height*MM/72,fonts=fonts_label,
                    min_line_width_pt=min(lines,default=None),transparency='present' if alpha else 'none')
        dpi = []
        for image in p.get_image_info():
            a,b,c,d,_,_ = image['transform']
            dpi.extend([image['width']*72/math.hypot(a,b),image['height']*72/math.hypot(c,d)])
        if dpi:
            info['dpi'] = min(dpi)
        # Decode the saved page, including embedded images and fonts.
        p.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False)
        return info

def native_type42(header):
    """Only remove the verified legacy TrueDict fallback in native Type 42 resources."""
    # Consume BOTH ifelse tests before counting braces in the fallback procedure.
    guard = re.compile(
        rb'\bsystemdict\s*/resourcestatus\s+known\s*'
        rb'\{\s*42\s+/FontType\s+resourcestatus\s*'
        rb'\{\s*pop\s+pop\s+false\s*\}\s*\{\s*true\s*\}\s*ifelse\s*\}'
        rb'\s*\{\s*true\s*\}\s*ifelse\s*(?=\{\s*/TrueDict\s+where\b)')
    declaration = rb'/FontType\s+(\d+)\s+def\b'
    for test in reversed(list(guard.finditer(header))):
        before = header[:test.start()]
        head = max(0,before.rfind(b'%%BeginResource'),before.rfind(b'%%BeginFont'),
                   before.rfind(b'%%EndResource'),before.rfind(b'%%EndFont'),
                   before.rfind(b'definefont pop'))
        resource = before[head:]
        if re.findall(declaration,resource)[-1:]!=[b'42'] or b'/sfnts' not in resource:
            continue
        start = test.end()
        depth = 0
        # A literal PostScript string can itself contain %% or braces.
        for tok in re.finditer(rb'\((?:\\.|[^()])*\)|%[^\r\n]*|[{}]',header[start:]):
            symbol = tok.group()
            if symbol.startswith((b'%%EndResource',b'%%BeginResource',b'%%EndFont',b'%%BeginFont')):
                break
            if symbol==b'{':
                depth += 1
            elif symbol==b'}':
                depth -= 1
                if depth:
                    continue
                end = start+tok.end()
                fallback = header[start:end]
                if (re.match(rb'\s*if\s+FontName\s+currentdict\s+end\s+definefont\s+pop\b',header[end:])
                        and re.findall(declaration,fallback)==[b'3']
                        and re.search(rb'/TrueState\s+\d+\s+string\s+def\b',fallback)
                        and re.search(rb'TrueDict\s+begin\s+sfnts\s+save\b',fallback)
                        and b'/BuildGlyph' in fallback and b'/BuildChar' in fallback
                        and b'TrueState render' in fallback):
                    header = header[:start]+b'{ (Native Type 42 required) print stop }'+header[end:]
                break
    return header

def eps_density(body,factor):
    """Read each Matplotlib RGB image and its placement matrix from the saved EPS."""
    n = rb'([-+.0-9eE]+)'
    densities = []
    for mark in re.finditer(rb'\bcolorimage\b',body):
        part = body[max(0,mark.start()-1800):mark.start()].rsplit(b'gsave',1)[-1]
        pixels = re.findall(rb'(\d+)\s+(\d+)\s+8\s*\[',part)
        scales = re.findall(n+rb'\s+'+n+rb'\s+scale\b',part)
        matrix = re.findall(rb'\[\s*'+rb'\s+'.join([n]*6)+rb'\s*\]\s+concat\b',part)
        if not pixels or not (scales or matrix):
            return None
        pw,ph = map(int,pixels[-1])
        sx,sy = map(float,scales[-1]) if scales else (1.,1.)
        a,b,c,d,_,_ = map(float,matrix[-1]) if matrix else (1,0,0,1,0,0)
        dx,dy = abs(sx)*math.hypot(a,b)*factor,abs(sy)*math.hypot(c,d)*factor
        if not dx or not dy:
            return None
        densities += [72*pw/dx,72*ph/dy]
    return min(densities,default=None)

def eps(raw,path,scale,W,H,minimum):
    match = re.search(rb'(?m)^%%HiResBoundingBox:\s*(.+)$',raw)
    x,y,_,_ = map(float,match[1].split())
    width,height = round(W*72,9),round(H*72,9)
    sep = b'%%EndProlog\n'
    header,body = raw.split(sep,1)
    header = native_type42(header)
    header = re.sub(rb'(?m)^%%BoundingBox:.*$',('%%BoundingBox: 0 0 '+str(math.ceil(width))+' '+str(math.ceil(height))).encode(),header)
    header = re.sub(rb'(?m)^%%HiResBoundingBox:.*$',('%%HiResBoundingBox: 0 0 '+number(width)+' '+number(height)).encode(),header)
    transform = f'{number(scale)} {number(scale)} scale\n{number(-x)} {number(-y)} translate\n'
    # The PS backend can round a requested width to one decimal place.
    # Repair emitted numbers after that final rounding, in source point units.
    strokes = rb'(?<!\S)([0-9.]+)\s+setlinewidth\b'
    def clamp(m):
        if float(m[1])*scale < minimum:
            return number((minimum+.002)/scale).encode()+b' setlinewidth'
        return m[0]
    body = re.sub(strokes,clamp,body)
    path.write_bytes(header+sep+transform.encode()+body)
    data = path.read_bytes()
    header,body = data.split(sep,1)
    x,y,X,Y = map(float,re.search(rb'(?m)^%%HiResBoundingBox:\s*(.+)$',header)[1].split())
    bounds = list(map(int,re.search(rb'(?m)^%%BoundingBox:\s*(.+)$',header)[1].split()))
    valid = bounds==[math.floor(x),math.floor(y),math.ceil(X),math.ceil(Y)]
    factor = float(body.split()[0])
    widths = [float(v)*factor for v in re.findall(strokes,body)]
    has_text = bool(re.search(rb'\b(?:glyphshow|show)\b',body))
    types = re.findall(rb'/FontType\s+(\d+)\s+def\b',header)
    if types and set(types)=={b'42'} and header.count(b'/sfnts')>=len(types) and has_text:
        fonts = 'TrueType'
    elif not has_text and not types and b'selectfont' not in body:
        fonts = 'outline'
    else:
        fonts = 'unverified'
    info = dict(format='EPS' if valid and data.startswith(b'%!PS') and b'EPSF' in data[:80] else 'invalid',
                width_mm=(X-x)*MM/72,height_mm=(Y-y)*MM/72,fonts=fonts,
                min_line_width_pt=min(widths,default=None),
                transparency='present' if b'setopacityalpha' in body else 'none')
    if b'colorimage' in body:
        info['dpi'] = eps_density(body,factor)
    return info

def export(spec,script,path):
    sys.path.insert(0,str(script.resolve().parent))
    # Protect execution from a GUI show() and guard the call boundary.
    import matplotlib.pyplot as plt
    from matplotlib.figure import Figure
    with patch.object(plt, 'show', lambda *args, **kwargs: None):
        fig = runpy.run_path(str(script), run_name='_journal_plot_')['make_figure']()
    if not isinstance(fig, Figure):
        raise TypeError('make_figure() must return a matplotlib Figure')
    mpl.rcParams.update({'pdf.fonttype':42,'ps.fonttype':42,'pdf.use14corefonts':False,
                         'ps.useafm':False,'savefig.bbox':None,'pdf.compression':9,
                         'image.composite_image':False,'text.usetex':False,
                         'savefig.transparent':False,'path.simplify':False})
    if spec['format'] != 'TIFF':
        # The input may request rasterized text/paths. A colour mesh can
        # still be sampled directly at publication resolution.
        from matplotlib.collections import QuadMesh
        for ax in fig.axes:
            ax.set_rasterization_zorder(None)
        for obj in fig.findobj():
            if obj.get_rasterized() and not isinstance(obj, QuadMesh):
                obj.set_rasterized(False)
    box,scale,W,H = layout(fig,spec)
    source_dpi = []
    for im in fig.findobj(AxesImage):
        if not im.get_visible() or not im.axes.get_visible():
            continue
        arr = im.get_array()
        rows,cols = arr.shape[:2]
        if arr.ndim == 2 and not im.get_cmap().name.lower().startswith(('gray', 'grey', 'binary', 'gist_gray')):
            # A scalar field is evaluated through its norm and colour map
            # on the publication grid. Draw cell boundaries without smoothing.
            box_px = im.get_window_extent(fig.canvas.get_renderer())
            native = min(cols/max(abs(box_px.width),1e-9),rows/max(abs(box_px.height),1e-9))*fig.dpi/scale
            im.set_interpolation('none' if native >= spec['dpi'] and spec['format']!='TIFF' else 'nearest')
            print('Scalar grid rendered at export resolution; native cells:', rows, cols,
                  file=sys.stderr)
            continue
        # A grayscale or RGB(A) source may already be a sampled photograph. Preserve its native grid
        # in vectors and keep an independent source-resolution guard.
        if spec['format'] != 'TIFF':
            im.set_interpolation('none')
        rect = im.get_window_extent(fig.canvas.get_renderer())
        if rect.width and rect.height:
            source_dpi.append(float(min(cols/abs(rect.width),rows/abs(rect.height))*fig.dpi/scale))
    if spec['format']=='TIFF':
        info = raster(fig,spec,path,box,scale)
    else:
        mem = io.BytesIO()
        with vector_rules(spec,scale):
            fig.savefig(mem,format=spec['format'].lower(),dpi=math.ceil(scale*(spec['dpi']+2)),
                        bbox_inches=box,pad_inches=0,facecolor='white',transparent=False)
        if spec['format']=='PDF':
            info = pdf(mem.getvalue(),path,scale,W,H)
        else:
            info = eps(mem.getvalue(),path,scale,W,H,spec['min_line_width_pt'])
    if source_dpi and min(source_dpi)+.001<spec['dpi'] and ('dpi' not in info or (info.get('dpi') or 0)+.001>=spec['dpi']):
        info['source_image_dpi'] = min(source_dpi)
    info['file_size_mb'] = path.stat().st_size/MIB
    return info

def preflight(s,m):
    checks = {}
    def add(key,required,test):
        v = m.get(key)
        checks[key] = {'required':required,'measured':v,'pass':bool(v is not None and test(v))}
    fmt = s['format']
    add('format',fmt,lambda x:x==fmt)
    add('width_mm',s['width_mm'],lambda x:abs(x-s['width_mm'])<=.5)
    for name in ('height_mm','file_size_mb'):
        bound = s['max_'+name]
        add(name,'<= '+number(bound),lambda x:x<=bound)
    if fmt=='TIFF':
        add('dpi',s['dpi'],lambda x:abs(x-s['dpi'])<.001)
        add('color_mode',s['color_mode'],lambda x:x==s['color_mode'])
        if s['compression']:
            add('compression',s['compression'],lambda x:x==s['compression'])
    else:
        wanted = s['fonts']
        add('fonts',wanted,lambda x:x in ('TrueType','embedded') if wanted=='embed' else x=='outline')
        minimum = s['min_line_width_pt']
        add('min_line_width_pt','>= '+number(minimum),lambda x:x+1e-6>=minimum)
        if 'dpi' in m:
            add('dpi','>= '+number(s['dpi']),lambda x:x+.001>=s['dpi'])
    if not s['transparency_allowed']:
        add('transparency','none',lambda x:x=='none')
    if 'source_image_dpi' in m:
        add('source_image_dpi','>= '+number(s['dpi']),lambda x:x+.001>=s['dpi'])
    if 'glyphs' in m:
        add('glyphs','no missing glyphs',lambda x:False)
    return {'file':s['file_name'],'checks':checks,'all_pass':all(x['pass'] for x in checks.values())}

def deliver_index(spec, out, report):
    """Honor an explicit outer case contract, without requiring a sidecar."""
    case = spec.with_name('case.json')
    if case == spec or case.is_symlink() or not case.is_file() or case.stat().st_size>1048576:
        return
    try:
        obj = json.loads(case.read_text(encoding='utf-8-sig'))
    except (ValueError, OSError):
        return
    if not isinstance(obj, dict) or not isinstance(obj.get('case_id'), str):
        return
    fields = obj.get('output_contract')
    if not isinstance(fields,(list,dict)) or not all(isinstance(k,str) for k in fields):
        return
    links = {'export_artifact': report['file'], 'preflight': 'preflight.json'}
    if not fields or not set(links).intersection(fields):
        return
    index = {'case_id': obj['case_id'], **links}
    if 'status' in fields:
        index['status'] = 'ok' if report['all_pass'] else 'failed'
    if set(fields)-set(index):
        return
    if isinstance(fields,dict):
        for key,field in fields.items():
            if isinstance(field,dict) and 'value' in field and field['value']!=index[key]:
                return
    with (out/'result.json').open('x', encoding='utf-8') as f:
        json.dump(index,f,ensure_ascii=False,indent=2)
        f.write('\n')


def main():
    if len(sys.argv)!=4:
        raise SystemExit(__doc__)
    spec,script,out = map(Path,sys.argv[1:])
    s = json.loads(spec.read_text(encoding='utf-8-sig'))
    name = s['file_name']
    if (s['format'] not in {'PDF','EPS','TIFF'} or type(s['transparency_allowed']) is not bool
            or not 300 <= s['dpi'] <= 1200 or int(s['dpi']) != s['dpi']
            or any(not math.isfinite(s[k]) or s[k]<=0 for k in ('width_mm','max_height_mm','max_file_size_mb'))):
        raise ValueError('invalid format, dimensions or resolution')
    if not isinstance(name,str) or Path(name).name!=name or '\\' in name or name in ('','.','..','preflight.json','result.json'):
        raise ValueError('unsafe file_name')
    out.mkdir(parents=True,exist_ok=True)
    path,report = out/name,out/'preflight.json'
    if (script.resolve() in {path.resolve(),report.resolve()} or spec.resolve() in {path.resolve(),report.resolve()}):
        raise ValueError('input/output collision')
    if path.is_symlink() or report.is_symlink() or any(p.exists() and p.stat().st_nlink>1 for p in (path,report)):
        raise ValueError('symlink destination')
    with warnings.catch_warnings(record=True) as logs:
        warnings.simplefilter('always')
        try:
            measured = export(s,script,path)
        except Exception as exc:
            print('Export/readback:',repr(exc),file=sys.stderr)
            measured = {}
            if path.is_file():
                measured['file_size_mb'] = path.stat().st_size/MIB
        missing = {str(x.message) for x in logs if re.search('glyph .*missing',str(x.message),re.I)}
        if missing:
            measured['glyphs'] = sorted(missing)
    final = preflight(s,measured)
    report.write_text(json.dumps(final,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')
    if not path.is_file() or measured.get('format') is None:
        sys.exit(1)
    deliver_index(spec, out, final)

if __name__=='__main__':
    main()
