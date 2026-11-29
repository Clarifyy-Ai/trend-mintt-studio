/* Hands-free Voice mode: mic -> in-browser VAD -> local STT -> Auto agent -> spoken reply (free Windows voice).
   Barge-in (talking stops the voice), "stop"/"ఆపు" cancels the run, approvals answered by voice
   (paid ones need the exact amount: "approve 4 cents"), passwords/OTPs/keys are never taken by voice.
   Ctrl+Space = push to talk (works with or without Voice mode). No external libraries. */
(() => {
  "use strict";
  const V = window.TMIVad, App = () => window.TMIApp || {};
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (_) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} };
  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    const res = await fetch(path, init);
    let data = null; try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    return data;
  }

  const S = {
    on: false, stream: null, ctx: null, node: null, src: null, seg: null, rate: 48000, pre: [], cur: null,
    runId: null, running: false, pending: null, slot: null, cardRead: false, card: null,
    paused: "", audio: null, audioDone: null, ptt: false, queue: Promise.resolve(), status: null, heard: "", msg: "", st: "off",
  };
  const panel = () => {
    let p = $("#voicePanel");
    if (!p) { p = document.createElement("div"); p.className = "vm-panel"; p.id = "voicePanel"; p.hidden = true; document.body.appendChild(p); }
    return p;
  };
  const btn = () => $("#voiceModeBtn");
  // Styles live here so the same script works in the legacy UI and the React UI (/app/).
  const CSS = `#voiceModeBtn.vm-toggle{align-self:flex-end;height:36px;padding:0 14px;border-radius:18px;font-weight:600;cursor:pointer;border:1px solid var(--line,#2a3a33);background:var(--glass,transparent);color:var(--text,inherit);white-space:nowrap}
#voiceModeBtn.on{background:#1f8f5f!important;border-color:#2fbf80!important;color:#fff!important;box-shadow:0 0 0 3px rgba(47,191,128,.25)}
.vm-fab{position:fixed;right:16px;bottom:16px;z-index:61}
.vm-panel{position:fixed;right:16px;bottom:110px;z-index:60;width:min(360px,calc(100vw - 32px));padding:12px 14px;border-radius:14px;border:1px solid #2a3a33;background:#0f1512;color:#e8efe9;box-shadow:0 8px 30px rgba(0,0,0,.35);font-size:13px}
.vm-panel .vm-state{display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px}
.vm-panel .vm-dot{width:12px;height:12px;border-radius:50%;background:#888}
.vm-panel[data-s=listening] .vm-dot{background:#2fbf80}
.vm-panel[data-s=hearing] .vm-dot{background:#ff6b6b;animation:vm-pulse 1s infinite}
.vm-panel[data-s=speaking] .vm-dot{background:#5aa7ff;animation:vm-pulse 1s infinite}
.vm-panel[data-s=thinking] .vm-dot,.vm-panel[data-s=transcribing] .vm-dot,.vm-panel[data-s=loading] .vm-dot{background:#f5b942}
.vm-panel[data-s=paused] .vm-dot,.vm-panel[data-s=error] .vm-dot{background:#ff6b6b}
.vm-panel .vm-meter{height:4px;border-radius:2px;background:#2a3a33;margin:8px 0;overflow:hidden}
.vm-panel .vm-meter i{display:block;height:100%;width:0;background:#2fbf80;transition:width .08s}
.vm-panel .vm-heard{min-height:1.2em;color:#9fb3a8;margin:4px 0}
.vm-panel select{width:100%;margin-top:6px;background:#0b0f0d;color:inherit;border:1px solid #2a3a33;border-radius:6px;padding:4px}
.vm-panel .vm-row{display:flex;gap:8px;align-items:center;margin-top:6px}
.vm-panel .muted{color:#9fb3a8}.vm-panel progress{width:100%}
@keyframes vm-pulse{50%{opacity:.35}}`;
  (function injectCss() { const st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st); })();

  // ---------------- panel ----------------
  const LABEL = { off: "Voice mode off", listening: "Listening…", hearing: "Hearing you…", transcribing: "Transcribing…",
    thinking: "Working on it…", speaking: "Speaking… (talk to interrupt)", paused: "Paused", error: "Voice problem", loading: "Preparing speech model…" };
  function setState(st, msg) {
    S.st = st; if (msg !== undefined) S.msg = msg;
    const p = panel(); if (!p) return;
    p.hidden = !S.on && !S.ptt && st === "off";
    p.dataset.s = st;
    const stEl = $(".vm-state b", p); if (stEl) stEl.textContent = LABEL[st] || st;
    const m = $(".vm-msg", p); if (m) m.textContent = S.msg || "";
    const h = $(".vm-heard", p); if (h) h.textContent = S.heard ? "You: " + S.heard : "";
  }
  function renderPanel() {
    const p = panel(); if (!p) return;
    p.innerHTML = `<div class="vm-state"><span class="vm-dot"></span><b></b></div>
      <div class="vm-meter"><i></i></div><div class="vm-heard"></div><div class="vm-msg"></div><div class="vm-model"></div>
      <select class="vm-dev" title="Microphone"><option value="">Default microphone</option></select>
      <label class="vm-row"><input type="checkbox" class="vm-te" ${lsGet("tm-voice-te-eleven", "0") === "1" ? "checked" : ""}> Speak Telugu replies with ElevenLabs (paid, asks each time)</label>
      <div class="vm-row muted">Say “stop” / “ఆపు” to cancel. Ctrl+Space = push to talk.</div>`;
    $(".vm-te", p).onchange = (e) => lsSet("tm-voice-te-eleven", e.target.checked ? "1" : "0");
    $(".vm-dev", p).onchange = async (e) => { lsSet("tm-voice-device", e.target.value); if (S.stream) { stopMic(); await startMic().catch(micError); } };
    fillDevices(); setState(S.st);
  }
  async function fillDevices() {
    const sel = $(".vm-dev", panel() || document); if (!sel || !navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      const devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput");
      const cur = lsGet("tm-voice-device", "");
      sel.innerHTML = `<option value="">Default microphone</option>` + devs.filter((d) => d.deviceId && d.deviceId !== "default")
        .map((d, i) => `<option value="${esc(d.deviceId)}" ${d.deviceId === cur ? "selected" : ""}>${esc(d.label || "Microphone " + (i + 1))}</option>`).join("");
    } catch (_) {}
  }
  const meter = (rms) => { const i = $(".vm-meter i", panel() || document); if (i) i.style.width = Math.min(100, rms * 600) + "%"; };

  // ---------------- mic + VAD ----------------
  function micError(e) {
    const n = (e && e.name) || "";
    const msg = n === "NotAllowedError" || n === "SecurityError"
      ? "Microphone permission denied. Allow it in Windows Settings > Privacy & security > Microphone (desktop apps), then try again."
      : n === "NotFoundError" || n === "OverconstrainedError" ? "No microphone found. Plug one in or pick another device below."
      : n === "NotReadableError" ? "The microphone is busy in another app." : "Microphone unavailable: " + ((e && e.message) || e);
    S.on = false; updateBtn(); setState("error", msg); App().toast && App().toast(msg, true);
  }
  async function startMic() {
    if (S.stream) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw Object.assign(new Error("This window has no microphone access"), { name: "NotFoundError" });
    const dev = lsGet("tm-voice-device", "");
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
    if (dev) audio.deviceId = { exact: dev };
    S.stream = await navigator.mediaDevices.getUserMedia({ audio });
    const AC = window.AudioContext || window.webkitAudioContext;
    S.ctx = new AC(); S.rate = S.ctx.sampleRate;
    S.src = S.ctx.createMediaStreamSource(S.stream);
    S.node = S.ctx.createScriptProcessor(2048, 1, 1);
    S.seg = new V.VadSegmenter({ silenceMs: 1200 });
    const preFrames = Math.ceil((0.4 * S.rate) / 2048);
    S.node.onaudioprocess = (ev) => {
      const data = new Float32Array(ev.inputBuffer.getChannelData(0));
      const rms = V.rmsOf(data), t = S.ctx.currentTime * 1000; meter(rms);
      S.pre.push(data); if (S.pre.length > preFrames) S.pre.shift();
      if (S.ptt) { if (S.cur) S.cur.push(data); return; }
      if (!S.on || S.paused) return;
      S.seg.boost = S.audio ? 2.5 : 1;
      const e = S.seg.push(rms, t);
      if (e === "start") { S.cur = S.pre.slice(); bargeIn(); setState("hearing"); }
      else if (S.cur) S.cur.push(data);
      if (e === "end" && S.cur) { const c = S.cur; S.cur = null; utterance(c); }
    };
    S.src.connect(S.node); S.node.connect(S.ctx.destination);
    fillDevices();
  }
  function stopMic() {
    try { S.node && S.node.disconnect(); S.src && S.src.disconnect(); } catch (_) {}
    try { S.stream && S.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    try { S.ctx && S.ctx.close(); } catch (_) {}
    S.stream = S.ctx = S.node = S.src = null; S.cur = null; S.pre = [];
  }
  function utterance(chunks) {
    const samples = chunks.reduce((n, c) => n + c.length, 0);
    if (samples / S.rate < 0.35) { setState(S.on ? "listening" : "off"); return; }
    const wav = V.encodeWav(chunks, S.rate, 16000);
    S.queue = S.queue.then(() => handleUtterance(new Blob([wav], { type: "audio/wav" }))).catch((e) => setState("error", e.message));
  }

  // ---------------- speech out ----------------
  function bargeIn() { if (S.audio) { try { S.audio.pause(); } catch (_) {} const d = S.audioDone; S.audio = null; S.audioDone = null; if (d) d(false); } }
  function play(url) {
    bargeIn();
    return new Promise((resolve) => {
      const a = new Audio(url); S.audio = a; S.audioDone = resolve; setState("speaking");
      const end = (ok) => { if (S.audio === a) { S.audio = null; S.audioDone = null; } resolve(ok); afterSpeech(); };
      a.onended = () => end(true); a.onerror = () => end(false);
      a.play().catch(() => end(false));
    });
  }
  function afterSpeech() { if (S.paused) setState("paused"); else if (S.running) setState("thinking"); else setState(S.on ? "listening" : "off"); }
  async function say(text, approvalId) {
    if (!text || !(S.on || S.ptt || approvalId !== undefined)) return true;
    try {
      const r = await api("/api/voice/mode/speak", { method: "POST", body: { text } });
      if (r.status === "ok") return await play(r.url);
      if (r.status === "unsupported" && lsGet("tm-voice-te-eleven", "0") === "1" && S.status && S.status.eleven_available) return await paidSpeak(text, "");
      if (r.say) { const e = await api("/api/voice/mode/speak", { method: "POST", body: { text: r.say, language: "en" } }); if (e.status === "ok") return await play(e.url); }
    } catch (e) { setState("error", "Voice output failed: " + e.message); }
    return false;
  }
  async function paidSpeak(text, approvalId) {  // Telugu via ElevenLabs: same spend approval, voice needs the amount phrase
    const r = await api("/api/voice/speak", { method: "POST", body: { text, approval_id: approvalId } });
    if (r.status === "approval_required") {
      S.card = { a: r.approval, el: null, onApprove: () => paidSpeak(text, r.approval.id) };
      return speakCard({ kind: "spend", approval: r.approval });
    }
    return play(r.url);
  }
  async function speakCard(p) {
    S.cardRead = false;
    try { const r = await api("/api/voice/mode/card", { method: "POST", body: { pending: p } }); const ok = await say(r.say); S.cardRead = ok; return ok; }
    catch (e) { setState("error", e.message); return false; }
  }

  // ---------------- understanding an utterance ----------------
  async function handleUtterance(blob) {
    setState("transcribing");
    const fd = new FormData(); fd.append("file", blob, "speech.wav");
    let r;
    try { r = await api("/api/voice/transcribe", { method: "POST", body: fd }); }
    catch (e) { setState("error", e.message); return; }
    if (r.status === "approval_required") { setState("error", "Cloud transcription would cost money. Voice mode uses free local speech-to-text: turn on “Prefer local” in Settings > Voice."); return; }
    const text = String(r.text || "").trim();
    if (!text) { afterSpeech(); return; }
    S.heard = text; setState("transcribing");
    await route(text);
  }
  function currentPending() {
    if (S.pending) return S.pending;
    if (S.card) return { kind: "spend", approval: S.card.a };
    return null;
  }
  async function route(text) {
    if (S.paused) { await say("Please type it in the box. I never take passwords or codes by voice."); return; }
    const p = currentPending();
    const r = await api("/api/voice/mode/interpret", { method: "POST", body: { text, pending: p, card_read: S.cardRead } });
    if (r.action === "stop") { await stopRun(); return; }
    if (p) {
      if (r.action === "approve" || r.action === "deny") { await answer(r.action); await say(r.action === "approve" ? "Approved." : "Denied."); return; }
      if (r.action === "need_read") { await say(r.say); await speakCard(p); return; }
      if (r.say) { await say(r.say); return; }
      await say(p.kind === "spend" ? "Say approve with the amount, or say deny." : "Say approve or deny."); return;
    }
    if (S.running) { await say("I'm still working on that. Say stop to cancel."); return; }
    setState("thinking", "");
    if (!App().sendVoice) { setState("error", "Chat is not ready"); return; }
    if (App().busy && App().busy()) { await say("One moment, I'm busy."); return; }
    App().sendVoice(text);
  }
  async function answer(decision) {
    if (S.pending && S.slot) {
      if (typeof S.slot === "function") { await S.slot(decision); S.pending = null; return; }
      const b = S.slot.querySelector(`[data-d="${decision}"]`); if (b) b.click(); S.pending = null; return;
    }
    if (S.card) {
      const c = S.card; S.card = null;
      if (typeof c.el === "function") { await c.el(decision); return; }
      if (c.el) { const b = c.el.querySelector(`[data-a="${decision}"]`); if (b) b.click(); return; }
      await api(`/api/approvals/${c.a.id}/${decision}`, { method: "POST" });
      if (decision === "approve" && c.onApprove) c.onApprove();
    }
  }
  async function stopRun() {
    bargeIn();
    if (S.runId && S.running) { try { await api(`/api/auto/runs/${S.runId}/cancel`, { method: "POST" }); } catch (_) {} }
    S.heard = ""; await say("Stopped.");
  }

  // ---------------- hooks from app.js ----------------
  window.TMIVoiceHook = {
    run(runId) { S.runId = runId; S.running = true; if (S.on) setState("thinking"); },
    pending(runId, p, slot) {
      const same = p && S.pending && JSON.stringify(p) === JSON.stringify(S.pending);
      S.pending = p || null; S.slot = slot;
      if (!p) { if (S.paused === "secret") { S.paused = ""; afterSpeech(); } return; }
      if (same || !S.on) return;
      if (["secret", "password", "otp"].includes(String(p.kind))) { S.paused = "secret"; speakCard(p).then(() => setState("paused", "Type it in the box; voice resumes after you submit.")); return; }
      speakCard(p);
    },
    done(runId, text) {
      if (runId !== S.runId) return;
      S.running = false; S.pending = null; if (S.paused === "secret") S.paused = "";
      if (S.on && text) say(text); else afterSpeech();
    },
    cardGone(id) { if (S.card && S.card.a && S.card.a.id === id) S.card = null; },
    card(a, el) {
      S.card = { a, el };
      if (el && el.nodeType === 1) new MutationObserver((_, obs) => { if (!el.isConnected) { if (S.card && S.card.el === el) S.card = null; obs.disconnect(); } }).observe(el.parentNode || document.body, { childList: true });
      if (S.on) speakCard({ kind: "spend", approval: a });
    },
  };
  // Browser password/OTP handoff dialog: pause listening until it is submitted or cancelled.
  new MutationObserver(() => {
    const open = !!document.querySelector(".handoff-backdrop");
    if (open && S.paused !== "handoff" && S.on) { S.paused = "handoff"; bargeIn(); say("Please type it in the box. I never take passwords or codes by voice.").then(() => setState("paused", "Type it in the box; voice resumes after you submit.")); }
    else if (!open && S.paused === "handoff") { S.paused = ""; afterSpeech(); }
  }).observe(document.body, { childList: true, subtree: true });

  // ---------------- toggle + push to talk ----------------
  function updateBtn() { const b = btn(); if (!b) return; b.classList.add("vm-toggle"); b.classList.toggle("on", S.on); b.setAttribute("aria-pressed", String(S.on)); b.title = S.on ? "Voice mode is ON (click to turn off). Ctrl+Space = push to talk" : "Hands-free voice mode (Ctrl+Space = push to talk)"; }
  async function ensureModel() {
    try { S.status = await api("/api/voice/mode/status"); } catch (e) { setState("error", e.message); return false; }
    const st = S.status.stt;
    if (!st.installed) { setState("error", "Free speech-to-text is not installed (pip install faster-whisper)."); return false; }
    if (st.ready) { $(".vm-model", panel()).innerHTML = ""; return true; }
    if (!st.downloading) { try { await api("/api/voice/mode/prepare", { method: "POST" }); } catch (e) { setState("error", e.message); return false; } }
    setState("loading", "Downloading the free offline speech model once (about 470 MB)…");
    for (;;) {
      await new Promise((r) => setTimeout(r, 1000));
      let s2; try { s2 = (await api("/api/voice/mode/status")).stt; } catch (_) { continue; }
      $(".vm-model", panel()).innerHTML = `<progress max="1" value="${s2.progress}"></progress> ${Math.round(s2.progress * 100)}%`;
      if (s2.ready) { $(".vm-model", panel()).innerHTML = ""; return true; }
      if (s2.error && !s2.downloading) { setState("error", "Model download failed: " + s2.error); return false; }
      if (!S.on) return false;
    }
  }
  async function toggle(force) {
    const want = force === undefined ? !S.on : force;
    if (!want) { S.on = false; bargeIn(); if (!S.ptt) stopMic(); S.paused = ""; updateBtn(); setState("off", ""); panel().hidden = true; return; }
    S.on = true; updateBtn(); renderPanel(); panel().hidden = false; setState("loading", "");
    try { await startMic(); } catch (e) { micError(e); return; }
    if (!(await ensureModel())) { if (S.st !== "error") toggle(false); return; }
    S.seg.reset(); setState("listening", "Say something. Example: what's on my schedule today?");
  }
  function boot() {
    // Delegated so a React re-render that replaces the button keeps working.
    document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest("#voiceModeBtn")) { e.preventDefault(); toggle(); } });
    new MutationObserver(() => { const b = btn(); if (b && b.getAttribute("aria-pressed") !== String(S.on)) updateBtn(); }).observe(document.body, { childList: true, subtree: true });
    updateBtn(); renderPanel(); panel().hidden = true;
    document.addEventListener("keydown", async (e) => {
      if (!(e.ctrlKey && e.code === "Space") || e.repeat) return;
      e.preventDefault();
      if (S.ptt) return;
      S.ptt = true; bargeIn(); renderPanel(); panel().hidden = false;
      try { await startMic(); } catch (err) { S.ptt = false; micError(err); return; }
      if (!S.ptt) return;  // released while the mic was opening
      S.cur = S.pre.slice(); setState("hearing", "Push to talk: release Ctrl+Space when done.");
    });
    document.addEventListener("keyup", (e) => {
      if (!S.ptt || !(e.code === "Space" || e.key === "Control")) return;
      S.ptt = false; const c = S.cur; S.cur = null;
      if (S.seg) S.seg.reset();
      if (c && c.length) utterance(c); else afterSpeech();
      if (!S.on) S.queue = S.queue.then(() => { if (!S.on) { stopMic(); } });
    });
    if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) navigator.mediaDevices.addEventListener("devicechange", fillDevices);
  }
  window.TMIVoiceMode = { toggle, state: () => ({ on: S.on, st: S.st, paused: S.paused, heard: S.heard, running: S.running, pending: S.pending, card: !!S.card }), _route: route, _S: S };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
