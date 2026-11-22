import json, math, os, re, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
sys.path.insert(0, os.path.dirname(__file__))
import textlib as T

EP = '/workspace/trendmintt/Mystery/Episode_001_Jagannath_Temple'
SEG = EP + '/_build/edit/seg'
FPS = 30; W, H = 1920, 1080
NAVY = (12, 21, 36); BLACK = (6, 7, 9); GREEN = (155, 226, 45); WHITE = (244, 244, 238); GREY = (165, 174, 186)
RED = (220, 70, 58); AMBER = (238, 178, 60); STEEL = (120, 160, 205)
GRADE = "eq=saturation=0.86:contrast=1.04:brightness=-0.01,colorbalance=rs=-0.02:bs=0.045:bm=0.015,vignette=angle=0.45"
LOGO = '/workspace/trendmintt/brand/TMi_logo_white_transparent.png'

def load_scenes():
    return json.load(open(EP + '/scenes.json'))['scenes']

def fr(t): return int(round(t * FPS))

def build_plan():
    sc = load_scenes(); plan = []; cur = 0
    for i, s in enumerate(sc):
        f0 = fr(s['start']); f1 = fr(s['end'])
        if f0 > cur: plan.append({'id': 'GAP%03d' % i, 'kind': 'gap', 'f0': cur, 'n': f0 - cur}); 
        if f0 < cur: f0 = cur
        p = {'id': s['id'], 'kind': s['shot_type'], 'f0': f0, 'n': f1 - f0, 's': s, 'idx': i}
        tr = s['transition']
        p['fade_in'] = tr.startswith('dip')
        p['xfade'] = tr.startswith('cross') and i > 0 and fr(sc[i-1]['end']) == f0
        p['fade_out'] = i + 1 < len(sc) and sc[i+1]['transition'].startswith('dip')
        p['hardcut'] = tr.startswith('hard cut')
        plan.append(p); cur = f0 + p['n']
    return plan

def ease(t): return 0.5 - 0.5 * math.cos(math.pi * max(0, min(1, t)))

# ---------------- Ken Burns ----------------
def up_path(asset):
    a = asset.split(' (')[0].strip()
    b = os.path.basename(a); stem = os.path.splitext(b)[0]
    if '/ai/' in a: return EP + '/images/ai_up/' + stem + '.jpg'
    if 'real_licensed' in a: return EP + '/images/real_licensed_up/' + stem + '.jpg'
    return EP + '/' + a

def kb_spec(s):
    c = s['camera'].lower(); sp = {'z0': 1.0, 'z1': 1.10, 'cx0': .5, 'cx1': .5, 'cy0': .5, 'cy1': .5, 'inset': False}
    amp = 0.06 if 'very slow' in c or 'gentle' in c else 0.10
    if 'low-res' in c or 'inset' in c: sp['inset'] = True; amp = 0.05
    if 'zoom-out' in c: sp['z0'], sp['z1'] = 1 + amp, 1.0
    elif 'pan' in c:
        sp['z0'] = sp['z1'] = 1.12
        if 'pan left' in c and 'left to right' not in c: sp['cx0'], sp['cx1'] = 0.62, 0.38
        else: sp['cx0'], sp['cx1'] = 0.38, 0.62
    elif 'tilt up' in c:
        sp['z0'] = sp['z1'] = 1.12; sp['cy0'], sp['cy1'] = 0.68, 0.32
    else: sp['z0'], sp['z1'] = 1.0, 1 + amp
    if 'flag' in c or 'wheel' in c or 'crop on' in c:
        sp['z0'] = max(sp['z0'], 1.25); sp['z1'] = max(sp['z1'], sp['z0'] + 0.08) if 'zoom-out' not in c else sp['z1']
        sp['cy0'] = min(sp['cy0'], 0.25); sp['cy1'] = min(sp['cy1'], 0.22)
    if 'staircase' in c: sp['cy0'] = sp['cy1'] = 0.35; sp['z0'], sp['z1'] = 1.18, 1.26
    a = s['asset']
    if 'temple_shikhara_07' in a:   # scaffolding below ~50% of frame height: keep window in the top
        sp['cy0'] = min(sp['cy0'], 0.15) * (0.15 / 0.68 if sp['cy0'] > 0.15 else 1); sp['cy1'] = min(sp['cy1'], 0.02)
        if 'tilt' in c: sp['cy0'], sp['cy1'] = 0.15, 0.0
    if 'temple_2014_ccby' in a:     # scaffolding at right edge: keep window left
        sp['z0'] = max(sp['z0'], 1.25); sp['z1'] = max(sp['z1'], 1.25)
        sp['cx0'], sp['cx1'] = (0.0, 0.15) if sp['cx1'] > sp['cx0'] else (0.05, 0.05)
    return sp

_imgc = {}
def src_img(path, prescale=True):
    if path in _imgc: return _imgc[path]
    im = Image.open(path).convert('RGB'); sw, sh = im.size
    # cover window at z=1 and prescale so window width ~ 1.15*W
    if sw / sh > W / H: ww = sh * W / H
    else: ww = sw
    f = (W * 1.2) / ww
    if prescale and f < 1: im = im.resize((round(sw * f), round(sh * f)), Image.LANCZOS)
    _imgc.clear(); _imgc[path] = im
    return im

def kb_render(im, sp, t):
    sw, sh = im.size
    if sw / sh > W / H: bw, bh = sh * W / H, sh
    else: bw, bh = sw, sw * H / W
    e = ease(t)
    z = sp['z0'] + (sp['z1'] - sp['z0']) * e
    ww, wh = bw / z, bh / z
    cx = sp['cx0'] + (sp['cx1'] - sp['cx0']) * e; cy = sp['cy0'] + (sp['cy1'] - sp['cy0']) * e
    x0 = (sw - ww) * cx; y0 = (sh - wh) * cy
    return im.transform((W, H), Image.AFFINE, (ww / W, 0, x0, 0, wh / H, y0), resample=Image.BICUBIC)

_insetbg = {}
def inset_render(path, sp, t):
    im = src_img(path, prescale=False)
    if path not in _insetbg:
        bg = kb_render(im, {'z0':1,'z1':1,'cx0':.5,'cx1':.5,'cy0':.5,'cy1':.5}, 0).filter(ImageFilter.GaussianBlur(30))
        bg = ImageEnhance.Brightness(bg).enhance(0.35); _insetbg.clear(); _insetbg[path] = bg
    bg = _insetbg[path].copy()
    e = ease(t); z = sp['z0'] + (sp['z1'] - sp['z0']) * e
    sw, sh = im.size; s = (min(1500 / sw, 860 / sh) if W > H else min((W - 100) / sw, (H * 0.5) / sh)) * z
    tw, th = sw * s, sh * s
    fg = im.transform((int(tw), int(th)), Image.AFFINE, (1 / s, 0, 0, 0, 1 / s, 0), resample=Image.BICUBIC)
    x = (W - fg.width) // 2; y = (H - 120 - fg.height) // 2 + 10
    d = ImageDraw.Draw(bg); d.rectangle([x - 6, y - 6, x + fg.width + 5, y + fg.height + 5], outline=(190, 170, 120), width=3)
    bg.paste(fg, (x, y)); return bg

# ---------------- cards ----------------
LABEL_RE = re.compile(r'^[A-Z][A-Z ]+$')
def items_of(ost):
    out = []
    for line in ost.split('\n'):
        out += [x.strip() for x in line.split(' · ') if x.strip()]
    return out

def bg_for(s):
    a = s['asset'] or ''
    if s['id'] == 'S039': a = 'images/ai/S034.jpg (dimmed)'
    if not a or 'brand/' in a: return None
    p = up_path(a)
    if not os.path.exists(p): return None
    cx = 0.0 if 'temple_2014_ccby' in p else .5; zz = 1.25 if 'temple_2014_ccby' in p else 1.03
    im = kb_render(src_img(p), {'z0':zz,'z1':zz,'cx0':cx,'cx1':cx,'cy0':.5,'cy1':.5}, 0)
    if 'blurred' in a: im = im.filter(ImageFilter.GaussianBlur(16)); br = 0.32
    else: im = im.filter(ImageFilter.GaussianBlur(3)); br = 0.26
    im = ImageEnhance.Color(im).enhance(0.6); im = ImageEnhance.Brightness(im).enhance(br)
    return im

def layout_type(s):
    """returns list of blocks: dict(kind,text,size,color,words)"""
    its = items_of(s['on_screen_text'] or ''); blocks = []
    for k, it in enumerate(its):
        if LABEL_RE.match(it): blocks.append({'k': 'chip', 'text': it, 'size': 40, 'color': GREEN})
        elif re.fullmatch(r'\d{1,2}', it): blocks.append({'k': 'num', 'text': it, 'size': 150, 'color': GREEN})
        elif it.startswith('తీర్పు'): blocks.append({'k': 'verdict', 'text': it, 'size': 78, 'color': GREEN})
        else: blocks.append({'k': 'text', 'text': it, 'size': 74, 'color': WHITE})
    if s['id'] in ('S011',):
        for b in blocks: b['size'] = 110
        blocks[-1]['color'] = GREEN
    return blocks

def place_blocks(blocks, top=None, bottom=None, maxw=None):
    if top is None: top, bottom, maxw = (110, 840, 1640) if W > H else (330, 1220, W - 140)
    maxl = 2 if W > H else 4
    # wrap & size, compute lines with word positions (centered)
    lines = []
    for bi, b in enumerate(blocks):
        size = b['size']; latin = 'mono' if b['k'] == 'chip' else 'la'
        while True:
            ls = T.wrap(b['text'], size, maxw - (60 if b['k'] == 'verdict' else 0), latin)
            if len(ls) <= maxl or size <= 50: break
            size -= 4
        for l in ls: lines.append({'b': bi, 'text': l, 'size': size, 'latin': latin, 'color': b['color'], 'k': b['k']})
    gap = 26
    hs = [l['size'] * 1.45 for l in lines]
    tot = sum(hs) + gap * (len(set(l['b'] for l in lines)) - 1)
    y = top + (bottom - top - tot) / 2; prevb = None
    for l, h in zip(lines, hs):
        if prevb is not None and l['b'] != prevb: y += gap
        l['base'] = y + l['size'] * 1.12; y += h; prevb = l['b']
        words = l['text'].split(' ') if l['k'] in ('text', 'verdict') else [l['text']]
        wsp = T.width(' ', l['size'], l['latin'])
        ws = [T.width(w, l['size'], l['latin']) for w in words]
        lw = sum(ws) + wsp * (len(words) - 1); x = (W - lw) / 2
        l['words'] = []
        for w, wd in zip(words, ws): l['words'].append((x, w, wd)); x += wd + wsp
        l['x0'] = (W - lw) / 2; l['w'] = lw
    return lines

def reveal_times(nwords, dur, start=0.35):
    span = min(max(0.12 * nwords, 0.4), 0.45 * dur, 2.6)
    return [start + span * i / max(1, nwords) for i in range(nwords)]

def type_card_events(s):
    blocks = layout_type(s); lines = place_blocks(blocks)
    nw = sum(len(l['words']) for l in lines)
    return reveal_times(nw, s['end'] - s['start'])

def draw_lines(img, lines, t, times, cursor=True):
    d = ImageDraw.Draw(img); k = 0; last = None
    for l in lines:
        if l['k'] == 'verdict' and times and t >= times[k]:
            pad = 26; x0 = l['x0'] - pad - 10; y0 = l['base'] - l['size'] * 1.05 - 10
            d.rounded_rectangle([x0, y0, l['x0'] + l['w'] + pad + 10, l['base'] + l['size'] * 0.42 + 6], radius=10, outline=GREEN, width=5)
        if l['k'] == 'chip' and t >= times[k]:
            x0 = l['x0'] - 22; d.rounded_rectangle([x0, l['base'] - l['size'] - 12, l['x0'] + l['w'] + 22, l['base'] + 14], radius=8, outline=GREEN, width=3)
        for (x, w, wd) in l['words']:
            if t >= times[k]:
                T.draw(d, x, l['base'], w, l['size'], l['color'], l['latin']); last = (x + wd, l)
            k += 1
    if cursor and last and t < times[-1] + 0.6 and int(t * 4) % 2 == 0:
        x, l = last; d.rectangle([x + 10, l['base'] - l['size'] * 0.8, x + 10 + l['size'] * 0.42, l['base'] + 4], fill=GREEN)
    return img

def topband(img, s, t, size=54, extra=None):
    txt = (s['on_screen_text'] or '').replace('\n', ' · ')
    if extra is not None: txt = extra
    if not txt: return img, []
    words = txt.split(' '); times = reveal_times(len(words), s['end'] - s['start'], 0.3)
    ov = Image.new('RGBA', (W, H), (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
    for i in range(200): od.line([(0, i), (W, i)], fill=(5, 8, 14, int(200 * (1 - i / 200) ** 1.2)))
    img = Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB')
    d = ImageDraw.Draw(img); x = 90; y = 110
    for w, tt in zip(words, times):
        if t >= tt:
            col = GREEN if LABEL_RE.match(w) or w in ('HISTORICAL', 'ACCOUNT', 'SCIENTIFIC', 'FACT', 'THEORY', 'LEGEND', 'UNCONFIRMED') else WHITE
            x = T.draw(d, x, y, w, size, col) + T.width(' ', size)
    d.rectangle([90, 128, 170, 134], fill=GREEN)
    return img, times

# ---------- maps ----------
_region = None
def region():
    global _region
    if _region is None: _region = json.load(open(EP + '/_build/mapdata/region_clip.json'))
    return _region
VIEW_OD = (85.3, 20.2, 215.0); VIEW_PURI = (85.86, 19.80, 2600.0)
def proj(view, lon, lat):
    lon0, lat0, sc = view; return (W / 2 + (lon - lon0) * sc * math.cos(math.radians(lat0)), H / 2 - (lat - lat0) * sc)
_mapc = {}
def map_base(view, hi=False):
    key = (view, hi)
    if key in _mapc: return _mapc[key].copy()
    img = Image.new('RGB', (W, H), NAVY); d = ImageDraw.Draw(img)
    for y in range(H): d.line([(0, y), (W, y)], fill=(8, 14 + y * 6 // H, 28 + y * 10 // H))
    R = region()
    for ring in R['land']:
        pts = [proj(view, x, y) for x, y in ring]
        if len(pts) > 2: d.polygon(pts, fill=(44, 52, 62), outline=(92, 112, 132))
    for ring in R['odisha']:
        pts = [proj(view, x, y) for x, y in ring]
        d.polygon(pts, fill=(58, 70, 80) if not hi else (52, 76, 58))
        d.line(pts + [pts[0]], fill=(110, 140, 120) if not hi else GREEN, width=2 if not hi else 4)
    # redraw coastline over
    for ring in R['land']:
        pts = [proj(view, x, y) for x, y in ring]
        if len(pts) > 2: d.line(pts + [pts[0]], fill=(110, 135, 160), width=2)
    _mapc[key] = img; return img.copy()

def pin(d, x, y, t, col=GREEN, r=12):
    ph = (t * 1.2) % 1
    d.ellipse([x - r - 40 * ph, y - r - 40 * ph, x + r + 40 * ph, y + r + 40 * ph], outline=tuple(int(c * (1 - ph)) for c in col), width=3)
    d.ellipse([x - r, y - r, x + r, y + r], fill=col, outline=(10, 10, 10), width=2)

def label(d, x, y, txt, size, col=WHITE, anchor='l'):
    w = T.width(txt, size)
    if anchor == 'c': x -= w / 2
    T.draw(d, x, y, txt, size, col, stroke=3, stroke_fill=(8, 12, 20))

def cyclone(img, x, y, ang, r=70):
    d = ImageDraw.Draw(img)
    for arm in range(3):
        pts = []
        for i in range(40):
            a = ang + arm * 2 * math.pi / 3 + i * 0.09; rr = r * (0.15 + i / 40)
            pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
        d.line(pts, fill=(235, 235, 245), width=7)
    d.ellipse([x - 9, y - 9, x + 9, y + 9], fill=(30, 40, 60), outline=(235, 235, 245), width=3)

def map_frame(s, t, dur):
    sid = s['id']; tt = t / dur
    if sid in ('S067', 'S081'):
        img = map_base(VIEW_PURI); d = ImageDraw.Draw(img)
        x, y = proj(VIEW_PURI, 85.8181, 19.8048)
        ov = Image.new('RGBA', (W, H)); od = ImageDraw.Draw(ov); r = 250
        od.ellipse([x - r, y - r, x + r, y + r], fill=(220, 60, 50, 60), outline=(235, 70, 58, 255), width=6)
        ph = (t * 0.8) % 1; rr = r * ph
        od.ellipse([x - rr, y - rr, x + rr, y + rr], outline=(235, 70, 58, int(160 * (1 - ph))), width=3)
        img = Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB'); d = ImageDraw.Draw(img)
        pin(d, x, y, t); label(d, x - 40, y + 300, 'Red Zone', 46, (240, 90, 80), 'c')
        lx, ly = proj(VIEW_PURI, 86.12, 19.62); label(d, lx, ly, 'బంగాళాఖాతం', 46, GREY, 'c')
        label(d, x - 330, y + 15, 'పూరీ', 52)
        img, _ = topband(img, s, t); return img
    hi = sid == 'S033'
    img = map_base(VIEW_OD, hi); d = ImageDraw.Draw(img)
    px, py = proj(VIEW_OD, 85.83, 19.81)
    if sid == 'S071':
        _, ly = proj(VIEW_OD, 85, 19.8); prog = ease(min(1, t / 1.6))
        for x in range(0, int(W * prog), 40): d.line([(x, ly), (x + 22, ly)], fill=GREEN, width=3)
        label(d, 1560, ly - 18, '19.8° N', 50, GREEN)
    if sid == 'S040':
        sx, sy = proj(VIEW_OD, 89.0, 17.9); e = ease(tt)
        cyclone(img, sx + (px - sx) * e, sy + (py - sy) * e, -t * 3.0, 80)
    if sid == 'S087': cyclone(img, px + 10, py + 10, -t * 3.0, 80)
    d = ImageDraw.Draw(img)
    pin(d, px, py, t)
    if sid == 'S016':
        labs = [(lambda: label(d, px - 175, py + 18, 'పూరీ', 58)), (lambda: label(d, *proj(VIEW_OD, 83.9, 20.6), 'ఒడిశా', 66, (210, 220, 200), 'c')),
                (lambda: label(d, *proj(VIEW_OD, 87.9, 18.9), 'బంగాళాఖాతం', 58, GREY, 'c'))]
        for i, f in enumerate(labs):
            if t >= 0.5 + i * 1.1: f()
        return img
    label(d, px - 160, py + 18, 'పూరీ', 52)
    label(d, *proj(VIEW_OD, 87.9, 18.9), 'బంగాళాఖాతం', 50, GREY, 'c')
    if hi: label(d, *proj(VIEW_OD, 83.9, 20.6), 'ఒడిశా', 62, GREEN, 'c')
    img, _ = topband(img, s, t); return img

# ---------- diagrams ----------
def diag_frame(s, t, dur):
    sid = s['id']; tt = t / dur
    bg = bg_for(s)
    img = bg.copy() if bg is not None else Image.new('RGB', (W, H), BLACK)
    if sid == 'S041':
        d = ImageDraw.Draw(img); base = 760
        def pennant(x, L, label_txt, show):
            if not show: return
            d.line([(x, base), (x, base - 520)], fill=(200, 200, 200), width=6)
            sc = 38; ln = L * sc; hh = L * sc * 0.28; wob = 12 * math.sin(t * 5 + x)
            d.polygon([(x, base - 520), (x + ln, base - 520 + hh / 2 + wob), (x, base - 520 + hh)], fill=(205, 40, 40))
            label(d, x - 10, base + 70, label_txt, 54)
        pennant(260, 15, '15 అడుగులు', t > 0.4)
        if t > 1.4: label(d, 1110, 420, '→', 110, GREEN)
        pennant(1330, 4, '4 అడుగులు', t > 1.8)
        d.text((W - 60, 1040), 'graphic · to scale (length)', font=T.font('mono', 22), fill=GREY, anchor='rs') if False else None
        return img
    if sid == 'S072':
        img = Image.new('RGB', (W, H), BLACK); d = ImageDraw.Draw(img)
        for y in range(0, 800): d.line([(0, y), (W, y)], fill=(10, 18 + y // 40, 34 + y // 25))
        d.rectangle([0, 800, W, H], fill=(22, 26, 30)); d.line([(0, 800), (W, 800)], fill=GREY, width=3)
        cx, cy, R = W / 2, 800, 600
        for a in range(0, 181, 3):
            if a % 6 == 0: d.arc([cx - R, cy - R, cx + R, cy + R], 180 + a, 180 + a + 3, fill=(90, 100, 120), width=3)
        el = 25 + 65 * ease(min(1, tt / 0.8))
        a = math.radians(el); sx, sy = cx - R * math.cos(a), cy - R * math.sin(a)
        d.ellipse([sx - 34, sy - 34, sx + 34, sy + 34], fill=(255, 200, 60))
        d.rectangle([cx - 14, 800 - 230, cx + 14, 800], fill=(200, 200, 200))
        sh = 230 / math.tan(a) if el < 89.5 else 0
        d.polygon([(cx + 14, 800), (cx + 14 + sh, 800 + 8), (cx + 14 + sh, 800 + 16), (cx + 14, 812)], fill=(70, 70, 75))
        label(d, cx + 40, 790 - 230, '90°' if el > 89 else '%d°' % el, 46, GREEN)
        img, _ = topband(img, s, t); return img
    if sid == 'S074':
        d = ImageDraw.Draw(img); cx, cy, S = 1300, 560, 520
        d.rectangle([cx - S / 2, cy - S / 2, cx + S / 2, cy + S / 2], outline=(200, 190, 160), width=6)
        d.rectangle([cx - S / 2 + 60, cy - S / 2 + 60, cx + S / 2 - 60, cy + S / 2 - 60], outline=(120, 115, 100), width=3)
        ang = math.radians(-160 + 140 * ease(tt)); L = 170
        ov = Image.new('RGBA', (W, H)); od = ImageDraw.Draw(ov)
        od.rectangle([cx - S / 2 + 3, cy - S / 2 + 3, cx + S / 2 - 3, cy + S / 2 - 3], fill=(150, 140, 115, 150))
        p1 = (cx + 34 * math.cos(ang + 1.57), cy + 34 * math.sin(ang + 1.57)); p2 = (cx + 34 * math.cos(ang - 1.57), cy + 34 * math.sin(ang - 1.57))
        tip = (cx + (L + 34) * math.cos(ang), cy + (L + 34) * math.sin(ang))
        od.polygon([p1, tip, p2], fill=(10, 10, 14, 235))
        img = Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB'); d = ImageDraw.Draw(img)
        d.ellipse([cx - 40, cy - 40, cx + 40, cy + 40], fill=(210, 200, 170))
        label(d, cx, cy + S / 2 + 70, 'పైనుంచి చూస్తే (సూచనాత్మకం)', 36, GREY, 'c')
        img, _ = topband(img, s, t); return img
    if sid == 'S078':
        d = ImageDraw.Draw(img); cx, cy = W / 2, 560
        d.ellipse([cx - 300, cy - 300, cx + 300, cy + 300], fill=(60, 38, 28), outline=(150, 90, 50), width=6)
        pos = [(cx, cy)] + [(cx + 190 * math.cos(math.radians(i * 45 - 90)), cy + 190 * math.sin(math.radians(i * 45 - 90))) for i in range(8)]
        for i, (x, y) in enumerate(pos):
            if t > 0.4 + i * 0.25:
                d.ellipse([x - 72, y - 72, x + 72, y + 72], fill=(170, 92, 52), outline=(225, 150, 95), width=4)
                d.ellipse([x - 34, y - 34, x + 34, y + 34], fill=(90, 48, 28))
        label(d, cx, cy + 370, 'సూచనాత్మక చిత్రం', 36, GREY, 'c')
        img, _ = topband(img, s, t); return img
    if sid == 'S086':
        img = Image.new('RGB', (W, H), BLACK); d = ImageDraw.Draw(img)
        tx, ground = 760, 900
        prof = [(tx - 170, ground), (tx - 165, 620), (tx - 140, 470), (tx - 95, 370), (tx - 45, 320), (tx - 20, 300), (tx - 20, 250), (tx + 20, 250), (tx + 20, 300), (tx + 45, 320), (tx + 95, 370), (tx + 140, 470), (tx + 165, 620), (tx + 170, ground)]
        for k, y0 in enumerate(range(140, 860, 70)):
            pts = []
            for x in range(80, 1840, 12):
                dx = x - tx; bump = 0
                if y0 > 230: bump = -90 * math.exp(-(dx / 260) ** 2) * (1 if y0 < 500 else 0.5)
                pts.append((x, y0 + bump))
            off = (t * 160 + k * 37) % 60
            for i in range(len(pts) - 1):
                if ((pts[i][0] + off) // 30) % 2 == 0: d.line([pts[i], pts[i + 1]], fill=(110, 170, 220), width=3)
        for j, (ex, ey, er) in enumerate([(tx + 330, 300, 60), (tx + 470, 420, 75), (tx + 300, 560, 55), (tx + 230, 200, 45)]):
            a0 = (t * 180 + j * 60) % 360
            d.arc([ex - er, ey - er, ex + er, ey + er], a0, a0 + 270, fill=GREEN, width=5)
        d.polygon(prof, fill=(48, 52, 60), outline=(120, 125, 135))
        d.ellipse([tx - 45, 160, tx + 45, 250], outline=(170, 170, 175), width=6); d.line([(tx, 250), (tx, 110)], fill=(170, 170, 175), width=5)
        flip = math.sin(t * 2.2) > 0
        d.polygon([(tx, 110), (tx + (90 if flip else -90), 125), (tx, 140)], fill=(210, 45, 45))
        label(d, tx + 520, 860, 'సూచనాత్మక చిత్రం', 34, GREY)
        img, _ = topband(img, s, t); return img
    return None

# ---------- scorecard ----------
COLS = [('CONFIRMED', 'నిర్ధారణ అయినవి', GREEN, ['S100', 'S101', 'S102']), ('NO BASIS', 'ఆధారం లేనివి', RED, ['S103', 'S104']),
        ('NOT CONFIRMED', 'నిర్ధారణ కానివి', AMBER, ['S105', 'S106']), ('STILL UNKNOWN', 'ఇంకా తెలియనివి', STEEL, ['S107'])]
def score_items(sc_by_id, sid):
    its = items_of(sc_by_id[sid]['on_screen_text'])
    its = [re.sub(r'^\+\s*', '', x) for x in its]
    if ':' in its[0]: its[0] = its[0].split(':', 1)[1].strip()
    return its
def score_frame(s, t, dur, sc_by_id):
    img = Image.new('RGB', (W, H), BLACK); d = ImageDraw.Draw(img)
    order = [x for c in COLS for x in c[3]]; cur = order.index(s['id'])
    cw = 440; x0 = (W - 4 * cw - 3 * 26) / 2
    for ci, (en, te, col, ids) in enumerate(COLS):
        if order.index(ids[0]) > cur: continue
        x = x0 + ci * (cw + 26)
        d.rectangle([x, 70, x + cw, 78], fill=col)
        d.text((x, 118), en, font=T.font('mono', 30), fill=col, anchor='ls')
        T.draw(d, x, 178, te, 44, WHITE)
        y = 250
        for sid in ids:
            if order.index(sid) > cur: break
            its = score_items(sc_by_id, sid); new = sid == s['id']
            times = reveal_times(len(its), dur, 0.35) if new else [-1] * len(its)
            for it, tt in zip(its, times):
                ls = T.wrap(it, 36, cw - 40)
                if t >= tt:
                    d.ellipse([x + 2, y - 24, x + 18, y - 8], fill=col)
                    for l in ls: T.draw(d, x + 34, y, l, 36, WHITE); y += 50
                else: y += 50 * len(ls)
                y += 14
    return img

# ---------- brand cards ----------
_logo = None
def logo():
    global _logo
    if _logo is None: _logo = Image.open(LOGO).convert('RGBA')
    return _logo
def brand_frame(s, t, dur):
    img = Image.new('RGB', (W, H), NAVY); lg = logo(); a = ease(min(1, t / 0.8))
    lw = 520 if s['id'] == 'S130' else 440; l2 = lg.resize((lw, round(lg.height * lw / lg.width)), Image.LANCZOS)
    al = l2.getchannel('A').point(lambda v: int(v * a)); l2.putalpha(al)
    y = 120 if s['id'] == 'S130' else 170
    img.paste(l2, ((W - lw) // 2, y), l2); d = ImageDraw.Draw(img); yb = y + l2.height + 80
    if t > 0.6:
        txt = 'Stories Beyond the Ordinary'; w = T.width(txt, 56)
        T.draw(d, (W - w) / 2, yb, txt, 56, WHITE)
    if s['id'] == 'S130':
        if t > 1.2:
            bw = 520; bx = (W - bw) / 2; by = yb + 50
            d.rounded_rectangle([bx, by, bx + bw, by + 92], radius=46, fill=GREEN)
            txt = 'SUBSCRIBE  ·  FOLLOW'; w = T.width(txt, 40); T.draw(d, (W - w) / 2, by + 62, txt, 40, (10, 16, 24))
        if t > 2.0:
            txt = 'Episode 002: కోణార్క్'; w = T.width(txt, 46); T.draw(d, (W - w) / 2, yb + 230, txt, 46, GREEN)
            txt = 'Photo credits in description'; w = T.width(txt, 30, bold=False); T.draw(d, (W - w) / 2, yb + 290, txt, 30, GREY, bold=False)
    else:
        pass
    return img

def title_frame(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK); d = ImageDraw.Draw(img)
    l1, l2, l3 = (s['on_screen_text'] or '').split('\n')[:3]
    words = [(l1, 120, WHITE, 'la', 440), (l2, 66, GREEN, 'la', 600), (l3, 36, GREY, 'mono', 700)]
    times = [0.2, 1.1, 1.9]
    for (txt, sz, col, lat, y), tt in zip(words, times):
        if t >= tt:
            n = len(txt) if lat == 'mono' else None
            w = T.width(txt, sz, lat); T.draw(d, (W - w) / 2, y, txt, sz, col, lat)
    d.rectangle([W / 2 - 60, 505, W / 2 + 60, 511], fill=GREEN)
    return img

DIAG = {'S041', 'S072', 'S074', 'S078', 'S086'}; MAPS = {'S016', 'S033', 'S040', 'S067', 'S071', 'S081', 'S087'}
SCORE = {'S100', 'S101', 'S102', 'S103', 'S104', 'S105', 'S106', 'S107'}
_cardcache = {}
def card_frame(s, k, n, sc_by_id):
    t = k / FPS; dur = n / FPS; sid = s['id']
    if sid == 'S015': return title_frame(s, t, dur)
    if sid in ('S126', 'S130'): return brand_frame(s, t, dur)
    if sid in MAPS: return map_frame(s, t, dur)
    if sid in DIAG: return diag_frame(s, t, dur)
    if sid in SCORE: return score_frame(s, t, dur, sc_by_id)
    if sid not in _cardcache:
        bg = bg_for(s); lines = place_blocks(layout_type(s))
        nw = sum(len(l['words']) for l in lines)
        _cardcache.clear(); _cardcache[sid] = (bg, lines, reveal_times(nw, dur))
    bg, lines, times = _cardcache[sid]
    img = bg.copy() if bg is not None else Image.new('RGB', (W, H), BLACK)
    return draw_lines(img, lines, t, times)

def card_events(s, n, sc_by_id):
    """typewriter click times (relative) for audio"""
    sid = s['id']; dur = n / FPS
    if sid == 'S015': return [0.2, 1.1, 1.9]
    if sid in ('S126', 'S130'): return []
    if sid == 'S016': return [0.5, 1.6, 2.7]
    if sid in SCORE: return reveal_times(len(score_items(sc_by_id, sid)), dur, 0.35)
    if sid in MAPS or sid in DIAG:
        txt = (s['on_screen_text'] or '').replace('\n', ' · ')
        return reveal_times(len(txt.split(' ')), dur, 0.3) if txt else []
    lines = place_blocks(layout_type(s)); nw = sum(len(l['words']) for l in lines)
    return reveal_times(nw, dur)
