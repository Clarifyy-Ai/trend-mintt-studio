from PIL import ImageFont
from fontTools.ttLib import TTFont
N='/usr/share/fonts/truetype/noto/'
FONTS={'te':N+'NotoSansTelugu-Bold.ttf','te_r':N+'NotoSansTelugu-Regular.ttf','la':N+'NotoSans-Bold.ttf','la_r':N+'NotoSans-Regular.ttf',
       'mono':N+'NotoSansMono-Bold.ttf','sym':'/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'}
_cm={k:set(TTFont(v).getBestCmap().keys()) for k,v in FONTS.items() if k in('la','mono')}
_fc={}
def font(kind,size):
    k=(kind,size)
    if k not in _fc: _fc[k]=ImageFont.truetype(FONTS[kind],size,layout_engine=ImageFont.Layout.RAQM)
    return _fc[k]
def is_te(ch): o=ord(ch); return 0x0C00<=o<=0x0C7F or o in (0x200C,0x200D)
def runs(text,latin='la'):
    out=[];cur='';ck=None
    for ch in text:
        if is_te(ch): k='te'
        elif ch==' ' or ch in '.,:;!?()-': k=ck or latin
        elif ord(ch) in _cm[latin if latin in _cm else 'la']: k=latin
        else: k='sym'
        if k!=ck and cur: out.append((ck,cur)); cur=''
        ck=k; cur+=ch
    if cur: out.append((ck,cur))
    return out
def fk(kind,bold=True):
    if kind=='te': return 'te' if bold else 'te_r'
    if kind=='la': return 'la' if bold else 'la_r'
    return kind
def width(text,size,latin='la',bold=True):
    return sum(font(fk(k,bold),size).getlength(t) for k,t in runs(text,latin))
def draw(d,x,y,text,size,fill,latin='la',bold=True,stroke=0,stroke_fill=None):
    """draw at baseline y, left x. returns end x"""
    for k,t in runs(text,latin):
        f=font(fk(k,bold),size)
        d.text((x,y),t,font=f,fill=fill,anchor='ls',stroke_width=stroke,stroke_fill=stroke_fill)
        x+=f.getlength(t)
    return x
def wrap(text,size,maxw,latin='la'):
    words=text.split(' ');lines=[];cur=''
    for w in words:
        t=(cur+' '+w).strip()
        if cur and width(t,size,latin)>maxw: lines.append(cur); cur=w
        else: cur=t
    if cur: lines.append(cur)
    return lines
