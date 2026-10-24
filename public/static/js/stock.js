(function () {
  const cfg = window.STOCK, $ = id => document.getElementById(id);
  let variants = [], ref = cfg.ref;
  const NONE = "__none";
  const sel = { cat: $("f-cat"), grp: $("f-grp"), prod: $("f-prod"), code: $("f-code"), pack: $("f-pack") };
  const opts = (items, ph) => '<option value="">' + ph + "</option>" + items.map(i => '<option value="' + esc(i.v) + '">' + esc(i.t) + "</option>").join("");
  const uniq = (arr, fn) => { const m = new Map(); arr.forEach(x => { const k = fn(x); if (!m.has(k.v)) m.set(k.v, k); }); return [...m.values()]; };

  function current() {
    return variants.filter(v => (!sel.cat.value || v.category === sel.cat.value)
      && (!sel.grp.value || (sel.grp.value === NONE ? !v.group : v.group === sel.grp.value))
      && (!sel.prod.value || v.product === sel.prod.value)
      && (!sel.code.value || v.code === sel.code.value));
  }
  function keep(el, html) { const old = el.value; el.innerHTML = html; if ([...el.options].some(o => o.value === old)) el.value = old; }
  function rebuild() {
    keep(sel.cat, opts(uniq(variants, v => ({ v: v.category, t: v.category })), "Choose category"));
    const inCat = variants.filter(v => !sel.cat.value || v.category === sel.cat.value);
    const groups = uniq(inCat.filter(v => v.group), v => ({ v: v.group, t: v.group }));
    $("grp-wrap").hidden = !groups.length;
    keep(sel.grp, opts(groups.concat(inCat.some(v => !v.group) && groups.length ? [{ v: NONE, t: "(No group)" }] : []), "Choose group"));
    const inGrp = inCat.filter(v => !sel.grp.value || (sel.grp.value === NONE ? !v.group : v.group === sel.grp.value));
    keep(sel.prod, opts(uniq(inGrp, v => ({ v: v.product, t: v.product })), "Choose product"));
    const inProd = inGrp.filter(v => !sel.prod.value || v.product === sel.prod.value);
    keep(sel.code, opts(uniq(inProd, v => ({ v: v.code, t: v.code })), "Choose base code"));
    const inCode = inProd.filter(v => !sel.code.value || v.code === sel.code.value);
    keep(sel.pack, opts(inCode.map(v => ({ v: v.id, t: v.pack })), "Choose pack size"));
    show();
  }
  function selected() { return variants.find(v => String(v.id) === sel.pack.value); }
  function show() {
    const v = selected();
    $("cur").textContent = v ? v.qty : "—";
    $("cur-name").textContent = v ? v.product + " · " + v.code + " · " + v.pack : "Pick a pack size to see current stock";
    $("go").disabled = !v;
  }
  ["cat", "grp", "prod", "code"].forEach(k => sel[k].addEventListener("change", rebuild));
  sel.pack.addEventListener("change", show);

  async function load() {
    const r = await fetch("/api/catalog", { credentials: "same-origin" });
    if (r.status === 401) return (location.href = "/login");
    variants = (await r.json()).variants;
    $("empty").hidden = variants.length > 0; $("form").hidden = variants.length === 0;
    const pre = variants.find(v => v.id === cfg.preselect);
    rebuild();
    if (pre && !sel.pack.value) {
      sel.cat.value = pre.category; rebuild();
      if (pre.group) sel.grp.value = pre.group; rebuild();
      sel.prod.value = pre.product; rebuild();
      sel.code.value = pre.code; rebuild();
      sel.pack.value = String(pre.id); show();
    }
  }

  $("form").addEventListener("submit", async e => {
    e.preventDefault();
    const v = selected(), qty = $("qty").value.trim();
    if (!v) return toast("Choose the product, base code and pack size first.", "danger");
    if (!/^\d+$/.test(qty) || (cfg.kind !== "ADJUST" && +qty < 1)) return toast(cfg.kind === "ADJUST" ? "Enter the counted number of cans (0 or more)." : "Enter at least 1 can.", "danger");
    if (cfg.kind === "OUT") {
      const ok = await confirmDialog("Confirm stock OUT", "Take <b>" + esc(qty) + "</b> can(s) of <b>" + esc(v.product) + " " + esc(v.code) + " " + esc(v.pack) + "</b> out of stock?<br>Stock now: " + v.qty + " → after: " + Math.max(v.qty - qty, 0), "Yes, stock out", "btn-out");
      if (!ok) return;
    }
    if (cfg.kind === "ADJUST") {
      const ok = await confirmDialog("Confirm correction", "Set <b>" + esc(v.product) + " " + esc(v.code) + " " + esc(v.pack) + "</b> from " + v.qty + " to <b>" + esc(qty) + "</b> cans? This is recorded in history.", "Apply correction");
      if (!ok) return;
    }
    const btn = $("go"); btn.disabled = true;
    const r = await api("/api/stock", { kind: cfg.kind, variant_id: v.id, quantity: qty, note: $("note").value, reference_id: ref });
    if (r.ok) {
      const t = r.transaction;
      toast(r.duplicate ? "Already recorded — nothing was applied twice." : (cfg.kind === "IN" ? "Stock IN saved." : cfg.kind === "OUT" ? "Stock OUT saved." : "Correction saved."), "success");
      $("result").innerHTML = '<div class="result-box"><div><small>Previous stock</small><br><b>' + t.previous + '</b></div><div><small>' + (t.new >= t.previous ? "Added" : "Removed") + '</small><br><b>' + (t.new >= t.previous ? "+" : "−") + t.quantity + '</b></div><div><small>New stock</small><br><b>' + t.new + '</b></div></div><p class="text-muted small mt-2 mb-0">Ref ' + esc(t.reference.slice(0, 8)) + ' · ' + esc(t.at) + '</p>';
      $("result").hidden = false;
      $("qty").value = ""; $("note").value = ""; ref = uuid();
      await load(); sel.pack.value = String(v.id); show();
    } else {
      toast(r.error || "Could not save.", "danger");
      if (r._status === 409) await load();
    }
    $("go").disabled = !selected();
  });
  load();
})();
