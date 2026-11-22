#!/usr/bin/env python3
"""9:16 Shorts/Reels cover thumbnails for Episode 001. Zero paid credits.
Reuses existing images/ai_up stills + brand logo. Telugu via PIL+RAQM (textlib).
"""
from __future__ import annotations
import os, sys, math
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance, ImageChops, ImageStat
import textlib as T

EP = '/workspace/trendmintt/Mystery/Episode_001_Jagannath_Temple'
OUT = os.path.join(EP, 'shorts/thumbnails')
QC = os.path.join(EP, 'qc_frames/shorts')
LOGO_PATH = '/workspace/trendmintt/brand/TMi_logo_white_transparent.png'

W, H = 1080, 1920
# Safe zones
Y_STATUS = 140
Y_45_TOP, Y_45_BOT = 285, 1635
Y_UI = 1420
Y_FOCUS_TOP, Y_FOCUS_BOT = 320, 1400

GREEN = (155, 226, 45)       # #9BE22D — sampled from thumbnail.png
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
BADGE_BG = (8, 12, 10, 210)

os.makedirs(OUT, exist_ok=True)
os.makedirs(QC, exist_ok=True)


def cover_zoom(im: Image.Image, zoom: float, cx: float, cy: float, w=W, h=H) -> Image.Image:
    im = im.convert('RGB')
    sw, sh = im.size
    scale = max(w / sw, h / sh) * zoom
    nw, nh = max(w, int(round(sw * scale))), max(h, int(round(sh * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x = int(round((nw - w) * cx))
    y = int(round((nh - h) * cy))
    x = max(0, min(nw - w, x))
    y = max(0, min(nh - h, y))
    return im.crop((x, y, x + w, y + h))


def shift_down(im: Image.Image, dy: int, sample=None) -> Image.Image:
    """Pad extra sky above a 16:9 still so the spire/flag can sit inside the 4:5 crop.
    Samples a clean sky patch (default: top-right) and extends it upward.
    """
    if not dy or dy <= 0:
        return im
    w, h = im.size
    if sample is None:
        sample = (max(0, w - 320), 0, w, min(60, h))
    swatch = im.crop(sample).resize((w, dy + 48), Image.Resampling.LANCZOS)
    swatch = swatch.filter(ImageFilter.GaussianBlur(12))
    # slightly darken the very top so the pad feels like a natural sky gradient
    top = Image.new('RGB', (w, dy + 48), (6, 10, 20))
    swatch = Image.blend(swatch, top, 0.18)
    out = Image.new('RGB', (w, h))
    out.paste(swatch.crop((0, 0, w, dy)), (0, 0))
    # soft seam: paste a 24px blended overlap
    kept = im.crop((0, 0, w, h - dy))
    out.paste(kept, (0, dy))
    return out


def grade(im: Image.Image, contrast=1.12, brightness=0.92, color=0.95, darken=0.0) -> Image.Image:
    if brightness != 1:
        im = ImageEnhance.Brightness(im).enhance(brightness)
    if contrast != 1:
        im = ImageEnhance.Contrast(im).enhance(contrast)
    if color != 1:
        im = ImageEnhance.Color(im).enhance(color)
    if darken:
        black = Image.new('RGB', im.size, (0, 0, 0))
        im = Image.blend(im, black, darken)
    return im


def vignette(im: Image.Image, bottom=0.92, top=0.42, sides=0.55, mid_lift=0.0) -> Image.Image:
    """Dark gradient vignette so typography pops, matching thumbnail.png mood."""
    w, h = im.size
    mask = Image.new('L', (w, h), 0)
    px = mask.load()
    cx, cy = w / 2, h * 0.38
    for y in range(h):
        # vertical: slight top fade, strong bottom fade toward UI / lower third
        if y < Y_FOCUS_TOP:
            vt = (Y_FOCUS_TOP - y) / max(1, Y_FOCUS_TOP)  # 1 at top edge
            v_vert = top * vt * vt
        elif y > 900:
            t = (y - 900) / (h - 900)
            # ease
            t = t * t * (3 - 2 * t)
            v_vert = bottom * t
        else:
            v_vert = 0.0
        for x in range(w):
            # radial side/edge
            nx = abs(x - cx) / (w * 0.55)
            ny = abs(y - cy) / (h * 0.70)
            r = math.sqrt(nx * nx + ny * ny)
            v_rad = sides * max(0.0, r - 0.55) / 0.80
            v = min(1.0, v_vert + v_rad)
            px[x, y] = int(255 * v)
    # slight blur so it isn't a hard band
    mask = mask.filter(ImageFilter.GaussianBlur(28))
    dark = Image.new('RGB', (w, h), (2, 4, 8))
    out = im.copy()
    out.paste(dark, (0, 0), mask)
    return out


def text_band(im: Image.Image, y0: int, y1: int, strength=0.72) -> Image.Image:
    """Extra dark band behind the headline block."""
    w, h = im.size
    mask = Image.new('L', (w, h), 0)
    md = ImageDraw.Draw(mask)
    # soft rectangle via blurred box
    pad = 80
    md.rectangle([0, y0 - pad, w, y1 + pad], fill=int(255 * strength))
    mask = mask.filter(ImageFilter.GaussianBlur(48))
    dark = Image.new('RGB', (w, h), (0, 0, 0))
    out = im.copy()
    out.paste(dark, (0, 0), mask)
    return out


def draw_sun(im: Image.Image, cx: int, cy: int, radius=70) -> Image.Image:
    """Soft overhead sun glow — custom graphic, no paid assets."""
    overlay = Image.new('RGBA', im.size, (0, 0, 0, 0))
    # glow layers
    for r, a, col in [
        (radius * 7, 28, (255, 180, 70)),
        (radius * 4, 50, (255, 200, 90)),
        (radius * 2, 90, (255, 220, 130)),
        (radius, 230, (255, 236, 170)),
        (int(radius * 0.55), 255, (255, 250, 230)),
    ]:
        layer = Image.new('RGBA', im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col + (a,))
        layer = layer.filter(ImageFilter.GaussianBlur(max(2, r // 8)))
        overlay = Image.alpha_composite(overlay, layer)
    base = im.convert('RGBA')
    out = Image.alpha_composite(base, overlay).convert('RGB')
    return out


def draw_nofly(im: Image.Image, cx: int, cy: int, scale=1.0) -> Image.Image:
    """Restricted-airspace motif: plane silhouette inside a red prohibition ring."""
    s = scale
    R = int(78 * s)
    overlay = Image.new('RGBA', im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # dark disc backing
    d.ellipse([cx - R - 10, cy - R - 10, cx + R + 10, cy + R + 10], fill=(0, 0, 0, 170))
    # red ring
    ring = (220, 40, 40, 240)
    sw = max(8, int(9 * s))
    d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=ring, width=sw)
    # prohibition slash
    # rotate-ish line from upper left to lower right, inset so it sits on the ring
    inset = int(18 * s)
    d.line([(cx - R + inset, cy - R + inset), (cx + R - inset, cy + R - inset)],
           fill=ring, width=sw)
    def P(x, y):
        return (cx + int(x * s), cy + int(y * s))
    # Cleaner side-view airliner, nose to the right, slightly pitched up.
    # Fuselage
    fuselage = [
        P(-30, -3), P(-22, -6), P(8, -6), P(22, -3), P(28, 0),  # nose
        P(22, 3), P(8, 5), P(-22, 5), P(-30, 2),
    ]
    d.polygon(fuselage, fill=(255, 255, 255, 240))
    # Main wing
    d.polygon([P(-6, 2), P(8, 2), P(-2, 18), P(-12, 18)], fill=(255, 255, 255, 240))
    # Tailplane
    d.polygon([P(-26, 2), P(-16, 2), P(-22, 12), P(-28, 12)], fill=(255, 255, 255, 240))
    # Vertical stabilizer
    d.polygon([P(-28, -6), P(-20, -6), P(-26, -16), P(-32, -16)], fill=(255, 255, 255, 240))
    base = im.convert('RGBA')
    out = Image.alpha_composite(base, overlay).convert('RGB')
    return out


def paste_logo(im: Image.Image, y=300, margin=44, width=236) -> Image.Image:
    logo = Image.open(LOGO_PATH).convert('RGBA')
    lw, lh = logo.size
    nh = int(round(width * lh / lw))
    logo = logo.resize((width, nh), Image.Resampling.LANCZOS)
    # subtle dark halo so white logo holds on mid-tone skies
    halo = Image.new('RGBA', im.size, (0, 0, 0, 0))
    hx = W - width - margin
    hy = y
    # soft shadow under logo
    shadow = Image.new('RGBA', (width + 40, nh + 40), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([0, 0, width + 40, nh + 40], radius=24, fill=(0, 0, 0, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    out = im.convert('RGBA')
    out.alpha_composite(shadow, (hx - 20, hy - 16))
    out.alpha_composite(logo, (hx, hy))
    return out.convert('RGB')


def draw_outlined(d, x, y, text, size, fill, stroke=10, shadow=True, anchor_center=False):
    """Baseline-left (or visually centered) outlined Telugu/Latin via RAQM."""
    if anchor_center:
        tw = T.width(text, size)
        x = x - tw / 2
    if shadow:
        for ox, oy, col, st in (
            (4, 6, (0, 0, 0), stroke + 2),
            (2, 3, (0, 0, 0), stroke + 1),
        ):
            T.draw(d, x + ox, y + oy, text, size, fill=col, stroke=st, stroke_fill=col)
    T.draw(d, x, y, text, size, fill=fill, stroke=stroke, stroke_fill=BLACK)
    return T.width(text, size)


def line_extent(text, size, stroke):
    """Approx vertical extent around baseline for Telugu + stroke + shadow."""
    # Noto Sans Telugu: generous ascent/descent for matras
    ascent = int(size * 0.95) + stroke + 4
    descent = int(size * 0.42) + stroke + 8
    return ascent, descent


def draw_headline(im, lines, x=72, bottom=1368, size=112, stroke=11, gap=1.22, center=False):
    """Draw multi-line headline so the block finishes near `bottom` (glyph descent).
    lines: list of (text, color)
    Returns (y_top_of_block, y_bottom_of_block).
    """
    # measure
    metrics = []
    for text, col in lines:
        a, de = line_extent(text, size, stroke)
        metrics.append((text, col, a, de))
    # baselines
    # spacing between baselines
    spacing = int(size * gap)
    # last baseline such that last descent ends at bottom
    last_base = bottom - metrics[-1][3]
    bases = [last_base - spacing * (len(lines) - 1 - i) for i in range(len(lines))]
    top = bases[0] - metrics[0][2]
    # draw on a slightly padded overlay to be safe
    overlay = im.convert('RGBA')
    # actually draw on RGB copy — stroke is opaque
    canvas = im.copy()
    d = ImageDraw.Draw(canvas)
    cx = W // 2 if center else x
    for (text, col, a, de), base in zip(metrics, bases):
        draw_outlined(d, cx if center else x, base, text, size, col, stroke=stroke,
                      shadow=True, anchor_center=center)
    return canvas, top, bottom


def draw_badge(im, label, x=72, y=330, fill_lime=False, large=False):
    """Small kicker badge, RAQM Latin/caps."""
    size = 36 if large else 30
    pad_x, pad_y = (22, 14) if large else (18, 11)
    # measure
    tw = T.width(label, size, latin='la', bold=True)
    # font ascent approx
    bh = int(size * 1.05) + pad_y * 2
    bw = int(tw + pad_x * 2)
    overlay = Image.new('RGBA', im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    if fill_lime:
        bg = (155, 226, 45, 230)
        fg = (8, 12, 8)
        stroke_c = (8, 12, 8)
        st = 0
    else:
        bg = (0, 0, 0, 200)
        fg = WHITE
        # lime left bar / underline vibe
        st = 0
    d.rounded_rectangle([x, y, x + bw, y + bh], radius=bh // 2, fill=bg)
    if not fill_lime:
        # lime accent bar at left of pill + thin lime outline
        d.rounded_rectangle([x, y, x + bw, y + bh], radius=bh // 2,
                            outline=GREEN + (240,), width=3)
    im2 = im.convert('RGBA')
    im2 = Image.alpha_composite(im2, overlay)
    # text: baseline roughly vertically centered
    d2 = ImageDraw.Draw(im2)
    # convert to RGB later; draw text with textlib on a temp RGB then... 
    # Easier: draw text directly with T.draw on RGBA via a helper on the RGB conversion
    rgb = im2.convert('RGB')
    d3 = ImageDraw.Draw(rgb)
    baseline = y + pad_y + int(size * 0.82)
    # For lime-filled badge, dark text no heavy stroke; else white with thin black stroke
    if fill_lime:
        T.draw(d3, x + pad_x, baseline, label, size, fill=fg, bold=True, stroke=0)
    else:
        T.draw(d3, x + pad_x, baseline, label, size, fill=WHITE, bold=True,
               stroke=2, stroke_fill=BLACK)
    # If we drew on rgb we lost nothing important (overlay already composited).
    # But we also lost the rounded rect's alpha softness against the photo — that's ok,
    # we composited first then... wait, converting RGBA->RGB flattens on black?
    # Image.convert('RGB') composites on black, which would dirty transparent areas.
    # We already composited onto the photo, so the image is fully opaque. Good.
    return rgb, y, y + bh, x + bw


# ---------------------------------------------------------------------------
# Per-short specs
# ---------------------------------------------------------------------------
SPECS = [
    dict(
        key='short1_flag_wind_thumb',
        # Same dusk establishing still as the episode YouTube thumbnail (S119)
        src='images/ai_up/S119.jpg',
        zoom=1.18, cx=0.66, cy=0.00,
        shift_down=260,
        contrast=1.18, brightness=0.90, color=1.00, darken=0.05,
        sun=None, nofly=None,
        badge='MYTH OR METHOD?',
        badge_lime=False, badge_large=False,
        lines=[
            ('జెండా గాలికి', WHITE),
            ('ఎదురుగా', WHITE),
            ('ఎగురుతుందా?', GREEN),
        ],
        size=118, stroke=12,
        text_bottom=1368,
        band=(980, 1420, 0.80),
        logo_y=300,
    ),
    dict(
        key='short2_ratna_bhandar_thumb',
        src='images/ai_up/S059.jpg',
        zoom=1.28, cx=0.50, cy=0.62,
        contrast=1.16, brightness=0.90, color=0.92, darken=0.05,
        sun=None, nofly=None,
        badge='LOCKED 46 YEARS',
        badge_lime=False, badge_large=False,
        lines=[
            ('రత్న భండార్', WHITE),
            ('46 ఏళ్ల తర్వాత', GREEN),
        ],
        size=118, stroke=12,
        text_bottom=1368,
        band=(1080, 1420, 0.72),
        logo_y=300,
    ),
    dict(
        key='short3_nabakalebara_thumb',
        src='images/ai_up/S055.jpg',
        # Figures in the lower 4:5; headline sits over the upper tree
        zoom=1.32, cx=0.46, cy=0.50,
        contrast=1.14, brightness=0.94, color=0.90, darken=0.04,
        sun=None, nofly=None,
        badge='NABAKALEBARA',
        badge_lime=False, badge_large=False,
        lines=[
            ('నబకళేబర', WHITE),
            ('పాత విగ్రహాలు', WHITE),
            ('ఎక్కడికి?', GREEN),
        ],
        size=114, stroke=12,
        text_bottom=980,          # upper typography — keep sevakas clear below
        band=(360, 1040, 0.70),
        logo_y=300,
    ),
    dict(
        key='short4_flag_climb_thumb',
        src='images/ai_up/S004.jpg',
        # Climber in the lower 4:5 (214-ft scale); title over the upper wall
        zoom=1.35, cx=0.52, cy=0.40,
        shift_down=110,
        contrast=1.16, brightness=0.94, color=1.00, darken=0.03,
        sun=None, nofly=None,
        badge='EVERY EVENING',
        badge_lime=False, badge_large=False,
        lines=[
            ('ప్రతి సాయంత్రం', WHITE),
            ('214 అడుగులు', GREEN),
            ('ఎందుకు?', WHITE),
        ],
        size=104, stroke=11,      # slightly smaller so it clears the top-right logo
        text_bottom=900,
        band=(340, 960, 0.72),
        logo_y=300,
    ),
    dict(
        key='short5_1568_rescue_thumb',
        src='images/ai_up/S036.jpg',
        zoom=1.36, cx=0.42, cy=0.12,
        contrast=1.22, brightness=1.12, color=0.88, darken=0.00,
        sun=None, nofly=None,
        badge='HISTORICAL ACCOUNT',
        badge_lime=False, badge_large=True,
        lines=[
            ('1568లో', GREEN),
            ('విగ్రహాలు ఎలా', WHITE),
            ('బతికాయి?', WHITE),
        ],
        size=114, stroke=12,
        text_bottom=1368,
        band=(980, 1420, 0.62),
        logo_y=300,
        manuscript='images/ai_up/S034.jpg',
    ),
    dict(
        key='short6_shadow_and_planes_thumb',
        src='images/ai_up/S038.jpg',
        zoom=1.22, cx=0.50, cy=0.20,
        contrast=1.14, brightness=0.92, color=0.98, darken=0.04,
        # sun in left sky (clear of logo); no-fly under the logo on the right
        sun=(230, 470, 68),
        nofly=(900, 560, 1.05),
        badge='SHADOW  ·  AIRSPACE',
        badge_lime=False, badge_large=False,
        lines=[
            ('నీడ పడదా?', WHITE),
            ('విమానాలు ఎగరవా?', GREEN),
        ],
        size=108, stroke=11,
        text_bottom=1368,
        band=(1000, 1420, 0.78),
        logo_y=300,
    ),
]


def maybe_manuscript(base: Image.Image, rel: str, opacity=0.22) -> Image.Image:
    """Faint palm-leaf texture in the lower third (historical atmosphere)."""
    tex = Image.open(os.path.join(EP, rel)).convert('RGB')
    # crop a tight texture patch and stretch across lower band
    tw, th = tex.size
    tex = tex.crop((0, int(th * 0.25), tw, int(th * 0.85))).resize((W, H), Image.Resampling.LANCZOS)
    tex = ImageEnhance.Contrast(tex).enhance(1.3)
    tex = ImageEnhance.Brightness(tex).enhance(0.7)
    tex = ImageEnhance.Color(tex).enhance(0.5)
    mask = Image.new('L', (W, H), 0)
    md = ImageDraw.Draw(mask)
    md.rectangle([0, 1050, W, 1650], fill=int(255 * opacity))
    mask = mask.filter(ImageFilter.GaussianBlur(40))
    out = base.copy()
    out.paste(tex, (0, 0), mask)
    return out


def render_one(spec, debug=False) -> Image.Image:
    src = Image.open(os.path.join(EP, spec['src']))
    im = cover_zoom(src, spec['zoom'], spec['cx'], spec['cy'])
    im = shift_down(im, spec.get('shift_down', 0), sample=spec.get('sky_sample'))
    im = grade(im, spec['contrast'], spec['brightness'], spec['color'], spec['darken'])
    if spec.get('manuscript'):
        im = maybe_manuscript(im, spec['manuscript'], opacity=0.18)
    if spec.get('sun'):
        sx, sy, r = spec['sun']
        im = draw_sun(im, sx, sy, r)
    if spec.get('nofly'):
        nx, ny, sc = spec['nofly']
        im = draw_nofly(im, nx, ny, sc)
    im = vignette(im, bottom=0.90, top=0.38, sides=0.50)
    if spec.get('band'):
        y0, y1, st = spec['band']
        im = text_band(im, y0, y1, st)
    # typography
    im, ttop, tbot = draw_headline(
        im, spec['lines'], x=68, bottom=spec['text_bottom'],
        size=spec['size'], stroke=spec['stroke'], gap=1.20, center=False,
    )
    # badge sits just above the headline block, still inside 4:5 and above UI
    badge_y = max(Y_45_TOP + 16, ttop - 86)
    # but don't collide with logo vertically if badge is huge — it's top-left so ok.
    # Prefer badge just above headline (keeps title+kicker as one unit in the safe zone).
    im, by0, by1, bx1 = draw_badge(
        im, spec['badge'], x=68, y=int(badge_y),
        fill_lime=spec.get('badge_lime', False),
        large=spec.get('badge_large', False),
    )
    im = paste_logo(im, y=spec.get('logo_y', 300), margin=44, width=236)
    if debug:
        d = ImageDraw.Draw(im)
        # safe-zone overlay
        d.rectangle([0, 0, W - 1, Y_STATUS], outline=(255, 80, 80), width=2)
        d.line([(0, Y_45_TOP), (W, Y_45_TOP)], fill=(80, 200, 255), width=2)
        d.line([(0, Y_45_BOT), (W, Y_45_BOT)], fill=(80, 200, 255), width=2)
        d.line([(0, Y_UI), (W, Y_UI)], fill=(255, 200, 40), width=2)
        d.rectangle([0, Y_FOCUS_TOP, W - 1, Y_FOCUS_BOT], outline=(155, 226, 45), width=2)
    return im


def contact_sheet(paths, dest, tile_w=360, tile_h=640, labels=None, overlay_45=False):
    cols, rows = 3, 2
    can = Image.new('RGB', (cols * tile_w, rows * tile_h), (8, 10, 14))
    for i, p in enumerate(paths):
        im = Image.open(p).convert('RGB').resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        if overlay_45:
            # scale safe lines
            sx, sy = tile_w / W, tile_h / H
            d = ImageDraw.Draw(im, 'RGBA')
            # dim outside 4:5
            top = Image.new('RGBA', (tile_w, int(Y_45_TOP * sy)), (0, 0, 0, 110))
            bot = Image.new('RGBA', (tile_w, tile_h - int(Y_45_BOT * sy)), (0, 0, 0, 110))
            im = im.convert('RGBA')
            im.alpha_composite(top, (0, 0))
            im.alpha_composite(bot, (0, int(Y_45_BOT * sy)))
            d = ImageDraw.Draw(im)
            d.line([(0, int(Y_45_TOP * sy)), (tile_w, int(Y_45_TOP * sy))], fill=(80, 200, 255, 255), width=2)
            d.line([(0, int(Y_45_BOT * sy)), (tile_w, int(Y_45_BOT * sy))], fill=(80, 200, 255, 255), width=2)
            d.line([(0, int(Y_UI * sy)), (tile_w, int(Y_UI * sy))], fill=(255, 200, 40, 255), width=2)
            im = im.convert('RGB')
        if labels:
            d = ImageDraw.Draw(im)
            d.rectangle([0, tile_h - 28, tile_w, tile_h], fill=(0, 0, 0))
            d.text((8, tile_h - 24), labels[i], fill=WHITE)
        r, c = divmod(i, cols)
        can.paste(im, (c * tile_w, r * tile_h))
    can.convert('RGB').save(dest, quality=92, subsampling=0, optimize=True)
    return dest


def main():
    debug = '--debug' in sys.argv
    paths = []
    labels = []
    for spec in SPECS:
        im = render_one(spec, debug=False)
        png = os.path.join(OUT, spec['key'] + '.png')
        im.save(png, optimize=True)
        # also a high-quality jpg under 2 MB as companion
        jpg = os.path.join(OUT, spec['key'] + '.jpg')
        im.save(jpg, quality=93, subsampling=0, optimize=True)
        paths.append(png)
        labels.append(spec['key'].replace('_thumb', ''))
        print('wrote', png, im.size, os.path.getsize(png), 'jpg', os.path.getsize(jpg))
        if debug:
            dbg = os.path.join(QC, spec['key'] + '_safe.png')
            render_one(spec, debug=True).save(dbg, optimize=True)
    sheet = os.path.join(QC, 'thumbnails_sheet.jpg')
    contact_sheet(paths, sheet, labels=None, overlay_45=False)
    print('sheet', sheet, os.path.getsize(sheet))
    sheet45 = os.path.join(QC, 'thumbnails_sheet_4x5_safe.jpg')
    contact_sheet(paths, sheet45, labels=labels, overlay_45=True)
    print('sheet45', sheet45, os.path.getsize(sheet45))
    # debug safe-zone full-res strip for self QC
    if True:
        for spec in SPECS:
            dbg = os.path.join(QC, spec['key'] + '_safe.jpg')
            render_one(spec, debug=True).resize((540, 960), Image.Resampling.LANCZOS).save(
                dbg, quality=90)
            print('safe', dbg)


if __name__ == '__main__':
    main()
