import sys, os, subprocess, json, math
sys.path.insert(0, os.path.dirname(__file__))
from render import *
from multiprocessing import Pool
os.makedirs(SEG, exist_ok=True)
PLAN = build_plan(); SC = load_scenes(); BY = {s['id']: s for s in SC}

def enc_cmd(out, grade):
    vf = ['-vf', grade] if grade else []
    return ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '%dx%d' % (W, H), '-r', str(FPS), '-i', '-'] + vf + \
           ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv420p', '-r', str(FPS), out]

def fade_arr(a, k, n, p):
    f = 1.0
    fi = 15 if p.get('id') == 'S001' else 8
    if p.get('fade_in') and k < fi: f = min(f, (k + 1) / (fi + 1))
    if p.get('fade_out') and k >= n - 8: f = min(f, (n - k) / 9)
    if f < 1: a = (a.astype(np.float32) * f).astype(np.uint8)
    return a

def last_frame_of(i):
    p = PLAN[i]
    if p['kind'] == 'gap': return Image.new('RGB', (W, H), (0, 0, 0))
    if p['kind'] == 'CARD': return card_frame(p['s'], p['n'] - 1, p['n'], BY)
    tmp = '/tmp/last_%s.png' % p['id']
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-sseof', '-0.2', '-i', SEG + '/%s.mp4' % p['id'], '-update', '1', tmp], check=True)
    return Image.open(tmp).convert('RGB')

def render(i):
    p = PLAN[i]; out = SEG + '/%s.mp4' % p['id']; n = p['n']
    if os.path.exists(out) and os.environ.get('FORCE') != '1' and p['id'] not in os.environ.get('ONLY', '').split(','): return p['id'], 'skip'
    if p['kind'] == 'gap':
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=1920x1080:r=30', '-frames:v', str(n), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv420p', out], check=True)
        return p['id'], 'gap'
    s = p['s']
    if p['kind'] == 'AI_I2V':
        clip = EP + '/raw_clips/%s.mp4' % p['id']
        vf = 'crop=1920:1080:0:4,framerate=fps=30,tpad=stop_mode=clone:stop_duration=3,trim=end_frame=%d,setpts=PTS-STARTPTS,%s' % (n, GRADE)
        if p['fade_in']: vf += ',fade=t=in:s=0:n=8'
        if p['fade_out']: vf += ',fade=t=out:s=%d:n=8' % (n - 8)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', clip, '-map', '0:v:0', '-vf', vf, '-frames:v', str(n), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv420p', '-r', '30', out], check=True)
        return p['id'], 'i2v'
    if p['kind'] in ('REAL_KB', 'AI_IMAGE'):
        path = up_path(s['asset']); sp = kb_spec(s)
        pr = subprocess.Popen(enc_cmd(out, GRADE), stdin=subprocess.PIPE)
        for k in range(n):
            t = k / max(1, n - 1)
            im = inset_render(path, sp, t) if sp['inset'] else kb_render(src_img(path), sp, t)
            pr.stdin.write(fade_arr(np.asarray(im), k, n, p).tobytes())
        pr.stdin.close(); pr.wait(); return p['id'], 'kb'
    # CARD
    prev = last_frame_of(i - 1) if p['xfade'] else None
    pr = subprocess.Popen(enc_cmd(out, None), stdin=subprocess.PIPE)
    for k in range(n):
        im = card_frame(s, k, n, BY)
        if prev is not None and k < 9: im = Image.blend(prev, im, (k + 1) / 10)
        pr.stdin.write(fade_arr(np.asarray(im), k, n, p).tobytes())
    pr.stdin.close(); pr.wait(); return p['id'], 'card'

if __name__ == '__main__':
    stage = sys.argv[1]
    idx = [i for i, p in enumerate(PLAN) if (p['kind'] == 'CARD') == (stage == 'cards')]
    with Pool(int(os.environ.get('NP', '3'))) as pool:
        for r in pool.imap_unordered(render, idx): print(*r, flush=True)
    if stage == 'concat':
        pass
