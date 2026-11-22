#!/usr/bin/env python3
"""Episode 001 — six broadcast-ready 9:16 Shorts. No paid generation."""
import sys, os, json, re, subprocess, math
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
import render as R
R.W, R.H = 1080, 1920
from render import *  # noqa: F401
W, H = 1080, 1920
import textlib as T
import shorts_cards as C
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

EPD = R.EP
SH = EPD + '/shorts'
TMP = EPD + '/_build/edit/shorts_tmp'
QC = EPD + '/qc_frames/shorts'
os.makedirs(TMP, exist_ok=True)
os.makedirs(QC, exist_ok=True)
os.makedirs(SH, exist_ok=True)

SC = R.load_scenes()
BY = {s['id']: s for s in SC}
SR = 48000
XFADE = 0.030
TL = json.load(open(EPD + '/narration/alignment/final_timeline.json'))

# existing hook/end takes (shorts 1–3 only)
TAKES = {1: dict(hook=(0.0, 6.05), end=(8.0, 12.96)),
         2: dict(hook=(0.0, 4.07), end=(5.98, 11.04)),
         3: dict(hook=(0.0, 4.32), end=(5.53, 10.08))}
HOOK_TXT = {
    1: 'దాదాపు రెండు వందల పద్నాలుగు అడుగుల ఎత్తులో ఈ జెండా గాలికి ఎదురుగా ఎగురుతుందా?',
    2: 'తాళం చెవులు కనిపించలేదు. అందుకే తాళాలు పగలగొట్టారు.',
    3: 'కొన్నేళ్లకు ఒకసారి, పూరీలో దేవతా విగ్రహాలను సమాధి చేస్తారు.',
}
END_TXT = {
    1: 'నిజమైన అద్భుతం ఏంటో తెలుసుకోవాలంటే, పూర్తి వీడియో మా channelలో చూడండి.',
    2: 'పూరీ జగన్నాథ ఆలయం గురించి పూర్తి కథ, మా channelలో full videoలో ఉంది.',
    3: 'బ్రహ్మ పదార్థం అంటే ఏమిటి? పూర్తి వీడియో మా channelలో.',
}
HOOK_OST = {
    1: [('జెండా గాలికి', WHITE), ('ఎదురుగా ఎగురుతుందా?', GREEN)],
    2: [('రత్న భండార్', GREEN), ('46 ఏళ్ల తర్వాత తెరిచారు', WHITE)],
    3: [('పాత విగ్రహాలను', WHITE), ('సమాధి చేస్తారు!', GREEN)],
    4: [('214 అడుగుల ఎత్తుకు', WHITE), ('ప్రతి రోజూ ఎందుకు ఎక్కుతాడు?', GREEN)],
    5: [('1568లో', GREEN), ('విగ్రహాలు ఎలా బతికాయి?', WHITE)],
    6: [('నీడ పడదా?', WHITE), ('విమానాలు ఎగరవా?', GREEN)],
}
HOOK_VIS = {
    1: ('kb', 'images/real_licensed/nilachakra_2017.jpg'),
    2: ('i2v', 'S062'),
    3: ('kb', 'images/real_licensed/temple_shikhara_night.jpg'),
}
# body ranges: list of (start_id, end_id, src_start or None, src_end or None)
# None = use the scene start/end of the first/last id.
BODY = {
    1: [('S084', 'S086', None, None), ('S088', 'S092', None, None)],
    2: [('S059', 'S066', None, None)],
    3: [('S051', 'S058', None, None)],
    # Short 4: start 0.20 to shave pad; keep callback sentence; end S119 at 655.00; S126 to 690.80
    4: [('S001', 'S006', 0.20, 34.35),
        ('S116', 'S119', 634.10, 655.00),
        ('S126', 'S126', 687.362, 690.80)],
    5: [('S032', 'S039', 167.18, 215.26),
        ('S126', 'S126', 687.362, 690.80)],
    # Short 6: trim opening words మొదటిది. / మూడోది. at the pause before the quote
    6: [('S070', 'S075', 379.15, 414.90),
        ('S080', 'S082', 440.55, 458.94),
        ('S126', 'S126', 687.362, 690.80)],
}
NAMES = {
    1: 'short1_flag_wind', 2: 'short2_ratna_bhandar', 3: 'short3_nabakalebara',
    4: 'short4_flag_climb', 5: 'short5_1568_rescue', 6: 'short6_shadow_and_planes',
}
SECTION = {
    1: 'జెండా  ·  గాలి', 2: 'రత్న భండార్', 3: 'నబకళేబర',
    4: 'జెండా సేవ', 5: '1568', 6: 'నీడ  ·  విమానాలు',
}
# shorts 4–6: visual-only hook overlay duration
HOOK_OV_DUR = 4.0
END_CARD_DUR = 2.80  # over the tail of S126 (or the dedicated end VO for 1–3)

KEYW = [
    'జెండా', 'గాలికి', 'ఎదురుగా', 'ASI', 'Fani', 'అధ్యయనం', 'సిద్ధాంతం', 'నిరూపణ',
    'రత్న', 'భండార్', 'తాళం', 'తాళాలు', 'చెవులు', 'ఖజానా', 'నబకళేబర', 'వేప',
    'విగ్రహాలను', 'విగ్రహాలు', 'సమాధి', 'కోయిలి', 'వైకుంఠం', 'బ్రహ్మ', 'పదార్థం',
    'అద్భుతం', 'పూర్తి', 'channelలో', 'ఎప్పుడూ', '1568', 'మాదల', 'పంజి', 'బిశర',
    'మహంతి', 'విమానాలు', 'పక్షులు', 'నీడ', 'Red', 'Zone', 'DGCA', 'బాధ్యత',
    'Trend', 'Mintt', 'follow', 'ఎక్కుతాడు', 'చట్టం', 'ఆధారం', 'లెక్కింపు',
]

CX = json.load(open(TMP + '/cx.json')) if os.path.exists(TMP + '/cx.json') else {}


def snap(t):
    return round(t * 30) / 30


def enc(out, grade=True):
    cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
           '-s', '%dx%d' % (W, H), '-r', '30', '-i', '-']
    if grade:
        cmd += ['-vf', R.GRADE]
    cmd += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14', '-pix_fmt', 'yuv420p', out]
    return cmd


def vert_kb(asset, camera, nfr, out, cx=None, fast=False):
    s = {'camera': camera, 'asset': asset}
    sp = R.kb_spec(s)
    if cx is not None:
        sp['cx0'] = sp['cx1'] = cx
    if 'pan' in camera.lower() and cx is None:
        sp['cx0'], sp['cx1'] = 0.30, 0.70
    if fast:
        sp['z0'], sp['z1'] = 1.0, 1.22
    if 'temple_shikhara_07' in asset:
        sp['z0'], sp['z1'], sp['cy0'], sp['cy1'] = 1.70, 1.82, 0.0, 0.0
        if cx is None:
            sp['cx0'] = sp['cx1'] = 0.40
    if 'temple_2014_ccby' in asset:
        sp['z0'] = max(sp['z0'], 1.25)
        sp['z1'] = max(sp['z1'], 1.25)
        if cx is None:
            sp['cx0'], sp['cx1'] = 0.08, 0.16
        sp['cy0'] = min(sp['cy0'], 0.4)
        sp['cy1'] = min(sp['cy1'], 0.35)
    path = R.up_path(asset)
    pr = subprocess.Popen(enc(out, grade=True), stdin=subprocess.PIPE)
    R._imgc.clear()
    for k in range(nfr):
        tt = k / max(1, nfr - 1)
        im = R.inset_render(path, sp, tt) if sp['inset'] else R.kb_render(R.src_img(path), sp, tt)
        pr.stdin.write(np.asarray(im).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError('vert_kb failed ' + out)


def vert_i2v(sid, nfr, out, cx=0.5, start=0.0):
    clip = EPD + '/raw_clips/%s.mp4' % sid
    x = int((1920 - 608) * float(cx))
    x = max(0, min(1312, x))
    vf = ('crop=608:1080:%d:4,scale=1080:1920:flags=lanczos,unsharp=5:5:0.5,'
          'framerate=fps=30,tpad=stop_mode=clone:stop_duration=8,trim=end_frame=%d,'
          'setpts=PTS-STARTPTS,%s') % (x, nfr, R.GRADE)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(start), '-i', clip,
                    '-map', '0:v:0', '-vf', vf, '-frames:v', str(nfr),
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14',
                    '-pix_fmt', 'yuv420p', '-r', '30', out], check=True)


def vert_card(s, nfr, out):
    """Native 1080x1920 card / diagram / map — never a letterboxed 16:9 strip."""
    sid = s['id']
    if sid in C.SPECIAL:
        pr = subprocess.Popen(enc(out, grade=False), stdin=subprocess.PIPE)
        dur = nfr / 30.0
        for k in range(nfr):
            im = C.render_special(s, k / 30.0, dur)
            pr.stdin.write(np.asarray(im).tobytes())
        pr.stdin.close()
        if pr.wait() != 0:
            raise RuntimeError('vert_card special failed ' + sid)
        return
    # generic typewriter card already respects W,H
    R._cardcache.clear()
    pr = subprocess.Popen(enc(out, grade=False), stdin=subprocess.PIPE)
    for k in range(nfr):
        pr.stdin.write(np.asarray(R.card_frame(s, k, nfr, BY)).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError('vert_card failed ' + sid)


def hook_overlay_png(n):
    ov = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    lines = HOOK_OST[n]
    y = 400
    sizes = []
    for txt, col in lines:
        sz = 100
        while T.width(txt, sz) > W - 140:
            sz -= 4
        sizes.append(sz)
    tot = sum(sz * 1.45 for sz in sizes)
    d.rounded_rectangle([40, y - 80, W - 40, y + tot + 16], radius=28, fill=(5, 8, 14, 175))
    for (txt, col), sz in zip(lines, sizes):
        w = T.width(txt, sz)
        T.draw(d, (W - w) / 2, y + sz * 1.05, txt, sz, col, stroke=2, stroke_fill=(0, 0, 0))
        y += sz * 1.45
    p = TMP + '/hook_ov_%d.png' % n
    ov.save(p)
    return p


def apply_hook_overlay(n, nfr, src, out, fade_out=0.35):
    png = hook_overlay_png(n)
    dur = nfr / 30.0
    st_out = max(0, dur - fade_out)
    fc = ("[1:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=%.3f:d=%.3f:alpha=1[hov];"
          "[0:v][hov]overlay=0:0") % (st_out, fade_out)
    # -loop 1 -t dur is required: a 1-frame PNG plus fade-in would otherwise
    # freeze a fully-transparent first frame over the whole clip.
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-loop', '1', '-t', '%.3f' % dur, '-i', png,
                    '-filter_complex', fc, '-c:v', 'libx264', '-preset', 'veryfast',
                    '-crf', '14', '-pix_fmt', 'yuv420p', '-shortest', out], check=True)


def end_card(nfr, out):
    lg = R.logo()
    pr = subprocess.Popen(enc(out, grade=False), stdin=subprocess.PIPE)
    lw = 560
    l2 = lg.resize((lw, round(lg.height * lw / lg.width)), Image.LANCZOS)
    for k in range(nfr):
        t = k / 30.0
        img = Image.new('RGB', (W, H), R.NAVY)
        a = R.ease(min(1, t / 0.45))
        l3 = l2.copy()
        l3.putalpha(l2.getchannel('A').point(lambda v: int(v * a)))
        img.paste(l3, ((W - lw) // 2, 260), l3)
        d = ImageDraw.Draw(img)
        y = 260 + l2.height + 130
        rows = [
            ('పూర్తి వీడియో', 96, GREEN, 0.25),
            ('మా channelలో', 80, WHITE, 0.50),
            ('Full video on the channel', 44, GREY, 0.80),
            ('Stories Beyond the Ordinary', 40, GREY, 0.80),
        ]
        for txt, sz, col, tt in rows:
            if t >= tt:
                w = T.width(txt, sz)
                T.draw(d, (W - w) / 2, y, txt, sz, col)
            y += int(sz * 1.55)
        pr.stdin.write(np.asarray(img).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError('end_card failed')


# ---------- subtitles from word timings ----------
def iter_words():
    for ln in TL['lines']:
        for w in ln.get('words', []):
            tx = w['text']
            if tx.startswith('[') and tx.endswith(']'):
                continue
            yield w['start'], w['end'], tx


def chunk_words(t0, t1, maxw=3):
    words = [(a, b, t) for a, b, t in iter_words() if b > t0 + 0.01 and a < t1 - 0.01]
    out, i = [], 0
    while i < len(words):
        g = [words[i]]
        i += 1
        while i < len(words):
            nxt = words[i]
            if len(g) >= maxw:
                break
            if len(' '.join(x[2] for x in g + [nxt])) > 26:
                break
            prev = g[-1][2]
            if prev.endswith(('.', '?', '!', '"', '.”', '?"', '."')):
                break
            g.append(nxt)
            i += 1
        ga, gb = max(g[0][0], t0), min(g[-1][1], t1)
        if gb > ga:
            out.append((ga, gb, ' '.join(x[2] for x in g)))
    return out


def chunks_from(text, t0, t1, maxw=3):
    words = text.split()
    groups, i = [], 0
    while i < len(words):
        g = words[i:i + maxw]
        while len(' '.join(g)) > 26 and len(g) > 1:
            g = g[:-1]
        groups.append(' '.join(g))
        i += len(g)
    tot = sum(len(g) + 3 for g in groups) or 1
    t, out = t0, []
    for g in groups:
        dt = (t1 - t0) * (len(g) + 3) / tot
        out.append((t, t + dt, g))
        t += dt
    return out


def ass_time(t):
    t = max(0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return '%d:%02d:%05.2f' % (h, m, s)


def colorize(g):
    out = []
    for w in g.split(' '):
        core = re.sub(r'[\.,!?“”"\'’‘]+', '', w)
        if any(core.startswith(k) for k in KEYW) or re.search(r'\d', core):
            out.append('{\\c&H2DE29B&}' + w + '{\\c&HFFFFFF&}')
        else:
            out.append(w)
    return ' '.join(out)


def write_ass(events, labels, path):
    # MarginV=520, MarginL=70, MarginR=135 — YT Shorts / IG Reels safe zones
    # Label: alignment 7 (top-left), MarginV=150, MarginL=50
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans Telugu,74,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,3,4,0,2,70,135,520,1
Style: Label,Noto Sans Telugu,40,&H00FFFFFF,&H00FFFFFF,&H70000000,&H00000000,1,0,0,0,100,100,0,0,3,8,0,7,50,200,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, 'w', encoding='utf-8') as f:
        f.write(head)
        for a, b, g in events:
            if b - a < 0.05:
                continue
            f.write('Dialogue: 0,%s,%s,Default,,0,0,0,,%s\n' % (ass_time(a), ass_time(b), colorize(g)))
        for a, b, g in labels:
            if b - a < 0.05:
                continue
            f.write('Dialogue: 1,%s,%s,Label,,0,0,0,,{\\fad(200,150)}%s\n' % (ass_time(a), ass_time(b), g))


def label_text(txt, chip=None):
    # small green bar + text; optional leading chip in green
    body = re.sub(r'\b([A-Z][A-Z]+(?: [A-Z][A-Z]+)*)\b',
                  lambda m: '{\\c&H2DE29B&}' + m.group(1) + '{\\c&HFFFFFF&}', txt)
    prefix = '{\\c&H2DE29B&}┃{\\c&HFFFFFF&} '
    if chip:
        prefix = '{\\c&H2DE29B&}┃ ' + chip + '{\\c&HFFFFFF&}  '
    return prefix + body


# ---------- audio ----------
def rd(path, ch, ss=None, to=None):
    cmd = ['ffmpeg', '-v', 'error']
    if ss is not None:
        cmd += ['-ss', str(ss)]
        if to is not None:
            cmd += ['-to', str(to)]
    cmd += ['-i', path, '-f', 'f32le', '-ac', str(ch), '-ar', str(SR), '-']
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32).reshape(-1, ch).copy()


def put(arr, x, t0):
    s0 = int(round(t0 * SR))
    if x.ndim == 1:
        x = x.reshape(-1, 1)
        if arr.ndim == 1:
            arr = arr  # still 1d
            e = min(len(arr), s0 + len(x))
            if e > s0:
                arr[s0:e] += x[:e - s0, 0]
            return
    if arr.ndim == 1:
        e = min(len(arr), s0 + len(x))
        if e > s0:
            arr[s0:e] += x[:e - s0].reshape(-1)[:e - s0]
        return
    e = min(len(arr), s0 + len(x))
    if e > s0:
        arr[s0:e] += x[:e - s0]


def xfade_join(chunks, sr=SR, fade=XFADE):
    """Join 2-D float arrays with a short equal-power crossfade."""
    if not chunks:
        return np.zeros((0, 2), np.float32)
    nch = chunks[0].shape[1] if chunks[0].ndim == 2 else 1
    def as2(a):
        a = np.array(a, dtype=np.float32, copy=True)
        return a if a.ndim == 2 else a.reshape(-1, 1)
    out = as2(chunks[0])
    nf = int(round(fade * sr))
    for c in chunks[1:]:
        c = as2(c)
        if nf > 0 and len(out) > nf and len(c) > nf:
            fade_out = np.linspace(1, 0, nf, dtype=np.float32)[:, None]
            fade_in = np.linspace(0, 1, nf, dtype=np.float32)[:, None]
            out[-nf:] = out[-nf:] * fade_out + c[:nf] * fade_in
            out = np.concatenate([out, c[nf:]], 0)
        else:
            out = np.concatenate([out, c], 0)
    return out


def take_piece(take, a, b, out):
    subprocess.run(['ffmpeg', '-v', 'error', '-y',
                    '-ss', str(max(0, a - 0.05)), '-to', str(b + 0.12), '-i', take,
                    '-af', 'atempo=1.05,aresample=48000', '-ac', '1', '-c:a', 'pcm_f32le', out], check=True)
    return float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                 '-of', 'csv=p=0', out], capture_output=True, text=True).stdout)


def body_plan(n):
    """List of body ranges: (src0, src1, shots) where shots are scene dicts clipped to [src0,src1]."""
    ids = [s['id'] for s in SC]
    out = []
    for a, b, t0o, t1o in BODY[n]:
        seg = ids[ids.index(a): ids.index(b) + 1]
        t0 = BY[seg[0]]['start'] if t0o is None else t0o
        t1 = BY[seg[-1]]['end'] if t1o is None else t1o
        shots = []
        for sid in seg:
            s = dict(BY[sid])  # copy
            # clip to range
            if s['end'] <= t0 or s['start'] >= t1:
                continue
            s['start'] = max(s['start'], t0)
            s['end'] = min(s['end'], t1)
            if s['end'] - s['start'] >= 0.08:
                shots.append(s)
        out.append((t0, t1, shots))
    return out


def render_shot(s, nfr, out, cx_map, n=None):
    sid = s['id']
    if sid == 'S126':
        # body-side S126 is replaced by the end card in the timeline; shouldn't be called
        end_card(nfr, out)
        return
    # Short 6 opens on this card under the hook overlay — use the photo, not typography
    if sid == 'S070' and n == 6:
        vert_kb('images/real_licensed/temple_2014_ccby.jpg', 'slow push-in', nfr, out, cx=0.10)
        return
    st = s['shot_type']
    if st in ('REAL_KB', 'AI_IMAGE'):
        vert_kb(s['asset'], s['camera'], nfr, out, cx=cx_map.get(sid))
    elif st == 'AI_I2V':
        # if the shot is trimmed at the start, offset into the clip
        orig = BY[sid]
        start = max(0.0, s['start'] - orig['start'])
        vert_i2v(sid, nfr, out, cx=cx_map.get(sid, 0.5), start=start)
    else:
        vert_card(s, nfr, out)


def build(n, cx_map=None):
    if cx_map is None:
        cx_map = CX
    name = NAMES[n]
    print('==== building', name, '====', flush=True)
    plan = body_plan(n)
    paid_hook = n in TAKES  # shorts 1–3 have recorded hook/end VO

    hook_len = 0.0
    end_len = 0.0
    hd = ed = 0.0
    if paid_hook:
        take = EPD + '/shorts/audio/short%d_hook_end.mp3' % n
        hd = take_piece(take, *TAKES[n]['hook'], TMP + '/s%d_hook.wav' % n)
        ed = take_piece(take, *TAKES[n]['end'], TMP + '/s%d_end.wav' % n)
        hook_len = snap(0.15 + hd + 0.25)
        end_len = snap(0.20 + ed + 0.80)
    else:
        # S126 range is the last body plan entry; end card covers its tail
        # hook is overlay only
        hook_len = 0.0
        end_len = 0.0

    # timeline of picture segments
    tl = []
    t = 0.0
    if paid_hook:
        tl.append(('hook', t, hook_len, None))
        t += hook_len
    body_ranges = []  # (src0, src1, at_in_short)
    cta_at = None
    for (src0, src1, shots) in plan:
        is_cta = (shots and shots[0]['id'] == 'S126' and not paid_hook)
        if is_cta:
            # last body frame hold + end card, audio is S126
            hold = max(0.15, (src1 - src0) - END_CARD_DUR)
            hold = snap(hold)
            card = snap(src1 - src0 - hold)
            if card < 1.8:
                card = snap(END_CARD_DUR)
                hold = snap(max(0.1, (src1 - src0) - card))
            body_ranges.append((src0, src1, t))
            cta_at = t
            if shots and len(plan) >= 2:
                # hold is a freeze of the last non-CTA shot — we'll render a still later
                tl.append(('hold_last', t, hold, plan[-2][2][-1] if plan[-2][2] else shots[0]))
            else:
                tl.append(('hold_last', t, hold, shots[0]))
            t += hold
            tl.append(('end', t, card, None))
            t += card
        else:
            body_ranges.append((src0, src1, t))
            for s in shots:
                du = s['end'] - s['start']
                tl.append(('shot', t + (s['start'] - src0), du, s))
            t += (src1 - src0)
    if paid_hook:
        tl.append(('end', t, end_len, None))
        t += end_len
    total = snap(t)
    # snap each segment's start to frames by reconstructing
    print(name, 'total %.2f s' % total, 'hook %.2f end-related %.2f' % (hook_len, end_len if paid_hook else END_CARD_DUR), flush=True)

    # --- video ---
    vids = []
    last_shot_frame = None
    for k, (kind, st, du, s) in enumerate(tl):
        f0 = round(st * 30)
        f1 = round((st + du) * 30)
        nfr = max(1, f1 - f0)
        out = TMP + '/s%d_%02d.mp4' % (n, k)
        vids.append(out)
        if kind == 'hook':
            raw = TMP + '/s%d_hookraw.mp4' % n
            typ, a = HOOK_VIS[n]
            if typ == 'kb':
                vert_kb(a, 'push-in on flag' if n == 1 else 'push-in', nfr, raw,
                        cx=cx_map.get('hook%d' % n), fast=True)
            else:
                vert_i2v(a, nfr, raw, cx=cx_map.get(a, 0.5))
            apply_hook_overlay(n, nfr, raw, out)
        elif kind == 'end':
            end_card(nfr, out)
        elif kind == 'hold_last':
            # 1-frame ken burns / last shot, looped
            one = TMP + '/s%d_holdsrc.mp4' % n
            render_shot(s, max(8, min(nfr, 24)), one, cx_map, n=n)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', one, '-vf',
                            'tpad=stop_mode=clone:stop_duration=8,trim=end_frame=%d,setpts=PTS-STARTPTS' % nfr,
                            '-frames:v', str(nfr), '-c:v', 'libx264', '-preset', 'veryfast',
                            '-crf', '14', '-pix_fmt', 'yuv420p', '-r', '30', out], check=True)
        else:
            render_shot(s, nfr, out, cx_map, n=n)
            last_shot_frame = out

    # For shorts 4–6, overlay hook on the *timeline start* (first body clip(s)) at mux time
    concat = TMP + '/s%d_concat.txt' % n
    with open(concat, 'w') as f:
        for v in vids:
            f.write("file '%s'\n" % v)

    # --- audio mix ---
    Nsamp = int(round(total * SR))
    vo = np.zeros(Nsamp, np.float32)
    mus = np.zeros((Nsamp, 2), np.float32)

    def put1(arr, x, t0):
        s0 = int(round(t0 * SR))
        x = np.asarray(x, np.float32)
        if x.ndim == 2:
            x = x[:, 0]
        e = min(len(arr), s0 + len(x))
        if e > s0:
            arr[s0:e] += x[:e - s0]

    def put2(arr, x, t0):
        s0 = int(round(t0 * SR))
        x = np.asarray(x, np.float32)
        if x.ndim == 1:
            x = np.repeat(x[:, None], 2, 1)
        e = min(len(arr), s0 + len(x))
        if e > s0:
            arr[s0:e] += x[:e - s0]

    if paid_hook:
        put1(vo, rd(TMP + '/s%d_hook.wav' % n, 1)[:, 0], 0.15)
        # body slices (no extra xfade needed — they are already continuous internally;
        # short 1 has a gap between S086 and S088, which we keep as a hard join with 30 ms xfade)
        body_chunks_vo = []
        body_chunks_mx = []
        ats = []
        for (src0, src1, at) in body_ranges:
            body_chunks_vo.append((at, rd(EPD + '/narration/full_narration.wav', 1, src0, src1)[:, 0]))
            mx = rd(EPD + '/_build/edit/music_bus.wav', 2, src0, src1) + rd(EPD + '/_build/edit/sfx_bus.wav', 2, src0, src1)
            k = int(0.25 * SR)
            if len(mx) > 2 * k:
                mx[:k] *= np.linspace(0, 1, k)[:, None]
                mx[-k:] *= np.linspace(1, 0, k)[:, None]
            body_chunks_mx.append((at, mx))
            ats.append(at)
        # if multiple body ranges, xfade VO/MX at the join
        if len(body_chunks_vo) == 1:
            put1(vo, body_chunks_vo[0][1], body_chunks_vo[0][0])
            put2(mus, body_chunks_mx[0][1], body_chunks_mx[0][0])
        else:
            # place first, then xfade subsequent into the running buffers
            put1(vo, body_chunks_vo[0][1], body_chunks_vo[0][0])
            put2(mus, body_chunks_mx[0][1], body_chunks_mx[0][0])
            for i in range(1, len(body_chunks_vo)):
                at, x = body_chunks_vo[i]
                # overlap 30 ms with whatever is already in the buffer
                put1(vo, x, at)  # may click; we'll do a proper splice below
        # redo multi-range as a proper splice into a continuous body then place
        if len(body_chunks_vo) > 1:
            # zero the body region and resplice
            body_start = body_chunks_vo[0][0]
            vo[int(body_start * SR):] = 0
            mus[int(body_start * SR):] = 0
            vo_j = xfade_join([c[1].reshape(-1, 1) for c in body_chunks_vo], fade=XFADE)[:, 0]
            mx_j = xfade_join([c[1] for c in body_chunks_mx], fade=XFADE)
            put1(vo, vo_j, body_start)
            put2(mus, mx_j, body_start)
        put1(vo, rd(TMP + '/s%d_end.wav' % n, 1)[:, 0], total - end_len + 0.2)
        m1 = rd(EPD + '/audio/music/M1_cold_open_tension.mp3', 2, 30, 30 + hook_len) * (10 ** (-8 / 20))
        k = int(0.3 * SR)
        if len(m1) > k:
            m1[-k:] *= np.linspace(1, 0, k)[:, None]
        put2(mus, m1, 0)
        m2 = rd(EPD + '/audio/music/M2_title_sting.mp3', 2) * (10 ** (-13 / 20))
        put2(mus, m2[:int(end_len * SR)], total - end_len)
        imp = rd(EPD + '/audio/sfx/X5_deep_impact.mp3', 2)
        imp = imp / max(1e-6, np.abs(imp).max()) * 10 ** (-9 / 20)
        put2(mus, imp, 0.0)
    else:
        # shorts 4–6: splice body ranges + S126 at natural pauses, 30 ms xfades
        vo_chunks, mx_chunks = [], []
        for (src0, src1, at) in body_ranges:
            vo_chunks.append(rd(EPD + '/narration/full_narration.wav', 1, src0, src1)[:, 0].reshape(-1, 1))
            mx = rd(EPD + '/_build/edit/music_bus.wav', 2, src0, src1) + rd(EPD + '/_build/edit/sfx_bus.wav', 2, src0, src1)
            vo_chunks  # noqa
            mx_chunks.append(mx)
        vo_j = xfade_join(vo_chunks, fade=XFADE)[:, 0]
        mx_j = xfade_join(mx_chunks, fade=XFADE)
        # short fades at the very start/end of the short
        k = int(0.12 * SR)
        if len(vo_j) > 2 * k:
            vo_j[:k] *= np.linspace(0, 1, k)
            vo_j[-k:] *= np.linspace(1, 0, k)
        if len(mx_j) > 2 * k:
            mx_j[:k] *= np.linspace(0, 1, k)[:, None]
            mx_j[-k:] *= np.linspace(1, 0, k)[:, None]
        put1(vo, vo_j, 0.0)
        put2(mus, mx_j, 0.0)
        # subtle sting under the end card
        tail_t = total - END_CARD_DUR
        try:
            m2 = rd(EPD + '/audio/music/M2_title_sting.mp3', 2) * (10 ** (-14 / 20))
            put2(mus, m2[:int(END_CARD_DUR * SR)], tail_t)
        except Exception:
            pass
        try:
            imp = rd(EPD + '/audio/sfx/X5_deep_impact.mp3', 2)
            imp = imp / max(1e-6, np.abs(imp).max()) * 10 ** (-12 / 20)
            put2(mus, imp, 0.0)
        except Exception:
            pass

    mix = mus + np.repeat(vo[:, None], 2, 1)
    # safety clip prevention before measure
    peak = np.max(np.abs(mix)) if mix.size else 1
    if peak > 0.95:
        mix = mix * (0.95 / peak)
    pre = TMP + '/s%d_pre.wav' % n
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ac', '2', '-ar', str(SR), '-i', '-', pre],
                   input=mix.astype(np.float32).tobytes(), check=True)
    o = subprocess.run(['ffmpeg', '-nostats', '-i', pre, '-af', 'ebur128', '-f', 'null', '-'],
                       capture_output=True, text=True).stderr
    I = float([l for l in o.splitlines() if l.strip().startswith('I:')][-1].split()[1])
    master = TMP + '/s%d_master.wav' % n
    # limiter 0.84 ≈ -1.5 dBTP
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', pre,
                    '-af', 'volume=%.2fdB,alimiter=limit=0.84:attack=3:release=60:level=false' % (-14.0 - I),
                    '-c:a', 'pcm_s24le', master], check=True)

    # --- subtitles + labels ---
    ev, labels = [], []
    if paid_hook:
        ev += chunks_from(HOOK_TXT[n], 0.15, 0.15 + hd - 0.1)
        for (src0, src1, at) in body_ranges:
            for (a, b, txt) in chunk_words(src0, src1):
                ev.append((a - src0 + at, b - src0 + at, txt))
        ev += chunks_from(END_TXT[n], total - end_len + 0.2, total - end_len + 0.2 + ed - 0.1)
        # section label after hook, until end card
        labels.append((hook_len + 0.15, total - end_len - 0.05,
                       label_text(SECTION[n])))
        # per-shot OST labels on photo/i2v (not on designed cards)
        t_cursor = hook_len
        for (src0, src1, shots) in plan:
            for s in shots:
                if s['shot_type'] == 'CARD' or s['id'] in C.SPECIAL:
                    continue
                ost = (s.get('on_screen_text') or '').replace('\n', ' · ').strip()
                if not ost:
                    continue
                st = t_cursor + (s['start'] - src0)
                en = st + (s['end'] - s['start'])
                labels.append((st + 0.20, en - 0.10, label_text(ost)))
            t_cursor += (src1 - src0)
    else:
        for (src0, src1, at) in body_ranges:
            for (a, b, txt) in chunk_words(src0, src1):
                ev.append((a - src0 + at, b - src0 + at, txt))
        # hide section label during hook overlay and during end card
        lab_start = HOOK_OV_DUR + 0.1
        lab_end = total - END_CARD_DUR - 0.05
        chip = 'HISTORICAL ACCOUNT' if n == 5 else None
        labels.append((lab_start, lab_end, label_text(SECTION[n], chip=chip)))
        t_cursor = 0.0
        for (src0, src1, shots) in plan:
            is_cta = shots and shots[0]['id'] == 'S126'
            if is_cta:
                t_cursor += (src1 - src0)
                continue
            for s in shots:
                if s['shot_type'] == 'CARD' or s['id'] in C.SPECIAL:
                    continue
                ost = (s.get('on_screen_text') or '').replace('\n', ' · ').strip()
                if not ost:
                    continue
                st = t_cursor + (s['start'] - src0)
                en = st + (s['end'] - s['start'])
                # don't fight the hook overlay
                st = max(st, HOOK_OV_DUR)
                if en - st > 0.3:
                    chip_s = 'HISTORICAL ACCOUNT' if n == 5 else None
                    labels.append((st + 0.15, en - 0.08, label_text(ost, chip=chip_s)))
            t_cursor += (src1 - src0)

    ass = TMP + '/s%d.ass' % n
    write_ass(ev, labels, ass)

    # --- final mux ---
    out = SH + '/%s.mp4' % name
    endst = total - (end_len if paid_hook else END_CARD_DUR)
    hook_png = hook_overlay_png(n)
    # logo: x=W-w-44, y=90, hidden on the end card
    if paid_hook:
        fc = ("[0:v]ass=%s:shaping=complex[s];"
              "[2:v]scale=150:-1:flags=lanczos,format=rgba,colorchannelmixer=aa=0.85[lg];"
              "[s][lg]overlay=W-w-44:90:enable='lt(t\\,%.3f)',format=yuv420p[v]") % (ass, endst)
        cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', concat,
               '-i', master, '-i', R.LOGO, '-filter_complex', fc,
               '-map', '[v]', '-map', '1:a',
               '-c:v', 'libx264', '-profile:v', 'high', '-preset', 'medium', '-crf', '19', '-r', '30',
               '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-shortest',
               '-movflags', '+faststart', out]
    else:
        # hook overlay on first HOOK_OV_DUR seconds, with fade
        fc = ("[3:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=%.3f:d=0.35:alpha=1[hov];"
              "[0:v][hov]overlay=0:0:enable='lt(t\\,%.3f)'[h];"
              "[h]ass=%s:shaping=complex[s];"
              "[2:v]scale=150:-1:flags=lanczos,format=rgba,colorchannelmixer=aa=0.85[lg];"
              "[s][lg]overlay=W-w-44:90:enable='lt(t\\,%.3f)',format=yuv420p[v]"
              ) % (HOOK_OV_DUR - 0.35, HOOK_OV_DUR, ass, endst)
        cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', concat,
               '-i', master, '-i', R.LOGO, '-loop', '1', '-t', '%.3f' % total, '-i', hook_png, '-filter_complex', fc,
               '-map', '[v]', '-map', '1:a',
               '-c:v', 'libx264', '-profile:v', 'high', '-preset', 'medium', '-crf', '19', '-r', '30',
               '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-shortest',
               '-movflags', '+faststart', out]
    subprocess.run(cmd, check=True)
    print('wrote', out, 'dur', total, flush=True)
    return out, total


# ---------- crop preview & contact sheets ----------
def mid_frame_shot(s, cx, dest):
    """Render a single 1080x1920 mid-frame for crop checking."""
    nfr = 2
    tmp = dest + '.tmp.mp4'
    st = s['shot_type']
    if st in ('REAL_KB', 'AI_IMAGE'):
        vert_kb(s['asset'], s['camera'], nfr, tmp, cx=cx)
    elif st == 'AI_I2V':
        # mid of the original clip
        orig = BY[s['id']]
        start = max(0.0, (orig['end'] - orig['start']) * 0.45)
        vert_i2v(s['id'], nfr, tmp, cx=cx if cx is not None else 0.5, start=start)
    else:
        # mid of the card
        # temporarily give the scene a duration
        ss = dict(s)
        vert_card(ss, 24, tmp)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '0.03', '-i', tmp, '-frames:v', '1', '-q:v', '2', dest], check=True)
    try:
        os.remove(tmp)
    except OSError:
        pass


def contact_sheet(paths, out, tw=270, th=480, cols=4, captions=None):
    n = len(paths)
    rows = int(math.ceil(n / cols))
    canvas = Image.new('RGB', (cols * tw, rows * th), (8, 10, 14))
    for i, p in enumerate(paths):
        if not os.path.exists(p):
            continue
        im = Image.open(p).convert('RGB')
        im = im.resize((tw, th), Image.LANCZOS)
        if captions and i < len(captions) and captions[i]:
            d = ImageDraw.Draw(im)
            d.rectangle([0, th - 36, tw, th], fill=(0, 0, 0))
            # caption may be Telugu; use textlib at small size
            cap = captions[i]
            try:
                T.draw(d, 6, th - 10, cap[:28], 18, WHITE)
            except Exception:
                pass
        r, c = divmod(i, cols)
        canvas.paste(im, (c * tw, r * th))
    canvas.save(out, quality=90)
    return out


def preview_crops(which=None):
    ids = []
    ns = which or [1, 2, 3, 4, 5, 6]
    for n in ns:
        for a, b, _, _ in BODY[n]:
            all_ids = [s['id'] for s in SC]
            for sid in all_ids[all_ids.index(a): all_ids.index(b) + 1]:
                if sid not in ids:
                    ids.append(sid)
    dest_dir = TMP + '/crop_preview'
    os.makedirs(dest_dir, exist_ok=True)
    paths, caps = [], []
    for sid in ids:
        s = BY[sid]
        if s['shot_type'] == 'CARD' or sid in C.SPECIAL or sid == 'S126':
            continue
        cx = CX.get(sid, 0.5)
        dest = dest_dir + '/%s_cx%.2f.jpg' % (sid, cx)
        print('preview', sid, s['shot_type'], 'cx', cx, flush=True)
        try:
            mid_frame_shot(s, cx, dest)
            paths.append(dest)
            caps.append('%s cx=%.2f' % (sid, cx))
        except Exception as e:
            print('  FAIL', sid, e, flush=True)
    out = QC + '/crop_preview_sheet.jpg'
    # 5 columns so many shots stay legible; also write in batches of 8? We'll do a wider grid
    cols = 5
    contact_sheet(paths, out, tw=216, th=384, cols=cols, captions=caps)
    print('wrote', out, 'n=', len(paths), flush=True)
    return out, paths, caps


def sheet_for_short(n, total=None):
    path = SH + '/%s.mp4' % NAMES[n]
    if total is None:
        total = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                      '-of', 'csv=p=0', path], capture_output=True, text=True).stdout)
    # 8 times: hook, early body, a card/diagram-ish mid, mid, later, late, pre-end, end card
    # even spread, always include ~0.8s (hook) and total-1.2 (end)
    ts = [0.8]
    for i in range(1, 7):
        ts.append(round((total - 1.6) * i / 7 + 0.3, 2))
    ts.append(max(ts[-1] + 0.4, total - 1.15))
    ts = [min(t, max(0.05, total - 0.08)) for t in ts]
    # unique, keep 8
    uniq = []
    for t in ts:
        if not uniq or abs(t - uniq[-1]) > 0.35:
            uniq.append(t)
    while len(uniq) < 8:
        uniq.append(min(total - 0.1, uniq[-1] + (total / 9)))
    uniq = uniq[:8]
    frames = []
    for i, t in enumerate(uniq):
        dest = QC + '/short%d_f%d.jpg' % (n, i)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(t), '-i', path,
                        '-frames:v', '1', '-q:v', '2', dest], check=True)
        frames.append(dest)
    out = QC + '/short%d_sheet.jpg' % n
    caps = ['t=%.1fs' % t for t in uniq]
    contact_sheet(frames, out, tw=270, th=480, cols=4, captions=caps)
    # also keep a named copy matching the brief
    named = QC + '/%s_sheet.jpg' % NAMES[n]
    if named != out:
        subprocess.run(['cp', '-f', out, named])
    print('sheet', out, 'times', uniq, flush=True)
    return out, uniq


def measure(path):
    dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                '-of', 'csv=p=0', path], capture_output=True, text=True).stdout)
    size = os.path.getsize(path)
    streams = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                              '-show_entries', 'stream=width,height,r_frame_rate,codec_name',
                              '-of', 'csv=p=0', path], capture_output=True, text=True).stdout.strip()
    o = subprocess.run(['ffmpeg', '-nostats', '-i', path, '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True, text=True).stderr
    def grab(prefix):
        lines = [l.strip() for l in o.splitlines() if l.strip().startswith(prefix)]
        return lines[-1] if lines else '?'
    I = grab('I:')
    TP = grab('Peak:') if 'Peak:' in o else grab('True peak:')
    # also Integrated and True peak from Summary
    integ = None
    tpeak = None
    for l in o.splitlines():
        if 'I:' in l and 'LUFS' in l:
            try:
                integ = float(l.split('I:')[1].split()[0])
            except Exception:
                pass
        if 'Peak:' in l and 'dBFS' in l:
            try:
                tpeak = float(l.split('Peak:')[1].split()[0])
            except Exception:
                pass
        if 'True peak:' in l:
            try:
                tpeak = float(l.split('True peak:')[1].split()[0])
            except Exception:
                pass
    return dict(path=path, dur=dur, size=size, streams=streams, I=integ, TP=tpeak, raw_I=I, raw_TP=TP)



def remux(n, total=None):
    """Re-mux an already-built short so the hook overlay is actually visible."""
    name = NAMES[n]
    concat = TMP + '/s%d_concat.txt' % n
    master = TMP + '/s%d_master.wav' % n
    ass = TMP + '/s%d.ass' % n
    if not (os.path.exists(concat) and os.path.exists(master) and os.path.exists(ass)):
        raise FileNotFoundError('missing concat/master/ass for short %d' % n)
    if total is None:
        total = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                      '-of', 'csv=p=0', master], capture_output=True, text=True).stdout)
    paid_hook = n in TAKES
    if paid_hook:
        first = open(concat).readline().split("'")[1]
        hook_len = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                         '-of', 'csv=p=0', first], capture_output=True, text=True).stdout)
        end_len = 0
        # end card is the last concat entry
        last = open(concat).read().strip().splitlines()[-1].split("'")[1]
        end_len = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                        '-of', 'csv=p=0', last], capture_output=True, text=True).stdout)
        endst = total - end_len
    else:
        hook_len = HOOK_OV_DUR
        endst = total - END_CARD_DUR
    hook_png = hook_overlay_png(n)
    out = SH + '/%s.mp4' % name
    fc = ("[3:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=%.3f:d=0.35:alpha=1[hov];"
          "[0:v][hov]overlay=0:0:enable='lt(t\\,%.3f)'[h];"
          "[h]ass=%s:shaping=complex[s];"
          "[2:v]scale=150:-1:flags=lanczos,format=rgba,colorchannelmixer=aa=0.85[lg];"
          "[s][lg]overlay=W-w-44:90:enable='lt(t\\,%.3f)',format=yuv420p[v]"
          ) % (hook_len - 0.35, hook_len, ass, endst)
    cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', concat,
           '-i', master, '-i', R.LOGO, '-loop', '1', '-t', '%.3f' % total, '-i', hook_png,
           '-filter_complex', fc, '-map', '[v]', '-map', '1:a',
           '-c:v', 'libx264', '-profile:v', 'high', '-preset', 'medium', '-crf', '19', '-r', '30',
           '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-shortest',
           '-movflags', '+faststart', out]
    subprocess.run(cmd, check=True)
    print('remuxed', out, 'hook_len', hook_len, 'total', total, flush=True)
    return out, total


if __name__ == '__main__':
    args = sys.argv[1:] or ['all']
    if args[0] == 'preview':
        preview_crops()
    elif args[0] == 'sheet':
        ns = [int(x) for x in args[1].split(',')] if len(args) > 1 else [1, 2, 3, 4, 5, 6]
        for n in ns:
            sheet_for_short(n)
    elif args[0] == 'remux':
        ns = [int(x) for x in args[1].split(',')] if len(args) > 1 else [1, 2, 3, 4, 5, 6]
        for n in ns:
            print(remux(n))
    elif args[0] == 'measure':
        for n in range(1, 7):
            p = SH + '/%s.mp4' % NAMES[n]
            if os.path.exists(p):
                print(measure(p))
    else:
        if args[0] == 'all':
            ns = [1, 2, 3, 4, 5, 6]
        else:
            ns = [int(x) for x in args[0].split(',')]
        for n in ns:
            print(build(n))
