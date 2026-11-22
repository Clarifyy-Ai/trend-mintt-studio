/* Budgets (spec 18.3) and voice privacy (spec 15.4) UI. Injected into the Settings drawer. */
(function () {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function call(path, body) {
    const init = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const res = await origFetch(path, init);
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new Error((data && data.detail) || res.statusText);
    return data;
  }

  // ---- cloud-upload consent for mic audio ----
  const origFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const res = await origFetch(input, init);
    if (!url.startsWith("/api/voice/transcribe") || !res.ok) return res;
    let data;
    try { data = await res.clone().json(); } catch (_) { return res; }
    if (!data || !data.needs_cloud_consent) return res;
    const provider = String(data.needs_cloud_consent);
    const typed = window.prompt(`This recording will be uploaded to the cloud provider "${provider}" for transcription.\nType the provider name to confirm (Cancel to stop):`, "");
    if (!typed || typed.trim().toLowerCase() !== provider.toLowerCase()) {
      return new Response(JSON.stringify({ detail: "Cloud upload cancelled. Nothing was sent." }), { status: 400, headers: { "Content-Type": "application/json" } });
    }
    const sep = url.includes("?") ? "&" : "?";
    if (data.status === "approval_required") {
      // Nothing uploaded yet; consent recorded, the normal approval card follows.
      delete data.needs_cloud_consent;
      return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return origFetch(url + sep + "cloud_consent=" + encodeURIComponent(provider), Object.assign({}, init, { body: init && init.body instanceof FormData ? new FormData() : init && init.body }));
  };

  // ---- settings section ----
  const row = (label, r) => `<tr><td>${esc(label)}</td><td>${r.limit_usd == null ? "none" : "$" + r.limit_usd.toFixed(2)}</td><td>$${r.spent_usd.toFixed(4)}</td><td>${r.remaining_usd == null ? "-" : "$" + r.remaining_usd.toFixed(2)}</td></tr>`;
  const mapLines = (o) => Object.entries(o || {}).map(([k, v]) => `${k}=${v}`).join("\n");
  const parseLines = (t) => {
    const out = {};
    t.split(/\n/).map((l) => l.trim()).filter(Boolean).forEach((l) => { const [k, ...v] = l.split("="); out[k.trim()] = v.join("=").trim(); });
    return out;
  };

  async function render(body) {
    body.querySelectorAll(".bv-section").forEach((n) => n.remove());
    const box = document.createElement("div");
    box.className = "bv-section";
    box.innerHTML = `<p class="muted">Loading budgets...</p>`;
    body.appendChild(box);
    try {
      const [b, v] = await Promise.all([call("/api/budgets"), call("/api/voice/privacy")]);
      const L = b.limits, S = b.spend;
      const rows = [row("Application", S.application)]
        .concat(Object.entries(S.project).map(([k, r]) => row("Project " + k, r)))
        .concat(Object.entries(S.episode).map(([k, r]) => row("Episode " + k, r)))
        .concat(Object.entries(S.task).map(([k, r]) => row("Task " + k, r)))
        .concat(Object.entries(S.provider).map(([k, r]) => row("Provider " + k, r))).join("");
      box.innerHTML = `<h3>Budgets</h3>
        <p class="muted">Every paid call is checked against each level before sending. Limits never rise automatically.</p>
        <table class="bv-table"><thead><tr><th>Level</th><th>Limit</th><th>Spent</th><th>Remaining</th></tr></thead><tbody>${rows}</tbody></table>
        <form id="bvBudgets">
          <div class="field"><label>Application limit (USD, blank = TMI_BUDGET)</label><input name="application_usd" value="${L.application_usd ?? ""}"></div>
          <div class="field"><label>Default per-episode limit (INR)</label><input name="episode_default_inr" value="${L.episode_default_inr ?? ""}"></div>
          <div class="field"><label>Default per-task limit (USD)</label><input name="task_default_usd" value="${L.task_default_usd ?? ""}"></div>
          <div class="field"><label>Project limits (id=USD per line)</label><textarea name="project" rows="2">${esc(mapLines(L.project))}</textarea></div>
          <div class="field"><label>Episode limits (id=USD)</label><textarea name="episode" rows="2">${esc(mapLines(L.episode))}</textarea></div>
          <div class="field"><label>Episode to project (episode=project)</label><textarea name="episode_projects" rows="2">${esc(mapLines(L.episode_projects))}</textarea></div>
          <div class="field"><label>Task limits (id=USD)</label><textarea name="task" rows="2">${esc(mapLines(L.task))}</textarea></div>
          <div class="field"><label>Provider limits (name=USD)</label><textarea name="provider" rows="2">${esc(mapLines(L.provider))}</textarea></div>
          <button class="btn primary" type="submit">Save budgets</button></form>
        <h3>Voice privacy</h3>
        <form id="bvVoice">
          <div class="field"><label>Keep recordings (days, 0 = delete right after transcription)</label><input name="keep_recordings_days" type="number" min="0" value="${v.keep_recordings_days}"></div>
          <div class="field"><label><input type="checkbox" name="prefer_local" ${v.prefer_local ? "checked" : ""}> Prefer local speech-to-text (faster-whisper ${v.local_available ? "installed" : "not installed"})</label></div>
          <p class="muted">Transcripts are never added to memory automatically. Cloud upload asks you to confirm the provider name first.</p>
          <button class="btn primary" type="submit">Save voice privacy</button></form>`;
      box.querySelector("#bvBudgets").onsubmit = async (e) => {
        e.preventDefault();
        const f = e.target, payload = {};
        ["application_usd", "episode_default_inr", "task_default_usd"].forEach((k) => (payload[k] = f[k].value.trim() === "" ? null : f[k].value.trim()));
        ["project", "episode", "task", "provider"].forEach((k) => {
          const now = parseLines(f[k].value);
          Object.keys(L[k] || {}).forEach((old) => { if (!(old in now)) now[old] = null; });
          payload[k] = now;
        });
        payload.episode_projects = parseLines(f.episode_projects.value);
        try { await call("/api/budgets", payload); render(body); } catch (err) { alert(err.message); }
      };
      box.querySelector("#bvVoice").onsubmit = async (e) => {
        e.preventDefault();
        const f = e.target;
        try { await call("/api/voice/privacy", { keep_recordings_days: Number(f.keep_recordings_days.value || 0), prefer_local: f.prefer_local.checked }); render(body); } catch (err) { alert(err.message); }
      };
    } catch (err) { box.innerHTML = `<p class="muted">Could not load budgets: ${esc(err.message)}</p>`; }
  }

  function inject() {
    const title = document.getElementById("drawerTitle");
    const body = document.getElementById("drawerBody");
    if (!title || !body || title.textContent !== "Settings") return;
    const tabs = body.querySelector(".tabs");
    if (!tabs || tabs.querySelector("[data-bv]")) return;
    const chip = document.createElement("button");
    chip.className = "chip"; chip.dataset.bv = "1"; chip.textContent = "Budgets & privacy";
    chip.onclick = (e) => {
      e.preventDefault(); e.stopPropagation();
      Array.from(body.children).forEach((n) => { if (n !== tabs) n.remove(); });
      tabs.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === chip));
      render(body);
    };
    tabs.appendChild(chip);
  }

  function start() {
    const body = document.getElementById("drawerBody");
    if (!body) return;
    new MutationObserver(inject).observe(body, { childList: true, subtree: false });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
