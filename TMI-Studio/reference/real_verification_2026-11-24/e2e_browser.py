import httpx, json, sys, threading, time, subprocess, os
B = "http://127.0.0.1:8765"
c = httpx.Client(base_url=B, timeout=120)
c.get("/")
out = {}
def mode(m, p): 
    r = c.post(f"/api/modes/{m}", json={"prompt": p}); return r.status_code, r.json()
def tool(n, a={}):
    r = c.post(f"/api/tools/{n}", json=a); return r.json()
s, r = mode("browser", "open example.com"); print("OPEN", s, json.dumps(r)[:300])
snap = tool("browser_snapshot"); print("SNAP has Example Domain:", "Example Domain" in json.dumps(snap))
s, r = mode("browser", "https://www.wikipedia.org"); print("WIKI", s, json.dumps(r)[:200])
snap = tool("browser_snapshot"); t = json.dumps(snap); print("WIKI snap title:", snap.get("title"), "| has 'Wikipedia':", "Wikipedia" in t, "| text sample:", (snap.get("text") or "")[:150].replace("\n"," "))
print("TABS new", json.dumps(tool("browser_tabs", {"action":"new","url":"https://example.com"}))[:300])
print("TABS list", json.dumps(tool("browser_tabs", {"action":"list"}))[:400])
print("TABS close", json.dumps(tool("browser_tabs", {"action":"close","index":1}))[:200])
print("SHOT", json.dumps(tool("browser_screenshot")))
# login
SECRETS = {"username": "fakeuser_tmi", "password": "Pw-Sekr1t-9931", "otp": "481516"}
res = {}
c2 = httpx.Client(base_url=B, timeout=200, cookies=c.cookies)
th = threading.Thread(target=lambda: res.update(r=c2.post("/api/modes/browser", json={"prompt": "login http://127.0.0.1:8899/"}).json()))
th.start()
seen = []; allresp = []
deadline = time.time() + 90
while th.is_alive() and time.time() < deadline:
    h = c.get("/api/handoff"); allresp.append(h.text)
    for req in h.json()["requests"]:
        if req["request_id"] in seen: continue
        seen.append(req["request_id"]); print("HANDOFF", json.dumps(req))
        kind = req.get("kind"); v = SECRETS["otp"] if kind == "otp" else SECRETS["password"] if kind == "password" else SECRETS["username"]
        r = c.post(f"/api/handoff/{req['request_id']}", json={"value": v}); allresp.append(r.text); print(" submit", r.status_code, r.text)
    time.sleep(0.5)
th.join(5)
print("LOGIN", json.dumps(res.get("r"))[:600]); allresp.append(json.dumps(res.get("r")))
t0=time.time(); cr=tool("browser_close"); print("CLOSE", json.dumps(cr), round(time.time()-t0,1), "s")
blob = "\n".join(allresp)
print("SECRETS in API responses:", [k for k, v in SECRETS.items() if k != "username" and v in blob])
