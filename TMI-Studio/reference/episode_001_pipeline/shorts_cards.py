# Native 1080x1920 typography, diagrams and maps for Episode 001 Shorts.
import math, os
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
import render as R
import textlib as T

W, H = 1080, 1920
NAVY, BLACK, GREEN, WHITE, GREY = R.NAVY, R.BLACK, R.GREEN, R.WHITE, R.GREY
RED, AMBER, STEEL = R.RED, R.AMBER, R.STEEL

# keep titles and chips below the logo / section label, above subtitles
SAFE_TOP = 240
SAFE_BOT = 1360


def _dim_bg(asset, cx=0.5, cy=0.45, z=1.08, blur=8, br=0.28):
    if not asset:
        return Image.new('RGB', (W, H), BLACK)
    a = asset.split(' (')[0].strip()
    p = R.up_path(a)
    if not os.path.exists(p):
        return Image.new('RGB', (W, H), BLACK)
    im = R.kb_render(R.src_img(p), {'z0': z, 'z1': z, 'cx0': cx, 'cx1': cx, 'cy0': cy, 'cy1': cy}, 0)
    im = im.filter(ImageFilter.GaussianBlur(blur))
    im = ImageEnhance.Color(im).enhance(0.55)
    im = ImageEnhance.Brightness(im).enhance(br)
    return im


def _center(d, y, txt, size, col, latin='la', stroke=0):
    w = T.width(txt, size, latin)
    T.draw(d, (W - w) / 2, y, txt, size, col, latin, stroke=stroke, stroke_fill=(0, 0, 0))
    return y


def _wrap_center(d, y, txt, size, col, maxw=W - 140, gap=None, latin='la'):
    lines = T.wrap(txt, size, maxw, latin)
    if gap is None:
        gap = int(size * 1.45)
    for ln in lines:
        _center(d, y, ln, size, col, latin)
        y += gap
    return y


def _chip(d, cx, y, txt, size=36, col=GREEN, pad_x=22, pad_y=12):
    w = T.width(txt, size, 'mono')
    x0 = cx - w / 2 - pad_x
    y0 = y - size - pad_y
    x1 = cx + w / 2 + pad_x
    y1 = y + pad_y + 6
    d.rounded_rectangle([x0, y0, x1, y1], radius=10, outline=col, width=3)
    T.draw(d, cx - w / 2, y, txt, size, col, 'mono')
    return y1


def _rule(d, y, w=160, col=GREEN):
    d.rectangle([(W - w) / 2, y, (W + w) / 2, y + 6], fill=col)


def _topveil(img, y1=420):
    ov = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for i in range(y1):
        a = int(210 * (1 - i / y1) ** 1.15)
        od.line([(0, i), (W, i)], fill=(6, 8, 14, a))
    return Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB')

def _title_block(d, s, t, y=SAFE_TOP):
    """Reveal OST items as a vertical title stack. Returns y after the block."""
    items = R.items_of(s.get('on_screen_text') or '')
    if not items:
        return y
    # first item may be a label chip
    gap_start = y
    revealed = 0
    times = R.reveal_times(len(items), max(0.8, (s['end'] - s['start']) if s.get('end') else 4), 0.25)
    for i, it in enumerate(items):
        if t < times[i]:
            continue
        revealed += 1
        if R.LABEL_RE.match(it) or it in ('HISTORICAL ACCOUNT', 'SCIENTIFIC FACT', 'SCIENTIFIC THEORY',
                                          'STILL UNKNOWN', 'UNCONFIRMED CLAIM', 'LEGEND'):
            _chip(d, W / 2, y + 8, it, 34)
            y += 70
        elif it.startswith('తీర్పు'):
            y = _wrap_center(d, y + 10, it, 70, GREEN, maxw=W - 120)
            y += 10
        else:
            y = _wrap_center(d, y, it, 58, WHITE, maxw=W - 120)
            y += 8
    if revealed:
        _rule(d, gap_start - 36, 120)
    return y


# --------------- typographic cards ---------------
def card_s053(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    y = 620
    if t > 0.2:
        y = _wrap_center(d, y, 'సాధారణంగా', 64, GREY)
    if t > 0.55:
        y = _wrap_center(d, y + 20, 'ఆషాఢం రెండుసార్లు', 78, WHITE)
        y = _wrap_center(d, y + 8, 'వచ్చే సంవత్సరం', 78, WHITE)
    if t > 1.1:
        _rule(d, y + 28)
        _center(d, y + 90, '12–19 ఏళ్లకు ఒకసారి', 56, GREEN)
    return img


def card_s061(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    y = 680
    if t > 0.2:
        _center(d, y, '14 జూలై 2024', 92, WHITE)
    if t > 0.7:
        _rule(d, y + 40)
        _center(d, y + 130, 'మధ్యాహ్నం  1:28', 78, GREEN)
    return img


def card_s064(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    y = 520
    if t > 0.2:
        _center(d, y, 'బయటి గది', 64, GREY)
    if t > 0.5:
        # big 118 → 147
        left, right, arrow = '118', '147', '→'
        sz = 160
        aw = T.width(arrow, 90)
        lw, rw = T.width(left, sz), T.width(right, sz)
        gap = 36
        total = lw + gap + aw + gap + rw
        x = (W - total) / 2
        base = y + 200
        if t > 0.5:
            T.draw(d, x, base, left, sz, WHITE)
        if t > 0.9:
            T.draw(d, x + lw + gap, base - 20, arrow, 90, GREEN)
        if t > 1.2:
            T.draw(d, x + lw + gap + aw + gap, base, right, sz, GREEN)
        # captions under the numbers
        if t > 1.4:
            c1 = '1978 జాబితా'
            c2 = 'కమిటీ'
            T.draw(d, x + (lw - T.width(c1, 40)) / 2, base + 90, c1, 40, GREY)
            rx = x + lw + gap + aw + gap
            T.draw(d, rx + (rw - T.width(c2, 40)) / 2, base + 90, c2, 40, GREY)
    return img


def card_s066(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    y = 560
    if t > 0.2:
        _chip(d, W / 2, y, 'STATUS  ·  20 NOV 2026', 34)
    if t > 0.6:
        y = _wrap_center(d, y + 90, '20 నవంబర్ 2026 నాటికి', 62, WHITE)
    if t > 1.1:
        y = _wrap_center(d, y + 30, 'లెక్కింపు పూర్తయినట్టు', 70, WHITE)
        y = _wrap_center(d, y + 8, 'అధికారిక ప్రకటన లేదు', 70, GREEN)
    return img


def card_s073(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    # two date blocks
    boxes = [
        (0.35, 'మే 20', 'ప్రాంతం'),
        (1.0, 'జూలై', 'చివర'),
    ]
    ys = [620, 980]
    for (tt, a, b), y in zip(boxes, ys):
        if t < tt:
            continue
        d.rounded_rectangle([140, y - 90, W - 140, y + 140], radius=24, outline=GREEN, width=4)
        _center(d, y, a, 96, GREEN)
        _center(d, y + 100, b, 56, WHITE)
    return img


def card_verdict(s, t, dur, line, sub=None):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    y = 720
    if t > 0.2:
        _chip(d, W / 2, y - 80, 'తీర్పు', 40)
        y = _wrap_center(d, y, line, 74, GREEN, maxw=W - 140)
    if sub and t > 1.0:
        _wrap_center(d, y + 30, sub, 48, GREY, maxw=W - 160)
    return img


def card_s039(s, t, dur):
    bg = _dim_bg('images/ai/S034.jpg', cx=0.5, cy=0.45, z=1.1, blur=14, br=0.22)
    d = ImageDraw.Draw(bg)
    y = 680
    if t > 0.25:
        _chip(d, W / 2, y, 'HISTORICAL ACCOUNT', 36)
    if t > 0.8:
        _wrap_center(d, y + 80, 'ఇతర ఆధారాలతో నిర్ధారించడం కష్టం', 64, WHITE, maxw=W - 140)
    return bg


def card_claim(s, t, dur, asset, cx, title, subtitle=None):
    bg = _dim_bg(asset, cx=cx, cy=0.35, z=1.15, blur=10, br=0.26)
    d = ImageDraw.Draw(bg)
    # dark veil in the mid band
    ov = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rounded_rectangle([50, 560, W - 50, 1180], radius=28, fill=(6, 8, 14, 180))
    bg = Image.alpha_composite(bg.convert('RGBA'), ov).convert('RGB')
    d = ImageDraw.Draw(bg)
    y = 680
    if t > 0.2 and title:
        # first token may be a number chip like '1' or '3'
        items = R.items_of(s.get('on_screen_text') or '')
        if items and items[0] in ('1', '3', '4', '5'):
            _center(d, y - 40, items[0], 100, GREEN)
            y += 80
        y = _wrap_center(d, y, title, 70, WHITE, maxw=W - 160)
    if subtitle and t > 0.9:
        _wrap_center(d, y + 16, subtitle, 48, GREY, maxw=W - 180)
    return bg


# --------------- diagrams ---------------
def diag_s086(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    for y in range(0, H):
        d.line([(0, y), (W, y)], fill=(6, 8 + y // 80, 16 + y // 60))
    # title
    if t > 0.2:
        _chip(d, W / 2, 280, 'SCIENTIFIC THEORY', 34)
        _wrap_center(d, 340, 'పెద్ద వస్తువుల వెనుక గాలి సుడులు', 48, WHITE, maxw=W - 140)
    tx, ground = W / 2, 1280
    # wind streamlines
    for k, y0 in enumerate(range(480, 1260, 70)):
        pts = []
        for x in range(40, 1040, 10):
            dx = x - tx
            bump = 0
            if y0 > 560:
                bump = -110 * math.exp(-(dx / 180) ** 2) * (1 if y0 < 900 else 0.45)
            pts.append((x, y0 + bump))
        off = (t * 160 + k * 37) % 60
        for i in range(len(pts) - 1):
            if ((pts[i][0] + off) // 30) % 2 == 0:
                d.line([pts[i], pts[i + 1]], fill=(110, 170, 220), width=4)
    # vortices on the right (lee side)
    for j, (ex, ey, er) in enumerate([(tx + 230, 620, 70), (tx + 310, 780, 86), (tx + 200, 940, 62), (tx + 160, 540, 50)]):
        a0 = (t * 180 + j * 60) % 360
        d.arc([ex - er, ey - er, ex + er, ey + er], a0, a0 + 270, fill=GREEN, width=6)
    # tower profile (taller, centered)
    prof = [
        (tx - 130, ground), (tx - 126, 1000), (tx - 108, 860), (tx - 74, 740),
        (tx - 36, 680), (tx - 16, 650), (tx - 16, 600),
        (tx + 16, 600), (tx + 16, 650), (tx + 36, 680), (tx + 74, 740),
        (tx + 108, 860), (tx + 126, 1000), (tx + 130, ground),
    ]
    d.polygon(prof, fill=(48, 52, 60), outline=(140, 145, 155))
    # wheel + flag
    d.ellipse([tx - 40, 500, tx + 40, 600], outline=(190, 190, 196), width=7)
    d.line([(tx, 600), (tx, 430)], fill=(190, 190, 196), width=6)
    flip = math.sin(t * 2.2) > 0
    d.polygon([(tx, 430), (tx + (100 if flip else -100), 448), (tx, 468)], fill=(210, 45, 45))
    if t > 0.6:
        T.draw(d, W - 80 - T.width('సూచనాత్మక చిత్రం', 32), 1320, 'సూచనాత్మక చిత్రం', 32, GREY)
    return img


def diag_s072(s, t, dur):
    img = Image.new('RGB', (W, H), BLACK)
    d = ImageDraw.Draw(img)
    ground = 1260
    for y in range(0, ground):
        d.line([(0, y), (W, y)], fill=(10, 16 + y // 50, 32 + y // 35))
    d.rectangle([0, ground, W, H], fill=(22, 26, 30))
    d.line([(0, ground), (W, ground)], fill=GREY, width=4)
    if t > 0.2:
        _chip(d, W / 2, 260, 'SCIENTIFIC FACT', 34)
        _wrap_center(d, 320, 'సూర్యుడు నెత్తి మీదకు: ఏటా 2 రోజులు', 48, WHITE, maxw=W - 140)
    cx, Rarc = W / 2, 520
    # arc ticks
    for a in range(0, 181, 3):
        if a % 6 == 0:
            d.arc([cx - Rarc, ground - Rarc, cx + Rarc, ground + Rarc], 180 + a, 180 + a + 3, fill=(90, 100, 120), width=3)
    tt = t / max(dur, 0.01)
    el = 25 + 65 * R.ease(min(1, tt / 0.8))
    a = math.radians(el)
    sx, sy = cx - Rarc * math.cos(a), ground - Rarc * math.sin(a)
    d.ellipse([sx - 38, sy - 38, sx + 38, sy + 38], fill=(255, 200, 60))
    # pillar
    d.rectangle([cx - 16, ground - 260, cx + 16, ground], fill=(210, 210, 214))
    sh = 260 / math.tan(a) if el < 89.5 else 0
    d.polygon([(cx + 16, ground), (cx + 16 + sh, ground + 8), (cx + 16 + sh, ground + 18), (cx + 16, ground + 14)], fill=(70, 70, 75))
    label = '90°' if el > 89 else '%d°' % int(el)
    T.draw(d, cx + 36, ground - 250, label, 48, GREEN, stroke=3, stroke_fill=(8, 12, 20))
    return img


def diag_s074(s, t, dur):
    bg = _dim_bg('images/real_licensed/temple_lord_jagannath_temple.jpg', cx=0.15, cy=0.4, z=1.2, blur=10, br=0.22)
    d = ImageDraw.Draw(bg)
    if t > 0.2:
        _wrap_center(d, 280, 'మిగతా రోజుల్లో నీడ ప్రాంగణంలోనే', 52, WHITE, maxw=W - 140)
    cx, cy, S = W / 2, 860, 560
    d.rectangle([cx - S / 2, cy - S / 2, cx + S / 2, cy + S / 2], outline=(220, 210, 180), width=6)
    d.rectangle([cx - S / 2 + 64, cy - S / 2 + 64, cx + S / 2 - 64, cy + S / 2 - 64], outline=(140, 135, 120), width=3)
    tt = t / max(dur, 0.01)
    ang = math.radians(-160 + 140 * R.ease(tt))
    L = 190
    ov = Image.new('RGBA', (W, H))
    od = ImageDraw.Draw(ov)
    od.rectangle([cx - S / 2 + 4, cy - S / 2 + 4, cx + S / 2 - 4, cy + S / 2 - 4], fill=(150, 140, 115, 140))
    p1 = (cx + 36 * math.cos(ang + 1.57), cy + 36 * math.sin(ang + 1.57))
    p2 = (cx + 36 * math.cos(ang - 1.57), cy + 36 * math.sin(ang - 1.57))
    tip = (cx + (L + 36) * math.cos(ang), cy + (L + 36) * math.sin(ang))
    od.polygon([p1, tip, p2], fill=(10, 10, 14, 235))
    bg = Image.alpha_composite(bg.convert('RGBA'), ov).convert('RGB')
    d = ImageDraw.Draw(bg)
    d.ellipse([cx - 42, cy - 42, cx + 42, cy + 42], fill=(210, 200, 170))
    T.draw(d, (W - T.width('పైనుంచి చూస్తే (సూచనాత్మకం)', 34)) / 2, cy + S / 2 + 60,
           'పైనుంచి చూస్తే (సూచనాత్మకం)', 34, GREY)
    return bg


# --------------- maps ---------------
# Vertical views: larger scale, Puri placed in the upper-middle of the safe area.
VIEW_OD_V = (85.90, 20.20, 200.0)
VIEW_PURI_V = (85.90, 19.84, 2300.0)
YOFF = -40  # keep Odisha inside the safe content band


def proj_v(view, lon, lat):
    lon0, lat0, sc = view
    return (W / 2 + (lon - lon0) * sc * math.cos(math.radians(lat0)),
            H / 2 + YOFF - (lat - lat0) * sc)


_mapc = {}


def map_base_v(view, hi=False):
    key = (view, hi, W, H, YOFF)
    if key in _mapc:
        return _mapc[key].copy()
    img = Image.new('RGB', (W, H), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(H):
        d.line([(0, y), (W, y)], fill=(8, 14 + y * 6 // H, 28 + y * 10 // H))
    region = R.region()
    for ring in region['land']:
        pts = [proj_v(view, x, y) for x, y in ring]
        if len(pts) > 2:
            d.polygon(pts, fill=(44, 52, 62), outline=(92, 112, 132))
    for ring in region['odisha']:
        pts = [proj_v(view, x, y) for x, y in ring]
        d.polygon(pts, fill=(58, 70, 80) if not hi else (52, 76, 58))
        d.line(pts + [pts[0]], fill=(110, 140, 120) if not hi else GREEN, width=3 if not hi else 5)
    for ring in region['land']:
        pts = [proj_v(view, x, y) for x, y in ring]
        if len(pts) > 2:
            d.line(pts + [pts[0]], fill=(110, 135, 160), width=2)
    _mapc[key] = img
    return img.copy()


def _pin(d, x, y, t, col=GREEN, r=14):
    ph = (t * 1.2) % 1
    d.ellipse([x - r - 44 * ph, y - r - 44 * ph, x + r + 44 * ph, y + r + 44 * ph],
              outline=tuple(int(c * (1 - ph)) for c in col), width=3)
    d.ellipse([x - r, y - r, x + r, y + r], fill=col, outline=(10, 10, 10), width=2)


def _mlabel(d, x, y, txt, size, col=WHITE, anchor='l'):
    w = T.width(txt, size)
    if anchor == 'c':
        x -= w / 2
    x = max(36, min(W - 36 - w, x))
    y = max(SAFE_TOP + 20, min(SAFE_BOT + 40, y))
    T.draw(d, x, y, txt, size, col, stroke=3, stroke_fill=(8, 12, 20))


def map_s033(s, t, dur):
    img = _topveil(map_base_v(VIEW_OD_V, hi=True), 460)
    d = ImageDraw.Draw(img)
    px, py = proj_v(VIEW_OD_V, 85.83, 19.81)
    _pin(d, px, py, t)
    _mlabel(d, px - 20, py + 52, 'పూరీ', 56)
    # place Odisha label well inside the visible land, not off the left edge
    _mlabel(d, W / 2 - 80, 620, 'ఒడిశా', 66, GREEN, 'c')
    _mlabel(d, W - 280, 1180, 'బంగాళాఖాతం', 46, GREY)
    if t > 0.2:
        _chip(d, W / 2, 250, 'HISTORICAL ACCOUNT', 36)
        _center(d, 360, '1568', 110, GREEN)
    return img


def map_s071(s, t, dur):
    img = map_base_v(VIEW_OD_V, hi=False)
    d = ImageDraw.Draw(img)
    px, py = proj_v(VIEW_OD_V, 85.83, 19.81)
    _, ly = proj_v(VIEW_OD_V, 85, 19.8)
    prog = R.ease(min(1, t / 1.6))
    x0, x1 = 70, W - 70
    for x in range(int(x0), int(x0 + (x1 - x0) * prog), 28):
        d.line([(x, ly), (x + 16, ly)], fill=GREEN, width=4)
    if t > 0.8:
        _mlabel(d, W - 240, ly - 24, '19.8° N', 50, GREEN)
    _pin(d, px, py, t)
    _mlabel(d, px - 16, py + 52, 'పూరీ', 56)
    _mlabel(d, W - 280, 1180, 'బంగాళాఖాతం', 46, GREY)
    img = _topveil(img, 420)
    d = ImageDraw.Draw(img)
    if t > 0.2:
        _wrap_center(d, 270, 'పూరీ ≈ 19.8° ఉత్తర అక్షాంశం', 52, WHITE, maxw=W - 120)
    return img


def map_s081(s, t, dur):
    img = map_base_v(VIEW_PURI_V, hi=False)
    d = ImageDraw.Draw(img)
    x, y = proj_v(VIEW_PURI_V, 85.8181, 19.8048)
    ov = Image.new('RGBA', (W, H))
    od = ImageDraw.Draw(ov)
    r = 280
    od.ellipse([x - r, y - r, x + r, y + r], fill=(220, 60, 50, 60), outline=(235, 70, 58, 255), width=7)
    ph = (t * 0.8) % 1
    rr = r * ph
    od.ellipse([x - rr, y - rr, x + rr, y + rr], outline=(235, 70, 58, int(160 * (1 - ph))), width=4)
    img = Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB')
    d = ImageDraw.Draw(img)
    _pin(d, x, y, t, col=RED, r=16)
    _mlabel(d, x, y + 330, 'Red Zone', 56, (240, 90, 80), 'c')
    _mlabel(d, x - 24, y + 52, 'పూరీ', 56)
    _mlabel(d, W - 280, 1200, 'బంగాళాఖాతం', 46, GREY)
    img = _topveil(img, 430)
    d = ImageDraw.Draw(img)
    if t > 0.2:
        _wrap_center(d, 250, 'విమానాలు: చట్టం (DGCA Red Zone)', 50, WHITE, maxw=W - 120)
        if t > 0.8:
            _center(d, 350, 'అద్భుతం కాదు', 64, GREEN)
    return img


# --------------- dispatcher ---------------
SPECIAL = {
    'S053': card_s053,
    'S061': card_s061,
    'S064': card_s064,
    'S066': card_s066,
    'S073': card_s073,
    'S075': lambda s, t, dur: card_verdict(s, t, dur, 'ఆధారం లేదు'),
    'S091': lambda s, t, dur: card_verdict(s, t, dur, '“ఎప్పుడూ” నిరూపణ కాలేదు',
                                           'ఇది ఒక శాస్త్రీయ సిద్ధాంతం మాత్రమే'),
    'S039': card_s039,
    'S070': lambda s, t, dur: card_claim(s, t, dur, 'images/real_licensed/temple_2014_ccby.jpg', 0.08,
                                          'గోపురం నీడ నేల మీద పడదు'),
    'S080': lambda s, t, dur: card_claim(s, t, dur, 'images/real_licensed/nilachakra_11.jpg', 0.5,
                                          'విమానాలు, పక్షులు ఎగరవు'),
    'S086': diag_s086,
    'S072': diag_s072,
    'S074': diag_s074,
    'S033': map_s033,
    'S071': map_s071,
    'S081': map_s081,
}


def render_special(s, t, dur):
    fn = SPECIAL.get(s['id'])
    if not fn:
        return None
    return fn(s, t, dur)
