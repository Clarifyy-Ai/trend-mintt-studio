import sys, os, json, subprocess, math
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from render import build_plan, load_scenes, card_events, fr, FPS, EP
SR = 48000; TOT = 717.38; NS = int(round(TOT * SR))
A = EP + '/audio/'
def dec(path, ch=2):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-f', 'f32le', '-ac', str(ch), '-ar', str(SR), '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, ch).copy()
def lufs(x):
    # approximate integrated loudness via ffmpeg ebur128 on temp
    p = '/tmp/_l.wav'; import wave
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ac', '2', '-ar', str(SR), '-i', '-', p], input=x.astype(np.float32).tobytes(), check=True)
    o = subprocess.run(['ffmpeg', '-nostats', '-i', p, '-af', 'ebur128', '-f', 'null', '-'], capture_output=True, text=True).stderr
    return float([l for l in o.splitlines() if l.strip().startswith('I:')][-1].split()[1])
def db(g): return 10 ** (g / 20)
def place(bus, x, t0, gain_db=0, fi=0.0, fo=0.0, maxlen=None):
    x = x.copy()
    if maxlen is not None: x = x[:int(maxlen * SR)]
    n = len(x)
    if fi > 0: k = min(n, int(fi * SR)); x[:k] *= np.linspace(0, 1, k)[:, None]
    if fo > 0: k = min(n, int(fo * SR)); x[n - k:] *= np.linspace(1, 0, k)[:, None]
    s = int(t0 * SR); e = min(len(bus), s + n)
    if e > s: bus[s:e] += x[:e - s] * db(gain_db)
def loop(x, dur):
    n = int(dur * SR); reps = n // len(x) + 1
    # crossfade loop seams 0.2s
    out = np.concatenate([x] * reps)[:n]; return out

vo = dec(EP + '/narration/full_narration.wav', 1)[:, 0]
vo = np.pad(vo, (0, max(0, NS - len(vo))))[:NS]
music = np.zeros((NS, 2), np.float32); sfx = np.zeros((NS, 2), np.float32)
M = {k: dec(A + 'music/%s.mp3' % k) for k in ['M1_cold_open_tension', 'M2_title_sting', 'M3_investigative_bed', 'M4_storm_tension', 'M5_mythbuster_pulse', 'M6_calm_conclusion']}
ML = {k: lufs(v) for k, v in M.items()}; print('music LUFS', ML)
BED = -24.0
cues = [('M1_cold_open_tension', 0, 0.0, 75.80, BED, 1.5, 1.2),
        ('M2_title_sting', 0, 75.80, 82.3, -18.0, 0.02, 1.8),
        ('M3_investigative_bed', 0, 80.10, 166.88, BED, 2.0, 1.5),
        ('M4_storm_tension', 0, 167.18, 238.01, BED, 1.5, 1.5),
        ('M3_investigative_bed', 0, 238.31, 373.69, BED, 2.0, 1.5),
        ('M5_mythbuster_pulse', 0, 373.99, 553.38, BED, 1.5, 1.5),
        ('M6_calm_conclusion', 0, 553.68, 612.09, BED, 2.0, 1.5),
        ('M1_cold_open_tension', 30.0, 612.39, 655.33, BED + 1, 1.5, 1.5),
        ('M6_calm_conclusion', 60.0, 655.63, 709.38, BED, 2.0, 1.5),
        ('M2_title_sting', 0, 709.38, 717.38, -19.0, 0.02, 2.5)]
for k, off, t0, t1, tgt, fi, fo in cues:
    x = M[k][int(off * SR):]
    place(music, x, t0, tgt - ML[k], fi, fo, maxlen=t1 - t0)
# music drops before reveal beats
DROPS = [410.52, 432.50, 492.79, 505.36, 528.12, 645.61]
for t in DROPS:
    a = int((t - 0.7) * SR); b = int(t * SR); r = int(0.08 * SR)
    g = np.ones(b - a + r, np.float32); g[:r] = np.linspace(1, 0, r); g[r:b - a] = 0; g[b - a:] = np.linspace(0, 1, r)
    music[a - r // 2: a - r // 2 + len(g)] *= 1  # keep shape simple below
    env = np.ones(NS, np.float32)
    env[a:a + r] = np.linspace(1, 0, r); env[a + r:b] = 0; env[b:b + r] = np.linspace(0, 1, r)
    music *= env[:, None]
# sidechain ducking from VO
hop = 480; nb = NS // hop
rms = np.sqrt(np.mean(vo[:nb * hop].reshape(nb, hop) ** 2, axis=1) + 1e-12); edb = 20 * np.log10(rms)
target = -7.0 * np.clip((edb + 48) / 10, 0, 1)
g = np.zeros(nb); cur = 0.0
for i in range(nb):
    tg = target[i]; c = 0.5 if tg < cur else 0.03   # fast attack (10ms frames), slow release
    cur += (tg - cur) * c; g[i] = cur
gl = np.interp(np.arange(NS) / hop, np.arange(nb), g)
music *= db(gl)[:, None].astype(np.float32)
# ---------- SFX ----------
X = {k: dec(A + 'sfx/%s.mp3' % k) for k in ['X1_typewriter', 'X2_wind_height', 'X3_sea_waves', 'X4_crowd_ambience', 'X5_deep_impact', 'X6_flag_flutter', 'X7_temple_bell']}
XL = {k: lufs(v) for k, v in X.items() if k not in ('X1_typewriter',)}; print('sfx LUFS', XL)
def amb(k, t0, t1, tgt, fi=0.8, fo=0.8):
    place(sfx, loop(X[k], t1 - t0), t0, tgt - XL[k], fi, fo)
for t0, t1 in [(0.0, 75.8), (612.39, 655.33)]: amb('X2_wind_height', t0, t1, -30)
amb('X2_wind_height', 167.18, 238.01, -34)
for t0, t1 in [(0, 5.53), (46.23, 50.66), (112.39, 118.12), (612.39, 618.26)]: amb('X3_sea_waves', t0, t1, -28, 0.5, 0.6)
amb('X3_sea_waves', 655.63, 681.0, -32, 1.5, 2.0)
for t0, t1 in [(254.33, 261.19), (285.10, 289.14), (666.70, 672.24)]: amb('X4_crowd_ambience', t0, t1, -30, 0.6, 0.6)
sc = {s['id']: s for s in load_scenes()}
for sid in ['S002', 'S005', 'S010', 'S013', 'S089', 'S098', 'S113', 'S114', 'S115', 'S118', 'S119']:
    amb('X6_flag_flutter', sc[sid]['start'], sc[sid]['end'], -29, 0.3, 0.4)
for t in [75.80, 410.52, 432.50, 505.36, 528.12]: place(sfx, X['X5_deep_impact'], t, -7 - 20*np.log10(np.abs(X['X5_deep_impact']).max()), 0, 0.3)
for t in [238.31, 634.10, 645.61]: place(sfx, X['X7_temple_bell'], t, -14 - 20*np.log10(np.abs(X['X7_temple_bell']).max()), 0, 1.0)
# typewriter clicks: detect onsets in X1
x1 = X['X1_typewriter']; m = np.abs(x1).mean(1)
w = 240; e = np.convolve(m, np.ones(w) / w, 'same'); thr = e.max() * 0.35
on = []; i = 0
while i < len(e):
    if e[i] > thr: on.append(max(0, i - 120)); i += int(0.07 * SR)
    else: i += 1
clicks = [x1[o:o + int(0.09 * SR)].copy() for o in on]
clicks = [c * np.linspace(1, 0, len(c))[:, None] ** 0.5 for c in clicks if len(c) > 1000]
print('typewriter clicks found', len(clicks))
plan = build_plan(); nclick = 0
for p in plan:
    if p['kind'] != 'CARD': continue
    for j, tt in enumerate(card_events(p['s'], p['n'], sc)):
        c = clicks[(nclick) % len(clicks)]; nclick += 1
        place(sfx, c, p['f0'] / FPS + tt, -17 - 20*np.log10(np.abs(c).max()+1e-9), 0, 0)
print('placed clicks', nclick)
mix = music + sfx + np.repeat(vo[:, None], 2, 1)
np.save('/tmp/mix_parts_peak.npy', np.array([np.abs(music).max(), np.abs(sfx).max()]))
out = EP + '/_build/edit/mix_premaster.wav'
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ac', '2', '-ar', str(SR), '-i', '-', '-c:a', 'pcm_f32le', out], input=mix.astype(np.float32).tobytes(), check=True)
for nm, arr in [('music_bus', music), ('sfx_bus', sfx)]:
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ac', '2', '-ar', str(SR), '-i', '-', '-c:a', 'pcm_s24le', EP + '/_build/edit/%s.wav' % nm], input=arr.astype(np.float32).tobytes(), check=True)
print('premaster written')
