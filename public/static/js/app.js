(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  window.CSRF = meta ? meta.content : "";
  window.esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  window.uuid = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : Date.now().toString(16) + Math.random().toString(16).slice(2, 18));

  window.api = async function (url, body) {
    let res;
    try {
      res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": window.CSRF, Accept: "application/json" }, body: JSON.stringify(body || {}), credentials: "same-origin" });
    } catch (e) { return { ok: false, error: "No connection. Nothing was changed; check your internet and try again." }; }
    if (res.status === 401) { location.href = "/login"; return { ok: false, error: "Signed out." }; }
    try { const j = await res.json(); j._status = res.status; return j; } catch (e) { return { ok: false, error: "Unexpected server reply." }; }
  };

  window.toast = function (msg, type) {
    const box = document.getElementById("toasts");
    const el = document.createElement("div");
    const cls = { success: "text-bg-success", danger: "text-bg-danger", warning: "text-bg-warning" }[type || "success"] || "text-bg-dark";
    el.className = "toast align-items-center border-0 " + cls;
    el.setAttribute("role", "alert");
    el.innerHTML = '<div class="d-flex"><div class="toast-body">' + esc(msg) + '</div><button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>';
    box.appendChild(el);
    const t = new bootstrap.Toast(el, { delay: type === "danger" ? 7000 : 4000 });
    el.addEventListener("hidden.bs.toast", () => el.remove());
    t.show();
  };

  window.confirmDialog = function (title, body, okLabel, okClass) {
    return new Promise(res => {
      const m = document.getElementById("confirmModal");
      m.querySelector(".modal-title").textContent = title;
      m.querySelector(".modal-body").innerHTML = body;
      const ok = m.querySelector("[data-ok]");
      ok.textContent = okLabel || "Confirm";
      ok.className = "btn " + (okClass || "btn-primary");
      const modal = bootstrap.Modal.getOrCreateInstance(m);
      let answer = false;
      ok.onclick = () => { answer = true; modal.hide(); };
      m.addEventListener("hidden.bs.modal", () => res(answer), { once: true });
      modal.show();
    });
  };

  // confirm-before-submit for any form/button with data-confirm
  document.addEventListener("submit", async e => {
    const f = e.target;
    if (f.dataset.confirm && !f.dataset.ok) {
      e.preventDefault();
      if (await confirmDialog("Please confirm", esc(f.dataset.confirm), "Yes, continue")) { f.dataset.ok = "1"; f.requestSubmit(); }
    }
  });
  document.addEventListener("submit", e => {
    const b = e.target.querySelector('button[type="submit"]:not([data-keep])');
    if (b && !e.defaultPrevented) setTimeout(() => { b.disabled = true; }, 0);
  });

  const fl = document.getElementById("flash-data");
  if (fl) JSON.parse(fl.textContent).forEach(([c, m]) => toast(m, c === "message" ? "dark" : c));

  // live dashboard: same database on every device, refreshed every 10 s
  if (document.body.dataset.page === "dashboard") {
    const set = (k, v) => document.querySelectorAll('[data-k="' + k + '"]').forEach(el => {
      if (el.textContent != v) { el.textContent = v; el.classList.add("flash-pulse"); setTimeout(() => el.classList.remove("flash-pulse"), 900); }
    });
    const tick = async () => {
      try {
        const r = await fetch("/api/dashboard", { credentials: "same-origin" });
        if (r.status === 401) return (location.href = "/login");
        const d = await r.json();
        set("total_cans", d.cans); set("total_litres", d.litres + " L"); set("variants", d.variants); set("low", d.low); set("last_update", d.last_update);
        d.cats.forEach(c => { set("c" + c.id + "t", c.cans); Object.entries(c.packs).forEach(([pid, n]) => set("c" + c.id + "p" + pid, n)); });
        if (window.updateCharts) window.updateCharts(d);
      } catch (e) { /* offline: keep showing last values */ }
    };
    setInterval(tick, 10000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  }
})();
