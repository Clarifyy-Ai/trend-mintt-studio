import httpx, json, time, threading, os, sys
import uvicorn, concurrent.futures as cf
from tmi.web.server import create_app
from tmi.tools import desktop_control as dc
B="http://127.0.0.1:8766"
srv=uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=8766, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start(); time.sleep(4)
H={t["name"]: t["handler"] for t in dc.TOOLS}; POOL=cf.ThreadPoolExecutor(4)
c=httpx.Client(base_url=B, timeout=10); c.get("/")
print("desktop session (allow must be False => every action needs a confirm card):", c.get("/api/desktop/session").json())
stop=False; approved=[]
def approver():
    a=httpx.Client(base_url=B, timeout=10, cookies=c.cookies)
    while not stop:
        for r in a.get("/api/handoff").json()["requests"]:
            if r["kind"]=="confirm" and r["prompt"].startswith("Desktop action:") and r["request_id"] not in approved:
                approved.append(r["request_id"]); print("  APPROVED via POST /api/handoff:", r["prompt"][:100])
                a.post(f"/api/handoff/{r['request_id']}", json={"value":"yes"})
        time.sleep(0.3)
threading.Thread(target=approver, daemon=True).start()
def tool(n, a, to=45):
    t=time.time(); r=POOL.submit(H[n], None, a).result(timeout=to)
    print(f"{n}({json.dumps(a)[:60]}) {time.time()-t:.1f}s -> ok={r.get('ok')} {'' if r.get('ok') else r.get('error')}"); return r
def np_windows():
    return [w for w in tool("desktop_list_windows", {})["windows"] if w["process"].lower()=="notepad.exe"]
if os.environ.get("CLEANUP_ONLY"):
    for h in [int(x) for x in sys.argv[1:]]: print("cleanup", h, close_tab(h)) if False else None
MARK=f"TMI desktop verify {int(time.time())}"
t0=time.time()
before={w["handle"] for w in np_windows()}
tool("desktop_launch", {"name":"notepad"})
win=None
for _ in range(20):
    ws=np_windows(); new=[w for w in ws if w["handle"] not in before]
    win=(new or ws or [None])[0]
    if win and (new or win["title"].lower().startswith("untitled")): break
    time.sleep(0.5)
print("notepad window:", win)
if not win["title"].lower().startswith("untitled"):
    # Windows 11 Notepad reuses its one window and may keep another tab active: open a fresh tab.
    tool("desktop_snapshot", {"window": str(win["handle"]), "max_nodes": 5})
    tool("desktop_keys", {"keys":"^n"}); time.sleep(1)
    win=[w for w in np_windows() if w["handle"]==win["handle"]][0]; print("after ^n:", win["title"])
assert win["title"].lower().startswith("untitled"), "refusing to type into a non-fresh Notepad tab"
snap=tool("desktop_snapshot", {"window": str(win["handle"]), "max_nodes": 20})
ed=[n for n in snap["controls"] if n["control_type"] in ("Edit","Document")][0]; print("editor control:", ed)
tool("desktop_type", {"ref": ed["ref"], "text": MARK})
time.sleep(0.5)
title=[w for w in np_windows() if w["handle"]==win["handle"]][0]["title"]; print("title after typing:", title, "| contains marker:", MARK in title)
snap2=tool("desktop_snapshot", {"window": str(win["handle"]), "max_nodes": 20}); print("snapshot window name:", snap2["window"])
print("screenshot:", tool("desktop_screenshot", {"window": str(win["handle"])}).get("path"))
def close_tab(handle):
    s3=tool("desktop_snapshot", {"window": str(handle), "max_nodes": 60})
    tabs=[n for n in s3["controls"] if n["control_type"]=="TabItem"]
    if len(tabs)!=1: print("  refusing: window has", len(tabs), "tabs"); return False
    f=[n for n in s3["controls"] if n["control_type"]=="MenuItem" and n["name"]=="File"]
    tool("desktop_click", {"ref": f[0]["ref"]}); time.sleep(0.8)
    s3=tool("desktop_snapshot", {"window": str(handle), "max_nodes": 120})
    ct=[n for n in s3["controls"] if n["control_type"]=="MenuItem" and n["name"]=="Close tab"]
    if len(ct)!=1: print("  no File > Close tab item"); return False
    tool("desktop_click", {"ref": ct[0]["ref"]})
    for _ in range(16):
        time.sleep(0.5)
        if not [w for w in np_windows() if w["handle"]==handle]: print("  window closed"); return True
        s4=tool("desktop_snapshot", {"window": str(handle), "max_nodes": 80})
        dont=[n for n in s4["controls"] if n["control_type"]=="Button" and n["name"].lower().replace("\u2019","'").startswith("don't save")]
        if dont:
            print("  save prompt found:", dont[0]); tool("desktop_click", {"ref": dont[0]["ref"]})
    return not [w for w in np_windows() if w["handle"]==handle]
print("closed without saving:", close_tab(win["handle"]))
for h in [int(x) for x in sys.argv[1:]]:
    print("cleanup of earlier test window", h, "->", close_tab(h))
left=[w for w in np_windows() if MARK in w["title"]]
print("windows still showing marker:", left)
print(f"TOTAL {time.time()-t0:.1f}s; confirms approved: {len(approved)}")
stop=True; os._exit(0)
