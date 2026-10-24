(function () {
  const log = document.getElementById("chat-log"), input = document.getElementById("chat-input"), form = document.getElementById("chat-form");
  function bubble(cls, html) { const d = document.createElement("div"); d.className = "msg " + cls; d.innerHTML = html; log.appendChild(d); log.scrollTop = log.scrollHeight; return d; }
  function table(t) { return t ? '<div class="table-responsive"><table class="tbl"><thead><tr>' + t.columns.map(c => "<th>" + esc(c) + "</th>").join("") + "</tr></thead><tbody>" + t.rows.map(r => "<tr>" + r.map(c => "<td>" + esc(c) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>" : ""; }
  function chips(opts) { return opts && opts.length ? '<div class="chips">' + opts.map((o, i) => '<button type="button" data-i="' + i + '">' + esc(o.label) + "</button>").join("") + "</div>" : ""; }

  function render(r) {
    if (r.type === "confirm") {
      const b = bubble("bot", "<b>" + esc(r.message) + "</b>" + '<table class="tbl mt-2"><tbody>' + r.preview.map(p => "<tr><td class='text-muted'>" + esc(p[0]) + "</td><td><b>" + esc(p[1]) + "</b></td></tr>").join("") + '</tbody></table><div class="d-flex gap-2 mt-3"><button class="btn btn-primary" data-act="ok">Confirm</button><button class="btn btn-outline-secondary" data-act="no">Cancel</button></div>');
      b.addEventListener("click", async e => {
        const act = e.target.dataset.act; if (!act) return;
        b.querySelectorAll("button").forEach(x => x.disabled = true);
        render(await api(act === "ok" ? "/api/assistant/confirm" : "/api/assistant/cancel", { log_id: r.log_id }));
      });
    } else if (r.type === "clarify") {
      const b = bubble("bot", esc(r.message) + chips(r.options));
      b.addEventListener("click", e => { const i = e.target.dataset.i; if (i !== undefined) send(r.options[+i].text); });
    } else if (r.type === "info") bubble("bot", esc(r.message) + table(r.table));
    else if (r.type === "result") { bubble("bot ok", esc(r.message)); toast("Stock updated.", "success"); }
    else bubble("bot err", esc(r.message || r.error || "Something went wrong. Nothing was changed."));
  }
  async function send(text) {
    text = text.trim(); if (!text) return;
    bubble("me", esc(text)); input.value = "";
    const wait = bubble("bot", '<div class="skeleton" style="width:140px"></div>');
    const r = await api("/api/assistant/message", { text });
    wait.remove(); render(r);
  }
  form.addEventListener("submit", e => { e.preventDefault(); send(input.value); });
  document.querySelectorAll("[data-example]").forEach(b => b.addEventListener("click", () => { input.value = b.dataset.example; input.focus(); }));
  bubble("bot", "Namaste! Tell me what to do in English or Hinglish — for example “Add PB5 4 litre 10 cans” or “PB5 1L ka kitna stock hai?”. I will always ask you to confirm before changing stock.");
})();
