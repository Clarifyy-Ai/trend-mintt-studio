/* TMI floating overlay (Module 32). Standalone page loaded in a frameless always-on-top pywebview window.
   Talks only to the local session API (/api/v1/operator, /api/v1/orchestrator, /api/voice/*).
   Screen content shown here is data from the app you are using; approvals are always your clicks or
   your spoken "approve" after the card was read. No external libraries. */
(() => {
  "use strict";
  const OP = "/api/v1/operator", OR = "/api/v1/orchestrator";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {}, credentials: "same-origin" };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    const res = await fetch(path, init);
    let data = null; try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    return data;
  }
  const S = { status: null, task: null, taskApprovals: [], capture: null, rec: null, chunks: [], usedVoice: false,
              polling: null, taskPoll: null, cardsRead: new Set() };

  // ---------------- feed
  function add(html, cls = "") {
    const d = document.createElement("div"); d.className = "msg " + cls; d.innerHTML = html;
    const f = $("#feed"); f.appendChild(d); f.scrollTop = f.scrollHeight; return d;
  }
  const say = (t, meta, cls) => add((meta ? `<div class="meta">${esc(meta)}</div>` : "") + esc(t), cls);

  // ---------------- status / chip / acting banner
  async function refresh() {
    let st; try { st = await api(OP + "/status"); } catch (e) { $("#chip").textContent = "Not connected: " + e.message; return; }
    S.status = st;
    const t = st.target || {};
    const chip = $("#chip"); chip.textContent = t.label || "No app selected"; chip.classList.toggle("private", !!t.excluded);
    chip.title = t.excluded ? "Private app: TMI never reads or controls it" : "TMI is looking at: " + (t.label || "nothing");
    $("#grant").checked = t.permission === "session"; $("#grant").disabled = !t.process || !!t.excluded;
    $("#grantLabel").textContent = t.process ? `Allow routine steps in ${t.process}` : "Allow routine steps in this app";
    $("#pause").checked = !!st.paused;
    const eng = st.engine || {};
    $("#acting").hidden = !eng.active; $("#actingWhat").textContent = eng.active ? (eng.action || "") : "";
    $("#app").dataset.busy = eng.active || (S.task && !isDone(S.task)) ? "1" : "0";
    renderApprovals();
    schedule(eng.active ? 600 : 1500);
  }
  function schedule(ms) { clearTimeout(S.polling); S.polling = setTimeout(refresh, ms); }
  const isDone = (t) => ["completed", "failed", "cancelled"].includes(t.status);

  // ---------------- approvals (direct actions + the overlay's task)
  function renderApprovals() {
    const box = $("#approvals"); box.innerHTML = "";
    const own = ((S.status && S.status.engine && S.status.engine.pending) || []).filter((p) => p.origin === "owner");
    for (const p of own) box.appendChild(card(p.title, p.preview, p.reason, (d) => resolveDirect(p.id, d), "d:" + p.id));
    for (const a of S.taskApprovals) {
      box.appendChild(card(a.title || ("Approve " + (a.tool || "step")), a.detail || "", a.agent_id ? "Asked by " + a.agent_id : "",
        (d) => resolveTask(a.subtask_id, d), "t:" + a.subtask_id + ":" + (a.approval_id || a.title)));
    }
  }
  function card(title, preview, why, onDecide, key) {
    const c = document.createElement("div"); c.className = "card"; c.dataset.key = key;
    c.innerHTML = `<div class="t">${esc(title)}</div><div class="p">${esc(preview)}</div>${why ? `<div class="why">${esc(why)}</div>` : ""}
      <div class="row"><button class="ok">Approve</button><button class="no">Deny</button></div>`;
    c.querySelector(".ok").onclick = () => onDecide("approve");
    c.querySelector(".no").onclick = () => onDecide("deny");
    return c;
  }
  async function resolveDirect(id, decision) {
    try {
      const r = await api(`${OP}/approvals/${encodeURIComponent(id)}`, { method: "POST", body: { decision } });
      report(r);
    } catch (e) { say(e.message, "Approval", "err"); }
    refresh();
  }
  async function resolveTask(subId, decision) {
    if (!S.task) return;
    try { await api(`${OR}/tasks/${S.task.id}/approvals/${encodeURIComponent(subId)}`, { method: "POST", body: { decision } }); }
    catch (e) { say(e.message, "Approval", "err"); }
    S.taskApprovals = []; renderApprovals(); pollTask();
  }
  function report(r) {
    if (!r) return;
    if (r.status === "needs_approval") return;  // card shows it
    if (r.ok) {
      const v = r.verification || {};
      const ver = v.verified === true ? "verified ✓" : v.verified === false ? "not verified" + (v.note ? " — " + v.note : "") : "done";
      say(`${r.target || r.action}: ${ver}` + (r.warning ? `\n${r.warning}` : ""), `Did ${r.action} (${r.strategy || ""})`);
    } else say(r.error || "Failed", r.status || "Error", "err");
  }

  // ---------------- read screen / capture / region
  async function readScreen() {
    const m = say("Reading the app…", "Screen");
    try {
      const c = await api(OP + "/context?ocr=true");
      if (c.error || c.excluded) { m.textContent = c.error || c.summary; m.classList.add("err"); return; }
      const parts = [c.summary];
      if (c.focused && c.focused.name) parts.push(`Focused: ${c.focused.type} “${c.focused.name}”`);
      if (c.selected_text) parts.push(`Selected: ${c.selected_text.slice(0, 300)}`);
      if (c.app_state && Object.keys(c.app_state).length) parts.push(`App: ${JSON.stringify(c.app_state).slice(0, 300)}`);
      parts.push(`UI Automation: ${c.uia_quality} (${(c.tree || []).length} controls)`);
      if (c.hint) parts.push(c.hint);
      const txt = (c.ocr && c.ocr.text) || c.visible_text || "";
      if (txt) parts.push("Text on screen:\n" + txt.slice(0, 900));
      m.innerHTML = `<div class="meta">Screen · ${new Date(c.timestamp * 1000).toLocaleTimeString()} · ${c.scale}x DPI</div>` + esc(parts.join("\n"));
    } catch (e) { m.textContent = e.message; m.classList.add("err"); }
  }
  async function shot() {
    try { const c = await api(OP + "/capture", { method: "POST", body: { scope: "window" } }); attach(c); }
    catch (e) { say(e.message, "Screenshot", "err"); }
  }
  async function region() {
    try { const r = await api(OP + "/capture/region-pick", { method: "POST", body: {} });
      if (!r.picker) say("Region picker needs the desktop window.", "Region", "err"); }
    catch (e) { say(e.message, "Region", "err"); }
  }
  async function attachById(id) {
    try { const l = await api(OP + "/captures"); const c = (l.captures || []).find((x) => x.id === id); if (c) attach(c); } catch (_) {}
  }
  function attach(c) {
    S.capture = c; const a = $("#attach"); a.hidden = false;
    a.innerHTML = `📎 ${esc(c.scope)} ${c.size ? c.size.join("×") : ""}<button title="Remove">✕</button>`;
    a.querySelector("button").onclick = () => { S.capture = null; a.hidden = true; };
    if (c.url) add(`<div class="meta">Attached screenshot</div><img src="${esc(c.url)}" alt="screenshot">`);
  }

  // ---------------- ask / do / task -> orchestrator
  async function submit(text) {
    text = (text || "").trim(); if (!text) return;
    const mode = (document.querySelector('input[name="mode"]:checked') || {}).value || "do";
    say(text, { ask: "Ask about screen", do: "Do it on screen", task: "Full task" }[mode], "me");
    $("#text").value = "";
    try {
      const t = await api(OP + "/ask", { method: "POST", body: { text, mode, capture_id: S.capture ? S.capture.id : "" } });
      S.task = t; S.taskApprovals = [];
      S.taskMsg = add(`<div class="meta">Task ${esc(t.id)}</div><span class="st">Starting…</span><progress max="1" value="0"></progress>`);
      pollTask();
    } catch (e) { say(e.message, "Could not start", "err"); }
  }
  async function pollTask() {
    clearTimeout(S.taskPoll); if (!S.task) return;
    let t; try { t = await api(`${OR}/tasks/${S.task.id}`); } catch (e) { return; }
    S.task = t;
    const m = S.taskMsg;
    if (m) { m.querySelector(".st").textContent = `${t.status}${t.notice ? " — " + t.notice : ""}`; m.querySelector("progress").value = t.progress || 0; }
    if (t.status === "awaiting_approval") {
      try { S.taskApprovals = (await api(`${OR}/tasks/${t.id}/approvals`)).approvals || []; } catch (_) {}
      renderApprovals(); maybeSpeakCard();
    } else if (S.taskApprovals.length) { S.taskApprovals = []; renderApprovals(); }
    if (isDone(t)) {
      const out = (t.outputs && t.outputs.final) || (t.errors && t.errors.length ? t.errors[t.errors.length - 1].error : "") || t.status;
      say(out, t.status === "completed" ? "Result" : "Task " + t.status, t.status === "completed" ? "" : "err");
      if (S.usedVoice) speak(out);
      S.usedVoice = false;
      return;
    }
    S.taskPoll = setTimeout(pollTask, 1200);
  }

  // ---------------- voice (local STT via /api/voice/transcribe; free SAPI speech; spoken approvals)
  async function micStart() {
    if (S.rec) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream); S.chunks = [];
      rec.ondataavailable = (e) => e.data.size && S.chunks.push(e.data);
      rec.onstop = () => { stream.getTracks().forEach((t) => t.stop()); handleAudio(new Blob(S.chunks, { type: rec.mimeType || "audio/webm" })); };
      rec.start(); S.rec = rec; $("#btnMic").classList.add("rec");
    } catch (e) { say("Microphone unavailable: " + e.message, "Voice", "err"); }
  }
  function micStop() { if (S.rec) { const r = S.rec; S.rec = null; $("#btnMic").classList.remove("rec"); try { r.stop(); } catch (_) {} } }
  async function handleAudio(blob) {
    if (!blob.size) return;
    const fd = new FormData(); fd.append("file", blob, "speech.webm");
    let r; try { r = await api("/api/voice/transcribe", { method: "POST", body: fd }); }
    catch (e) { say(e.message, "Voice", "err"); return; }
    if (r.status !== "ok") { say("Free local speech-to-text is not set up (Voice mode > prepare). Please type instead.", "Voice", "err"); return; }
    const text = (r.text || "").trim(); if (!text) return;
    const pending = firstPending();
    if (pending) {
      const key = pending.key;
      const i = await api("/api/voice/mode/interpret", { method: "POST", body: { text, pending: { kind: "confirm" }, card_read: S.cardsRead.has(key) } });
      if (i.action === "approve" || i.action === "deny") { pending.decide(i.action); return; }
      if (i.action === "stop") { stopAll(); return; }
      if (i.say) speak(i.say);
      if (i.action === "need_read") { await speakCard(pending); }
      return;
    }
    const st = await api("/api/voice/mode/interpret", { method: "POST", body: { text } }).catch(() => ({}));
    if (st.action === "stop") { stopAll(); return; }
    S.usedVoice = true; submit(text);
  }
  function firstPending() {
    const c = document.querySelector("#approvals .card"); if (!c) return null;
    return { key: c.dataset.key, text: c.querySelector(".t").textContent + ". " + c.querySelector(".p").textContent,
             decide: (d) => c.querySelector(d === "approve" ? ".ok" : ".no").click() };
  }
  async function speakCard(p) { S.cardsRead.add(p.key); await speak(p.text + ". Say approve or deny."); }
  function maybeSpeakCard() { const p = firstPending(); if (S.usedVoice && p && !S.cardsRead.has(p.key)) speakCard(p); }
  async function speak(text) {
    try { const r = await api("/api/voice/mode/speak", { method: "POST", body: { text: String(text).slice(0, 600) } });
      if (r.url) await new Promise((res) => { const a = new Audio(r.url); a.onended = res; a.onerror = res; a.play().catch(res); }); }
    catch (_) {}
  }

  // ---------------- controls
  async function stopAll() {
    try { const r = await api(OP + "/stop-all", { method: "POST" }); say(`Stopped. ${r.pending_dropped || 0} pending approvals dropped, ${(r.tasks_cancelled || []).length} task(s) cancelled.`, "Stop"); }
    catch (e) { say(e.message, "Stop", "err"); }
    refresh();
  }
  async function hide() { micStop(); try { await api(OP + "/overlay/hide", { method: "POST", body: {} }); } catch (_) {} }

  function bootOverlay() {
    $("#form").onsubmit = (e) => { e.preventDefault(); submit($("#text").value); };
    $("#text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit($("#text").value); } });
    $("#btnRead").onclick = readScreen; $("#btnShot").onclick = shot; $("#btnRegion").onclick = region;
    $("#btnStopActing").onclick = stopAll; $("#btnStopAll").onclick = stopAll; $("#btnClose").onclick = hide;
    $("#chip").onclick = refresh;
    $("#btnCompact").onclick = async () => {
      const m = $("#app").dataset.mode === "compact" ? "expanded" : "compact"; $("#app").dataset.mode = m;
      try { await api(OP + "/overlay/mode", { method: "POST", body: { mode: m } }); } catch (_) {}
    };
    $("#btnMic").onclick = () => (S.rec ? micStop() : micStart());
    $("#grant").onchange = async (e) => {
      const p = S.status && S.status.target && S.status.target.process; if (!p) return;
      try { await api(OP + "/permissions", { method: "POST", body: { app: p, mode: e.target.checked ? "session" : "ask" } }); } catch (err) { say(err.message, "Permission", "err"); }
      refresh();
    };
    $("#pause").onchange = async (e) => { try { await api(OP + "/permissions/pause", { method: "POST", body: { paused: e.target.checked } }); } catch (_) {} refresh(); };
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
    refresh();
    say("Press the hotkey over any app. Pick Ask, Do it on screen, or Full task, then type or talk.", "TMI Overlay");
  }

  // ---------------- region picker mode (?mode=region&cap=ID)
  function bootRegion(capId) {
    $("#app").hidden = true; const rg = $("#region"); rg.hidden = false;
    const img = $("#rgImg"), box = $("#rgBox"); let start = null, sel = null;
    api(OP + "/captures").then((l) => { const c = (l.captures || []).find((x) => x.id === capId); if (c) img.src = c.url; });
    rg.onmousedown = (e) => { start = [e.clientX, e.clientY]; box.hidden = false; draw(e); };
    rg.onmousemove = (e) => { if (start) draw(e); };
    rg.onmouseup = (e) => { if (start) { draw(e); start = null; } };
    function draw(e) {
      const x = Math.min(start[0], e.clientX), y = Math.min(start[1], e.clientY), w = Math.abs(e.clientX - start[0]), h = Math.abs(e.clientY - start[1]);
      Object.assign(box.style, { left: x + "px", top: y + "px", width: w + "px", height: h + "px" }); sel = { x, y, w, h };
    }
    document.addEventListener("keydown", async (e) => {
      if (e.key === "Escape") { await api(OP + "/capture/region-cancel", { method: "POST" }).catch(() => {}); }
      if (e.key === "Enter" && sel && sel.w > 4 && sel.h > 4) {
        const sx = (img.naturalWidth || innerWidth) / innerWidth, sy = (img.naturalHeight || innerHeight) / innerHeight;
        const region = { left: Math.round(sel.x * sx), top: Math.round(sel.y * sy), width: Math.round(sel.w * sx), height: Math.round(sel.h * sy) };
        await api(`${OP}/capture/${capId}/crop`, { method: "POST", body: { region } }).catch(() => {});
      }
    });
  }

  window.TMIOverlay = {
    opened: () => { refresh(); setTimeout(() => $("#text").focus(), 50); },
    engine: () => refresh(),
    ptt: (down) => (down ? micStart() : micStop()),
    regionDone: (id) => attachById(id),
    _S: S,
  };
  const q = new URLSearchParams(location.search);
  if (q.get("mode") === "region" && q.get("cap")) bootRegion(q.get("cap")); else bootOverlay();
})();
