// "Check for updates": adds a button to the Settings drawer tabs (local/network folder only, no download).
(() => {
  "use strict";
  const api = async (url, opts) => {
    const r = await fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}));
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
    return d;
  };
  async function checkNow(btn) {
    btn.disabled = true;
    try {
      const d = await api("/api/update");
      if (!d.available) { alert(`TMI Studio ${d.current}: ${d.message}`); return; }
      const mb = (d.size / 1048576).toFixed(1);
      if (confirm(`TMI Studio ${d.latest} is available (you have ${d.current}).\n${d.file} (${mb} MB)\n\nRun the installer now? Close TMI Studio when the installer asks.`)) {
        await api("/api/update/launch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file: d.file }) });
      }
    } catch (e) { alert(`Update check failed: ${e.message}`); }
    finally { btn.disabled = false; }
  }
  function inject() {
    const body = document.getElementById("drawerBody");
    const tabs = body && body.querySelector(".tabs");
    if (!tabs || !tabs.querySelector('[data-tab="keys"]') || tabs.querySelector("[data-update-check]")) return;
    const btn = document.createElement("button");
    btn.className = "chip"; btn.dataset.updateCheck = "1"; btn.textContent = "Check for updates";
    btn.onclick = (e) => { e.stopPropagation(); checkNow(btn); };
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
