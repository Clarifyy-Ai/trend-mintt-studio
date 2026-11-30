/* Trend Mintt Studio web UI. Vanilla JS, no network dependencies. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  // Voice mode (voice_mode.js) listens to agent runs through these hooks.
  const vhook = (n, ...a) => { try { const h = window.TMIVoiceHook; if (h && h[n]) h[n](...a); } catch (e) { console.error(e); } };
  const state = { agent: null, conv: null, convs: [], mode: "chat", tools: [], busy: false, attachments: [], jobsTimer: null };
  const MODES = [
    { id: "chat", label: "Auto", match: null, ph: "Ask anything — I'll pick the tools (images, research, browser, code, terminal)..." },
    { id: "image", label: "Image", match: /image_generate/, ph: "Describe the image to generate..." },
    { id: "video", label: "Video", match: /video_text_to_video/, ph: "Describe the video to generate..." },
    { id: "code", label: "Code", match: /code_propose_fix/, ph: "/workspace C:\\path  ·  describe a bug  ·  /test pytest -q" },
    { id: "research", label: "Research", match: /web_answer/, ph: "What should I research?" },
    { id: "terminal", label: "Terminal", match: /terminal_propose/, ph: "Get-ChildItem  ·  cmd: dir  ·  bash: ls -la" },
    { id: "browser", label: "Browser", match: /browser_open/, ph: "open instagram.com  ·  login instagram.com" },
  ];
  const SUGGESTIONS = [
    ["Plan a documentary", "Outline a 5-minute short on a trending topic", "chat"],
    ["Generate a thumbnail", "Bold, lime-accented YouTube thumbnail", "image"],
    ["Research a topic", "Find sources and key facts with citations", "research"],
    ["Write some code", "A Python script that renames files by date", "code"],
  ];

  // ---------- helpers ----------
  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    const res = await fetch(path, init);
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    return data;
  }
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function toast(msg, err) {
    const t = $("#toast"); t.textContent = msg; t.className = "toast show" + (err ? " error" : "");
    clearTimeout(t._h); t._h = setTimeout(() => (t.className = "toast"), 3200);
  }
  const fmtUsd = (n) => "$" + Number(n || 0).toFixed(4);

  // ---------- markdown (safe: escapes first) ----------
  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
      .replace(/\[([^\]]+)\]\((\/media\/[^)\s]+\.(?:png|jpe?g|webp|gif))\)/gi, '<img class="inline-media" src="$2" alt="$1">')
      .replace(/\[([^\]]+)\]\((\/media\/[^)\s]+\.(?:mp4|webm|mov))\)/gi, '<video class="inline-media" src="$2" controls></video>')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+|\/media\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  }
  window.tmiMarkdown = (src) => markdown(src);
  function markdown(src) {
    const blocks = [];
    let text = String(src ?? "").replace(/```([\w+-]*)\n?([\s\S]*?)(```|$)/g, (_, lang, code) => {
      blocks.push({ lang, code: code.replace(/\n$/, "") });
      return `\u0000${blocks.length - 1}\u0000`;
    });
    text = esc(text);
    const out = []; let list = null; let para = [];
    const flushP = () => { if (para.length) { out.push("<p>" + inline(para.join("<br>")) + "</p>"); para = []; } };
    const flushL = () => { if (list) { out.push(`<${list.t}>` + list.items.map((i) => "<li>" + inline(i) + "</li>").join("") + `</${list.t}>`); list = null; } };
    for (const line of text.split("\n")) {
      let m;
      if ((m = line.match(/^\u0000(\d+)\u0000$/))) { flushP(); flushL(); out.push(`\u0000${m[1]}\u0000`); }
      else if ((m = line.match(/^(#{1,3})\s+(.*)/))) { flushP(); flushL(); out.push(`<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`); }
      else if ((m = line.match(/^\s*[-*]\s+(.*)/))) { flushP(); if (!list || list.t !== "ul") { flushL(); list = { t: "ul", items: [] }; } list.items.push(m[1]); }
      else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { flushP(); if (!list || list.t !== "ol") { flushL(); list = { t: "ol", items: [] }; } list.items.push(m[1]); }
      else if ((m = line.match(/^&gt;\s?(.*)/))) { flushP(); flushL(); out.push("<blockquote>" + inline(m[1]) + "</blockquote>"); }
      else if (!line.trim()) { flushP(); flushL(); }
      else { flushL(); para.push(line); }
    }
    flushP(); flushL();
    return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => {
      const b = blocks[+i];
      return `<div class="codeblock"><div class="code-head"><span>${esc(b.lang || "code")}</span><button class="copy" data-copy="${i}">Copy</button></div><pre><code>${esc(b.code)}</code></pre></div>`;
    });
  }
  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".copy");
    if (!btn) return;
    const code = btn.closest(".codeblock").querySelector("code").innerText;
    (navigator.clipboard ? navigator.clipboard.writeText(code) : Promise.reject()).then(
      () => { btn.textContent = "Copied"; setTimeout(() => (btn.textContent = "Copy"), 1400); },
      () => { const ta = document.createElement("textarea"); ta.value = code; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); btn.textContent = "Copied"; });
  });

  // ---------- theme ----------
  function setTheme(t) { document.documentElement.dataset.theme = t; try { localStorage.setItem("tm-theme", t); } catch (_) {} }
  try { setTheme(localStorage.getItem("tm-theme") || "dark"); } catch (_) { setTheme("dark"); }
  $("#themeToggle").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");

  // ---------- modes ----------
  function toolFor(mode) {
    const m = MODES.find((x) => x.id === mode);
    return m && m.match ? state.tools.find((t) => m.match.test(t)) : null;
  }
  function renderModes() {
    $("#modes").innerHTML = MODES.map((m) => {
      const off = m.match && !toolFor(m.id);
      return `<button type="button" class="chip ${state.mode === m.id ? "active" : ""} ${off ? "disabled" : ""}" data-mode="${m.id}" title="${off ? "Tool not installed yet; will send as chat" : m.label}">${m.label}</button>`;
    }).join("");
    $("#input").placeholder = MODES.find((m) => m.id === state.mode).ph;
  }
  $("#modes").onclick = (e) => { const b = e.target.closest("[data-mode]"); if (b) { state.mode = b.dataset.mode; renderModes(); $("#input").focus(); } };

  // ---------- conversations ----------
  async function loadAgents() {
    const d = await api("/api/agents");
    state.agent = d.active;
    $("#agentSelect").innerHTML = d.agents.map((a) => `<option value="${esc(a.id)}" ${a.id === d.active ? "selected" : ""}>${esc(a.name)} · ${esc(a.model)}</option>`).join("");
  }
  $("#agentSelect").onchange = async (e) => { await api(`/api/agents/${e.target.value}/select`, { method: "POST" }); state.agent = e.target.value; await loadConversations(); };

  async function loadConversations(q = $("#convSearch").value) {
    const d = await api("/api/conversations?q=" + encodeURIComponent(q || ""));
    state.convs = d.conversations;
    if (!state.conv || !state.convs.some((c) => c.id === state.conv)) state.conv = d.active;
    renderConvs();
  }
  function renderConvs() {
    $("#convList").innerHTML = state.convs.map((c) => `<li data-id="${esc(c.id)}" class="${c.id === state.conv ? "active" : ""}"><span>${esc(c.title)}</span><button class="mini" data-act="rename" title="Rename">&#9998;</button><button class="mini" data-act="delete" title="Delete">&#128465;</button></li>`).join("") || `<li class="muted">No chats found</li>`;
    const cur = state.convs.find((c) => c.id === state.conv);
    $("#convTitle").textContent = cur ? cur.title : "New conversation";
  }
  $("#convList").onclick = async (e) => {
    const li = e.target.closest("li[data-id]"); if (!li) return;
    const id = li.dataset.id, act = e.target.dataset && e.target.dataset.act;
    if (act === "delete") {
      if (!confirm("Delete this conversation?")) return;
      const r = await api(`/api/conversations/${id}`, { method: "DELETE" });
      state.conv = r.active; await loadConversations(); await loadMessages(); return;
    }
    if (act === "rename") {
      const span = li.querySelector("span"); const input = document.createElement("input"); input.value = span.textContent;
      span.replaceWith(input); input.focus(); input.select();
      const done = async (save) => { if (save && input.value.trim()) { await api(`/api/conversations/${id}`, { method: "PATCH", body: { title: input.value.trim() } }); } await loadConversations(); };
      input.onkeydown = (k) => { if (k.key === "Enter") done(true); if (k.key === "Escape") done(false); };
      input.onblur = () => done(true); input.onclick = (k) => k.stopPropagation();
      return;
    }
    await selectConv(id);
  };
  async function selectConv(id) {
    state.conv = id; await api(`/api/conversations/${id}/select`, { method: "POST" });
    renderConvs(); await loadMessages(); $("#sidebar").classList.remove("open");
  }
  let searchT; $("#convSearch").oninput = () => { clearTimeout(searchT); searchT = setTimeout(() => loadConversations(), 200); };
  $("#newChat").onclick = async () => { const c = await api("/api/conversations", { method: "POST", body: {} }); state.conv = c.id; await loadConversations(); await loadMessages(); $("#input").focus(); };

  async function loadProjects() {
    try {
      const d = await api("/api/projects");
      $("#projectList").innerHTML = d.projects.map((p) => `<li data-id="${esc(p.id)}" class="${p.id === d.active ? "active" : ""}"><span>${esc(p.id)}${p.archived ? " (archived)" : ""}</span></li>`).join("") || `<li class="muted">No projects yet</li>`;
    } catch (_) {}
  }
  $("#projectList").onclick = async (e) => { const li = e.target.closest("li[data-id]"); if (!li) return; await api(`/api/projects/${encodeURIComponent(li.dataset.id)}/open`, { method: "POST" }); toast("Project opened for this chat"); loadProjects(); };

  // ---------- messages ----------
  function mediaHtml(url) {
    return /\.(mp4|webm|mov)$/i.test(url) ? `<video class="inline-media" src="${esc(url)}" controls></video>` : `<img class="inline-media" src="${esc(url)}" alt="">`;
  }
  function msgEl(role, html, meta) {
    const el = document.createElement("div"); el.className = "msg " + role;
    el.innerHTML = `<div class="avatar">TM</div><div class="bubble">${html}${meta ? `<div class="meta">${esc(meta)}</div>` : ""}</div>`;
    if (role === "assistant") { const b = document.createElement("button"); b.type = "button"; b.className = "speak-btn"; b.title = "Read aloud"; b.innerHTML = "&#128264;"; el.appendChild(b); }
    return el;
  }
  function renderMessages(rows) {
    const box = $("#messages"); box.innerHTML = "";
    $("#empty").hidden = rows.length > 0;
    for (const r of rows) {
      const role = r.role === "user" ? "user" : "assistant";
      box.appendChild(msgEl(role, role === "user" ? esc(r.content) : markdown(r.content), r.mock ? "mock reply" : ""));
    }
    scrollDown();
  }
  const scrollDown = () => { const c = $("#chat"); c.scrollTop = c.scrollHeight; };
  async function loadMessages() {
    if (!state.conv) return renderMessages([]);
    const d = await api(`/api/conversations/${state.conv}/messages`);
    renderMessages(d.messages); return d.messages;
  }
  async function typeOut(bubble, text) {
    // These modes return a finished result. Only Auto uses real provider token events.
    bubble.innerHTML = markdown(text); scrollDown();
  }
  function pending() {
    $("#empty").hidden = true;
    const el = msgEl("assistant", `<div class="typing"><i></i><i></i><i></i></div>`); $("#messages").appendChild(el); scrollDown(); return el;
  }
  async function waitJob(id) {
    for (let i = 0; i < 1800; i++) {
      const j = await api(`/api/jobs/${id}`);
      if (["done", "error", "failed", "cancelled", "interrupted"].includes(j.status)) return j;
      await sleep(i < 20 ? 300 : 1000);
    }
    throw new Error("Timed out waiting for job");
  }

  async function sendChat(text, approvalId, auto) {
    const r = await api(`/api/conversations/${state.conv}/${auto ? "auto" : "messages"}`, { method: "POST", body: { text, approval_id: approvalId || "" } });
    if (r.status === "approval_required") {
      approvalCard(r.approval, async () => { await withBusy(() => sendChat(text, r.approval.id, auto)); });
      return;
    }
    if (!approvalId) $("#messages").appendChild(msgEl("user", esc(text)));
    if (r.run_id) return runAuto(r.run_id);
    const ph = pending(); refreshJobs(); vhook("run", "job:" + r.job_id);
    const job = await waitJob(r.job_id);
    const rows = await api(`/api/conversations/${state.conv}/messages`).then((d) => d.messages);
    const last = [...rows].reverse().find((m) => m.role === "assistant");
    ph.remove(); renderMessages(rows.slice(0, rows.length - (last && rows[rows.length - 1] === last ? 1 : 0)));
    if (last && rows[rows.length - 1] === last) {
      const el = msgEl("assistant", "", last.mock ? "mock reply" : ""); $("#messages").appendChild(el);
      vhook("done", "job:" + r.job_id, last.content);
      await typeOut($(".bubble", el), last.content);
    } else { vhook("done", "job:" + r.job_id, job.status === "done" ? "" : "Error: " + job.status); if (job.status !== "done") toast("Chat " + job.status + (job.error ? ": " + job.error : ""), true); }
    loadConversations(); refreshJobs();
  }

  // ---------- auto agent run: tool steps + inline approvals + final answer ----------
  const STEP_ICON = { running: "&#8987;", done: "&#10003;", error: "&#9888;", denied: "&#10007;", awaiting_approval: "&#9995;" };
  function stepHtml(s, i) {
    return `<details class="tool-step ${esc(s.status)}" data-i="${i}"><summary><span class="ico">${STEP_ICON[s.status] || "&#8226;"}</span><b>${esc(s.name)}</b><span class="muted"> ${esc(s.args)}</span></summary>
      <div class="step-body">${s.result ? `<div class="muted">${esc(s.result)}</div>` : ""}${s.ui && s.ui.job_id ? `<div class="muted">Background job ${esc(s.ui.job_id)} &mdash; see Jobs.</div>` : ""}<div class="step-term"></div></div></details>`;
  }
  function pendingHtml(p) {
    if (p.kind === "secret") {
      return `<div class="approval inline confirm"><div class="info"><b>${esc(p.title || "Add API key")}</b><small>${esc(p.reason || "")} Saved only on this computer; never shown in chat or sent to the AI.</small></div>
        <input type="password" data-secret autocomplete="off" spellcheck="false" placeholder="Paste key">
        <button class="btn" data-d="deny">Skip</button><button class="btn primary" data-d="approve">Save key</button></div>`;
    }
    if (p.kind === "spend") {
      const a = p.approval || {};
      return `<div class="approval inline" data-id="${esc(a.id)}"><div class="info"><b>Approve paid call: ${esc(a.provider)} · ${esc(a.operation)}</b><small>${esc(a.note || "")}</small></div>
        <div class="cost">${fmtUsd(a.amount_usd)}${a.amount_inr ? ` <span class="muted">≈ ₹${Number(a.amount_inr).toFixed(2)}</span>` : ""}</div>
        <button class="btn" data-d="deny">Deny</button><button class="btn primary" data-d="approve">Approve</button></div>`;
    }
    return `<div class="approval inline confirm"><div class="info"><b>${esc(p.title || "Confirm")}</b></div>
      ${p.detail ? `<pre class="diff"><code>${esc(p.detail)}</code></pre>` : ""}
      <button class="btn" data-d="deny">Deny</button><button class="btn primary" data-d="approve">Approve</button></div>`;
  }
  // Live token streaming over SSE; falls back to polling if EventSource is unavailable or fails.
  function runAuto(runId) {
    if (typeof EventSource === "undefined") return runAutoPoll(runId);
    $("#empty").hidden = true;
    const el = msgEl("assistant", `<div class="steps"></div><div class="pending-slot"></div><div class="typing"><i></i><i></i><i></i></div><div class="final"></div><div class="media-out"></div><div class="stream-ctl"><button class="btn small" data-stop>Stop</button></div>`);
    $("#messages").appendChild(el); scrollDown(); refreshJobs();
    const stepsBox = $(".steps", el), slot = $(".pending-slot", el), typing = $(".typing", el), fin = $(".final", el), ctl = $(".stream-ctl", el);
    const steps = [], termDone = new Set();
    let text = "", turn = 0, timer = null, gotAny = false, closed = false;
    vhook("run", runId);
    const render = () => { timer = null; fin.innerHTML = markdown(text); fin.classList.add("caret"); scrollDown(); };
    const schedule = () => { if (!timer) timer = setTimeout(render, 60); };
    ctl.querySelector("[data-stop]").onclick = () => api(`/api/auto/runs/${runId}/cancel`, { method: "POST" }).catch((e) => toast(e.message, true));
    return new Promise((resolve) => {
      const es = new EventSource(`/api/auto/runs/${runId}/stream`);
      const finish = () => { vhook("done", runId, text); closed = true; es.close(); if (timer) clearTimeout(timer); timer = null; fin.classList.remove("caret"); typing.remove(); ctl.remove(); slot.innerHTML = ""; scrollDown(); loadConversations(); refreshJobs(); resolve(); };
      const on = (name, fn) => es.addEventListener(name, (e) => { gotAny = true; try { fn(JSON.parse(e.data)); } catch (err) { console.error(err); } });
      on("token", (d) => { typing.hidden = true; if (d.turn !== turn) { turn = d.turn; text = ""; } text += d.text; schedule(); });
      on("step", (d) => {
        steps[d.index] = d;
        const open = new Set([...stepsBox.querySelectorAll("details[open]")].map((x) => x.dataset.i));
        stepsBox.innerHTML = steps.map(stepHtml).join("");
        stepsBox.querySelectorAll("details").forEach((x) => { if (open.has(x.dataset.i)) x.open = true; });
        steps.forEach((s, k) => {
          const box = stepsBox.querySelector(`details[data-i="${k}"] .step-term`);
          if (s && s.ui && s.ui.terminal && box) { const holder = document.createElement("div"); box.appendChild(holder); terminalCard(holder, s.ui.terminal); if (!termDone.has(k)) { stepsBox.querySelector(`details[data-i="${k}"]`).open = true; termDone.add(k); } }
          if (s && s.media && box) box.insertAdjacentHTML("beforeend", s.media.map(mediaHtml).join(""));
        });
        text = ""; fin.innerHTML = ""; typing.hidden = false; scrollDown();
      });
      on("approval", (d) => {
        const p = d.pending; slot.innerHTML = p ? pendingHtml(p) : ""; typing.hidden = !!p;
        slot.querySelectorAll("[data-d]").forEach((b) => (b.onclick = async () => {
          slot.querySelectorAll("[data-d]").forEach((x) => (x.disabled = true));
          try { await api(`/api/auto/runs/${runId}/resolve`, { method: "POST", body: { decision: b.dataset.d, value: ($("input[data-secret]", slot) || {}).value } }); slot.innerHTML = ""; vhook("pending", runId, null, slot); }
          catch (e) { toast(e.message, true); slot.querySelectorAll("[data-d]").forEach((x) => (x.disabled = false)); }
        }));
        vhook("pending", runId, p || null, slot);
        scrollDown();
      });
      on("final", (d) => {
        text = d.final || ""; fin.innerHTML = markdown(text) + (d.status === "cancelled" ? `<p class="muted">Stopped.</p>` : "");
        if (d.media && d.media.length) $(".media-out", el).innerHTML = d.media.map(mediaHtml).join("");
      });
      on("error", (d) => { fin.innerHTML = (d.partial ? markdown(d.partial) : "") + `<p class="error">Error: ${esc(d.error)}</p>`; });
      on("done", () => finish());
      es.onerror = () => {
        if (closed) return;
        es.close();
        if (!gotAny) { el.remove(); closed = true; resolve(runAutoPoll(runId)); }  // SSE unsupported: poll
        else { closed = true; if (timer) clearTimeout(timer); el.remove(); resolve(runAutoPoll(runId)); }
      };
    });
  }

  async function runAutoPoll(runId) {
    $("#empty").hidden = true; vhook("run", runId);
    const el = msgEl("assistant", `<div class="steps"></div><div class="pending-slot"></div><div class="typing"><i></i><i></i><i></i></div><div class="final"></div><div class="media-out"></div>`);
    $("#messages").appendChild(el); scrollDown(); refreshJobs();
    const stepsBox = $(".steps", el), slot = $(".pending-slot", el), typing = $(".typing", el);
    let shownSteps = "", shownPending = "", termDone = new Set();
    for (let i = 0; i < 3600; i++) {
      let v; try { v = await api(`/api/auto/runs/${runId}`); } catch (e) { toast(e.message, true); break; }
      const sig = JSON.stringify(v.steps.map((s) => [s.status, s.result]));
      if (sig !== shownSteps) {
        const open = new Set([...stepsBox.querySelectorAll("details[open]")].map((d) => d.dataset.i));
        stepsBox.innerHTML = v.steps.map(stepHtml).join("");
        stepsBox.querySelectorAll("details").forEach((d) => { if (open.has(d.dataset.i)) d.open = true; });
        v.steps.forEach((s, k) => {
          const box = stepsBox.querySelector(`details[data-i="${k}"] .step-term`);
          if (s.ui && s.ui.terminal && box) { const holder = document.createElement("div"); box.appendChild(holder); terminalCard(holder, s.ui.terminal); if (!termDone.has(k)) { stepsBox.querySelector(`details[data-i="${k}"]`).open = true; termDone.add(k); } }
          if (s.media && box) box.insertAdjacentHTML("beforeend", s.media.map(mediaHtml).join(""));
        });
        shownSteps = sig; scrollDown();
      }
      const psig = v.pending ? JSON.stringify(v.pending) : "";
      if (psig !== shownPending) {
        slot.innerHTML = v.pending ? pendingHtml(v.pending) : ""; shownPending = psig; vhook("pending", runId, v.pending || null, slot);
        slot.querySelectorAll("[data-d]").forEach((b) => (b.onclick = async () => {
          slot.querySelectorAll("[data-d]").forEach((x) => (x.disabled = true));
          try { await api(`/api/auto/runs/${runId}/resolve`, { method: "POST", body: { decision: b.dataset.d, value: ($("input[data-secret]", slot) || {}).value } }); slot.innerHTML = ""; shownPending = ""; }
          catch (e) { toast(e.message, true); slot.querySelectorAll("[data-d]").forEach((x) => (x.disabled = false)); }
        }));
        scrollDown();
      }
      typing.hidden = v.status === "awaiting_approval";
      if (!["done", "error", "cancelled"].includes(v.status) && v.stream_text) { typing.hidden = true; $(".final", el).innerHTML = markdown(v.stream_text); $(".final", el).classList.add("caret"); }
      if (v.status === "done" || v.status === "error" || v.status === "cancelled") {
        vhook("done", runId, v.status === "error" ? "Error: " + v.error : v.final || "");
        typing.remove(); slot.innerHTML = ""; $(".final", el).classList.remove("caret");
        $(".final", el).innerHTML = markdown(v.status === "error" ? (v.final ? v.final + "\n\n" : "") + "Error: " + v.error : v.final);
        if (v.media.length) $(".media-out", el).innerHTML = v.media.map(mediaHtml).join("");
        scrollDown(); break;
      }
      await sleep(i < 30 ? 500 : 1000);
    }
    loadConversations(); refreshJobs();
  }

  async function runTool(tool, text, approvalId) {
    if (!approvalId) { $("#empty").hidden = true; $("#messages").appendChild(msgEl("user", esc(text))); }
    const ph = pending();
    let r;
    try { r = await api(`/api/modes/${encodeURIComponent(state.mode)}`, { method: "POST", body: { prompt: text, conversation_id: state.conv, approval_id: approvalId || "" } }); }
    catch (e) { ph.remove(); $("#messages").appendChild(msgEl("assistant", `<p>${esc(e.message)}</p>`, tool)); return; }
    const appr = r.approval && r.approval.status === "pending" ? r.approval : null;
    if (appr || r.status === "approval_required") {
      ph.remove();
      approvalCard(appr || r.approval, async () => { await withBusy(() => runTool(tool, text, (appr || r.approval).id)); });
      return;
    }
    if (r.job_id) {
      let live = null;
      if (r.kind === "browser_task") {
        // Live step log for multi-step browser tasks, with a Stop button.
        ph.innerHTML = `<div class="bubble"><p class="muted">Browser task running&hellip; <button class="btn" data-stop>Stop</button></p><ol data-steps></ol></div>`;
        const stop = ph.querySelector("[data-stop]");
        if (stop) stop.onclick = () => api(`/api/jobs/${r.job_id}/cancel`, { method: "POST" }).catch(() => {});
        live = setInterval(async () => {
          try {
            const s = await api(`/api/jobs/${r.job_id}/steps`);
            const ol = ph.querySelector("[data-steps]");
            if (ol) ol.innerHTML = (s.steps || []).map((e) => `<li>${esc(e.action)} &rarr; ${esc(e.result)}</li>`).join("");
            scrollDown();
          } catch (_) {}
        }, 1000);
      }
      try {
        const j = await waitJob(r.job_id);
        let res = j.result || {};
        if (typeof res === "string") { try { res = JSON.parse(res); } catch (_) { res = { text: res }; } }
        r = Object.assign({}, r, res, { status: j.status }, j.error ? { error: j.error } : {});
      } finally { if (live) clearInterval(live); }
    }
    ph.remove();
    const el = msgEl("assistant", "", tool); $("#messages").appendChild(el);
    const bubble = $(".bubble", el);
    if (r.terminal) { terminalCard(bubble, r.terminal); scrollDown(); return; }
    const textOut = r.diff ? "```diff\n" + r.diff + "\n```" : r.error ? "Error: " + r.error : r.text || r.reply || r.content || r.summary || r.answer || r.message || "";
    const media = [].concat(r.url || [], r.urls || r.paths || [], r.media || [], r.path || [], r.files || [])
      .map((m) => (typeof m === "string" ? m : m.url || m.path || "")).filter(Boolean)
      .map((p) => (/^(https?:|\/)/.test(p) ? p : "/media/" + p.replace(/\\/g, "/")));
    if (textOut) await typeOut(bubble, textOut);
    else if (!media.length) bubble.innerHTML = markdown("```json\n" + JSON.stringify(r, null, 2) + "\n```");
    if (media.length) bubble.insertAdjacentHTML("beforeend", media.map(mediaHtml).join(""));
    scrollDown(); refreshJobs();
  }

  async function describeImage(text, approvalId) {
    if (!approvalId) { $("#empty").hidden = true; $("#messages").appendChild(msgEl("user", esc(text))); }
    const ph = pending();
    try {
      const r = await api("/api/vision", { method: "POST", body: { path: state.lastImage, conversation_id: state.conv, question: text, approval_id: approvalId || "" } });
      ph.remove();
      if (r.status === "approval_required") { approvalCard(r.approval, () => withBusy(() => describeImage(text, r.approval.id))); return; }
      const el = msgEl("assistant", "", "vision" + (r.provider ? " · " + r.provider : "")); $("#messages").appendChild(el);
      await typeOut($(".bubble", el), (r.notice ? `(${r.notice})\n\n` : "") + (r.text || "(no answer)"));
    } catch (e) { ph.remove(); $("#messages").appendChild(msgEl("assistant", `<p>${esc(e.message)}</p>`, "vision")); }
  }

  // Voice mode sends transcripts to the Auto agent (same path as typing in Auto mode).
  window.TMIApp = {
    toast: (m, bad) => toast(m, bad),
    busy: () => state.busy,
    sendVoice: (text) => withBusy(async () => {
      if (!state.conv) { const c = await api("/api/conversations", { method: "POST", body: {} }); state.conv = c.id; }
      await sendChat(text, "", true);
    }),
  };
  async function withBusy(fn) {
    state.busy = true; $("#sendBtn").disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); $(".typing") && $(".typing").closest(".msg").remove(); }
    finally { state.busy = false; $("#sendBtn").disabled = false; }
  }
  $("#composer").onsubmit = (e) => {
    e.preventDefault(); if (state.busy) return;
    const text = $("#input").value.trim(); if (!text) return;
    $("#input").value = ""; autosize(); state.attachments = []; renderAttachments();
    const tool = toolFor(state.mode);
    withBusy(async () => {
      if (!state.conv) { const c = await api("/api/conversations", { method: "POST", body: {} }); state.conv = c.id; }
      if (state.mode === "image" && /^(describe|what|read|ocr)\b/i.test(text) && state.lastImage) await describeImage(text);
      else if (tool) await runTool(tool, text); else await sendChat(state.mode === "chat" ? text : `[${state.mode}] ${text}`, "", state.mode === "chat");
    });
  };
  const autosize = () => { const t = $("#input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 220) + "px"; };
  $("#input").addEventListener("input", autosize);
  $("#input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); } });

  // ---------- voice: mic -> transcribe, speaker -> speak ----------
  const pref = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v === "1"; } catch (_) { return d; } };
  const setPref = (k, v) => { try { localStorage.setItem(k, v ? "1" : "0"); } catch (_) {} };
  let recorder = null, chunks = [];
  async function transcribe(fd, query) {
    const r = await api("/api/voice/transcribe" + (query || ""), { method: "POST", body: fd || new FormData() });
    if (r.status === "approval_required") {
      approvalCard(r.approval, () => transcribe(null, `?upload_id=${encodeURIComponent(r.upload_id)}&approval_id=${encodeURIComponent(r.approval.id)}`).catch((e) => toast(e.message, true)));
      toast("Approve the transcription cost to continue"); return;
    }
    const t = $("#input"); t.value = (t.value ? t.value + " " : "") + (r.text || ""); autosize(); t.focus();
    if (pref("tm-voice-autosend", false) && r.text) $("#composer").requestSubmit();
  }
  $("#micBtn").onclick = async () => {
    const btn = $("#micBtn");
    if (recorder && recorder.state === "recording") { recorder.stop(); return; }
    if (!navigator.mediaDevices || typeof MediaRecorder === "undefined") return toast("Microphone is not available in this window", true);
    let stream; try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e) { return toast("Microphone permission denied", true); }
    chunks = []; recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop()); btn.classList.remove("rec");
      const fd = new FormData(); fd.append("file", new Blob(chunks, { type: "audio/webm" }), "speech.webm");
      btn.disabled = true; try { await transcribe(fd); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
    };
    recorder.start(); btn.classList.add("rec"); toast("Recording... click the mic again to stop");
  };
  async function speak(text, btn, approvalId) {
    btn.disabled = true;
    try {
      const r = await api("/api/voice/speak", { method: "POST", body: { text, approval_id: approvalId || "" } });
      if (r.status === "approval_required") { approvalCard(r.approval, () => speak(text, btn, r.approval.id)); toast("Approve the voice cost to play"); return; }
      new Audio(r.url).play().catch((e) => toast(e.message, true));
    } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest(".speak-btn"); if (!b) return;
    const bubble = b.closest(".msg").querySelector(".bubble");
    const text = (bubble.querySelector(".final") || bubble).innerText.trim();
    if (text) speak(text, b); else toast("Nothing to read yet");
  });

  // attachments
  function renderAttachments() { $("#attachList").innerHTML = state.attachments.map((a) => `<span class="chip">&#128206; ${esc(a)}</span>`).join(""); }
  $("#fileInput").onchange = async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    if (!state.conv) { const c = await api("/api/conversations", { method: "POST", body: {} }); state.conv = c.id; await loadConversations(); }
    const fd = new FormData(); fd.append("file", f);
    try { const item = await api(`/api/conversations/${state.conv}/attachments`, { method: "POST", body: fd }); state.attachments.push(f.name); if (item && item.kind === "image") state.lastImage = item.path; renderAttachments(); toast("Attached " + f.name); }
    catch (err) { toast(err.message, true); }
  };

  // ---------- terminal approval card ----------
  function terminalCard(bubble, t) {
    const risk = t.risk || "medium";
    bubble.innerHTML = `<div class="term-card"><div class="row"><span class="risk risk-${esc(risk)}">${esc(risk.toUpperCase())}</span><span class="muted">${esc(t.shell || "powershell")}</span></div>
      <pre><code>${esc(t.command)}</code></pre>
      ${t.status === "blocked" ? `<p class="muted">Blocked: this command could damage the system, so it will not run.</p>` :
        `<div class="row"><button class="btn ghost" data-a="deny">Deny</button><button class="btn primary" data-a="run">Approve &amp; run</button></div>`}
      <div class="term-out"></div></div>`;
    const out = bubble.querySelector(".term-out");
    const btns = bubble.querySelectorAll("[data-a]");
    btns.forEach((b) => b.onclick = async () => {
      btns.forEach((x) => (x.disabled = true));
      try {
        if (b.dataset.a === "deny") { await api("/api/tools/terminal_deny", { method: "POST", body: { id: t.id } }); out.innerHTML = `<p class="muted">Denied.</p>`; return; }
        if (t.status !== "approved") await api("/api/tools/terminal_approve", { method: "POST", body: { id: t.id } });
        out.innerHTML = `<p class="muted">Running...</p>`;
        const rr = await api("/api/tools/terminal_run", { method: "POST", body: { id: t.id } }); const r = rr.ok === false ? rr : rr.result || {};
        const text = r.ok === false ? "Error: " + r.error : ((r.stdout || "") + (r.stderr ? "\n[stderr]\n" + r.stderr : "")) || "(no output)";
        out.innerHTML = `<div class="muted">exit ${esc(r.exit_code ?? "?")}</div><pre><code>${esc(text)}</code></pre>`;
      } catch (e) { out.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
      scrollDown();
    });
  }

  // ---------- browser handoff (password / OTP / captcha) ----------
  const shownHandoff = new Set();
  async function pollHandoff() {
    let d; try { d = await api("/api/handoff"); } catch (_) { return; }
    (d.requests || []).filter((q) => q.status === "pending" && !shownHandoff.has(q.request_id)).forEach(showHandoff);
  }
  function showHandoff(q) {
    shownHandoff.add(q.request_id);
    const secret = q.secret || q.kind === "password" || q.kind === "otp";
    const needsValue = q.kind !== "captcha" && q.kind !== "confirm";
    const el = document.createElement("div"); el.className = "handoff-backdrop";
    el.innerHTML = `<form class="handoff"><div class="handoff-kind">${esc(q.kind.toUpperCase())}</div><h3>TM Browser needs you</h3><p>${esc(q.prompt)}</p>
      ${needsValue ? `<input class="input" name="v" type="${secret ? "password" : "text"}" autocomplete="off" ${q.kind === "otp" ? 'inputmode="numeric"' : ""}>` : `<p class="muted">Finish it in the browser window, then press Continue.</p>`}
      <div class="row"><button type="button" class="btn ghost" data-a="cancel">Cancel</button><button class="btn primary">${needsValue ? "Submit" : "Continue"}</button></div>
      <p class="muted small">${secret ? "Typed straight into the site. Never saved, logged, or shown to the AI." : ""}</p></form>`;
    document.body.appendChild(el);
    const f = el.querySelector("form"); const inp = el.querySelector("input"); if (inp) inp.focus();
    f.onsubmit = async (e) => { e.preventDefault(); const v = inp ? inp.value : "ok"; if (inp) inp.value = "";
      try { await api(`/api/handoff/${q.request_id}`, { method: "POST", body: { value: v } }); } catch (err) { toast(err.message, true); } el.remove(); };
    el.querySelector("[data-a=cancel]").onclick = async () => { try { await api(`/api/handoff/${q.request_id}/cancel`, { method: "POST" }); } catch (_) {} el.remove(); };
  }

  // ---------- approvals ----------
  function approvalCard(a, onApproved) {
    const el = document.createElement("div"); el.className = "approval"; el.dataset.id = a.id;
    el.innerHTML = `<div class="info"><b>Approve paid call: ${esc(a.provider)} · ${esc(a.operation)}</b><small>${esc(a.note || "Safety estimate. Not a vendor invoice.")}</small></div>
      <div class="cost">${fmtUsd(a.amount_usd)}${a.amount_inr ? ` <span class="muted">≈ ₹${Number(a.amount_inr).toFixed(2)}</span>` : ""}</div>
      <button class="btn" data-a="deny">Deny</button><button class="btn primary" data-a="approve">Approve</button>`;
    el.onclick = async (e) => {
      const act = e.target.dataset.a; if (!act) return;
      try {
        await api(`/api/approvals/${a.id}/${act}`, { method: "POST" }); el.remove();
        if (act === "approve") { toast("Approved"); if (onApproved) onApproved(); } else toast("Denied");
      } catch (err) { toast(err.message, true); }
    };
    $("#approvals").appendChild(el);
    vhook("card", a, el);
  }
  async function loadPendingApprovals() {
    try {
      const d = await api("/api/approvals?status=pending");
      const shown = new Set([...document.querySelectorAll(".approval")].map((x) => x.dataset.id));
      d.approvals.filter((a) => !shown.has(a.id)).forEach((a) => approvalCard(a));
    } catch (_) {}
  }

  // ---------- drawer ----------
  function openDrawer(title, html, wide) {
    $("#drawerTitle").textContent = title; $("#drawerBody").innerHTML = html;
    $("#drawer").classList.toggle("wide", !!wide); $("#drawer").classList.add("open"); $("#scrim").classList.add("show");
  }
  function closeDrawer() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("show"); $("#sidebar").classList.remove("open"); clearInterval(state.jobsTimer); }
  $("#closeDrawer").onclick = closeDrawer; $("#scrim").onclick = closeDrawer;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeDrawer(); const lb = $(".lightbox"); if (lb) lb.remove(); } });
  $("#openSidebar").onclick = () => { $("#sidebar").classList.add("open"); $("#scrim").classList.add("show"); };
  $("#closeSidebar").onclick = closeDrawer;

  // jobs
  function jobsHtml(jobs) {
    if (!jobs.length) return `<p class="muted">No jobs yet.</p>`;
    return jobs.map((j) => {
      const pct = j.progress_total ? Math.round((100 * j.progress_done) / j.progress_total) : (j.status === "done" ? 100 : 0);
      const active = ["queued", "running"].includes(j.status);
      return `<div class="card"><div class="row"><div class="grow"><b>${esc(j.kind)}</b> <span class="muted">${esc(j.lane || "")} · ${esc((j.created_at || "").replace("T", " ").slice(0, 19))}</span></div><span class="status ${esc(j.status)}">${esc(j.status)}</span></div>
        ${j.progress_message ? `<div class="muted">${esc(j.progress_message)}</div>` : ""}${j.error ? `<div class="muted" style="color:#ff8a80">${esc(j.error)}</div>` : ""}
        <div class="progress"><div style="width:${pct}%"></div></div>
        <div class="row" style="margin-top:8px;justify-content:flex-end">${active ? `<button class="btn" data-job="${j.id}" data-act="cancel">Cancel</button>` : ""}${["error", "failed", "cancelled", "interrupted"].includes(j.status) ? `<button class="btn" data-job="${j.id}" data-act="retry">Retry</button>` : ""}</div></div>`;
    }).join("");
  }
  async function refreshJobs() {
    try {
      const d = await api("/api/jobs?limit=40");
      const active = d.jobs.filter((j) => ["queued", "running"].includes(j.status)).length;
      const b = $("#jobBadge"); b.hidden = !active; b.textContent = active;
      if ($("#drawer").classList.contains("open") && $("#drawerTitle").textContent === "Jobs") $("#drawerBody").innerHTML = jobsHtml(d.jobs);
    } catch (_) {}
  }
  $("#openJobs").onclick = async () => { openDrawer("Jobs", `<p class="muted">Loading...</p>`); await refreshJobs(); clearInterval(state.jobsTimer); state.jobsTimer = setInterval(refreshJobs, 1500); };
  $("#drawerBody").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-job]"); if (!b) return;
    try { await api(`/api/jobs/${b.dataset.job}/${b.dataset.act}`, { method: "POST" }); refreshJobs(); } catch (err) { toast(err.message, true); }
  });

  // media gallery
  $("#openMedia").onclick = async () => {
    openDrawer("Media gallery", `<p class="muted">Loading...</p>`, true);
    try {
      const d = await api("/api/media");
      const items = d.media.filter((m) => m.kind === "image" || m.kind === "video");
      $("#drawerBody").innerHTML = items.length ? `<div class="gallery">${items.map((m) => `<figure>${m.kind === "video" ? `<video src="${esc(m.url)}" muted preload="metadata" data-full="${esc(m.url)}"></video>` : `<img src="${esc(m.url)}" loading="lazy" alt="" data-full="${esc(m.url)}">`}<figcaption title="${esc(m.path)}">${esc(m.name)}</figcaption></figure>`).join("")}</div>` : `<p class="muted">Generated images and videos will appear here.</p>`;
    } catch (e) { $("#drawerBody").innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  };
  document.addEventListener("click", (e) => {
    const m = e.target.closest("[data-full], .bubble img.inline-media"); if (!m) return;
    const url = m.dataset.full || m.src; const lb = document.createElement("div"); lb.className = "lightbox";
    lb.innerHTML = mediaHtml(url).replace("<video", "<video autoplay"); lb.onclick = (x) => { if (x.target === lb) lb.remove(); }; document.body.appendChild(lb);
  });

  // settings
  $("#openSettings").onclick = () => openSettings("keys");
  async function openSettings(tab) {
    openDrawer("Settings", `<p class="muted">Loading...</p>`, true);
    const tabs = `<div class="tabs"><button class="chip ${tab === "keys" ? "active" : ""}" data-tab="keys">API keys</button><button class="chip ${tab === "providers" ? "active" : ""}" data-tab="providers">Providers</button><button class="chip ${tab === "budget" ? "active" : ""}" data-tab="budget">Budget & approvals</button><button class="chip ${tab === "connectors" ? "active" : ""}" data-tab="connectors">Connectors</button><button class="chip ${tab === "memory" ? "active" : ""}" data-tab="memory">Memory</button><button class="chip ${tab === "schedules" ? "active" : ""}" data-tab="schedules">Schedules</button><button class="chip ${tab === "desktop" ? "active" : ""}" data-tab="desktop">Voice &amp; desktop</button></div>`;
    try {
      if (tab === "keys") {
        const s = await api("/api/settings");
        $("#drawerBody").innerHTML = tabs + `<p class="muted">Keys are stored in your local .env and never shown in full. Leave a field blank to keep the current value.</p>
          <form id="keysForm">${Object.entries(s.keys).map(([k, v]) => `<div class="field"><label>${esc(k)} ${v.set ? `<span class="status connected">set ${esc(v.masked)}</span>` : `<span class="status">not set</span>`}</label><input type="password" name="${esc(k)}" autocomplete="off" placeholder="${v.set ? "Enter a new value to replace" : "Paste key"}"></div>`).join("")}
          <div class="field"><label>Provider mode</label><select name="TMI_PROVIDER_MODE" class="select"><option value="mock" ${s.provider_mode === "mock" ? "selected" : ""}>mock (no paid calls)</option><option value="live" ${s.provider_mode === "live" ? "selected" : ""}>live (approval required)</option></select></div>
          <button class="btn primary" type="submit">Save settings</button></form>`;
        $("#keysForm").onsubmit = async (e) => {
          e.preventDefault(); const fd = new FormData(e.target); const keys = {}; const settings = {};
          for (const [k, v] of fd.entries()) { if (k.startsWith("TMI_")) settings[k] = v; else if (v.trim()) keys[k] = v.trim(); }
          try { const r = await api("/api/settings", { method: "POST", body: { keys, settings } }); toast("Saved " + (r.saved.length ? r.saved.length + " value(s)" : "")); updateModePill(r.provider_mode); if (keys.OPENAI_API_KEY) { await openSettings("providers"); $("#imageModelCheck")?.click(); } else openSettings("keys"); }
          catch (err) { toast(err.message, true); }
        };
      } else if (tab === "providers") {
        const d = await api("/api/providers");
        const s = await api("/api/settings");
        const o = await api("/api/ollama?refresh=true").catch(() => null);
        const imageCard = `<div class="card"><b>OpenAI image generation and editing</b>
          <p class="muted">Current model: ${esc(s.models.openai_image || "not selected")}. Check the saved key, then choose a listed image model. This free check does not generate an image or confirm generation access.</p>
          <div class="row"><button class="btn small" id="imageModelCheck">Check image models</button><span class="muted" id="imageModelStatus"></span></div>
          <div class="field"><label>Image model</label><select class="select" id="imageModelPick" disabled><option>${esc(s.models.openai_image || "")}</option></select></div>
          <button class="btn small primary" id="imageModelSave" disabled>Save image model</button></div>`;
        const ollamaCard = o ? `<div class="card"><div class="row"><div class="grow"><b>Local AI (Ollama)</b> <span class="muted">free fallback · ${esc(o.url || "")}</span></div><span class="status ${o.running ? "connected" : ""}">${o.running ? "running" : "not running"}</span></div>
          <div class="muted" style="margin-top:6px">${esc(o.detail || "")}${o.running ? "" : " Install: winget install Ollama.Ollama, then ollama pull qwen2.5:7b"}</div>
          <form id="ollamaForm"><div class="field"><label><input type="checkbox" name="TMI_OLLAMA_FALLBACK" ${o.fallback_enabled ? "checked" : ""}> Fallback to local Ollama when no cloud key is set or OpenAI/Gemini fails (free, no approval)</label></div>
          <div class="field"><label>Ollama model</label><select name="TMI_OLLAMA_MODEL" class="select">${[...new Set([o.model, ...(o.models || [])])].filter(Boolean).map((m) => `<option value="${esc(m)}" ${m === o.model ? "selected" : ""}>${esc(m)}${(o.models || []).includes(m) ? "" : " (not installed)"}</option>`).join("")}</select></div>
          <button class="btn primary" type="submit">Save</button></form></div>` : "";
        $("#drawerBody").innerHTML = tabs + imageCard + ollamaCard + d.integrations.filter((p) => !(o && p.provider_id === "ollama")).map((p) => `<div class="card"><div class="row"><div class="grow"><b>${esc(p.name)}</b> <span class="muted">${esc(p.category)}</span><div class="muted">${esc((p.capabilities || []).join(", "))}</div></div><span class="status ${esc(p.status)}">${esc(String(p.status).replace(/_/g, " "))}</span></div>${p.detail ? `<div class="muted" style="margin-top:6px">${esc(p.detail)}</div>` : ""}</div>`).join("");
        $("#imageModelCheck").onclick = async () => {
          const status = $("#imageModelStatus"), pick = $("#imageModelPick"), save = $("#imageModelSave");
          status.textContent = "Checking...";
          try {
            const r = await api("/api/settings/openai-image-models", { method: "POST" });
            status.textContent = r.connected ? (r.models.length ? "Models listed; generation untested." : "Key connected, but no supported image model was listed.") : r.detail;
            pick.innerHTML = r.models.map((m) => `<option value="${esc(m)}" ${m === r.selected_model ? "selected" : ""}>${esc(m)}</option>`).join("");
            pick.disabled = save.disabled = !r.models.length;
            if (r.models.length && !r.models.includes(r.selected_model)) pick.value = r.models.includes("gpt-image-2.5-flare") ? "gpt-image-2.5-flare" : r.models[0];
          } catch (err) { status.textContent = err.message; }
        };
        $("#imageModelSave").onclick = async () => {
          try { await api("/api/settings", { method: "POST", body: { keys: {}, settings: { TMI_OPENAI_IMAGE_MODEL: $("#imageModelPick").value } } }); toast("Image model saved"); openSettings("providers"); }
          catch (err) { toast(err.message, true); }
        };
        if ($("#ollamaForm")) $("#ollamaForm").onsubmit = async (e) => {
          e.preventDefault(); const f = e.target;
          const settings = { TMI_OLLAMA_FALLBACK: f.TMI_OLLAMA_FALLBACK.checked ? "1" : "0", TMI_OLLAMA_MODEL: f.TMI_OLLAMA_MODEL.value };
          try { await api("/api/settings", { method: "POST", body: { keys: {}, settings } }); toast("Saved"); openSettings("providers"); }
          catch (err) { toast(err.message, true); }
        };
      } else if (tab === "connectors") {
        await renderConnectors(tabs);
      } else if (tab === "memory") {
        await renderMemory(tabs);
      } else if (tab === "schedules") {
        await renderSchedules(tabs);
      } else if (tab === "desktop") {
        const d = await api("/api/desktop/session");
        $("#drawerBody").innerHTML = tabs + `<div class="card"><b>Voice</b><div class="field"><label><input type="checkbox" id="vAuto" ${pref("tm-voice-autosend", false) ? "checked" : ""}> Send automatically after voice transcription</label></div>
          <p class="muted">The mic uses OpenAI/Gemini when a key is set (asks you to approve), otherwise local faster-whisper if installed. The speaker uses ElevenLabs/OpenAI (approval) or the free Windows voice for English.</p></div>
          <div class="card"><b>Desktop control</b><div class="field"><label><input type="checkbox" id="dAllow" ${d.allow ? "checked" : ""}> Allow desktop control this session (skip the confirm for each click/type)</label></div>
          <p class="muted">${d.available ? "Off by default: every desktop action asks you first. Resets when the app restarts." : "pywinauto is not installed, so the agent has no desktop tools (pip install pywinauto)."}</p></div>`;
        $("#vAuto").onchange = (e) => setPref("tm-voice-autosend", e.target.checked);
        $("#dAllow").onchange = async (e) => { try { await api("/api/desktop/session", { method: "POST", body: { allow: e.target.checked } }); toast(e.target.checked ? "Desktop control allowed for this session" : "Desktop actions will ask first"); } catch (err) { toast(err.message, true); } };
      } else {
        const d = await api("/api/approvals?status=");
        $("#drawerBody").innerHTML = tabs + `<div class="card"><div class="row"><div class="grow">Budget <b>${fmtUsd(d.budget_usd)}</b></div><div>Spent <b>${fmtUsd(d.spent_usd)}</b></div><div>Remaining <b style="color:var(--accent)">${fmtUsd(d.remaining_usd)}</b></div></div></div>` +
          (d.approvals.slice(0, 50).map((a) => `<div class="card"><div class="row"><div class="grow"><b>${esc(a.provider || a.kind)} · ${esc(a.operation || a.stage)}</b><div class="muted">${esc(a.note)}</div></div><b>${fmtUsd(a.amount_usd)}</b><span class="status ${esc(a.status)}">${esc(a.status)}</span></div></div>`).join("") || `<p class="muted">No approvals yet.</p>`);
      }
      $("#drawerBody").querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => openSettings(b.dataset.tab)));
    } catch (e) { $("#drawerBody").innerHTML = tabs + `<p class="muted">${esc(e.message)}</p>`; }
  }
  // MCP connectors: secrets go to the OS vault as MCP_* keys; only key names and "set" flags come back.
  async function renderConnectors(tabs, tested) {
    const d = await api("/api/connectors");
    const pol = (cur) => d.policies.map((p) => `<option value="${p}" ${p === cur ? "selected" : ""}>${p}</option>`).join("");
    const card = (c) => {
      const secrets = c.type === "stdio" ? (c.env || []).map((e) => `${esc(e.var)} <span class="status ${e.set ? "connected" : ""}">${e.set ? "set" : "missing"}</span>`).join(" ")
        : (c.token ? `token <span class="status ${c.token.set ? "connected" : ""}">${c.token.set ? "set" : "missing"}</span>` : "no token");
      const tools = (c.tools || []).map((t) => `<div class="row" style="margin-top:4px"><div class="grow"><code>${esc(t.name)}</code> <span class="muted">${esc((t.description || "").slice(0, 90))}</span></div>
        <select class="select" data-pol="${esc(c.name)}" data-tool="${esc(t.name)}">${pol((c.policies || {})[t.name] || c.default_policy || "ask")}</select></div>`).join("");
      return `<div class="card"><div class="row"><div class="grow"><b>${esc(c.name)}</b> <span class="muted">${esc(c.type)} · ${esc(c.type === "stdio" ? [c.command, ...(c.args || [])].join(" ") : c.url)}</span><div class="muted">${secrets}</div></div>
        <label><input type="checkbox" data-en="${esc(c.name)}" ${c.enabled ? "checked" : ""}> enabled</label>
        ${c.type === "stdio" && !c.command_approved ? `<button class="btn small primary" data-approve="${esc(c.name)}" data-cmd="${esc(c.command_line || "")}">Approve command</button>` : ""}<button class="btn small" data-test="${esc(c.name)}">Test</button><button class="btn small" data-rm="${esc(c.name)}">Remove</button></div>
        ${tested && tested.name === c.name ? `<div class="muted" style="margin-top:6px">${esc(tested.msg)}</div>` : ""}
        ${tools ? `<div style="margin-top:6px">${tools}</div>` : `<div class="muted" style="margin-top:6px">Press Test to list tools.</div>`}</div>`;
    };
    $("#drawerBody").innerHTML = tabs + `<p class="muted">MCP connectors let the Auto agent use Gmail, Drive, GitHub, WhatsApp, files and more. Every tool call asks you first unless you set it to auto; "off" hides the tool.</p>` +
      (d.connectors.map(card).join("") || `<p class="muted">No connectors yet.</p>`) +
      `<div class="card"><b>Add connector</b><form id="connForm">
        <div class="field"><label>Name</label><input name="name" placeholder="github" required></div>
        <div class="field"><label>Type</label><select name="type" class="select"><option value="stdio">stdio (local command)</option><option value="http">http (remote URL)</option></select></div>
        <div class="field" data-k="stdio"><label>Command</label><input name="command" placeholder="npx"></div>
        <div class="field" data-k="stdio"><label>Arguments (space separated, or one per line)</label><textarea name="args" rows="2" placeholder="-y @modelcontextprotocol/server-filesystem C:\\Users\\me\\Documents"></textarea></div>
        <div class="field" data-k="stdio"><label>Secret env vars (one per line: NAME=value; stored in the Windows vault)</label><textarea name="secrets" rows="2" placeholder="GITHUB_PERSONAL_ACCESS_TOKEN=..."></textarea></div>
        <div class="field" data-k="http" hidden><label>URL</label><input name="url" placeholder="https://api.githubcopilot.com/mcp/"></div>
        <div class="field" data-k="http" hidden><label>Bearer token (stored in the Windows vault)</label><input type="password" name="token" autocomplete="off"></div>
        <button class="btn primary" type="submit">Add</button></form>
        <div class="muted" style="margin-top:6px">${d.suggestions.map((s) => `<div><b>${esc(s.label)}:</b> ${esc(s.server)}</div>`).join("")}</div></div>`;
    const f = $("#connForm");
    const syncKind = () => f.querySelectorAll("[data-k]").forEach((el) => (el.hidden = el.dataset.k !== f.elements["type"].value));
    f.elements["type"].onchange = syncKind; syncKind();
    const reload = (t) => renderConnectors(tabs, t).then(() => $("#drawerBody").querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => openSettings(b.dataset.tab))));
    f.onsubmit = async (e) => {
      e.preventDefault();
      const secrets = {}; f.secrets.value.split("\n").forEach((l) => { const i = l.indexOf("="); if (i > 0) secrets[l.slice(0, i).trim()] = l.slice(i + 1).trim(); });
      const body = { name: f.elements["name"].value.trim(), type: f.elements["type"].value, command: f.command.value.trim(), args: f.args.value, url: f.url.value.trim(), token: f.token.value, secrets, enabled: true };
      try {
        const r = await api("/api/connectors", { method: "POST", body });
        const added = (r.connectors || []).find((c) => c.name === body.name);
        // S4: a local command only ever runs after the owner approves its exact command line.
        if (added && added.type === "stdio" && !added.command_approved && confirm(`Allow TMI Studio to run this exact command for connector "${added.name}"?\n\n${added.command_line}`)) {
          await api(`/api/connectors/${encodeURIComponent(added.name)}/approve-command`, { method: "POST", body: { command_line: added.command_line } });
        }
        toast("Connector added"); reload();
      } catch (err) { toast(err.message, true); }
    };
    const body = $("#drawerBody");
    body.querySelectorAll("[data-en]").forEach((el) => (el.onchange = async () => { try { await api(`/api/connectors/${encodeURIComponent(el.dataset.en)}`, { method: "PATCH", body: { enabled: el.checked } }); } catch (err) { toast(err.message, true); } }));
    body.querySelectorAll("[data-pol]").forEach((el) => (el.onchange = async () => { try { await api(`/api/connectors/${encodeURIComponent(el.dataset.pol)}`, { method: "PATCH", body: { policies: { [el.dataset.tool]: el.value } } }); toast("Saved"); } catch (err) { toast(err.message, true); } }));
    body.querySelectorAll("[data-test]").forEach((el) => (el.onclick = async () => {
      el.disabled = true; el.textContent = "Testing...";
      try { const r = await api(`/api/connectors/${encodeURIComponent(el.dataset.test)}/test`, { method: "POST" }); reload({ name: el.dataset.test, msg: r.ok ? `Connected: ${r.tools.length} tool(s).` : `Failed: ${r.error}` }); }
      catch (err) { toast(err.message, true); el.disabled = false; el.textContent = "Test"; }
    }));
    body.querySelectorAll("[data-approve]").forEach((el) => (el.onclick = async () => {
      if (!confirm(`Allow TMI Studio to run this exact command for connector "${el.dataset.approve}"?\n\n${el.dataset.cmd}`)) return;
      try { await api(`/api/connectors/${encodeURIComponent(el.dataset.approve)}/approve-command`, { method: "POST", body: { command_line: el.dataset.cmd } }); toast("Command approved"); reload(); } catch (err) { toast(err.message, true); }
    }));
    body.querySelectorAll("[data-rm]").forEach((el) => (el.onclick = async () => { if (!confirm(`Remove connector ${el.dataset.rm}?`)) return; try { await api(`/api/connectors/${encodeURIComponent(el.dataset.rm)}`, { method: "DELETE" }); reload(); } catch (err) { toast(err.message, true); } }));
  }
  // Memory: list / search / edit / pin / delete + on/off
  const rebindTabs = () => $("#drawerBody").querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => openSettings(b.dataset.tab)));
  async function renderMemory(tabs, q = "") {
    const d = await api("/api/memory?q=" + encodeURIComponent(q));
    const rows = d.memories.map((m) => `<div class="card" data-mem="${m.id}"><div class="row"><div class="grow"><input class="mem-text" value="${esc(m.text)}"><div class="muted">${esc(m.category)}${m.pinned ? " · pinned" : ""} · ${esc((m.updated_at || "").slice(0, 16).replace("T", " "))}</div></div>
      <button class="btn small" data-mact="pin">${m.pinned ? "Unpin" : "Pin"}</button><button class="btn small" data-mact="save">Save</button><button class="btn small" data-mact="del">Delete</button></div></div>`).join("");
    $("#drawerBody").innerHTML = tabs + `<div class="card"><label><input type="checkbox" id="memOn" ${d.enabled ? "checked" : ""}> Use memory in Auto chats (relevant memories are added to each turn; "remember ..." saves new ones)</label></div>
      <input class="search" id="memQ" placeholder="Search memories" value="${esc(q)}">
      <form id="memAdd" class="row" style="margin:8px 0"><input class="grow" name="text" placeholder="Add a memory, e.g. I prefer short Telugu titles"><button class="btn primary small">Add</button></form>
      ${rows || `<p class="muted">No memories yet. Say "remember that ..." in chat.</p>`}`;
    const body = $("#drawerBody");
    const again = () => renderMemory(tabs, $("#memQ") ? $("#memQ").value : "").then(rebindTabs);
    $("#memOn").onchange = async (e) => { try { await api("/api/memory/settings", { method: "POST", body: { enabled: e.target.checked } }); toast(e.target.checked ? "Memory on" : "Memory off"); } catch (err) { toast(err.message, true); } };
    let t; $("#memQ").oninput = () => { clearTimeout(t); t = setTimeout(() => again().then(() => { const i = $("#memQ"); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }), 300); };
    $("#memAdd").onsubmit = async (e) => { e.preventDefault(); try { await api("/api/memory", { method: "POST", body: { text: e.target.elements["text"].value } }); again(); } catch (err) { toast(err.message, true); } };
    body.querySelectorAll("[data-mact]").forEach((b) => (b.onclick = async () => {
      const card = b.closest("[data-mem]"), id = card.dataset.mem;
      try {
        if (b.dataset.mact === "del") { if (!confirm("Delete this memory?")) return; await api(`/api/memory/${id}`, { method: "DELETE" }); }
        else if (b.dataset.mact === "pin") await api(`/api/memory/${id}`, { method: "PATCH", body: { pinned: b.textContent === "Pin" } });
        else await api(`/api/memory/${id}`, { method: "PATCH", body: { text: card.querySelector(".mem-text").value } });
        toast("Saved"); again();
      } catch (err) { toast(err.message, true); }
    }));
  }

  // Schedules: create / list / enable / run now / delete
  async function renderSchedules(tabs) {
    const d = await api("/api/schedules");
    const card = (s) => {
      const run = /\(run ([0-9a-f]+)\)/.exec(s.last_result || "");
      return `<div class="card" data-sid="${esc(s.id)}"><div class="row"><div class="grow"><b>${esc(s.name)}</b> <span class="muted">${esc(s.schedule_text || s.schedule)} · max $${Number(s.max_cost_usd || 0).toFixed(2)}</span>
        <div class="muted">Next: ${esc((s.next_run || "-").replace("T", " "))}${s.running ? " · running" : ""}</div>
        <div class="muted">Last: ${esc(s.last_result || "never")}</div></div>
        <label><input type="checkbox" data-sen ${s.enabled ? "checked" : ""}> on</label>
        <button class="btn small" data-sact="run">Run now</button>${run ? `<button class="btn small" data-open="${run[1]}">Open run</button>` : ""}<button class="btn small" data-sact="del">Delete</button></div>
        ${(s.history || []).length ? `<details><summary class="muted">History (${s.history.length})</summary>${s.history.slice().reverse().slice(0, 20).map((h) => `<div class="muted">${esc((h.at || "").replace("T", " "))} · ${esc(h.status)} · ${esc(h.summary)}</div>`).join("")}</details>` : ""}</div>`;
    };
    $("#drawerBody").innerHTML = tabs + `<p class="muted">Scheduled prompts run as Auto chats in a "Scheduled" conversation. Max cost 0 = free local AI only. Paid tools, patches and desktop actions still wait for you.</p>
      <div class="card"><b>New schedule</b><form id="schedForm">
        <div class="field"><label>Name</label><input name="name" placeholder="Morning brief"></div>
        <div class="field"><label>Prompt</label><textarea name="prompt" rows="2" required placeholder="Summarize trending Telugu news topics"></textarea></div>
        <div class="field"><label>When (e.g. every day at 8am, weekdays 09:30, every 2 hours, once 2026-12-01 08:00)</label><input name="schedule" required></div>
        <div class="field"><label>Max cost per run (USD)</label><input name="max_cost_usd" type="number" min="0" step="0.01" value="0"></div>
        <button class="btn primary">Create</button></form></div>` + (d.schedules.map(card).join("") || `<p class="muted">No schedules yet.</p>`);
    const body = $("#drawerBody"), again = () => renderSchedules(tabs).then(rebindTabs);
    $("#schedForm").onsubmit = async (e) => { e.preventDefault(); const f = e.target.elements;
      try { await api("/api/schedules", { method: "POST", body: { name: f["name"].value, prompt: f["prompt"].value, schedule: f["schedule"].value, max_cost_usd: Number(f["max_cost_usd"].value || 0) } }); toast("Scheduled"); again(); } catch (err) { toast(err.message, true); } };
    body.querySelectorAll("[data-sen]").forEach((el) => (el.onchange = async () => { try { await api(`/api/schedules/${el.closest("[data-sid]").dataset.sid}`, { method: "PATCH", body: { enabled: el.checked } }); again(); } catch (err) { toast(err.message, true); } }));
    body.querySelectorAll("[data-sact]").forEach((b) => (b.onclick = async () => {
      const id = b.closest("[data-sid]").dataset.sid;
      try {
        if (b.dataset.sact === "del") { if (!confirm("Delete this schedule?")) return; await api(`/api/schedules/${id}`, { method: "DELETE" }); }
        else { const r = await api(`/api/schedules/${id}/run`, { method: "POST" }); toast(r.ok ? "Started" : "Already running"); }
        setTimeout(again, 500);
      } catch (err) { toast(err.message, true); }
    }));
    body.querySelectorAll("[data-open]").forEach((b) => (b.onclick = async () => { closeDrawer(); await loadConversations(); const c = state.convs.find((x) => x.title === "Scheduled"); if (c) await selectConv(c.id); runAuto(b.dataset.open); }));
  }

  function updateModePill(mode) { const p = $("#modePill"); p.textContent = mode === "live" ? "Live" : "Mock mode"; p.className = "mode-pill" + (mode === "live" ? " live" : ""); }

  // ---------- boot ----------
  $("#suggestions").innerHTML = SUGGESTIONS.map(([t, d, m]) => `<button data-s="${esc(d)}" data-m="${m}"><b>${esc(t)}</b><small>${esc(d)}</small></button>`).join("");
  $("#suggestions").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.mode = b.dataset.m; renderModes(); $("#input").value = b.dataset.s; autosize(); $("#input").focus(); };
  (async function boot() {
    try {
      const h = await api("/api/health"); state.tools = h.tools || []; updateModePill(h.mode);
      renderModes(); await loadAgents(); await loadConversations(); await loadMessages(); loadProjects(); loadPendingApprovals(); refreshJobs();
      setInterval(() => { refreshJobs(); loadPendingApprovals(); }, 5000);
      setInterval(pollHandoff, 1000);
    } catch (e) { toast("Could not reach the local server: " + e.message, true); }
    $("#input").focus();
  })();
})();
