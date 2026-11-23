/* Timeline editor view: media bin, zoomable tracks, trim/reorder, transitions, text, music, look, render.
   Vanilla JS, offline. Injected into the page without touching app.js. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60); return `${m}:${(t - m * 60).toFixed(1).padStart(4, "0")}`; };
  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.form) init.body = opts.form;
    else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    const res = await fetch(path, init);
    let data = null; try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    return data;
  }
  function note(msg, err) {
    const t = $("#toast"); if (!t) return;
    t.textContent = msg; t.className = "toast show" + (err ? " error" : "");
    clearTimeout(t._h); t._h = setTimeout(() => (t.className = "toast"), 3600);
  }

  const S = { meta: null, tl: null, media: [], pps: 40, playhead: 0, sel: null, job: null, loaded: false };
  const PRESET_LABEL = { youtube_1080p: "1080p 16:9", shorts_1080x1920: "Shorts 9:16", "4k": "4K UHD", hdr10: "HDR10 (4K)", draft_360p: "Draft 360p" };
  const SNAP = 0.1, SNAP_PX = 8;

  // ---------- DOM injection ----------
  function inject() {
    const actions = $(".side-actions");
    if (actions && !$("#openTimeline")) {
      const b = document.createElement("button");
      b.className = "icon-btn"; b.id = "openTimeline"; b.title = "Timeline editor"; b.innerHTML = "&#9636;";
      actions.insertBefore(b, actions.firstChild);
      b.addEventListener("click", () => show(!document.body.classList.contains("tl-mode")));
    }
    const view = document.createElement("section");
    view.className = "tl-view"; view.id = "timelineView"; view.hidden = true;
    view.innerHTML = `
      <div class="tl-top">
        <strong>Timeline</strong>
        <select class="select tl-pick" id="tlPick" title="Timeline"></select>
        <button class="btn small" id="tlNew">New</button>
        <input class="search tl-name" id="tlName" placeholder="Name">
        <button class="btn small" id="tlUndo" title="Undo (Ctrl+Z)">Undo</button>
        <button class="btn small" id="tlRedo" title="Redo (Ctrl+Y)">Redo</button>
        <span class="tl-spacer"></span>
        <select class="select" id="tlPreset" title="Output preset"></select>
        <label class="tl-check"><input type="checkbox" id="tlGpu"> Use GPU</label>
        <button class="btn small primary" id="tlRender">Render</button>
        <div class="tl-progress" id="tlProg" hidden><div class="tl-bar"><span id="tlBar"></span></div><small id="tlProgMsg"></small><button class="btn small" id="tlCancel">Cancel</button></div>
        <button class="icon-btn" id="tlClose" title="Close">&#x2715;</button>
      </div>
      <div class="tl-body">
        <aside class="tl-bin">
          <div class="tl-head">Media bin <label class="btn small tl-upload">Upload<input type="file" id="tlUpload" accept="video/*,audio/*" hidden></label></div>
          <ul id="tlBin" class="tl-bin-list"></ul>
        </aside>
        <div class="tl-center">
          <video id="tlVideo" class="tl-video" controls playsinline></video>
          <div class="tl-under"><span id="tlTime">0:00.0</span> / <span id="tlDur">0:00.0</span> <span class="muted" id="tlPreviewNote"></span> <span id="tlQc"></span> <a id="tlOutputLink" hidden download="TrendMintt-render.mp4">Save MP4</a></div>
        </div>
        <aside class="tl-side">
          <div class="tl-head">Inspector</div><div id="tlInspector" class="tl-panel muted">Select a clip or text.</div>
          <div class="tl-head">Look</div>
          <div class="tl-panel">
            <label>Grade <select class="select" id="lkGrade"><option value="">None</option></select></label>
            <label>Intensity <input type="range" id="lkGradeI" min="0" max="1" step="0.05" value="1"></label>
            <label>LUT <select class="select" id="lkLut"><option value="">None</option></select></label>
            <label>LUT mix <input type="range" id="lkLutI" min="0" max="1" step="0.05" value="1"></label>
            <label>Vignette <input type="range" id="lkVig" min="0" max="1" step="0.05" value="0"></label>
            <label>Grain <input type="range" id="lkGrain" min="0" max="1" step="0.05" value="0"></label>
            <label class="tl-check"><input type="checkbox" id="lkBox"> Letterbox 2.39</label>
          </div>
          <div class="tl-head">Music</div>
          <div class="tl-panel">
            <label>Track <select class="select" id="muPath"><option value="">None</option></select></label>
            <label>License (required) <input class="search" id="muLic" placeholder="own / royalty-free: source"></label>
            <label>Duck <span id="muDuckV">-12</span> dB <input type="range" id="muDuck" min="-40" max="0" step="1" value="-12"></label>
            <div class="tl-row"><button class="btn small" id="muApply">Apply</button><button class="btn small" id="muRemove">Remove</button></div>
          </div>
        </aside>
      </div>
      <div class="tl-tracks" id="tlTracks">
        <div class="tl-trackbar"><span>Zoom</span><input type="range" id="tlZoom" min="8" max="200" value="40"><button class="btn small" id="tlAddText">+ Text at playhead</button><span class="muted">Drag media onto the video track. Drag edges to trim. Delete removes selection.</span></div>
        <div class="tl-scroll" id="tlScroll">
          <div class="tl-ruler" id="tlRuler"></div>
          <div class="tl-track tl-vtrack" id="tlVTrack" data-label="Video"></div>
          <div class="tl-track tl-ttrack" id="tlTTrack" data-label="Text"></div>
          <div class="tl-track tl-mtrack" id="tlMTrack" data-label="Music"></div>
          <div class="tl-playhead" id="tlPlayhead"></div>
        </div>
      </div>
      <div class="tl-list" id="tlList"></div>`;
    const code = $("#codeView");
    (code ? code.parentNode : document.body).insertBefore(view, code ? code.nextSibling : null);
    bind();
  }

  function show(on) {
    document.body.classList.toggle("tl-mode", on);
    if (on && document.body.classList.contains("code-mode")) { const b = $("#openCode"); if (b) b.click(); }
    $("#timelineView").hidden = !on;
    $("#openTimeline").classList.toggle("active", on);
    try { localStorage.setItem("tm-timeline", on ? "1" : "0"); } catch (_) {}
    if (on && !S.loaded) { S.loaded = true; boot().catch((e) => note(e.message, true)); }
  }

  // ---------- data ----------
  async function boot() {
    S.meta = await api("/api/timelines");
    $("#tlPreset").innerHTML = S.meta.presets.map((p) => `<option value="${p}">${esc(PRESET_LABEL[p] || p)}</option>`).join("");
    $("#lkGrade").innerHTML = '<option value="">None</option>' + S.meta.grades.map((g) => `<option>${esc(g)}</option>`).join("");
    $("#lkLut").innerHTML = '<option value="">None</option>' + S.meta.luts.map((g) => `<option>${esc(g)}</option>`).join("");
    await loadMedia();
    let list = S.meta.timelines;
    if (!list.length) { await api("/api/timelines", { method: "POST", body: { name: "My timeline" } }); list = (await api("/api/timelines")).timelines; }
    fillPick(list);
    await open(list[0].id);
  }
  function fillPick(list) {
    $("#tlPick").innerHTML = list.map((t) => `<option value="${t.id}">${esc(t.name)} (${t.clips} clips)</option>`).join("");
  }
  async function loadMedia() {
    S.media = (await api("/api/media?limit=300")).media.filter((m) => m.kind === "video" || m.kind === "audio");
    $("#tlBin").innerHTML = S.media.map((m, i) => `<li draggable="${m.kind === "video"}" data-i="${i}" class="tl-media ${m.kind}">
      <span class="tl-kind">${m.kind === "video" ? "&#9654;" : "&#9835;"}</span><span class="tl-mname" title="${esc(m.path)}">${esc(m.name)}</span>
      ${m.kind === "video" ? '<button class="btn small tl-addclip" title="Append to timeline">+</button>' : ""}</li>`).join("") || '<li class="muted">No media yet. Upload a video.</li>';
    $("#muPath").innerHTML = '<option value="">None</option>' + S.media.map((m) => `<option value="${esc(m.path)}">${esc(m.name)}</option>`).join("");
  }
  async function open(id) {
    const tl = await api(`/api/timelines/${id}`);
    S.tl = tl; S.sel = null; $("#tlPick").value = id; render();
    if (tl.renders && tl.renders.length) showResult(tl.renders[tl.renders.length - 1].url, true);
  }
  async function op(body) {
    try { const tl = await api(`/api/timelines/${S.tl.id}/ops`, { method: "POST", body }); S.tl = { ...S.tl, ...tl }; render(); return true; }
    catch (e) { note(e.message, true); render(); return false; }
  }
  async function hist(kind) {
    try { const tl = await api(`/api/timelines/${S.tl.id}/${kind}`, { method: "POST" }); S.tl = { ...S.tl, ...tl }; render(); }
    catch (e) { note(e.message, true); }
  }

  // ---------- layout math ----------
  function layout() {
    const st = S.tl.state; let t = 0; const out = [];
    st.clips.forEach((c, i) => {
      const len = c.out - c.in;
      if (i > 0) { const tr = st.transitions[i - 1]; t -= tr ? tr.duration : 0; }
      out.push({ clip: c, start: t, len }); t += len;
    });
    return out;
  }
  const mediaUrl = (p) => "/media/" + p.split("/").map(encodeURIComponent).join("/");
  const x = (t) => t * S.pps;
  function snapTime(t, exclude) {
    const pts = [0, S.playhead];
    layout().forEach((l) => { if (l.clip.id !== exclude) pts.push(l.start, l.start + l.len); });
    S.tl.state.texts.forEach((tx) => { if (tx.id !== exclude) pts.push(tx.start, tx.start + tx.duration); });
    for (const p of pts) if (Math.abs(x(p) - x(t)) <= SNAP_PX) return p;
    return Math.round(t / SNAP) * SNAP;
  }

  // ---------- rendering ----------
  function render() {
    if (!S.tl) return;
    const st = S.tl.state, lay = layout(), total = Math.max(S.tl.duration || 0, 1);
    $("#tlName").value = st.name; $("#tlPreset").value = st.output.preset; $("#tlGpu").checked = !!st.output.use_gpu;
    $("#tlUndo").disabled = !S.tl.can_undo; $("#tlRedo").disabled = !S.tl.can_redo;
    $("#tlDur").textContent = fmt(S.tl.duration);
    const width = x(total + 10);
    $$("#tlScroll > div").forEach((d) => { if (d.id !== "tlPlayhead") d.style.width = width + "px"; });
    // ruler
    const step = S.pps >= 80 ? 1 : S.pps >= 30 ? 2 : S.pps >= 15 ? 5 : 10;
    let r = ""; for (let s = 0; s <= total + 10; s += step) r += `<span style="left:${x(s)}px">${fmt(s)}</span>`;
    $("#tlRuler").innerHTML = r;
    // video
    $("#tlVTrack").innerHTML = lay.map((l, i) => {
      const name = l.clip.path.split("/").pop();
      const tr = i < st.transitions.length ? st.transitions[i] : undefined;
      const chip = i < lay.length - 1 ? `<div class="tl-chip ${tr ? "on" : ""}" data-j="${i}" style="left:${x(l.start + l.len - (tr ? tr.duration : 0)) - 14}px" title="Transition">${tr ? esc(tr.type) + " " + tr.duration + "s" : "cut"}</div>` : "";
      return `<div class="tl-clip ${S.sel && S.sel.id === l.clip.id ? "sel" : ""}" draggable="true" data-id="${l.clip.id}" style="left:${x(l.start)}px;width:${Math.max(6, x(l.len))}px">
        <span class="tl-edge l" data-edge="in"></span><span class="tl-clabel">${esc(name)}<small>${l.len.toFixed(1)}s</small></span><span class="tl-edge r" data-edge="out"></span></div>${chip}`;
    }).join("") || '<div class="tl-drop muted">Drop video clips here</div>';
    // text
    $("#tlTTrack").innerHTML = st.texts.map((t) => `<div class="tl-text ${S.sel && S.sel.id === t.id ? "sel" : ""}" data-id="${t.id}" style="left:${x(t.start)}px;width:${Math.max(6, x(t.duration))}px" title="${esc(t.text)}"><span class="tl-edge r" data-edge="dur"></span>${esc(t.text || "(empty)")}</div>`).join("");
    // music
    const mu = st.music;
    $("#tlMTrack").innerHTML = mu ? `<div class="tl-music" style="width:${x(S.tl.duration)}px">&#9835; ${esc(mu.path.split("/").pop())} <small>duck ${mu.duck_db} dB &middot; ${esc(mu.license)}</small></div>` : "";
    if (mu) { $("#muPath").value = mu.path; $("#muLic").value = mu.license; $("#muDuck").value = mu.duck_db; $("#muDuckV").textContent = mu.duck_db; }
    // look
    const lk = st.look || {};
    $("#lkGrade").value = (lk.grade && lk.grade.preset) || ""; $("#lkGradeI").value = lk.grade ? (lk.grade.intensity ?? 1) : 1;
    $("#lkLut").value = (lk.lut && lk.lut.path) || ""; $("#lkLutI").value = lk.lut ? (lk.lut.intensity ?? 1) : 1;
    $("#lkVig").value = lk.vignette ? lk.vignette.strength : 0; $("#lkGrain").value = lk.grain ? lk.grain.strength : 0;
    $("#lkBox").checked = !!lk.letterbox;
    movePlayhead(S.playhead, true);
    inspector(); listEditor();
  }

  function inspector() {
    const box = $("#tlInspector"), st = S.tl.state;
    const sel = S.sel && (S.sel.kind === "clip" ? st.clips.find((c) => c.id === S.sel.id) : st.texts.find((t) => t.id === S.sel.id));
    if (!sel) { box.className = "tl-panel muted"; box.innerHTML = "Select a clip or text."; S.sel = null; return; }
    box.className = "tl-panel";
    if (S.sel.kind === "clip") {
      box.innerHTML = `<div class="tl-mname">${esc(sel.path.split("/").pop())}</div>
        <label>In (s) <input type="number" step="0.1" min="0" id="inIn" value="${sel.in}"></label>
        <label>Out (s) <input type="number" step="0.1" min="0" id="inOut" value="${sel.out}"></label>
        <div class="tl-row"><button class="btn small" id="inApply">Apply</button><button class="btn small" id="inDel">Remove</button></div>`;
      $("#inApply").onclick = () => op({ op: "trim_clip", clip_id: sel.id, in: +$("#inIn").value, out: +$("#inOut").value });
    } else {
      const styles = S.meta.text_styles.map((s) => `<option ${s === sel.style ? "selected" : ""}>${s}</option>`).join("");
      const pos = ["bottom", "center", "top"].map((s) => `<option ${s === sel.position ? "selected" : ""}>${s}</option>`).join("");
      box.innerHTML = `<label>Text <textarea id="inTxt" rows="2" lang="te">${esc(sel.text)}</textarea></label>
        <label>Start <input type="number" step="0.1" min="0" id="inStart" value="${sel.start}"></label>
        <label>Duration <input type="number" step="0.1" min="0.1" id="inDur" value="${sel.duration}"></label>
        <label>Style <select class="select" id="inStyle">${styles}</select></label>
        <label>Position <select class="select" id="inPos">${pos}</select></label>
        <label>Size <input type="number" min="8" max="300" id="inSize" value="${sel.size}"></label>
        <div class="tl-row"><button class="btn small" id="inApply">Apply</button><button class="btn small" id="inDel">Remove</button></div>`;
      $("#inApply").onclick = () => op({ op: "update_text", text_id: sel.id, text: $("#inTxt").value, start: +$("#inStart").value,
        duration: +$("#inDur").value, style: $("#inStyle").value, position: $("#inPos").value, size: +$("#inSize").value });
    }
    $("#inDel").onclick = removeSelected;
  }

  function listEditor() {
    const st = S.tl.state;
    $("#tlList").innerHTML = `<h3>Clips</h3>` + (st.clips.map((c, i) => `<div class="tl-li" data-id="${c.id}">
        <b>${i + 1}. ${esc(c.path.split("/").pop())}</b>
        <label>In <input type="number" step="0.1" class="li-in" value="${c.in}"></label>
        <label>Out <input type="number" step="0.1" class="li-out" value="${c.out}"></label>
        <button class="btn small li-up" ${i ? "" : "disabled"}>&#8593;</button><button class="btn small li-dn" ${i < st.clips.length - 1 ? "" : "disabled"}>&#8595;</button>
        <button class="btn small li-trim">Set</button><button class="btn small li-del">&#x2715;</button></div>`).join("") || '<p class="muted">Add clips from the media bin.</p>')
      + `<h3>Text</h3>` + st.texts.map((t) => `<div class="tl-li" data-tid="${t.id}"><input class="search li-txt" value="${esc(t.text)}" lang="te"><label>Start <input type="number" step="0.1" class="li-st" value="${t.start}"></label><label>Dur <input type="number" step="0.1" class="li-du" value="${t.duration}"></label><button class="btn small li-tset">Set</button><button class="btn small li-tdel">&#x2715;</button></div>`).join("");
  }

  function movePlayhead(t, quiet) {
    S.playhead = Math.max(0, Math.min(t, S.tl ? S.tl.duration : 0));
    $("#tlPlayhead").style.left = x(S.playhead) + "px";
    $("#tlTime").textContent = fmt(S.playhead);
    if (quiet) return;
    const hit = layout().find((l) => S.playhead >= l.start && S.playhead < l.start + l.len) || layout().slice(-1)[0];
    const v = $("#tlVideo");
    if (!hit) return;
    const url = mediaUrl(hit.clip.path), at = hit.clip.in + Math.min(hit.len, S.playhead - hit.start);
    $("#tlPreviewNote").textContent = "source preview";
    if (!v.src.endsWith(url)) { v.src = url; v.addEventListener("loadedmetadata", () => { v.currentTime = at; }, { once: true }); }
    else v.currentTime = at;
  }
  function showResult(url, quiet, result) {
    const v = $("#tlVideo"); v.src = url; $("#tlPreviewNote").textContent = "rendered result";
    const link = $("#tlOutputLink"); link.href = url; link.hidden = false;
    const loudness = result && result.audio_report && result.audio_report.loudness;
    const qcLabel = result ? (result.qc_passed ? "QC passed" :
      (result.audio_report && result.audio_report.status === "needs_review" ? "Audio needs review" : "QC failed")) : "";
    $("#tlQc").textContent = qcLabel + (loudness ?
      ` · ${loudness.integrated_lufs.toFixed(1)} LUFS · ${loudness.true_peak_dbtp.toFixed(1)} dBTP` : "");
    if (!quiet) note("Render complete");
  }

  // ---------- actions ----------
  function selectedClipIndexAt(px) {
    const lay = layout(); let idx = lay.length;
    for (let i = 0; i < lay.length; i++) if (px < x(lay[i].start + lay[i].len / 2)) { idx = i; break; }
    return idx;
  }
  async function removeSelected() {
    if (!S.sel) return;
    const sel = S.sel; S.sel = null;
    await op(sel.kind === "clip" ? { op: "remove_clip", clip_id: sel.id } : { op: "remove_text", text_id: sel.id });
  }
  function lookFromPanel() {
    const look = {};
    if ($("#lkGrade").value) look.grade = { preset: $("#lkGrade").value, intensity: +$("#lkGradeI").value };
    if ($("#lkLut").value) look.lut = { path: $("#lkLut").value, intensity: +$("#lkLutI").value };
    if (+$("#lkVig").value > 0) look.vignette = { strength: +$("#lkVig").value };
    if (+$("#lkGrain").value > 0) look.grain = { strength: +$("#lkGrain").value };
    if ($("#lkBox").checked) look.letterbox = true;
    return look;
  }
  async function startRender() {
    try {
      const r = await api(`/api/timelines/${S.tl.id}/render`, { method: "POST" });
      S.job = r.job_id; $("#tlProg").hidden = false; $("#tlRender").disabled = true; poll();
    } catch (e) { note(e.message, true); }
  }
  async function poll() {
    if (!S.job) return;
    let j; try { j = await api(`/api/timeline-jobs/${S.job}`); } catch (e) { note(e.message, true); return; }
    const pct = j.progress_total ? Math.round(100 * j.progress_done / j.progress_total) : 2;
    $("#tlBar").style.width = pct + "%"; $("#tlProgMsg").textContent = j.progress_message || j.status;
    if (["done", "error", "cancelled", "interrupted"].includes(j.status)) {
      S.job = null; $("#tlRender").disabled = false; setTimeout(() => ($("#tlProg").hidden = true), 1500);
      if (j.status === "done" && j.result && j.result.url) showResult(j.result.url, false, j.result);
      else if (j.status === "error") note("Render failed: " + (j.error || "unknown error"), true);
      else note("Render " + j.status);
      return;
    }
    setTimeout(poll, 800);
  }

  // ---------- events ----------
  function bind() {
    $("#tlClose").onclick = () => show(false);
    $("#tlPick").onchange = (e) => open(e.target.value);
    $("#tlNew").onclick = async () => { const t = await api("/api/timelines", { method: "POST", body: { name: "Timeline " + new Date().toLocaleString() } }); fillPick((await api("/api/timelines")).timelines); open(t.id); };
    $("#tlName").onchange = (e) => op({ op: "rename", name: e.target.value });
    $("#tlUndo").onclick = () => hist("undo"); $("#tlRedo").onclick = () => hist("redo");
    $("#tlPreset").onchange = (e) => op({ op: "set_output", preset: e.target.value });
    $("#tlGpu").onchange = (e) => op({ op: "set_output", use_gpu: e.target.checked });
    $("#tlRender").onclick = startRender;
    $("#tlCancel").onclick = async () => { if (S.job) try { await api(`/api/timeline-jobs/${S.job}/cancel`, { method: "POST" }); note("Cancelling after the current step"); } catch (e) { note(e.message, true); } };
    $("#tlZoom").oninput = (e) => { S.pps = +e.target.value; render(); };
    $("#tlAddText").onclick = async () => { if (await op({ op: "add_text", text: "Title", start: +S.playhead.toFixed(2), duration: 3 })) { const t = S.tl.state.texts.slice(-1)[0]; S.sel = { kind: "text", id: t.id }; render(); } };
    ["lkGrade", "lkLut", "lkBox"].forEach((id) => ($("#" + id).onchange = () => op({ op: "set_look", look: lookFromPanel() })));
    ["lkGradeI", "lkLutI", "lkVig", "lkGrain"].forEach((id) => ($("#" + id).onchange = () => op({ op: "set_look", look: lookFromPanel() })));
    $("#muDuck").oninput = (e) => ($("#muDuckV").textContent = e.target.value);
    $("#muApply").onclick = () => {
      if (!$("#muPath").value) return note("Pick a music file", true);
      if (!$("#muLic").value.trim()) return note("A music license is required", true);
      op({ op: "set_music", path: $("#muPath").value, license: $("#muLic").value, duck_db: +$("#muDuck").value });
    };
    $("#muRemove").onclick = () => op({ op: "remove_music" });
    $("#tlUpload").onchange = async (e) => {
      const f = e.target.files[0]; if (!f) return;
      const fd = new FormData(); fd.append("file", f);
      try { note("Uploading " + f.name + "..."); await api("/api/timeline-media", { method: "POST", form: fd }); await loadMedia(); note("Imported " + f.name); }
      catch (err) { note(err.message, true); }
      e.target.value = "";
    };
    // bin
    $("#tlBin").addEventListener("click", (e) => {
      const li = e.target.closest("li[data-i]"); if (!li) return;
      const m = S.media[+li.dataset.i];
      if (e.target.closest(".tl-addclip")) op({ op: "add_clip", path: m.path });
      else if (m.kind === "video") { $("#tlVideo").src = m.url; $("#tlPreviewNote").textContent = "bin preview"; }
    });
    $("#tlBin").addEventListener("dragstart", (e) => {
      const li = e.target.closest("li[data-i]"); if (!li) return;
      e.dataTransfer.setData("text/tm-media", S.media[+li.dataset.i].path); e.dataTransfer.effectAllowed = "copy";
    });
    const vt = $("#tlVTrack");
    vt.addEventListener("dragstart", (e) => { const c = e.target.closest(".tl-clip"); if (c) { e.dataTransfer.setData("text/tm-clip", c.dataset.id); e.dataTransfer.effectAllowed = "move"; } });
    vt.addEventListener("dragover", (e) => { e.preventDefault(); vt.classList.add("over"); });
    vt.addEventListener("dragleave", () => vt.classList.remove("over"));
    vt.addEventListener("drop", (e) => {
      e.preventDefault(); vt.classList.remove("over");
      const px = e.clientX - vt.getBoundingClientRect().left, idx = selectedClipIndexAt(px);
      const media = e.dataTransfer.getData("text/tm-media"), clip = e.dataTransfer.getData("text/tm-clip");
      if (media) op({ op: "add_clip", path: media, index: idx });
      else if (clip) {
        const from = S.tl.state.clips.findIndex((c) => c.id === clip);
        const to = Math.max(0, Math.min(S.tl.state.clips.length - 1, idx > from ? idx - 1 : idx));
        if (to !== from) op({ op: "move_clip", clip_id: clip, index: to });
      }
    });
    vt.addEventListener("click", (e) => {
      const chip = e.target.closest(".tl-chip"); if (chip) return transitionEditor(chip);
      const c = e.target.closest(".tl-clip"); if (!c) return;
      S.sel = { kind: "clip", id: c.dataset.id }; render();
    });
    // trim edges / text drag via pointer events
    $("#tlScroll").addEventListener("pointerdown", pointerDown);
    $("#tlRuler").addEventListener("pointerdown", (e) => { movePlayhead((e.clientX - $("#tlRuler").getBoundingClientRect().left) / S.pps); });
    $("#tlTTrack").addEventListener("click", (e) => { const t = e.target.closest(".tl-text"); if (t) { S.sel = { kind: "text", id: t.id || t.dataset.id }; render(); } });
    // list editor
    $("#tlList").addEventListener("click", (e) => {
      const row = e.target.closest(".tl-li"); if (!row) return;
      const id = row.dataset.id, tid = row.dataset.tid, idx = S.tl.state.clips.findIndex((c) => c.id === id);
      if (e.target.closest(".li-up")) op({ op: "move_clip", clip_id: id, index: idx - 1 });
      else if (e.target.closest(".li-dn")) op({ op: "move_clip", clip_id: id, index: idx + 1 });
      else if (e.target.closest(".li-del")) op({ op: "remove_clip", clip_id: id });
      else if (e.target.closest(".li-trim")) op({ op: "trim_clip", clip_id: id, in: +$(".li-in", row).value, out: +$(".li-out", row).value });
      else if (e.target.closest(".li-tdel")) op({ op: "remove_text", text_id: tid });
      else if (e.target.closest(".li-tset")) op({ op: "update_text", text_id: tid, text: $(".li-txt", row).value, start: +$(".li-st", row).value, duration: +$(".li-du", row).value });
    });
    document.addEventListener("keydown", (e) => {
      if (!document.body.classList.contains("tl-mode") || !S.tl) return;
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target.tagName || "")) || e.target.isContentEditable;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !typing && (k === "z" || k === "y")) {
        e.preventDefault(); hist(k === "y" || e.shiftKey ? "redo" : "undo");
      } else if (!typing && (e.key === "Delete" || e.key === "Backspace") && S.sel) { e.preventDefault(); removeSelected(); }
    });
    window.addEventListener("resize", () => S.tl && render());
  }

  function transitionEditor(chip) {
    const j = +chip.dataset.j, cur = S.tl.state.transitions[j];
    $$(".tl-pop").forEach((p) => p.remove());
    const pop = document.createElement("div"); pop.className = "tl-pop";
    pop.innerHTML = `<select class="select" id="trType"><option value="">Cut</option>${S.meta.transitions.map((t) => `<option ${cur && cur.type === t ? "selected" : ""}>${t}</option>`).join("")}</select>
      <input type="number" id="trDur" min="0.05" max="5" step="0.05" value="${cur ? cur.duration : 0.5}"><button class="btn small" id="trOk">OK</button>`;
    pop.style.left = chip.style.left; chip.parentNode.appendChild(pop);
    $("#trOk", pop).onclick = () => { const t = $("#trType", pop).value; pop.remove(); op({ op: "set_transition", index: j, transition: t ? { type: t, duration: +$("#trDur", pop).value } : null }); };
  }

  function pointerDown(e) {
    const edge = e.target.closest(".tl-edge"), item = e.target.closest(".tl-clip, .tl-text");
    if (!item || (!edge && !item.classList.contains("tl-text"))) return;
    e.preventDefault(); e.stopPropagation();
    const st = S.tl.state, id = item.dataset.id, x0 = e.clientX, w0 = item.offsetWidth, l0 = item.offsetLeft;
    const isText = item.classList.contains("tl-text");
    const clip = st.clips.find((c) => c.id === id), text = st.texts.find((t) => t.id === id);
    const lay = layout().find((l) => l.clip.id === id);
    let result = null;
    item.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const dt = (ev.clientX - x0) / S.pps;
      if (isText && !edge) {
        const start = snapTime(Math.max(0, text.start + dt), id); item.style.left = x(start) + "px"; result = { start };
      } else if (isText) {
        const end = snapTime(text.start + text.duration + dt, id), dur = Math.max(0.1, end - text.start);
        item.style.width = x(dur) + "px"; result = { duration: +dur.toFixed(2) };
      } else if (edge.dataset.edge === "in") {
        let nin = Math.max(0, Math.min(clip.out - 0.1, clip.in + dt));
        nin = clip.in + (snapTime(lay.start + (nin - clip.in), id) - lay.start);
        nin = Math.max(0, Math.min(clip.out - 0.1, nin));
        item.style.left = (l0 + x(nin - clip.in)) + "px"; item.style.width = x(clip.out - nin) + "px"; result = { in: +nin.toFixed(2) };
      } else {
        let nout = Math.min(clip.source_duration, Math.max(clip.in + 0.1, clip.out + dt));
        nout = clip.in + (snapTime(lay.start + nout - clip.in, id) - lay.start);
        nout = Math.min(clip.source_duration, Math.max(clip.in + 0.1, nout));
        item.style.width = (w0 + x(nout - clip.out)) + "px"; result = { out: +nout.toFixed(2) };
      }
    };
    const up = () => {
      item.removeEventListener("pointermove", move); item.removeEventListener("pointerup", up);
      S.sel = { kind: isText ? "text" : "clip", id };
      if (!result) return render();
      op(isText ? { op: "update_text", text_id: id, ...result } : { op: "trim_clip", clip_id: id, ...result });
    };
    item.addEventListener("pointermove", move); item.addEventListener("pointerup", up);
  }

  function init() {
    inject();
    let on = false; try { on = localStorage.getItem("tm-timeline") === "1"; } catch (_) {}
    if (on) show(true);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
