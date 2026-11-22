/* Code workspace view: tree, tabbed editor, diff viewer, terminal panel, AI coding agent. Vanilla JS, offline. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    const res = await fetch(path, init);
    let data = null; try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    return data;
  }
  function note(msg, err) {
    const t = $("#toast"); if (!t) return;
    t.textContent = msg; t.className = "toast show" + (err ? " error" : "");
    clearTimeout(t._h); t._h = setTimeout(() => (t.className = "toast"), 3200);
  }
  const S = { ws: null, tabs: [], active: null, diffs: [], runId: null, approval: null };

  // ---------- syntax highlighting (tiny, regex based) ----------
  const KW = {
    py: "and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield self",
    js: "async await break case catch class const continue default delete do else export extends false finally for function if import in instanceof let new null return super switch this throw true try typeof undefined var void while yield of",
  };
  function langOf(path) {
    const ext = (path.split(".").pop() || "").toLowerCase();
    if (ext === "py") return "py";
    if (["js", "ts", "jsx", "tsx", "mjs", "json", "css", "java", "c", "cpp", "cs", "go", "rs"].includes(ext)) return "js";
    if (["html", "xml", "svg", "md", "txt"].includes(ext)) return "plain";
    return "js";
  }
  function highlight(text, lang) {
    if (lang === "plain" || text.length > 200000) return esc(text);
    const kws = new Set(KW[lang].split(" "));
    const comment = lang === "py" ? "#[^\\n]*" : "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/";
    const re = new RegExp(`(${comment})|("""[\\s\\S]*?"""|'''[\\s\\S]*?'''|"(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'|\`(?:\\\\.|[^\`\\\\])*\`)|\\b(\\d+(?:\\.\\d+)?)\\b|\\b([A-Za-z_]\\w*)\\b`, "g");
    let out = "", last = 0, m;
    while ((m = re.exec(text))) {
      out += esc(text.slice(last, m.index));
      if (m[1]) out += `<span class="hl-c">${esc(m[1])}</span>`;
      else if (m[2]) out += `<span class="hl-s">${esc(m[2])}</span>`;
      else if (m[3]) out += `<span class="hl-n">${m[3]}</span>`;
      else out += kws.has(m[4]) ? `<span class="hl-k">${m[4]}</span>` : m[4];
      last = re.lastIndex;
    }
    return out + esc(text.slice(last));
  }

  // ---------- view toggle ----------
  function show(on) {
    document.body.classList.toggle("code-mode", on);
    $("#codeView").hidden = !on;
    $("#openCode").classList.toggle("active", on);
    try { localStorage.setItem("tm-code", on ? "1" : "0"); } catch (_) {}
    if (on && !S.loaded) { S.loaded = true; loadWorkspace(); }
  }

  // ---------- workspace ----------
  function renderRecent(list) {
    $("#cwRecent").innerHTML = (list || []).map((r) => `<option value="${esc(r)}"></option>`).join("");
  }
  async function loadWorkspace() {
    const info = await api("/api/code/workspace");
    renderRecent(info.recent);
    if (info.root) applyWs(info);
  }
  function applyWs(info) {
    S.ws = info; $("#cwPath").value = info.root; $("#cwAuto").checked = !!info.auto_accept;
    renderRecent(info.recent);
    $("#cwTree").innerHTML = ""; loadDir("", $("#cwTree"));
    $("#cwName").textContent = info.name;
    refreshDiffs();
  }
  async function openFolder() {
    try { applyWs(await api("/api/code/open", { method: "POST", body: { root: $("#cwPath").value } })); note("Workspace opened"); }
    catch (e) { note(e.message, true); }
  }
  async function loadDir(path, ul) {
    try {
      const { entries } = await api("/api/code/tree?path=" + encodeURIComponent(path));
      ul.innerHTML = entries.map((e) => `<li data-path="${esc(e.path)}" data-dir="${e.dir ? 1 : ""}"><span class="cw-node ${e.dir ? "dir" : "file"}">${e.dir ? "&#9656; " : ""}${esc(e.name)}</span>${e.dir ? '<ul hidden></ul>' : ""}</li>`).join("") || '<li class="muted">(empty)</li>';
    } catch (e) { note(e.message, true); }
  }
  async function treeClick(ev) {
    const li = ev.target.closest("li[data-path]"); if (!li) return;
    ev.stopPropagation();
    if (li.dataset.dir) {
      const ul = li.querySelector("ul"), node = li.querySelector(".cw-node");
      ul.hidden = !ul.hidden;
      node.innerHTML = (ul.hidden ? "&#9656; " : "&#9662; ") + esc(li.dataset.path.split("/").pop());
      if (!ul.hidden && !ul.dataset.loaded) { ul.dataset.loaded = 1; await loadDir(li.dataset.path, ul); }
    } else openFile(li.dataset.path);
  }

  // ---------- tabs / editor ----------
  async function openFile(path) {
    let tab = S.tabs.find((t) => t.path === path);
    if (!tab) {
      try { const f = await api("/api/code/file?path=" + encodeURIComponent(path)); tab = { path: f.path, text: f.text, saved: f.text, protected: f.protected }; S.tabs.push(tab); }
      catch (e) { return note(e.message, true); }
    }
    S.active = tab.path; S.diffOpen = null; renderTabs(); renderEditor();
  }
  function cur() { return S.tabs.find((t) => t.path === S.active); }
  function renderTabs() {
    $("#cwTabs").innerHTML = S.tabs.map((t) => `<div class="cw-tab${t.path === S.active && !S.diffOpen ? " on" : ""}" data-path="${esc(t.path)}">${esc(t.path.split("/").pop())}${t.text !== t.saved ? '<span class="dot" title="Unsaved">&#9679;</span>' : ""}<button class="x" data-close="${esc(t.path)}" title="Close">&#x2715;</button></div>`).join("")
      + (S.diffs.length ? `<div class="cw-tab diff${S.diffOpen ? " on" : ""}" data-diffs="1">Changes (${S.diffs.length})</div>` : "");
  }
  function renderEditor() {
    const tab = cur();
    $("#cwDiff").hidden = !S.diffOpen; $("#cwEditorWrap").hidden = !!S.diffOpen || !tab;
    $("#cwEmpty").hidden = !!(tab || S.diffOpen);
    if (S.diffOpen) return renderDiffs();
    if (!tab) return;
    const ta = $("#cwText");
    if (ta.value !== tab.text) ta.value = tab.text;
    ta.readOnly = !!tab.protected;
    paint();
    $("#cwStatus").textContent = tab.path + (tab.protected ? "  (read-only: protected)" : "");
  }
  function paint() {
    const tab = cur(); if (!tab) return;
    const text = $("#cwText").value;
    $("#cwHl").innerHTML = highlight(text, langOf(tab.path)) + "\n";
    const n = text.split("\n").length;
    $("#cwLines").textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n");
    syncScroll();
  }
  function syncScroll() {
    const ta = $("#cwText");
    $("#cwHl").style.transform = `translate(${-ta.scrollLeft}px, ${-ta.scrollTop}px)`;
    $("#cwLines").style.transform = `translateY(${-ta.scrollTop}px)`;
  }
  async function save() {
    const tab = cur(); if (!tab || S.diffOpen) return;
    try { await api("/api/code/save", { method: "POST", body: { path: tab.path, text: tab.text } }); tab.saved = tab.text; renderTabs(); note("Saved " + tab.path); }
    catch (e) { note(e.message, true); }
  }
  async function undo() {
    try { const r = await api("/api/code/undo", { method: "POST" }); note("Undone: " + r.files.join(", ")); await reloadTabs(r.files); }
    catch (e) { note(e.message, true); }
  }
  async function reloadTabs(paths) {
    for (const t of S.tabs) {
      if (paths && !paths.includes(t.path)) continue;
      if (t.text !== t.saved) continue; // keep unsaved work
      try { const f = await api("/api/code/file?path=" + encodeURIComponent(t.path)); t.text = t.saved = f.text; } catch (_) {}
    }
    renderTabs(); renderEditor();
  }

  // ---------- diff viewer ----------
  async function refreshDiffs() {
    try { S.diffs = (await api("/api/code/edits")).edits; } catch (_) { S.diffs = []; }
    if (!S.diffs.length && S.diffOpen) S.diffOpen = null;
    renderTabs(); renderEditor();
  }
  function diffHtml(diff) {
    return diff.split("\n").map((l) => {
      const cls = l.startsWith("+++") || l.startsWith("---") ? "h" : l.startsWith("@@") ? "at" : l[0] === "+" ? "add" : l[0] === "-" ? "del" : "";
      return `<div class="dl ${cls}">${esc(l) || " "}</div>`;
    }).join("");
  }
  function renderDiffs() {
    $("#cwDiff").innerHTML = S.diffs.length ? S.diffs.map((d) => `<section class="cw-diffcard"><header><strong>${esc(d.path)}</strong>${d.is_new ? ' <span class="badge-new">new</span>' : ""}<span class="sp"></span><button class="btn small primary" data-accept="${d.id}">Accept</button><button class="btn small" data-reject="${d.id}">Reject</button></header><pre class="cw-diffbody">${diffHtml(d.diff)}</pre></section>`).join("") : '<p class="muted">No pending changes.</p>';
  }
  async function decide(id, decision) {
    try {
      const r = await api(`/api/code/edits/${id}/${decision}`, { method: "POST" });
      note(decision === "accept" ? "Applied " + r.edit.path : "Rejected " + r.edit.path);
      await refreshDiffs(); if (decision === "accept") await reloadTabs([r.edit.path]);
      if (r.run_id && !S.polling) pollRun(r.run_id);
    } catch (e) { note(e.message, true); refreshDiffs(); }
  }

  // ---------- terminal ----------
  function termCard(c) {
    let el = document.getElementById("term-" + c.id);
    if (!el) { el = document.createElement("div"); el.id = "term-" + c.id; el.className = "cw-term-item"; $("#cwTermOut").appendChild(el); }
    const out = [c.stdout, c.stderr].filter(Boolean).join("\n");
    const actions = c.status === "pending" ? `<button class="btn small primary" data-run="${c.id}">Run</button><button class="btn small" data-deny="${c.id}">Dismiss</button>` : "";
    el.innerHTML = `<div class="cw-term-head"><span class="risk ${esc(c.risk)}">${esc(c.risk)}</span><code>${esc(c.command)}</code><span class="sp"></span><span class="muted">${esc(c.status)}${c.exit_code !== undefined && c.exit_code !== null ? " · exit " + c.exit_code : ""}</span>${actions}</div>${c.reason ? `<div class="muted small">${esc(c.reason)}</div>` : ""}${out ? `<pre>${esc(out)}</pre>` : ""}`;
    $("#cwTermOut").scrollTop = 1e9;
  }
  async function termPropose(ev) {
    ev.preventDefault();
    const cmd = $("#cwTermIn").value.trim(); if (!cmd) return;
    try { const r = await api("/api/code/terminal/propose", { method: "POST", body: { command: cmd, shell: $("#cwShell").value } }); termCard(r.command); $("#cwTermIn").value = ""; }
    catch (e) { note(e.message, true); }
  }
  async function termRun(id) {
    try {
      let r = await api(`/api/code/terminal/${id}/run`, { method: "POST" }); termCard({ ...r.command, status: "running" });
      for (let i = 0; i < 1200; i++) {
        await sleep(i < 10 ? 300 : 1000);
        r = await api(`/api/code/terminal/${id}`); termCard(r.command);
        if (!["approved", "running"].includes(r.command.status)) break;
      }
    } catch (e) { note(e.message, true); }
  }

  // ---------- AI panel ----------
  function aiMsg(role, html) {
    const d = document.createElement("div"); d.className = "cw-msg " + role; d.innerHTML = html;
    $("#cwAiLog").appendChild(d); $("#cwAiLog").scrollTop = 1e9; return d;
  }
  async function aiSend(ev, approvalId) {
    if (ev) ev.preventDefault();
    const text = approvalId ? S.lastText : $("#cwAiIn").value.trim();
    if (!text) return;
    if (!S.ws) return note("Open a workspace folder first", true);
    if (!approvalId) { aiMsg("user", esc(text)); $("#cwAiIn").value = ""; }
    S.lastText = text;
    try {
      const r = await api("/api/code/agent", { method: "POST", body: { text, approval_id: approvalId || "", max_iterations: +$("#cwIters").value || 5 } });
      if (r.status === "approval_required") {
        const a = r.approval;
        const box = aiMsg("pending", `<div>Live AI run: up to <b>$${Number(a.amount_usd).toFixed(4)}</b> (${esc(a.provider)}). Approve?</div><button class="btn small primary">Approve</button> <button class="btn small">Cancel</button>`);
        const [yes, no] = box.querySelectorAll("button");
        yes.onclick = async () => { box.remove(); try { await api(`/api/approvals/${a.id}/approve`, { method: "POST" }); aiSend(null, a.id); } catch (e) { note(e.message, true); } };
        no.onclick = async () => { box.remove(); try { await api(`/api/approvals/${a.id}/deny`, { method: "POST" }); } catch (_) {} };
        return;
      }
      pollRun(r.run_id);
    } catch (e) { aiMsg("error", esc(e.message)); }
  }
  function renderRun(box, v, runId) {
    const plan = (v.plan || []).length ? `<div class="cw-plan"><b>Plan</b><ol>${v.plan.map((p) => `<li>${esc(p)}</li>`).join("")}</ol></div>` : "";
    const steps = v.steps.map((s) => `<div class="cw-step ${esc(s.status)}"><span class="nm">${esc(s.name)}</span> <span class="muted">${esc(s.args)}</span>${s.result ? `<div class="res">${esc(s.result)}</div>` : ""}</div>`).join("");
    const tests = v.test_runs ? `<div class="muted small">Test runs: ${v.test_runs}/${v.max_iterations} · ${v.tests_passed ? "passing" : "failing"}</div>` : "";
    let pend = "";
    if (v.pending) {
      if (v.pending.kind === "edit") pend = `<div class="cw-pend">Waiting for you to review <b>${esc(v.pending.path)}</b> in Changes.</div>`;
      else pend = `<div class="cw-pend">${esc(v.pending.title || (v.pending.approval && v.pending.approval.note) || "Approve this step?")} <button class="btn small primary" data-resolve="approve">Approve</button> <button class="btn small" data-resolve="deny">Deny</button></div>`;
    }
    const md = window.tmiMarkdown || esc;
    const live = ["running"].includes(v.status) ? `<div class="cw-final cw-live caret">${md(v.stream_text || "")}</div><button class="btn small" data-stop>Stop</button>` : "";
    const fin = v.status === "cancelled" ? `<div class="cw-final">${md(v.final || "")}<div class="muted">Stopped.</div></div>`
      : v.error ? `<div class="cw-final">${v.final ? md(v.final) : ""}<div class="err">${esc(v.error)}</div></div>`
      : v.final ? `<div class="cw-final">${md(v.final)}</div>` : "";
    box.innerHTML = plan + steps + tests + pend + live + fin;
    box.dataset.run = runId;
    const stop = box.querySelector("[data-stop]");
    if (stop) stop.onclick = () => api(`/api/auto/runs/${runId}/cancel`, { method: "POST" }).catch((e) => note(e.message, true));
  }
  // Returns "stop" when the caller should stop following the run.
  async function afterView(v, seenTerm) {
    for (const s of v.steps) if (s.ui && s.ui.terminal && !seenTerm.has(s.ui.terminal.id)) { seenTerm.add(s.ui.terminal.id); termCard(s.ui.terminal); }
    $("#cwAiLog").scrollTop = 1e9;
    if (v.steps.some((s) => s.name === "edit_file" || s.name === "write_file")) { await refreshDiffs(); }
    if (v.pending && v.pending.kind === "edit") { S.diffOpen = true; await refreshDiffs(); return "stop"; }
    if (["done", "error", "cancelled"].includes(v.status)) { await reloadTabs(); return "stop"; }
    if (v.status === "awaiting_approval") return "stop";
    return "";
  }
  async function pollRun(runId) {
    if (typeof EventSource !== "undefined") return streamRun(runId);
    return pollLoop(runId);
  }
  function streamRun(runId) {
    S.runId = runId; S.polling = true;
    const box = document.getElementById("run-" + runId) || aiMsg("agent", ""); box.id = "run-" + runId;
    const seenTerm = new Set();
    let text = "", turn = 0, timer = null, gotAny = false, closed = false, busy = false;
    return new Promise((resolve) => {
      const es = new EventSource(`/api/auto/runs/${runId}/stream`);
      const end = () => { closed = true; es.close(); if (timer) clearTimeout(timer); S.polling = false; resolve(); };
      const refresh = async () => {
        if (busy || closed) return; busy = true;
        try { const v = await api("/api/auto/runs/" + runId); renderRun(box, v, runId); text = v.stream_text || ""; if (await afterView(v, seenTerm)) end(); }
        catch (e) { aiMsg("error", esc(e.message)); end(); }
        busy = false;
      };
      const paint = () => { timer = null; const live = box.querySelector(".cw-live"); if (live) { live.innerHTML = (window.tmiMarkdown || esc)(text); $("#cwAiLog").scrollTop = 1e9; } else refresh(); };
      es.addEventListener("token", (e) => { gotAny = true; const d = JSON.parse(e.data); if (d.turn !== turn) { turn = d.turn; text = ""; } text += d.text; if (!timer) timer = setTimeout(paint, 60); });
      for (const name of ["step", "approval", "final", "error"]) es.addEventListener(name, () => { gotAny = true; refresh(); });
      es.addEventListener("done", async () => { gotAny = true; es.close(); busy = false; await refresh(); end(); });
      es.onerror = () => { if (closed) return; end(); pollLoop(runId); };  // fall back to polling
      refresh();
    });
  }
  async function pollLoop(runId) {
    S.runId = runId; S.polling = true;
    const box = document.getElementById("run-" + runId) || aiMsg("agent", ""); box.id = "run-" + runId;
    const seenTerm = new Set();
    try {
      for (let i = 0; i < 3600; i++) {
        const v = await api("/api/auto/runs/" + runId);
        renderRun(box, v, runId);
        if (await afterView(v, seenTerm)) break;
        await sleep(900);
      }
    } catch (e) { aiMsg("error", esc(e.message)); }
    S.polling = false;
  }
  async function resolveRun(runId, decision) {
    try { await api(`/api/auto/runs/${runId}/resolve`, { method: "POST", body: { decision } }); pollRun(runId); }
    catch (e) { note(e.message, true); }
  }

  // ---------- wiring ----------
  function wire() {
    $("#openCode").addEventListener("click", () => show(!document.body.classList.contains("code-mode")));
    $("#cwOpen").addEventListener("click", openFolder);
    $("#cwPath").addEventListener("keydown", (e) => { if (e.key === "Enter") openFolder(); });
    $("#cwUndo").addEventListener("click", undo);
    $("#cwRefresh").addEventListener("click", () => S.ws && applyWs(S.ws));
    $("#cwAuto").addEventListener("change", async (e) => {
      try { S.ws = await api("/api/code/settings", { method: "POST", body: { auto_accept: e.target.checked } }); note(e.target.checked ? "AI edits will be applied automatically" : "AI edits need your review"); }
      catch (err) { e.target.checked = false; note(err.message, true); }
    });
    $("#cwTree").addEventListener("click", treeClick);
    $("#cwTabs").addEventListener("click", (e) => {
      const close = e.target.closest("[data-close]");
      if (close) {
        const t = S.tabs.find((x) => x.path === close.dataset.close);
        if (t && t.text !== t.saved && !confirm("Discard unsaved changes to " + t.path + "?")) return;
        S.tabs = S.tabs.filter((x) => x !== t); if (S.active === close.dataset.close) S.active = S.tabs.length ? S.tabs[S.tabs.length - 1].path : null;
        renderTabs(); return renderEditor();
      }
      const tab = e.target.closest(".cw-tab"); if (!tab) return;
      if (tab.dataset.diffs) S.diffOpen = true; else { S.diffOpen = null; S.active = tab.dataset.path; }
      renderTabs(); renderEditor();
    });
    const ta = $("#cwText");
    ta.addEventListener("input", () => { const t = cur(); if (!t) return; const dirty = t.text !== t.saved; t.text = ta.value; paint(); if ((t.text !== t.saved) !== dirty) renderTabs(); });
    ta.addEventListener("scroll", syncScroll);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("    ", s, ta.selectionEnd, "end"); ta.dispatchEvent(new Event("input")); }
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && document.body.classList.contains("code-mode")) { e.preventDefault(); save(); }
    });
    $("#cwDiff").addEventListener("click", (e) => {
      const a = e.target.closest("[data-accept]"), r = e.target.closest("[data-reject]");
      if (a) decide(a.dataset.accept, "accept"); if (r) decide(r.dataset.reject, "reject");
    });
    $("#cwTermForm").addEventListener("submit", termPropose);
    $("#cwTermOut").addEventListener("click", async (e) => {
      const run = e.target.closest("[data-run]"), deny = e.target.closest("[data-deny]");
      if (run) termRun(run.dataset.run);
      if (deny) { try { termCard((await api(`/api/code/terminal/${deny.dataset.deny}/deny`, { method: "POST" })).command); } catch (err) { note(err.message, true); } }
    });
    $("#cwAiForm").addEventListener("submit", aiSend);
    $("#cwAiIn").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); aiSend(); } });
    $("#cwAiLog").addEventListener("click", (e) => {
      const b = e.target.closest("[data-resolve]"); if (!b) return;
      const box = b.closest("[data-run]"); if (box) resolveRun(box.dataset.run, b.dataset.resolve);
    });
    window.addEventListener("beforeunload", (e) => { if (S.tabs.some((t) => t.text !== t.saved)) { e.preventDefault(); e.returnValue = ""; } });
    let on = false; try { on = localStorage.getItem("tm-code") === "1"; } catch (_) {}
    if (on) show(true);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire); else wire();
})();
