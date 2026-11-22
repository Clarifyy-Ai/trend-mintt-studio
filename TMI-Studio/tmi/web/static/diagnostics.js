// Connection Diagnostics: injects a "Diagnostics" tab into the Settings drawer (no app.js edits).
(() => {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "never");
  const yn = (v) => (v === null || v === undefined ? "unknown" : v ? "yes" : "no");
  const api = async (url, opts) => {
    const r = await fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}));
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
    return d;
  };

  function row(x) {
    const path = x.kind === "mcp" ? `connector/${encodeURIComponent(x.id)}` : `provider/${encodeURIComponent(x.id)}`;
    return `<div class="card"><div class="row"><div class="grow"><b>${esc(x.name)}</b> <span class="muted">${x.kind === "mcp" ? "MCP connector" : "provider"}</span>
      <div class="muted">Enabled: ${yn(x.enabled)} &middot; Runtime: ${esc(x.runtime)} (${yn(x.runtime_available)}) &middot; Auth: ${esc(x.auth)}</div>
      <div class="muted">Last success: ${esc(when(x.last_ok))}${x.last_error ? ` &middot; Last error: ${esc(x.last_error)}` : ""}</div>
      ${x.fix ? `<div class="muted" style="color:var(--accent)">Fix: ${esc(x.fix)}</div>` : ""}
      <div class="muted diag-result" data-for="${esc(path)}"></div></div>
      <button class="chip" data-diag-test="${esc(path)}">Test</button></div></div>`;
  }

  async function render(body) {
    const tabsNode = body.querySelector(".tabs");
    const tabsHtml = "";
    const put = (html) => { body.innerHTML = html; if (tabsNode) body.prepend(tabsNode); };
    put(`<p class="muted">Checking connections...</p>`);
    let d;
    try { d = await api("/api/diagnostics"); } catch (e) { put(`<p class="muted">${esc(e.message)}</p>`); rebind(body); return; }
    const rt = Object.entries(d.runtimes).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.available ? "yes" : "no"}</td><td class="muted">${esc(v.version || v.detail)}</td></tr>`).join("");
    const ports = d.ports.map((p) => `<tr><td>${p.port}</td><td>${esc(p.service)}</td><td>${p.in_use ? "in use" : "free"}</td><td class="muted">${esc(p.note)}</td></tr>`).join("");
    put(`<p class="muted">Free, read-only checks. Key values are never shown. Test never makes paid calls.</p>
      <div class="card"><b>Runtimes</b><table style="width:100%">${rt}</table></div>
      <div class="card"><b>Ports</b><table style="width:100%">${ports}</table></div>
      <h3>Providers</h3>${d.providers.map(row).join("")}
      <h3>MCP connectors</h3>${d.connectors.length ? d.connectors.map(row).join("") : `<p class="muted">No connectors configured.</p>`}`);
    rebind(body);
    body.querySelectorAll("[data-diag-test]").forEach((b) => (b.onclick = async (ev) => {
      ev.stopPropagation();
      const path = b.dataset.diagTest, out = body.querySelector(`.diag-result[data-for="${CSS.escape(path)}"]`);
      b.disabled = true; if (out) out.textContent = "Testing...";
      try {
        const r = await api(`/api/diagnostics/${path}/test`, { method: "POST" });
        if (out) out.textContent = (r.ok ? "OK: " : "Failed: ") + r.detail + (r.fix ? ` - ${r.fix}` : "");
      } catch (e) { if (out) out.textContent = e.message; }
      b.disabled = false;
    }));
  }

  // The original tabs node is re-inserted, so app.js tab handlers stay bound.
  function rebind(body) {
    const tabs = body.querySelector(".tabs");
    if (!tabs) return;
    tabs.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === "diagnostics"));
  }

  function inject() {
    const body = document.getElementById("drawerBody");
    if (!body) return;
    const tabs = body.querySelector(".tabs");
    if (!tabs || !tabs.querySelector('[data-tab="keys"]') || tabs.querySelector('[data-tab="diagnostics"]')) return;
    const btn = document.createElement("button");
    btn.className = "chip"; btn.dataset.tab = "diagnostics"; btn.textContent = "Diagnostics";
    btn.onclick = (e) => { e.stopPropagation(); render(body); };
    tabs.appendChild(btn);
  }

  function start() {
    const body = document.getElementById("drawerBody");
    if (!body) return;
    new MutationObserver(inject).observe(body, { childList: true, subtree: true });
    inject();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
