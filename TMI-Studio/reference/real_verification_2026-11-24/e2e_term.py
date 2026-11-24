import httpx, json, time, threading
B="http://127.0.0.1:8765"; ROOT=r"C:\Users\TECH-GENIUSES\OneDrive\Documents\ChatGPT\trend mint\TMI-Studio"
c=httpx.Client(base_url=B, timeout=60); c.get("/")
print("WS", c.post("/api/code/open", json={"root": ROOT}).status_code)
def stream(cid, maxlines=None, stop_after=None):
    lines=[]; ev=None
    with httpx.Client(base_url=B, timeout=120, cookies=c.cookies) as s:
        with s.stream("GET", f"/api/code/terminal/{cid}/stream") as r:
            for raw in r.iter_lines():
                if raw.startswith("event:"): ev=raw[6:].strip()
                elif raw.startswith("data:"):
                    d=json.loads(raw[5:])
                    if ev=="line": lines.append(d["text"])
                    if ev=="exit": return lines, d
                    if stop_after and len(lines)==stop_after:
                        threading.Thread(target=lambda: print("  STOP ->", c.post(f"/api/code/terminal/{cid}/stop").json()["stopped"])).start()
    return lines, None
def go(label, cmd, shell, via_mode=False, **kw):
    if via_mode:
        rec=c.post("/api/modes/terminal", json={"prompt": cmd}).json()["terminal"]
    else:
        rec=c.post("/api/code/terminal/propose", json={"command": cmd, "shell": shell}).json()["command"]
    print(f"[{label}] proposed status={rec['status']} risk={rec.get('risk')}")
    r=c.post(f"/api/code/terminal/{rec['id']}/run")
    if r.status_code!=200: print("  run refused:", r.status_code, r.json()); return
    t=time.time(); lines, ex = stream(rec["id"], **kw)
    print(f"  {len(lines)} SSE lines, exit={ex}, {time.time()-t:.1f}s; first: {lines[:3]}")
    return lines
go("powershell Get-ChildItem","Get-ChildItem -Name","powershell")
go("cmd dir (mode endpoint)","cmd: dir /b",None,via_mode=True)
go("python --version","python --version","powershell")
go("git status","git status --short --branch","powershell")
go("ffmpeg -version","ffmpeg -version","powershell")
go("long ping + stop","ping -n 60 127.0.0.1","cmd",stop_after=3)
go("blocked format","format C: /q","cmd")
l=go("redaction","Write-Output 'key=sk-proj-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA Bearer abcdefghijklmnopqrstuvwxyz0123456789'","powershell")
