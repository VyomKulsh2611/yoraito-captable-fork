"use strict";
/* State: the selected company and the as-of date apply to every page. */
const state = { companies: [], company: null, asOf: today(), view: "class", pool: false };
try { state.company = localStorage.getItem("captable.company"); } catch (e) {}

function today() { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }
const $ = (sel, el = document) => el.querySelector(sel);
const fmtInt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const fmtMoney = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
const fmtPrice = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
function n(v) { return v === null || v === undefined || v === "" ? "" : fmtInt.format(v); }
function money(v) { return v ? fmtMoney.format(v) : ""; }
function price(v) { return v || v === 0 ? fmtPrice.format(v) : ""; }
function pct(v) { return v || v === 0 ? v.toFixed(2) + "%" : ""; }
function cap(v) { return v ? v[0].toUpperCase() + v.slice(1) : ""; }
function esc(v) { return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function dateText(v) { if (!v) return ""; const d = new Date(v + "T00:00:00"); return isNaN(d) ? v : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }); }

function toast(text) { const t = $("#toast"); t.textContent = text; t.classList.add("on"); clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("on"), 2200); }

async function api(path, options = {}) {
  const res = await fetch(path, options);
  const body = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error((body && body.detail) || res.statusText);
  return body;
}
function post(path, body) { return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
function cid() { return encodeURIComponent(state.company); }
function q() { return "as_of_date=" + encodeURIComponent(state.asOf); }

/* Class colours: stable per class name, shared by the dots on the class view and the chips on the holder view. */
const palette = ["--c1", "--c2", "--c3", "--c4", "--c5", "--c6", "--c7"];
const colorOf = {};
function color(key) { if (!(key in colorOf)) colorOf[key] = `var(${palette[Object.keys(colorOf).length % palette.length]})`; return colorOf[key]; }

/* Forms are built from field lists; required fields are starred, help text sits under the input. */
// Every input gets its own id: the same form can be on the page and in an edit dialog at once (the Add share class form
// and Edit share class), and a label must point at its own input or the dialog's fields have no names.
let fieldSeq = 0;
function field(f, value) {
  const id = `f-${f.name}-${++fieldSeq}`;
  const req = f.required ? ' <span class="req" aria-hidden="true">*</span>' : "";
  let input;
  if (f.type === "select") {
    const opts = (f.options || []).map(o => `<option value="${esc(o.value)}"${String(o.value) === String(value ?? f.value ?? "") ? " selected" : ""}>${esc(o.label)}</option>`).join("");
    input = `<select id="${id}" name="${f.name}"${f.required ? " required" : ""}>${f.blank !== false && !f.required ? '<option value=""></option>' : ""}${opts}</select>`;
  } else {
    const v = value ?? f.value ?? "";
    input = `<input id="${id}" name="${f.name}" type="${f.type || "text"}"${f.step ? ` step="${f.step}"` : ""}${f.min !== undefined ? ` min="${f.min}"` : ""} value="${esc(v)}"${f.required ? " required" : ""}${f.placeholder ? ` placeholder="${esc(f.placeholder)}"` : ""}>`;
  }
  const link = f.link ? `<a class="help" href="${esc(f.link.href)}">${esc(f.link.label)}</a>` : "";
  return `<div class="field" data-name="${f.name}"><label for="${id}">${esc(f.label)}${req}</label>${input}${f.help ? `<span class="help">${esc(f.help)}</span>` : ""}${link}</div>`;
}
function form(fields, submitLabel, onSubmit, extra = "") {
  const wrap = document.createElement("form");
  wrap.className = "f"; wrap.noValidate = true;
  wrap.innerHTML = fields.map(f => field(f)).join("") + `<div class="actions"><button class="btn primary" type="submit">${esc(submitLabel)}</button>${extra}</div>`;
  wrap.addEventListener("submit", async ev => {
    ev.preventDefault();
    wrap.querySelectorAll(".err, .formerr").forEach(e => e.remove());
    wrap.querySelectorAll(".bad").forEach(e => e.classList.remove("bad"));
    const values = {}; let missing = false;
    for (const f of fields) {
      const el = wrap.elements[f.name]; let v = el.value.trim();
      if (f.required && !v) { const box = el.closest(".field"); box.classList.add("bad"); box.insertAdjacentHTML("beforeend", '<span class="err">Required field</span>'); missing = true; continue; }
      if (v === "") continue;
      values[f.name] = f.type === "number" ? Number(v) : v;
    }
    if (missing) return;
    const button = wrap.querySelector("button[type=submit]"); button.disabled = true;
    try { await onSubmit(values); }
    catch (e) { wrap.insertAdjacentHTML("afterbegin", `<div class="formerr" role="alert">${esc(e.message)}</div>`); }
    finally { button.disabled = false; }
  });
  return wrap;
}
function addPanel(title, buttonLabel, fields, submitLabel, onSubmit, open = false, primary = false) {
  const box = document.createElement("details");
  box.className = "add panel";
  box.open = !!open;
  box.innerHTML = `<summary class="body row spread"><strong>${esc(title)}</strong><span class="btn small${primary ? " primary" : ""}">${esc(buttonLabel)}</span></summary><div class="body"></div>`;
  box.lastElementChild.append(form(fields, submitLabel, async v => { await onSubmit(v); box.open = false; }));
  return box;
}
function skeleton(rows = 4) { return `<div class="panel">${"<div class='skel'></div>".repeat(rows)}</div>`; }
function table(head, rows, empty) {
  if (!rows.length) return `<div class="empty">${empty}</div>`;
  return `<div class="tablewrap"><table><thead><tr>${head.map(h => `<th${h.n ? ' class="n"' : ""}${h.title ? ` title="${esc(h.title)}"` : ""}>${esc(h.label ?? h)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

/* Corrections: Edit opens the record's fields; Delete removes a record entered by mistake (refused, with the
   reason, when anything refers to it). Records are kept by "what:id" while a page is on screen. */
const recs = {};
const editFields = {
  stakeholders: [{ name: "name", label: "Name", required: true }, { name: "type", label: "Type", type: "select", required: true, options: ["founder", "employee", "advisor", "investor", "board"].map(x => ({ value: x, label: x })) }, { name: "email", label: "Email", type: "email" }],
  "share-classes": [{ name: "name", label: "Name", required: true }, { name: "authorized_shares", label: "Authorized shares", type: "number", min: 0 }, { name: "issue_price", label: "Original issue price", type: "number", step: "any", min: 0 }, { name: "liquidation_pref", label: "Preference multiple", type: "number", step: "any", min: 0 }, { name: "conversion_ratio", label: "Conversion ratio", type: "number", step: "any", min: 0 }, { name: "anti_dilution", label: "Anti-dilution", type: "select", required: true, options: [["none", "None"], ["broad_weighted_average", "Broad-based weighted average"], ["narrow_weighted_average", "Narrow-based weighted average"], ["full_ratchet", "Full ratchet"]].map(([value, label]) => ({ value, label })), help: "The series' charter provision, tested against its issue price: only a round priced below it adjusts the series" }],
  plans: [{ name: "name", label: "Name", required: true }, { name: "authorized_shares", label: "Authorized shares", type: "number", min: 1, help: "Raise it to top up the pool; it cannot go below what is granted" }, { name: "board_approval_date", label: "Board approval date", type: "date" }],
  rounds: [{ name: "name", label: "Name", required: true }, { name: "close_date", label: "Close date", type: "date" }, { name: "price_per_share", label: "Price per share", type: "number", step: "any", min: 0 }, { name: "pre_money", label: "Pre-money valuation", type: "number", step: "any", min: 0 }],
  valuations: [{ name: "fmv_per_share", label: "FMV per share", type: "number", step: "any", min: 0, required: true }, { name: "valuation_date", label: "Valuation date", type: "date", required: true }, { name: "shares_valued", label: "Shares valued", type: "number", min: 0 }, { name: "equity_value", label: "Company equity value", type: "number", step: "any", min: 0 }, { name: "provider", label: "Provider" }, { name: "methodology", label: "Method" }],
};
const recordValue = (what, r, f) => what === "valuations" && f === "valuation_date" ? r.date : what === "plans" && f === "authorized_shares" ? (r.authorized ?? r.authorized_shares) : r[f];
function rowActions(what, r, canEdit = true) {
  recs[`${what}:${r.id}`] = r;
  return `<td class="row" style="flex-wrap:nowrap;gap:6px;justify-content:flex-end">${canEdit && editFields[what] ? `<button class="btn small" type="button" data-edit="${what}:${esc(r.id)}">Edit</button>` : ""}<button class="btn small" type="button" data-del="${what}:${esc(r.id)}">Delete</button></td>`;
}
function editDialog(what, r) {
  const dlg = document.createElement("dialog");
  dlg.className = "panel"; dlg.style.cssText = "padding:0;max-width:640px;width:calc(100% - 32px);color:var(--text);background:var(--surface)";
  dlg.innerHTML = `<header><h2>Edit ${esc(r.name || dateText(r.date) || r.id)}</h2><button class="btn small" type="button" data-close>Close</button></header><div class="body"></div>`;
  // Anti-dilution is a term of preferred stock only.
  const fields = editFields[what].filter(f => !(what === "share-classes" && f.name === "anti_dilution" && r.type !== "preferred"))
    .map(f => ({ ...f, value: recordValue(what, r, f.name) ?? "" }));
  dlg.lastElementChild.append(form(fields, "Save", async v => {
    await post(`/api/companies/${cid()}/records/${what}/${encodeURIComponent(r.id)}`, v); dlg.close(); toast("Saved"); render();
  }));
  dlg.querySelector("[data-close]").onclick = () => dlg.close();
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg); dlg.showModal();
}
async function deleteRecord(what, r) {
  const label = r.name || (r.date ? `the ${dateText(r.date)} entry` : r.id);
  if (!confirm(`Delete ${label}? Use this for a record entered by mistake. The activity log keeps what it was.`)) return;
  try {
    const path = what === "drafts" ? `/api/companies/${cid()}/drafts/${encodeURIComponent(r.id)}` : `/api/companies/${cid()}/records/${what}/${encodeURIComponent(r.id)}`;
    await api(path, { method: "DELETE" }); toast("Deleted"); render();
  } catch (e) { toast(e.message); }
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-edit],[data-del]");
  if (!b) return;
  e.preventDefault(); e.stopPropagation();
  const key = b.dataset.edit || b.dataset.del, [what] = key.split(":");
  const r = recs[key]; if (!r) return;
  if (b.dataset.edit) editDialog(what, r); else deleteRecord(what, r);
}, true);

/* Records shared by several pages, fetched per render. */
async function lists(...what) {
  const out = {};
  await Promise.all(what.map(async w => { out[w] = await api(`/api/companies/${cid()}/records/${w}`); }));
  return out;
}
const opts = (rows, label = r => r.name) => rows.map(r => ({ value: r.id, label: label(r) }));

/* ---------- pages ---------- */
const pages = {};

pages.dashboard = async main => {
  main.innerHTML = skeleton(5);
  const d = await api(`/api/companies/${cid()}/dashboard?${q()}`);
  const s = d.snapshot, v = s.valuation;
  const fmvBadge = { current: '<span class="badge ok">Current</span>', due: '<span class="badge attention">Due soon</span>', stale: '<span class="badge required">Stale</span>', missing: '<span class="badge neutral">None</span>' }[v.status];
  const setup = d.setup && !d.setup.complete ? d.setup : null;
  const nextStep = setup ? setup.steps.find(x => !x.done && !x.optional) || setup.steps.find(x => !x.done) : null;
  const shownTasks = setup ? d.tasks.filter(t => !String(t.code).startsWith("setup-")) : d.tasks;
  const setupCard = setup ? `<section class="panel setup"><header><h2>Set up ${esc(d.company.name)}</h2><span class="row muted" style="gap:10px">${setup.done} of ${setup.total} done <span class="meter"><span style="width:${Math.round(setup.done / setup.total * 100)}%"></span></span></span></header><ol>${setup.steps.map((x, i) => `<li class="${x.done ? "done" : ""}"><span class="mark">${x.done ? "&#10003;" : i + 1}</span><span class="what">${esc(x.title)}${x.optional && !x.done ? ' <span class="badge neutral">Optional for now</span>' : ""}<small>${esc(x.detail)}</small></span><span class="row" style="gap:6px">${x.done ? "" : `${x.alternative ? `<a class="btn small" href="${x.alternative.href}">${esc(x.alternative.action)}</a>` : ""}<a class="btn small${x === nextStep ? " primary" : ""}" href="${x.href}">${esc(x.action)}</a>`}</span></li>`).join("")}</ol></section>` : "";
  const tasks = shownTasks.length ? shownTasks.map(t => `<div class="task ${t.level}"><span class="bar"></span><span class="t">${t.count !== null ? `<b>${n(t.count)}</b>` : ""}${esc(t.title)}</span><a class="btn small" href="${t.href}">${esc(t.action)}</a></div>`).join("")
    : setup ? `<div class="empty"><strong>Nothing else yet</strong>Tasks such as approvals, a 409A that is due and health fixes show here once the setup above is done.</div>`
    : `<div class="empty"><strong>Nothing needs doing</strong>No missing approvals, the 409A is current and the health checks have no required fixes.</div>`;
  const askCard = `<section class="panel askpanel" aria-label="Ask Yoraito AI"><form class="askbar" id="dashask"><input id="dashq" placeholder="Ask about ${esc(d.company.name)}'s equity in your own words" aria-label="Question for Yoraito AI" autocomplete="off"><button class="btn primary" type="submit">Ask</button></form><div class="sugg">${SUGGESTIONS.slice(0, 3).map(x => `<button type="button" data-ask="${esc(x)}">${esc(x)}</button>`).join("")}</div></section>`;
  main.innerHTML = setupCard + askCard + `<div class="grid2">
    <section class="panel"><header><h2>Your tasks</h2><span class="muted">As of ${dateText(d.as_of_date)}</span></header>${tasks}</section>
    <section class="panel snap" aria-label="Snapshot">
      <a href="#/valuations"><span>Latest FMV per share ${fmvBadge}</span><strong>${v.fmv_per_share !== null ? price(v.fmv_per_share) : "Not recorded"}</strong>${v.date ? `<em>${dateText(v.date)}, ${v.age_months} months</em>` : ""}</a>
      <a href="#/captable"><span>Fully diluted shares</span><strong>${n(s.fully_diluted)}</strong><em>${n(s.issued)} outstanding</em></a>
      <a href="#/settings"><span>Equity plan used</span><strong>${s.plan_utilization !== null ? s.plan_utilization + "%" : "No plan"}</strong>${s.plan_authorized ? `<em>${n(s.plan_used)} of ${n(s.plan_authorized)}</em>` : ""}</a>
      <a href="#/stakeholders"><span>Stakeholders</span><strong>${n(s.stakeholders)}</strong></a>
      <a href="#/captable"><span>Raised (stock, SAFEs and notes)</span><strong>${s.raised ? money(s.raised) : "$0"}</strong></a>
    </section></div>`;
  $("#dashask", main).onsubmit = e => { e.preventDefault(); const v = $("#dashq", main).value.trim(); if (v) openAsk(v); };
};

pages.captable = async main => {
  main.innerHTML = skeleton(6);
  const c = await api(`/api/companies/${cid()}/captable?${q()}&include_unallocated_pool=${state.pool}`);
  const raised = c.classes.reduce((a, r) => a + r.raised, 0);
  const controls = `<div class="row spread" style="margin-bottom:12px">
      <div class="row"><div class="seg" role="group" aria-label="View"><button type="button" data-view="class" aria-pressed="${state.view === "class"}">By class</button><button type="button" data-view="stakeholder" aria-pressed="${state.view === "stakeholder"}">By stakeholder</button></div>
      <label class="row muted" style="gap:6px"><input type="checkbox" id="pool" ${state.pool ? "checked" : ""}> Count the available pool in fully diluted</label></div>
      <div class="row"><a class="btn" href="#/settings/class">Add share class</a><a class="btn" href="/api/companies/${cid()}/captable.xlsx?${q()}&include_unallocated_pool=${state.pool}">Export .xlsx</a><a class="btn" href="/api/companies/${cid()}/captable.xlsx?${q()}&include_unallocated_pool=${state.pool}&detail=summary" title="Class totals only, without each holder">Export class totals</a></div></div>
    <p class="lead">Outstanding counts shares issued on ${dateText(c.as_of_date)}. Fully diluted adds options, unvested RSUs, and SAFEs and notes as if they converted; preferred counts at its conversion ratio. How sure each SAFE's and note's shares are is in the list below the table.</p>
    <div class="totals"><div><span>Fully diluted</span><strong>${n(c.total_fully_diluted)}</strong></div><div><span>Outstanding</span><strong>${n(c.total_issued)}</strong></div><div><span>Raised</span><strong>${raised ? money(raised) : "$0"}</strong></div>${c.pools.map(p => `<div><span>Available in ${esc(p.name)}</span><strong>${n(p.available)}</strong></div>`).join("")}</div>`;
  let body;
  if (state.view === "class") {
    const rows = c.classes.map(r => {
      const sub = r.kind !== "stock";
      return `<tr class="${sub ? "sub" : ""}"><td>${sub ? "" : `<span class="dot" style="background:${color(r.name)}"></span>`}${esc(r.name)}</td><td class="n">${n(r.authorized || "")}</td><td class="n">${sub ? "" : n(r.outstanding)}</td><td class="n">${sub ? "" : pct(r.outstanding_percentage)}</td><td class="n">${n(r.fully_diluted)}</td><td class="n">${pct(r.fully_diluted_percentage)}</td><td class="n">${money(r.raised)}</td></tr>`;
    });
    if (rows.length) rows.push(`<tr class="total"><td>Total</td><td></td><td class="n">${n(c.total_issued)}</td><td class="n">100.00%</td><td class="n">${n(c.total_fully_diluted)}</td><td class="n">100.00%</td><td class="n">${money(raised)}</td></tr>`);
    body = table([{ label: "Class" }, { label: "Authorized", n: 1 }, { label: "Outstanding", n: 1, title: "Shares issued today" }, { label: "Outstanding %", n: 1 }, { label: "Fully diluted", n: 1, title: "As if every option, RSU, SAFE and note converted" }, { label: "Fully diluted %", n: 1 }, { label: "Raised", n: 1 }], rows,
      `<strong>No equity recorded on this date</strong>Issue stock or grants on the <a href="#/securities">Securities</a> page.`);
  } else {
    const people = c.stakeholders.filter(r => r.shares || r.type === "pool");
    const rows = people.map(r => {
      const chips = Object.entries(r.holdings || {}).map(([k, v]) => `<span class="chip" style="color:${color(k)};border-color:${color(k)}" title="${esc(k)}">${esc(k)} ${n(v)}</span>`).join("");
      const link = r.type === "pool" ? "" : ` class="link" data-href="#/stakeholders/${encodeURIComponent(r.id)}"`;
      return `<tr${link}><td>${esc(r.name)}<div class="muted" style="font-size:12px">${esc(r.type)}</div></td><td>${chips}</td><td class="n">${n(r.issued)}</td><td class="n">${n(r.shares)}</td><td class="n">${pct(r.percentage)}</td><td class="n">${n(r.vested)}</td></tr>`;
    });
    body = `<div class="body" style="border-bottom:1px solid var(--line)"><input id="search" type="search" placeholder="Search by name" aria-label="Search stakeholders" style="padding:7px 8px;border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--surface);width:min(320px,100%)"></div>` +
      table([{ label: "Stakeholder" }, { label: "Holdings" }, { label: "Outstanding", n: 1 }, { label: "Fully diluted", n: 1 }, { label: "Fully diluted %", n: 1 }, { label: "Vested", n: 1 }], rows,
        `<strong>No holders on this date</strong>Add stakeholders, then issue stock or grants.`);
  }
  // SAFEs and notes are contracts for future shares: each says how sure its as-converted shares are.
  const who = Object.fromEntries(c.stakeholders.map(r => [r.id, r.name]));
  const BASIS = { fixed: ["ok", "Fixed %"], estimate: ["attention", "Estimate"], round: ["neutral", "At the round"], not_counted: ["required", "Not counted"] };
  const convRows = c.convertibles.map(x => { const [tone, label] = BASIS[x.basis] || ["neutral", x.basis]; return `<tr><td>${esc(x.kind === "safe" ? "SAFE" : "Note")}<div class="mono">${esc(x.id)}</div></td><td>${esc(who[x.investor_id] || x.investor_id)}</td><td class="n">${money(x.amount)}</td><td class="n">${x.cap ? money(x.cap) : ""}</td><td class="n">${x.shares ? n(x.shares) : ""}</td><td><span class="badge ${tone}">${label}</span><div class="muted" style="font-size:12px">${esc(x.basis_text)}${x.remark && x.basis !== "not_counted" ? " " + esc(x.remark) + "." : ""}</div></td></tr>`; });
  const cb = c.convertible_basis || {};
  const convPanel = convRows.length ? `<section class="panel" style="margin-top:20px"><header><h2>SAFEs and notes</h2><span class="muted">Contracts for future shares, counted as converted</span></header>${table([{ label: "Security" }, { label: "Holder" }, { label: "Amount", n: 1 }, { label: "Cap", n: 1 }, { label: "Shares counted", n: 1 }, { label: "How sure" }], convRows, "")}<div class="body muted" style="font-size:13px">${[cb.fixed_shares ? `${n(cb.fixed_shares)} shares from post-money SAFEs (their percentage is fixed)` : "", cb.estimated_shares ? `${n(cb.estimated_shares)} estimated from pre-money caps, final at the round` : "", cb.not_counted ? `${cb.not_counted} with no cap (${money(cb.not_counted_amount)}) not counted until a round prices them` : ""].filter(Boolean).join("; ")}.</div></section>` : "";
  main.innerHTML = controls + `<section class="panel">${body}</section>` + convPanel;
  main.querySelectorAll("[data-view]").forEach(b => b.onclick = () => { state.view = b.dataset.view; render(); });
  $("#pool", main).onchange = e => { state.pool = e.target.checked; render(); };
  main.querySelectorAll("tr.link").forEach(tr => tr.onclick = () => location.hash = tr.dataset.href);
  const search = $("#search", main);
  if (search) search.oninput = () => main.querySelectorAll("tbody tr").forEach(tr => { tr.hidden = !tr.textContent.toLowerCase().includes(search.value.toLowerCase()); });
};

pages.stakeholders = async (main, arg) => {
  main.innerHTML = skeleton(5);
  const [{ stakeholders }, c, vest, terms] = await Promise.all([lists("stakeholders"), api(`/api/companies/${cid()}/captable?${q()}`), api(`/api/companies/${cid()}/vesting?${q()}`), api(`/api/companies/${cid()}/terms`)]);
  const byId = Object.fromEntries(c.stakeholders.map(r => [r.id, r]));
  // Vesting from active grants; stock issued outright has none, so it shows as nothing to vest.
  const vesting = v => {
    if (!v) return `<span class="muted">No vesting</span>`;
    const when = v.cliff_date ? `Cliff on ${dateText(v.cliff_date)}` : v.next_vest_date ? `Next on ${dateText(v.next_vest_date)}` : "Fully vested";
    const end = v.fully_vested_date && v.unvested ? `; all by ${dateText(v.fully_vested_date)}` : "";
    return `${esc(v.schedules.join("; "))}<div class="muted" style="font-size:12px">${when}${end}</div>`;
  };
  const rows = stakeholders.map(s => { const v = vest[s.id]; const t = terms[s.id]; return `<tr class="link" data-href="#/stakeholders/${encodeURIComponent(s.id)}"><td>${esc(s.name)}${t && t.protected ? ` <span class="badge neutral" title="${esc(termsText(t).join("; "))}">Protected</span>` : ""}<div class="muted" style="font-size:12px">${esc(s.type)}${s.email ? ", " + esc(s.email) : ""}</div></td><td class="n">${n(byId[s.id]?.shares ?? 0)}</td><td class="n">${pct(byId[s.id]?.percentage ?? 0)}</td><td class="n">${v ? n(v.vested) : ""}</td><td class="n">${v ? n(v.unvested) : ""}</td><td style="min-width:200px">${vesting(v)}</td><td class="mono">${esc(s.id)}</td></tr>`; });
  main.innerHTML = "";
  main.append(addPanel("People and funds who hold equity", "Add stakeholder", [
    { name: "name", label: "Name", required: true },
    { name: "type", label: "Type", type: "select", required: true, value: stakeholders.length ? "employee" : "founder", options: ["founder", "employee", "advisor", "investor", "board"].map(x => ({ value: x, label: x })) },
    { name: "email", label: "Email", type: "email" },
  ], "Add stakeholder", async v => { await post(`/api/companies/${cid()}/records/stakeholders`, v); toast(`${v.name} added`); location.hash = "#/stakeholders/~new"; render(); }, arg === "~new" || !stakeholders.length));
  const panel = document.createElement("section"); panel.className = "panel"; panel.style.marginTop = "20px";
  panel.innerHTML = table([{ label: "Name" }, { label: "Fully diluted", n: 1 }, { label: "%", n: 1 }, { label: "Vested", n: 1, title: "Vested in their grants on this date" }, { label: "Unvested", n: 1, title: "Still to vest: lost if they leave before it vests" }, { label: "Vesting and cliff" }, { label: "ID" }], rows, "<strong>No stakeholders yet</strong>Add the founders first, then investors and employees.");
  main.append(panel);
  panel.querySelectorAll("tr.link").forEach(tr => tr.onclick = () => location.hash = tr.dataset.href);
};

function vestingChart(g) {
  if (!g.vesting_months) return "";
  const start = new Date(g.vesting_start + "T00:00:00"), W = 600, H = 110, pad = 26;
  const pts = []; for (let m = 0; m <= g.vesting_months; m++) { const vested = m < g.cliff_months ? 0 : Math.floor(g.quantity * m / g.vesting_months); pts.push([m, vested]); }
  const x = m => pad + (W - 2 * pad) * m / g.vesting_months, y = v => H - 18 - (H - 30) * v / g.quantity;
  let d = `M${x(0)},${y(0)}`; pts.forEach(([m, v], i) => { if (i) d += ` H${x(m)} V${y(v)}`; });
  const asOf = new Date(state.asOf + "T00:00:00"); const nowM = (asOf.getFullYear() - start.getFullYear()) * 12 + asOf.getMonth() - start.getMonth();
  const now = nowM >= 0 && nowM <= g.vesting_months ? `<line x1="${x(nowM)}" x2="${x(nowM)}" y1="6" y2="${H - 18}" stroke="var(--attention)" stroke-dasharray="3 3"/><text x="${x(nowM) + 4}" y="14">as of</text>` : "";
  const cliff = g.cliff_months ? `<text x="${x(g.cliff_months)}" y="${H - 4}" text-anchor="middle">cliff</text>` : "";
  return `<svg class="vchart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Vesting over ${g.vesting_months} months"><line x1="${pad}" x2="${W - pad}" y1="${H - 18}" y2="${H - 18}" stroke="var(--line-strong)"/><path d="${d}" fill="none" stroke="var(--accent)" stroke-width="2"/>${now}${cliff}<text x="${pad}" y="${H - 4}">${esc(dateText(g.vesting_start))}</text><text x="${W - pad}" y="${H - 4}" text-anchor="end">${n(g.quantity)} vested</text></svg>`;
}

pages.stakeholder = async (main, id) => {
  main.innerHTML = skeleton(6);
  const d = await api(`/api/companies/${cid()}/stakeholders/${encodeURIComponent(id)}?${q()}`);
  setTitle(d.stakeholder.name);
  recs[`stakeholders:${id}`] = d.stakeholder;
  const r = d.row || {};
  const grants = d.grants.map(g => `<tr><td>${esc(g.type.toUpperCase())}<div class="mono">${esc(g.id)}</div><div class="row" style="flex-wrap:nowrap;gap:6px;margin-top:6px"><button class="btn small" data-approve="${esc(g.id)}">Approval</button>${g.exercisable ? `<button class="btn small" data-act="exercise" data-id="${esc(g.id)}" data-max="${g.exercisable}">Exercise</button>` : ""}${g.status === "active" && g.vested + g.unvested > g.exercised ? `<button class="btn small" data-act="cancel" data-id="${esc(g.id)}">Cancel</button>` : ""}</div></td><td>${dateText(g.grant_date)}<div class="muted" style="font-size:12px">${esc(g.schedule)}${g.cliff_date && g.cliff_date > state.asOf ? `; cliff ${dateText(g.cliff_date)}` : ""}${g.next_vest_date ? `; next ${dateText(g.next_vest_date)}` : ""}</div></td><td class="n">${n(g.quantity)}</td><td class="n">${n(g.vested)}</td><td class="n">${n(g.unvested)}</td><td class="n">${n(g.exercised)}</td><td class="n">${g.exercise_price ? price(g.exercise_price) : ""}</td><td class="n">${g.exercisable ? money(g.cost_to_exercise) : ""}</td><td class="n">${g.value_at_fmv ? money(g.value_at_fmv) : ""}</td><td>${g.board_approval_date ? dateText(g.board_approval_date) : '<span class="badge attention">Missing</span>'}${g.board_consent_document ? ` <a href="/api/companies/${cid()}/documents/${encodeURIComponent(g.board_consent_document)}">consent</a>` : ""}</td><td>${g.accepted_date ? dateText(g.accepted_date) : '<span class="badge neutral">Not yet</span>'}${g.agreement_document ? ` <a href="/api/companies/${cid()}/documents/${encodeURIComponent(g.agreement_document)}">signed</a>` : ""}</td></tr>`);
  const stock = d.stock.map(s => `<tr><td>${esc(s.share_class)}<div class="mono">${esc(s.id)}</div></td><td>${esc(s.certificate)}</td><td>${dateText(s.issue_date)}</td><td class="n">${n(s.quantity)}</td><td class="n">${n(s.held)}</td><td class="n">${price(s.price_per_share)}</td></tr>`);
  const txns = d.transactions.map(t => `<tr><td>${dateText(t.date)}</td><td>${esc(t.kind)}</td><td class="mono">${esc(t.security_id)}</td><td class="n">${n(t.quantity)}</td><td class="n">${t.price_per_share ? price(t.price_per_share) : ""}</td></tr>`);
  main.innerHTML = `<div class="row spread"><p class="lead" style="margin:0">${esc(cap(d.stakeholder.type))}${d.stakeholder.email ? ", " + esc(d.stakeholder.email) : ""}. <a href="#/stakeholders">All stakeholders</a></p><div class="row"><button class="btn" type="button" data-edit="stakeholders:${esc(id)}">Edit</button><button class="btn" type="button" data-del="stakeholders:${esc(id)}">Delete</button><a class="btn" target="_blank" rel="noopener" href="/api/companies/${cid()}/stakeholders/${encodeURIComponent(id)}/statement.html?${q()}">Equity statement</a><button class="btn" type="button" data-ask="${esc(`Summarise ${d.stakeholder.name}'s equity: what they hold, what has vested, what vests next and the cost to exercise.`)}">Ask about ${esc(d.stakeholder.name.split(" ")[0])}</button></div></div>
    <div class="totals"><div><span>Fully diluted</span><strong>${n(r.shares || 0)}</strong></div><div><span>Of the company</span><strong>${pct(r.percentage || 0)}</strong></div><div><span>Outstanding</span><strong>${n(r.issued || 0)}</strong></div><div><span>Vested</span><strong>${n(r.vested || 0)}</strong></div>${d.fmv_per_share ? `<div><span>409A FMV</span><strong>${price(d.fmv_per_share)}</strong></div>` : ""}</div>
    <div class="stack">
    ${termsPanel(d.terms, id)}
    <section class="panel"><header><h2>Grants</h2></header>${table([{ label: "Grant" }, { label: "Granted" }, { label: "Quantity", n: 1 }, { label: "Vested", n: 1 }, { label: "Unvested", n: 1 }, { label: "Exercised", n: 1 }, { label: "Exercise price", n: 1 }, { label: "Cost to exercise", n: 1, title: "Vested, unexercised options x exercise price" }, { label: "Spread at FMV", n: 1, title: "(FMV - exercise price) x exercisable options" }, { label: "Board approval" }, { label: "Accepted" }], grants, "No grants.")}
      ${d.grants.filter(g => g.vesting_months).map(g => `<div class="body"><div class="muted" style="font-size:12px">${esc(g.type.toUpperCase())} ${esc(g.id)}: ${g.cliff_months}-month cliff, ${g.vesting_months} months in all</div>${vestingChart(g)}</div>`).join("")}</section>
    ${stock.length ? `<section class="panel"><header><h2>Stock</h2></header>${table([{ label: "Class" }, { label: "Certificate" }, { label: "Issued" }, { label: "Quantity", n: 1 }, { label: "Held now", n: 1 }, { label: "Price paid", n: 1 }], stock, "")}</section>` : ""}
    ${txns.length ? `<section class="panel"><header><h2>Transactions</h2></header>${table([{ label: "Date" }, { label: "Kind" }, { label: "Security" }, { label: "Quantity", n: 1 }, { label: "Price", n: 1 }], txns, "")}</section>` : ""}
    </div>`;
  main.querySelectorAll("[data-act]").forEach(b => b.onclick = () => transactionDialog(b.dataset.act, b.dataset.id, b.dataset.max));
  main.querySelectorAll("[data-approve]").forEach(b => b.onclick = () => approvalDialog(b.dataset.approve));
  const termsButton = $("#edit-terms", main);
  if (termsButton) termsButton.onclick = () => termsDialog(id, d.stakeholder.name, d.terms);
};

const ANTI_DILUTION = [["none", "None"], ["broad_weighted_average", "Broad-based weighted average"], ["narrow_weighted_average", "Narrow-based weighted average"], ["full_ratchet", "Full ratchet"]];
function termsText(t) {
  if (!t) return [];
  const out = [];
  if (t.pro_rata) out.push("Pro rata: may buy their percentage of a new round");
  if (t.anti_dilution && t.anti_dilution !== "none") out.push(`Anti-dilution: ${(ANTI_DILUTION.find(a => a[0] === t.anti_dilution) || [, t.anti_dilution])[1]}, in a down round`);
  if (t.fixed_percentage) out.push(`Kept at ${t.fixed_percentage}% of fully diluted${t.fixed_until_raised ? ` until ${money(t.fixed_until_raised)} has been raised` : ""}`);
  if (t.lock_up_until) out.push(`Lock-up until ${dateText(t.lock_up_until)}`);
  return out;
}
function termsPanel(t, id) {
  const lines = termsText(t);
  const body = lines.length ? `<ul style="margin:0;padding-left:18px">${lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul>${t.note ? `<div class="muted" style="font-size:12px;margin-top:6px">From: ${esc(t.note)}</div>` : ""}`
    : `<span class="muted">No protection: dilutes equally with everyone else in a new round.</span>`;
  return `<section class="panel"><header><h2>Terms</h2><button class="btn small" type="button" id="edit-terms">Edit terms</button></header><div class="body">${body}</div></section>`;
}
function termsDialog(id, name, t) {
  t = t || {};
  const dlg = document.createElement("dialog");
  dlg.className = "panel"; dlg.style.cssText = "padding:0;max-width:640px;width:calc(100% - 32px);color:var(--text);background:var(--surface)";
  dlg.innerHTML = `<header><h2>Terms for ${esc(name)}</h2><button class="btn small" type="button" data-close>Close</button></header><div class="body"><p class="muted" style="margin-top:0">Holders dilute equally unless their terms protect them. Scenarios apply these.</p></div>`;
  dlg.lastElementChild.append(form([
    { name: "pro_rata", label: "Pro-rata right", type: "select", required: true, value: t.pro_rata ? "true" : "false", options: [{ value: "false", label: "No" }, { value: "true", label: "Yes: may buy their percentage of a new round" }] },
    { name: "anti_dilution", label: "Anti-dilution", type: "select", required: true, value: t.anti_dilution || "none", options: ANTI_DILUTION.map(([value, label]) => ({ value, label })), help: "Applies to their preferred, in a round priced below what they paid" },
    { name: "fixed_percentage", label: "Fixed percentage", type: "number", step: "any", min: 0, value: t.fixed_percentage || "", help: "Kept at this % of fully diluted by top-up shares; leave empty for none" },
    { name: "fixed_until_raised", label: "Until the company has raised", type: "number", step: "any", min: 0, value: t.fixed_until_raised || "", help: "The fixed percentage ends after this much in all; leave empty for no limit" },
    { name: "lock_up_until", label: "Lock-up until", type: "date", value: t.lock_up_until || "" },
    { name: "note", label: "Where the terms come from", value: t.note || "", placeholder: "Seed SPA, section 4" },
  ], "Save terms", async v => {
    const body = { pro_rata: v.pro_rata === "true", anti_dilution: v.anti_dilution, fixed_percentage: v.fixed_percentage ?? 0,
                   fixed_until_raised: v.fixed_until_raised ?? 0, lock_up_until: v.lock_up_until ?? "", note: v.note ?? "" };
    await post(`/api/companies/${cid()}/stakeholders/${encodeURIComponent(id)}/terms`, body); dlg.close(); toast("Terms saved"); render();
  }));
  dlg.querySelector("[data-close]").onclick = () => dlg.close();
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg); dlg.showModal();
}

function approvalDialog(grantId) {
  const dlg = document.createElement("dialog");
  dlg.className = "panel"; dlg.style.cssText = "padding:0;max-width:560px;width:calc(100% - 32px);color:var(--text);background:var(--surface)";
  dlg.innerHTML = `<header><h2>Approval and acceptance</h2><button class="btn small" type="button" data-close>Close</button></header><div class="body"><form class="f" id="apform">
    <div class="field"><label for="ap-board">Board approval date</label><input id="ap-board" name="board_approval_date" type="date"></div>
    <div class="field"><label for="ap-consent">Board consent (PDF)</label><input id="ap-consent" name="board_consent" type="file"></div>
    <div class="field"><label for="ap-acc">Accepted by the holder on</label><input id="ap-acc" name="accepted_date" type="date"></div>
    <div class="field"><label for="ap-agr">Signed agreement (PDF)</label><input id="ap-agr" name="agreement" type="file"></div>
    <div class="actions"><button class="btn primary" type="submit">Save</button><span class="muted">Empty fields keep what is recorded. Files are kept in the cap table's folder on this computer.</span></div></form></div>`;
  dlg.querySelector("[data-close]").onclick = () => dlg.close();
  dlg.querySelector("#apform").onsubmit = async e => {
    e.preventDefault();
    try { await api(`/api/companies/${cid()}/grants/${encodeURIComponent(grantId)}/approval`, { method: "POST", body: new FormData(e.target) }); dlg.close(); toast("Saved"); render(); }
    catch (err) { e.target.insertAdjacentHTML("afterbegin", `<div class="formerr" role="alert">${esc(err.message)}</div>`); }
  };
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg); dlg.showModal();
}

function transactionDialog(kind, securityId, max) {
  const dlg = document.createElement("dialog");
  dlg.className = "panel"; dlg.style.cssText = "padding:0;max-width:560px;width:calc(100% - 32px);color:var(--text);background:var(--surface)";
  dlg.innerHTML = `<header><h2>${kind === "exercise" ? "Exercise options" : "Cancel what is left of the grant"}</h2><button class="btn small" type="button" data-close>Close</button></header><div class="body"></div>`;
  const fields = kind === "exercise"
    ? [{ name: "quantity", label: "Quantity", type: "number", min: 1, required: true, value: max, help: `Up to ${n(max)} vested and not yet exercised` }, { name: "on", label: "Exercise date", type: "date", required: true, value: state.asOf }]
    : [{ name: "quantity", label: "Quantity", type: "number", min: 0, help: "Leave empty to cancel everything left; vesting stops on the date" }, { name: "on", label: "Date", type: "date", required: true, value: state.asOf }, { name: "note", label: "Reason" }];
  dlg.lastElementChild.append(form(fields, kind === "exercise" ? "Record exercise" : "Record cancellation", async v => {
    await post(`/api/companies/${cid()}/transactions`, { kind, ...(kind === "exercise" ? { grant_id: securityId } : { security_id: securityId }), ...v });
    dlg.close(); toast(kind === "exercise" ? "Exercise recorded" : "Cancellation recorded"); render();
  }));
  dlg.querySelector("[data-close]").onclick = () => dlg.close();
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg); dlg.showModal();
}

pages.securities = async (main, tab = "grants") => {
  main.innerHTML = skeleton(5);
  const l = await lists("stakeholders", "share-classes", "plans", "rounds", "valuations", "grants", "issuances", "safes", "notes", "transactions");
  const names = Object.fromEntries(l.stakeholders.map(s => [s.id, s.name]));
  const classes = Object.fromEntries(l["share-classes"].map(s => [s.id, s.name]));
  const latest = [...l.valuations].filter(v => v.date <= state.asOf).sort((a, b) => a.date < b.date ? -1 : 1).pop();
  const tabs = [["grants", "Options and awards"], ["stock", "Stock"], ["convertibles", "SAFEs and notes"], ["transactions", "Transactions"]];
  main.innerHTML = `<nav class="tabs">${tabs.map(([k, label]) => `<a href="#/securities/${k}"${k === tab ? ' aria-current="page"' : ""}>${label}</a>`).join("")}</nav><div class="stack" id="sec"></div>`;
  const sec = $("#sec", main);
  const people = opts(l.stakeholders, s => `${s.name} (${s.type})`);
  const needSetup = !l.stakeholders.length || !l["share-classes"].length;
  if (needSetup) { sec.innerHTML = `<div class="panel empty"><strong>Add stakeholders and share classes first</strong>Securities need a holder and a class. <a href="#/stakeholders">Stakeholders</a>, <a href="#/settings">share classes</a>.</div>`; return; }
  const done = label => async () => { toast(label); render(); };
  if (tab === "grants") {
    sec.append(addPanel("Grant options, RSUs or restricted stock", "New grant", [
      { name: "stakeholder_id", label: "Stakeholder", type: "select", required: true, options: people },
      { name: "share_class_id", label: "Share class", type: "select", required: true, options: opts(l["share-classes"], c => `${c.name} (${c.type})`), link: { href: "#/settings/class", label: "Add a share class" } },
      { name: "grant_type", label: "Type", type: "select", required: true, value: "iso", options: [["iso", "ISO"], ["nso", "NSO"], ["rsu", "RSU"], ["rsa", "RSA"], ["sar", "SAR"]].map(([value, label]) => ({ value, label })) },
      { name: "quantity", label: "Quantity", type: "number", min: 1, required: true },
      { name: "exercise_price", label: "Exercise price", type: "number", step: "any", min: 0, value: latest ? latest.fmv_per_share : "", help: latest ? `From the 409A of ${dateText(latest.date)}` : "No 409A recorded; options need one" },
      { name: "grant_date", label: "Grant date", type: "date", required: true, value: state.asOf },
      { name: "plan_id", label: "Equity plan", type: "select", options: opts(l.plans, p => `${p.name} (${n(p.available)} left)`), help: "The pool the grant draws from" },
      { name: "vesting", label: "Vesting", type: "select", required: true, value: "4y1c", options: [["4y1c", "4 years, 1-year cliff"], ["4y", "4 years, no cliff"], ["immediate", "Vested when granted"]].map(([value, label]) => ({ value, label })) },
      { name: "board_approval_date", label: "Board approval date", type: "date", help: "Checks flag grants without one" },
      { name: "expiration_date", label: "Expires", type: "date" },
    ], "Issue grant", async v => { await post(`/api/companies/${cid()}/records/grants`, v); await done("Grant issued")(); }));
    const rows = l.grants.map(g => `<tr class="link" data-href="#/stakeholders/${encodeURIComponent(g.stakeholder_id)}"><td>${esc(names[g.stakeholder_id] || g.stakeholder_id)}</td><td>${esc(String(g.grant_type).toUpperCase())}</td><td>${esc(classes[g.share_class_id] || "")}</td><td class="n">${n(g.quantity)}</td><td class="n">${g.exercise_price ? price(g.exercise_price) : ""}</td><td>${dateText(g.grant_date)}</td><td>${g.board_approval_date ? dateText(g.board_approval_date) : '<span class="badge attention">Missing</span>'}</td><td class="mono">${esc(g.id)}</td>${rowActions("grants", g, false)}</tr>`);
    const p = document.createElement("section"); p.className = "panel";
    p.innerHTML = table([{ label: "Holder" }, { label: "Type" }, { label: "Class" }, { label: "Quantity", n: 1 }, { label: "Exercise price", n: 1 }, { label: "Granted" }, { label: "Board approval" }, { label: "ID" }, { label: "" }], rows, "<strong>No grants yet</strong>Use New grant above.");
    sec.append(p); p.querySelectorAll("tr.link").forEach(tr => tr.onclick = () => location.hash = tr.dataset.href);
  } else if (tab === "stock") {
    sec.append(addPanel("Issue stock with the price paid", "Issue stock", [
      { name: "stakeholder_id", label: "Stakeholder", type: "select", required: true, options: people },
      { name: "share_class_id", label: "Share class", type: "select", required: true, options: opts(l["share-classes"].filter(c => ["common", "preferred", "rsa"].includes(c.type)), c => `${c.name} (${c.type})`), link: { href: "#/settings/class", label: "Add a share class" } },
      { name: "quantity", label: "Quantity", type: "number", min: 1, required: true },
      { name: "price_per_share", label: "Price per share", type: "number", step: "any", min: 0, help: "Defaults to the round's price" },
      { name: "issue_date", label: "Issue date", type: "date", help: "Defaults to the round's close date, else today" },
      { name: "round_id", label: "Round", type: "select", options: opts(l.rounds) },
      { name: "certificate", label: "Certificate", placeholder: "CS-1" },
      { name: "board_approval_date", label: "Board approval date", type: "date" },
    ], "Issue stock", async v => { await post(`/api/companies/${cid()}/records/issuances`, v); await done("Stock issued")(); }));
    const rows = l.issuances.map(s => `<tr><td>${esc(names[s.stakeholder_id] || s.stakeholder_id)}</td><td>${esc(classes[s.share_class_id] || "")}</td><td>${esc(s.certificate)}</td><td class="n">${n(s.quantity)}</td><td class="n">${price(s.price_per_share)}</td><td class="n">${money(s.quantity * s.price_per_share)}</td><td>${dateText(s.issue_date)}</td><td class="mono">${esc(s.id)}</td>${rowActions("issuances", s, false)}</tr>`);
    const p = document.createElement("section"); p.className = "panel";
    p.innerHTML = table([{ label: "Holder" }, { label: "Class" }, { label: "Certificate" }, { label: "Quantity", n: 1 }, { label: "Price", n: 1 }, { label: "Paid", n: 1 }, { label: "Issued" }, { label: "ID" }, { label: "" }], rows, "<strong>No stock issued</strong>Founder common and each round's preferred go here.");
    sec.append(p);
  } else if (tab === "convertibles") {
    const investors = people;
    sec.append(addPanel("Record a SAFE", "Add SAFE", [
      { name: "investor_id", label: "Investor", type: "select", required: true, options: investors },
      { name: "amount", label: "Amount", type: "number", step: "any", min: 0, required: true },
      { name: "cap", label: "Valuation cap", type: "number", step: "any", min: 0 },
      { name: "discount", label: "Discount", type: "number", step: "any", min: 0, help: "A fraction: 0.2 for 20%" },
      { name: "type", label: "Type", type: "select", required: true, value: "post_money", options: [{ value: "post_money", label: "Post-money" }, { value: "pre_money", label: "Pre-money" }] },
      { name: "safe_date", label: "Date", type: "date", value: state.asOf },
    ], "Add SAFE", async v => { await post(`/api/companies/${cid()}/records/safes`, v); await done("SAFE added")(); }));
    sec.append(addPanel("Record a convertible note", "Add note", [
      { name: "investor_id", label: "Investor", type: "select", required: true, options: investors },
      { name: "principal", label: "Principal", type: "number", step: "any", min: 0, required: true },
      { name: "interest_rate", label: "Interest rate", type: "number", step: "any", min: 0, help: "Simple, annual, a fraction: 0.08 for 8%" },
      { name: "issue_date", label: "Issue date", type: "date", value: state.asOf, help: "Interest accrues from this date" },
      { name: "maturity_date", label: "Maturity date", type: "date" },
      { name: "cap", label: "Conversion cap", type: "number", step: "any", min: 0 },
      { name: "discount", label: "Discount", type: "number", step: "any", min: 0, help: "A fraction: 0.2 for 20%" },
    ], "Add note", async v => { await post(`/api/companies/${cid()}/records/notes`, v); await done("Note added")(); }));
    const rows = l.safes.map(s => `<tr><td>SAFE</td><td>${esc(names[s.investor_id] || s.investor_id)}</td><td class="n">${money(s.amount)}</td><td class="n">${money(s.cap)}</td><td class="n">${s.discount ? (s.discount * 100).toFixed(1) + "%" : ""}</td><td>${dateText(s.date)}</td><td>${esc(s.status)}</td>${rowActions("safes", s, false)}</tr>`)
      .concat(l.notes.map(x => `<tr><td>Note</td><td>${esc(names[x.investor_id] || x.investor_id)}</td><td class="n">${money(x.principal)}</td><td class="n">${money(x.conversion_cap)}</td><td class="n">${x.conversion_discount ? (x.conversion_discount * 100).toFixed(1) + "%" : ""}</td><td>${dateText(x.issue_date)}</td><td>${esc(x.status)}</td>${rowActions("notes", x, false)}</tr>`));
    const p = document.createElement("section"); p.className = "panel";
    p.innerHTML = table([{ label: "Kind" }, { label: "Investor" }, { label: "Amount", n: 1 }, { label: "Cap", n: 1 }, { label: "Discount", n: 1 }, { label: "Date" }, { label: "Status" }, { label: "" }], rows, "<strong>No SAFEs or notes</strong>They convert at their cap and discount on the cap table.");
    sec.append(p);
  } else {
    const securities = l.grants.map(g => ({ value: g.id, label: `${names[g.stakeholder_id] || ""}: ${String(g.grant_type).toUpperCase()} ${n(g.quantity)} (${g.id})` }))
      .concat(l.issuances.map(s => ({ value: s.id, label: `${names[s.stakeholder_id] || ""}: ${classes[s.share_class_id] || "stock"} ${n(s.quantity)} (${s.id})` })));
    sec.append(addPanel("Record a repurchase or transfer", "Record", [
      { name: "kind", label: "Kind", type: "select", required: true, value: "transfer", options: [["transfer", "Transfer issued stock"], ["repurchase", "Repurchase"], ["cancel", "Cancel"], ["expire", "Options expired"], ["exercise", "Exercise options"]].map(([value, label]) => ({ value, label })) },
      { name: "security_id", label: "Security", type: "select", required: true, options: securities },
      { name: "quantity", label: "Quantity", type: "number", min: 0, help: "Cancel and expire: empty means everything left" },
      { name: "on", label: "Date", type: "date", required: true, value: state.asOf },
      { name: "price_per_share", label: "Price per share", type: "number", step: "any", min: 0 },
      { name: "to_stakeholder_id", label: "Transfer to", type: "select", options: people },
    ], "Record", async v => {
      const body = { kind: v.kind, on: v.on, quantity: v.quantity };
      if (v.kind === "exercise") body.grant_id = v.security_id; else if (v.kind === "transfer") { body.issuance_id = v.security_id; body.to_stakeholder_id = v.to_stakeholder_id; } else body.security_id = v.security_id;
      if ((v.kind === "repurchase" || v.kind === "transfer") && v.price_per_share !== undefined) body.price_per_share = v.price_per_share;
      if (body.quantity === undefined) delete body.quantity;
      await post(`/api/companies/${cid()}/transactions`, body); await done("Transaction recorded")();
    }));
    const rows = [...l.transactions].reverse().map(t => `<tr><td>${dateText(t.date)}</td><td>${esc(t.kind)}</td><td class="mono">${esc(t.security_id)}</td><td class="n">${n(t.quantity)}</td><td class="n">${t.price_per_share ? price(t.price_per_share) : ""}</td><td>${esc(names[t.from_stakeholder_id] || "")}</td><td>${esc(names[t.to_stakeholder_id] || "")}</td></tr>`);
    const p = document.createElement("section"); p.className = "panel";
    p.innerHTML = table([{ label: "Date" }, { label: "Kind" }, { label: "Security" }, { label: "Quantity", n: 1 }, { label: "Price", n: 1 }, { label: "From" }, { label: "To" }], rows, "<strong>No transactions</strong>Exercises, cancellations, repurchases and transfers are listed here, latest first.");
    sec.append(p);
  }
};

pages.issue = async (main, draftId) => {
  main.innerHTML = skeleton(4);
  if (draftId) return draftEditor(main, draftId);
  const [drafts, l] = await Promise.all([api(`/api/companies/${cid()}/drafts`), lists("plans")]);
  main.innerHTML = `<p class="lead">Put grants in a draft, check them, look at what they do to the plan and to each holder, then issue them together. Nothing in a draft is on the cap table until it is issued.</p>`;
  main.append(addPanel("Drafts", "New draft", [
    { name: "name", label: "Name", placeholder: "Engineering hires, July" },
    { name: "plan_id", label: "Equity plan", type: "select", options: opts(l.plans, p => `${p.name} (${n(p.available)} left)`) },
  ], "Create draft", async v => { const d = await post(`/api/companies/${cid()}/drafts`, v); location.hash = `#/issue/${d.id}`; }));
  const rows = drafts.map(d => `<tr class="link" data-href="#/issue/${encodeURIComponent(d.id)}"><td>${esc(d.name)}</td><td>${d.status === "issued" ? '<span class="badge ok">Issued</span>' : '<span class="badge neutral">In progress</span>'}</td><td class="n">${n(d.rows.length)}</td><td>${esc((l.plans.find(p => p.id === d.plan_id) || {}).name || "")}</td><td>${esc(String(d.updated_at).replace("T", " ").slice(0, 16))}</td>${d.status === "in_progress" ? rowActions("drafts", d, false) : "<td></td>"}</tr>`);
  const panel = document.createElement("section"); panel.className = "panel"; panel.style.marginTop = "20px";
  panel.innerHTML = table([{ label: "Draft" }, { label: "Status" }, { label: "Grants", n: 1 }, { label: "Plan" }, { label: "Last changed" }, { label: "" }], rows, "<strong>No drafts yet</strong>Start one with New draft.");
  main.append(panel);
  panel.querySelectorAll("tr.link").forEach(tr => tr.onclick = () => location.hash = tr.dataset.href);
};

async function draftEditor(main, draftId) {
  const [draft, l] = await Promise.all([api(`/api/companies/${cid()}/drafts/${encodeURIComponent(draftId)}`), lists("stakeholders", "share-classes", "plans", "valuations")]);
  setTitle(draft.name);
  const issued = draft.status === "issued";
  const latest = [...l.valuations].sort((a, b) => a.date < b.date ? -1 : 1).pop();
  const awardClasses = l["share-classes"].filter(c => c.type !== "preferred");
  const blank = () => ({ grant_type: "iso", vesting: "4y1c", grant_date: state.asOf, exercise_price: latest ? latest.fmv_per_share : "", share_class_id: (awardClasses.find(c => c.type === "option") || awardClasses[0] || {}).id || "" });
  let rows = draft.rows.length ? draft.rows.map(r => ({ ...r })) : [blank()];
  let result = null;
  const sel = (name, value, options) => `<select data-f="${name}" aria-label="${name}"${issued ? " disabled" : ""}><option value=""></option>${value && !options.some(o => String(o.value) === String(value)) ? `<option value="${esc(value)}" selected>${esc(value)} (not found)</option>` : ""}${options.map(o => `<option value="${esc(o.value)}"${String(o.value) === String(value ?? "") ? " selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
  const inp = (name, value, type = "text", cls = "") => `<input data-f="${name}" aria-label="${name}" type="${type}" class="${cls}" value="${esc(value ?? "")}"${type === "number" ? ' step="any" min="0"' : ""}${issued ? " disabled" : ""}>`;
  const types = [["iso", "ISO"], ["nso", "NSO"], ["rsu", "RSU"], ["rsa", "RSA"], ["sar", "SAR"]].map(([value, label]) => ({ value, label }));
  const vest = [["4y1c", "4y, 1y cliff"], ["4y", "4y, no cliff"], ["immediate", "Vested"]].map(([value, label]) => ({ value, label }));
  const plan = l.plans.find(p => p.id === draft.plan_id);
  main.innerHTML = `<p class="lead">${plan ? `Drawn from ${esc(plan.name)} (${n(plan.available)} available). ` : "Not drawn from a plan. "}${latest ? `Exercise prices default to the 409A of ${dateText(latest.date)} (${price(latest.fmv_per_share)}).` : "No 409A recorded: option grants need one."} <a href="#/issue">All drafts</a></p>
    <div class="row spread" style="margin-bottom:12px">
      <div class="row">${issued ? '<span class="badge ok">Issued</span>' : `<button class="btn" id="add">Add row</button><button class="btn" id="paste">Paste from a spreadsheet</button><button class="btn" id="upload">Upload agreement</button><button class="btn" id="save">Save</button>`}</div>
      <div class="row">${issued ? "" : `<button class="btn" id="check">Check for errors</button><button class="btn primary" id="issue" disabled>Issue grants</button>`}</div>
    </div>
    <div class="panel" id="docbox" hidden style="margin-bottom:12px"><div class="body"><div class="row"><input id="docfile" type="file" accept=".docx,.pdf,.txt" aria-label="Grant agreement"><label class="row muted" style="gap:6px"><input type="checkbox" id="docai"> Also ask the configured model</label><button class="btn" id="docread">Read</button><button class="btn" id="docclose">Close</button></div><p class="muted" style="margin:8px 0 0;font-size:13px">Rules read the document on this computer. The model, if ticked, gets the text with the names of existing stakeholders replaced by labels; other names in it are sent as written, and with Ollama nothing leaves this computer. Every value shows the words it came from; nothing is issued until you issue the draft.</p><div id="docout"></div></div></div>
    <div class="panel" id="pastebox" hidden><div class="body"><label for="pastetext" class="muted" style="display:block;margin-bottom:6px">Paste rows with a header row (CSV or straight from Excel). Columns: Stakeholder, Class, Type, Quantity, Price, Grant date, Vesting, Board approval. Names are matched to stakeholders and classes.</label><textarea id="pastetext"></textarea><div class="row" style="margin-top:8px"><button class="btn primary" id="pasteok">Replace rows</button><button class="btn" id="pastecancel">Cancel</button></div></div></div>
    <div class="stack" style="margin-top:12px"><section class="panel"><div class="tablewrap"><table class="grid"><thead><tr><th>Stakeholder <span class="req" style="color:var(--required)">*</span></th><th>Class <span style="color:var(--required)">*</span></th><th>Type</th><th class="n">Quantity <span style="color:var(--required)">*</span></th><th class="n">Exercise price</th><th>Grant date</th><th>Vesting</th><th>Board approval</th><th></th></tr></thead><tbody id="gridrows"></tbody></table></div></section>
    <section class="panel" style="max-width:560px"><header><h2>Impact</h2></header><div class="body" id="impact"><span class="muted">Check the draft to see the plan, fully diluted shares and each holder before and after.</span></div></section></div>`;
  const body = $("#gridrows", main);
  const draw = () => {
    body.innerHTML = rows.map((r, i) => {
      const res = result && result.rows[i];
      const msgs = res ? res.errors.map(e => `<span class="e">${esc(e)}</span>`).join("") + res.warnings.map(w => `<span class="w">${esc(w)}</span>`).join("") : "";
      return `<tr data-i="${i}"${msgs ? ' class="has-msg"' : ""}><td>${sel("stakeholder_id", r.stakeholder_id, opts(l.stakeholders))}</td><td>${sel("share_class_id", r.share_class_id, opts(awardClasses))}</td><td>${sel("grant_type", r.grant_type || "iso", types)}</td><td>${inp("quantity", r.quantity, "number", "qty")}</td><td>${inp("exercise_price", r.exercise_price, "number", "price")}</td><td>${inp("grant_date", r.grant_date, "date")}</td><td>${sel("vesting", r.vesting || "4y1c", vest)}</td><td>${inp("board_approval_date", r.board_approval_date, "date")}</td><td>${issued ? (r.grant_id ? `<span class="mono">${esc(r.grant_id)}</span>` : "") : `<button class="btn small" data-del="${i}" aria-label="Remove row ${i + 1}">Remove</button>`}</td></tr>${msgs ? `<tr class="msg"><td colspan="9">Row ${i + 1}: ${msgs}</td></tr>` : ""}`;
    }).join("");
    body.querySelectorAll("[data-f]").forEach(el => el.onchange = () => {
      const r = rows[+el.closest("tr").dataset.i]; const v = el.value;
      if (v === "") delete r[el.dataset.f]; else r[el.dataset.f] = el.type === "number" ? Number(v) : v;
      result = null; const b = $("#issue"); if (b) b.disabled = true;
    });
    body.querySelectorAll("[data-del]").forEach(b => b.onclick = () => { rows.splice(+b.dataset.del, 1); result = null; draw(); });
  };
  const showImpact = r => {
    const im = r.impact, rowsOk = r.ok;
    $("#impact").innerHTML = `<div class="impact"><p style="margin:0 0 8px">${rowsOk ? `<span class="badge ok">No errors</span>${r.warnings ? ` <span class="badge attention">${r.warnings} warning${r.warnings > 1 ? "s" : ""}</span>` : ""}` : `<span class="badge required">${r.errors} error${r.errors > 1 ? "s" : ""}</span>`}</p>
      <div><span>Fully diluted</span><span>${n(im.fully_diluted_before)} &rarr; ${n(im.fully_diluted_after)}</span></div>
      ${im.pools.map(p => `<div><span>${esc(p.name)} available</span><span>${n(p.available_before)} &rarr; ${n(p.available_after)}</span></div>`).join("")}
      <hr style="border:0;border-top:1px solid var(--line);width:100%">
      ${im.holders.slice(0, 8).map(h => `<div><span>${esc(h.name)}</span><span>${pct(h.percentage_before)} &rarr; ${pct(h.percentage_after)}</span></div>`).join("")}</div>`;
  };
  const save = async () => { const d = await post(`/api/companies/${cid()}/drafts/${encodeURIComponent(draftId)}/rows`, { rows }); rows = d.rows; return d; };
  draw();
  if (issued) return;
  $("#add").onclick = () => { rows.push(blank()); result = null; draw(); };
  $("#save").onclick = async () => { try { await save(); result = null; draw(); toast("Draft saved"); } catch (e) { toast(e.message); } };
  $("#paste").onclick = () => { $("#pastebox").hidden = false; $("#pastetext").focus(); };
  $("#upload").onclick = () => { $("#docbox").hidden = false; $("#docfile").focus(); };
  $("#docclose").onclick = () => { $("#docbox").hidden = true; };
  $("#docread").onclick = async () => {
    const file = $("#docfile").files[0]; if (!file) { toast("Choose the agreement first"); return; }
    const fd = new FormData(); fd.append("file", file); fd.append("use_model", $("#docai").checked ? "true" : "false");
    try {
      const p = await api(`/api/companies/${cid()}/agreements/propose`, { method: "POST", body: fd });
      const labels = { stakeholder: "Stakeholder", share_class: "Class", grant_type: "Type", quantity: "Quantity", exercise_price: "Exercise price", grant_date: "Grant date", vesting: "Vesting", cliff_months: "Cliff months", vesting_months: "Vesting months", board_approval_date: "Board approval", expiration_date: "Expires" };
      const fieldRows = Object.entries(p.fields).map(([k, f]) => `<tr><td>${esc(labels[k] || k)}</td><td><strong>${esc(f.value)}</strong></td><td>${f.by === "AI proposal" ? '<span class="badge attention">AI proposal</span>' : f.by === "company" ? '<span class="badge neutral">The company</span>' : '<span class="badge neutral">Document</span>'}</td><td class="muted">${f.by === "company" ? esc(f.source) : `"${esc(f.source)}"`}</td></tr>`);
      $("#docout").innerHTML = `<div style="margin-top:12px">${table([{ label: "Field" }, { label: "Value" }, { label: "From" }, { label: "Words in the document" }], fieldRows, "Nothing found.")}</div>${[...p.notes, ...(p.model_error ? [p.model_error] : []), ...(p.missing.length ? [`Not found: ${p.missing.join(", ")}`] : [])].map(x => `<p class="muted" style="margin:6px 0 0">${esc(x)}</p>`).join("")}<div class="row" style="margin-top:10px"><button class="btn primary" id="docadd">Add to draft</button></div>`;
      $("#docadd").onclick = () => {
        const r = { ...blank(), ...p.row }; const name = r.stakeholder; delete r.stakeholder;
        if (name) { const match = l.stakeholders.find(s => s.name.toLowerCase() === String(name).toLowerCase()); r.stakeholder_id = match ? match.id : name; }
        rows.push(r); result = null; draw(); $("#docbox").hidden = true; toast("Added to the draft; check it, then save");
      };
    } catch (e) { $("#docout").innerHTML = `<div class="formerr" role="alert" style="margin-top:10px">${esc(e.message)}</div>`; }
  };
  $("#pastecancel").onclick = () => { $("#pastebox").hidden = true; };
  $("#pasteok").onclick = async () => {
    try { const d = await post(`/api/companies/${cid()}/drafts/${encodeURIComponent(draftId)}/rows`, { csv: $("#pastetext").value }); rows = d.rows; result = null; $("#pastebox").hidden = true; draw(); toast(`${d.rows.length} rows loaded`); }
    catch (e) { toast(e.message); }
  };
  $("#check").onclick = async e => {
    e.target.disabled = true;
    try { await save(); result = await post(`/api/companies/${cid()}/drafts/${encodeURIComponent(draftId)}/check`, {}); draw(); showImpact(result); $("#issue").disabled = !result.ok; $("#issue").textContent = `Issue ${rows.length} grant${rows.length > 1 ? "s" : ""}`; }
    catch (err) { toast(err.message); } finally { e.target.disabled = false; }
  };
  $("#issue").onclick = async e => {
    if (!confirm(`Issue ${rows.length} grant${rows.length > 1 ? "s" : ""}? They go on the cap table and the draft can no longer be changed.`)) return;
    e.target.disabled = true;
    try { const r = await post(`/api/companies/${cid()}/drafts/${encodeURIComponent(draftId)}/issue`, {}); toast(`Issued ${r.issued.length} grant${r.issued.length > 1 ? "s" : ""}`); render(); }
    catch (err) { toast(err.message); e.target.disabled = false; }
  };
}

pages.import = async main => {
  main.innerHTML = `<p class="lead">Load an existing cap table from a workbook: one sheet per kind of record (classes, stakeholders, plans, valuations, rounds, stock, grants, SAFEs, notes), with rows referring to each other by name. Preview first: nothing is saved until every row passes, and then everything is saved at once.</p>
    <div class="stack"><section class="panel"><div class="body"><form class="f" id="impform">
      <div class="field"><label for="impfile">Workbook (.xlsx) or one sheet (.csv) <span class="req">*</span></label><input id="impfile" name="file" type="file" accept=".xlsx,.csv" required></div>
      <div class="field"><label for="impsheet">For a .csv, which sheet</label><select id="impsheet" name="sheet"><option value=""></option>${["Share classes", "Stakeholders", "Equity plans", "Valuations", "Rounds", "Stock", "Grants", "SAFEs", "Notes"].map(x => `<option>${x}</option>`).join("")}</select></div>
      <div class="actions"><button class="btn" type="submit">Preview</button><button class="btn primary" type="button" id="impgo" disabled>Import</button><a class="btn" href="/api/import/template.xlsx">Download the template</a></div>
    </form></div></section><div id="impout"></div>
    <section class="panel"><header><h2>Open Cap Table Format (OCF 1.2.0)</h2><a class="btn small" href="/api/companies/${cid()}/ocf.zip">Export this company</a></header>
      <div class="body"><p class="muted" style="margin:0 0 10px">Move a cap table between tools. Export writes every record and transaction; import reads an OCF .zip into this company after a preview.</p>
      <div class="row"><input id="ocffile" type="file" accept=".zip,.json" aria-label="OCF package"><button class="btn" id="ocfprev">Preview</button><button class="btn primary" id="ocfgo" disabled>Import</button></div><div id="ocfout" style="margin-top:12px"></div></div></section></div>`;
  const ocfSend = async commit => {
    const f = $("#ocffile").files[0]; if (!f) { toast("Choose an OCF .zip first"); return null; }
    const fd = new FormData(); fd.append("file", f); fd.append("commit", commit ? "true" : "false");
    return api(`/api/companies/${cid()}/ocf-import`, { method: "POST", body: fd });
  };
  const ocfShow = r => { $("#ocfout").innerHTML = `<p style="margin:0 0 6px">${r.ok ? `<span class="badge ok">${r.imported ? "Imported" : "Ready to import"}</span>` : `<span class="badge required">${r.problems.length} problem${r.problems.length > 1 ? "s" : ""}, nothing saved</span>`} OCF ${esc(r.ocf_version || "")}${r.issuer ? `, issuer ${esc(r.issuer)}` : ""}</p><div class="muted">${Object.entries(r.added).map(([k, v]) => `${esc(k)}: ${n(v)}`).join(", ")}</div>${r.problems.map(p => `<span style="color:var(--required);display:block">${esc(p)}</span>`).join("")}`; };
  $("#ocfprev").onclick = async () => { try { const r = await ocfSend(false); if (r) { ocfShow(r); $("#ocfgo").disabled = !r.ok; } } catch (e) { $("#ocfout").innerHTML = `<div class="formerr" role="alert">${esc(e.message)}</div>`; } };
  $("#ocfgo").onclick = async () => { if (!confirm("Import this OCF package into the cap table?")) return; try { const r = await ocfSend(true); ocfShow(r); $("#ocfgo").disabled = true; if (r.imported) toast("Imported"); } catch (e) { toast(e.message); } };
  const send = async commit => {
    const f = $("#impfile").files[0]; if (!f) { toast("Choose a file first"); return null; }
    const fd = new FormData(); fd.append("file", f); fd.append("sheet", $("#impsheet").value); fd.append("commit", commit ? "true" : "false");
    return api(`/api/companies/${cid()}/import`, { method: "POST", body: fd });
  };
  const show = r => {
    const rows = r.sheets.map(s => `<tr><td>${esc(s.sheet)}</td><td class="n">${n(s.rows)}</td><td class="n">${n(s.added)}</td><td>${s.problems.map(p => `<span style="color:var(--required);display:block">Row ${p.row}: ${p.errors.map(esc).join("; ")}</span>`).join("") || '<span class="badge ok">OK</span>'}</td></tr>`);
    const res = r.result ? `<div class="totals" style="margin:14px 16px"><div><span>Outstanding</span><strong>${n(r.result.outstanding)}</strong></div><div><span>Fully diluted</span><strong>${n(r.result.fully_diluted)}</strong></div><div><span>Holders</span><strong>${n(r.result.stakeholders)}</strong></div></div>` : "";
    $("#impout").innerHTML = `<section class="panel"><header><h2>${r.imported ? "Imported" : "Preview"}</h2>${r.ok ? `<span class="badge ok">${r.imported ? "Saved" : "No errors"}</span>` : `<span class="badge required">${r.errors} error${r.errors > 1 ? "s" : ""}, nothing saved</span>`}</header>${table([{ label: "Sheet" }, { label: "Rows", n: 1 }, { label: r.imported ? "Added" : "Would add", n: 1 }, { label: "Problems" }], rows, "No known sheets.")}${r.unknown_sheets.length ? `<div class="body muted">Not read (unknown sheet names): ${r.unknown_sheets.map(esc).join(", ")}</div>` : ""}${res}</section>`;
  };
  $("#impform").onsubmit = async e => { e.preventDefault(); try { const r = await send(false); if (r) { show(r); $("#impgo").disabled = !r.ok; } } catch (err) { $("#impout").innerHTML = `<div class="formerr" role="alert">${esc(err.message)}</div>`; } };
  $("#impgo").onclick = async () => {
    if (!confirm("Import these records into the cap table?")) return;
    try { const r = await send(true); show(r); $("#impgo").disabled = true; if (r.imported) toast("Imported"); } catch (err) { toast(err.message); }
  };
};

pages.compliance = async main => {
  main.innerHTML = skeleton(5);
  const c = await api(`/api/companies/${cid()}/compliance?${q()}`);
  const v = c.valuation, r = c.rule_701, best = r.largest_12_months, f = c.form_3921;
  const badge = (level, text) => `<span class="badge ${level}">${esc(text)}</span>`;
  const vBadge = { current: badge("ok", "Current"), due: badge("attention", "Due soon"), stale: badge("required", "Stale"), missing: badge("neutral", "None") }[v.status];
  const isoRows = c.iso_limit.map(row => `<tr><td>${esc(row.name)}</td><td class="n">${row.year}</td><td class="n">${money(row.value)}</td><td class="n">${row.excess_shares ? n(row.excess_shares) : ""}</td><td class="n">${row.excess_value ? money(row.excess_value) : ""}</td><td>${row.over ? badge("attention", "Over") : badge("ok", "Within")}${row.missing_fmv ? " " + badge("required", "No 409A at grant") : ""}</td></tr>`);
  const f3921 = f.rows.map(x => `<tr><td>${esc(x.employee)}</td><td>${dateText(x.box1_grant_date)}</td><td>${dateText(x.box2_exercise_date)}</td><td class="n">${price(x.box3_exercise_price)}</td><td class="n">${x.box4_fmv_on_exercise !== null ? price(x.box4_fmv_on_exercise) : badge("required", "No 409A")}</td><td class="n">${n(x.box5_shares)}</td></tr>`);
  main.innerHTML = `<p class="lead">Checks computed from the cap table on ${dateText(c.as_of_date)}. They tell you what to act on; they are not legal or tax advice.</p><div class="stack">
    <section class="panel"><header><h2>409A valuation</h2>${vBadge}</header><div class="body">${v.date ? `Latest: ${price(v.fmv_per_share)} on ${dateText(v.date)}, ${v.age_months} months old${v.after_round ? `, before the ${esc(v.after_round)} round` : ""}. New option grants need a 409A under 12 months old and from after the last priced round.` : "No 409A is recorded. Option grants need one on or before their grant date."} <a href="#/valuations">Valuations</a></div></section>
    <section class="panel"><header><h2>ISO $100,000 limit</h2>${c.iso_over.length ? badge("attention", `${c.iso_over.length} over`) : badge("ok", "No one over")}</header><div class="body muted">The FMV at grant of ISOs that first become exercisable for one person in a calendar year counts toward $100,000; the shares above it are NSOs. Grants count in the order they were granted.</div>${table([{ label: "Holder" }, { label: "Year", n: 1 }, { label: "First exercisable (FMV at grant)", n: 1 }, { label: "Shares over", n: 1 }, { label: "Value over", n: 1 }, { label: "" }], isoRows, "No ISOs.")}</section>
    <section class="panel"><header><h2>Rule 701</h2>${r.disclosure_required ? badge("required", "Disclosure needed") : r.status === "ok" ? badge("ok", "Within") : badge("attention", "Check total assets")}</header><div class="body"><div class="totals"><div><span>Largest 12 months</span><strong>${money(best.amount) || "$0"}</strong></div><div><span>Shares</span><strong>${n(best.shares)}</strong></div><div><span>15% of common outstanding</span><strong>${n(r.fifteen_percent_shares)}</strong></div></div><p style="margin:0">${best.start ? `${dateText(best.start)} to ${dateText(best.end)}, ${best.grants} grant(s). ` : ""}${esc(r.message)}</p>${r.disclosure_required ? `<p style="margin:8px 0 0;color:var(--required)">${esc(r.disclosure_message)}</p>` : ""}</div></section>
    <section class="panel"><header><h2>Form 3921, ${f.year}</h2><a class="btn small" href="/api/companies/${cid()}/form3921/${f.year}.xlsx">Download .xlsx</a></header><div class="body muted">One per ISO exercise. Due ${esc(f.due)}.</div>${table([{ label: "Employee" }, { label: "Box 1 Granted" }, { label: "Box 2 Exercised" }, { label: "Box 3 Exercise price", n: 1 }, { label: "Box 4 FMV on exercise", n: 1 }, { label: "Box 5 Shares", n: 1 }], f3921, `No ISO exercises in ${f.year}.`)}</section>
  </div>`;
};

pages.scenarios = async (main, tab = "round") => {
  main.innerHTML = skeleton(4);
  const saved = await api(`/api/companies/${cid()}/scenarios`);
  const params = state.scenario || (saved[0] && saved[0].parameters) || { investment: 2000000, pre_money: 8000000, pool_percent: 10, exit_value: 50000000 };
  main.innerHTML = `<nav class="tabs"><a href="#/scenarios/round"${tab === "round" ? ' aria-current="page"' : ""}>Priced round</a><a href="#/scenarios/exit"${tab === "exit" ? ' aria-current="page"' : ""}>Exit waterfall</a></nav>
    <div class="grid2"><section class="panel"><header><h2>${tab === "round" ? "Round" : "Exit"}</h2></header><div class="body" id="scform"></div></section>
    <section class="panel"><header><h2>Saved</h2></header>${table([{ label: "Name" }, { label: "Investment", n: 1 }, { label: "Pre-money", n: 1 }, { label: "Pool %", n: 1 }], saved.map((s, i) => `<tr class="link" data-i="${i}"><td>${esc(s.name)}</td><td class="n">${money(s.parameters.investment)}</td><td class="n">${money(s.parameters.pre_money)}</td><td class="n">${s.parameters.pool_percent}</td></tr>`), "Nothing saved yet.")}</section></div>
    <div id="scout" style="margin-top:20px"></div>`;
  main.querySelectorAll("tr.link").forEach(tr => tr.onclick = () => { state.scenario = saved[+tr.dataset.i].parameters; render(); });
  const roundFields = [
    { name: "investment", label: "New money", type: "number", step: "any", min: 0, value: params.investment, required: tab === "round", help: tab === "exit" ? "Leave empty for the exit today" : "" },
    { name: "pre_money", label: "Pre-money valuation", type: "number", step: "any", min: 0, value: params.pre_money, required: tab === "round" },
    { name: "pool_percent", label: "Pool after the round, % of post-money", type: "number", step: "any", min: 0, value: params.pool_percent, help: "The top-up is in the pre-money, so it dilutes holders today, not the new investor" },
    { name: "exit_value", label: "Exit value", type: "number", step: "any", min: 0, value: params.exit_value, required: tab === "exit" },
  ];
  const fields = tab === "round" ? roundFields : [roundFields[3], roundFields[0], roundFields[1], roundFields[2]];
  if (state.applyTerms === undefined) state.applyTerms = true;
  const extra = `<label class="row muted" style="gap:6px" title="Holders dilute equally unless their terms protect them (set on each stakeholder's page)"><input type="checkbox" id="applyterms" ${state.applyTerms ? "checked" : ""}> Apply holders' terms</label>` + '<input id="scname" placeholder="Name to save as" aria-label="Scenario name" style="padding:7px 8px;border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--surface)"><button class="btn" type="button" id="scsave">Save</button>';
  const f = form(fields, tab === "round" ? "Model the round" : "Work out the payouts", async v => {
    state.scenario = { ...params, ...v };
    if (tab === "round") showRound(await post(`/api/companies/${cid()}/round-model`, { ...v, as_of_date: state.asOf, apply_terms: state.applyTerms }));
    else showExit(await post(`/api/companies/${cid()}/waterfall`, { ...v, as_of_date: state.asOf, apply_terms: state.applyTerms }), v);
  }, extra);
  $("#scform", main).append(f);
  $("#applyterms", main).onchange = e => { state.applyTerms = e.target.checked; f.requestSubmit(); };
  $("#scsave", main).onclick = async () => {
    const name = $("#scname").value.trim(); if (!name) { toast("Give the scenario a name"); return; }
    const v = Object.fromEntries(fields.map(x => [x.name, Number(f.elements[x.name].value || 0)]));
    try { await post(`/api/companies/${cid()}/scenarios`, { name, ...v }); toast("Scenario saved"); state.scenario = v; render(); } catch (e) { toast(e.message); }
  };
  const showRound = r => {
    const rows = r.holders.map(h => `<tr${h.type === "investor" || h.type === "pool" ? ' class="sub"' : ""}><td>${esc(h.name)}${h.protection && h.protection.length ? `<div class="muted" style="font-size:12px">${h.protection.map(esc).join("<br>")}</div>` : ""}</td><td class="n">${n(h.shares_today)}</td><td class="n">${pct(h.percentage_today)}</td><td class="n">${n(h.shares_after)}</td><td class="n">${pct(h.percentage_after)}</td><td class="n">${h.shares_today ? (h.percentage_after - h.percentage_today).toFixed(2) + " pts" : ""}</td></tr>`);
    const protectedCount = r.holders.filter(h => h.protected).length;
    const termsLine = !r.terms_applied ? "Everyone dilutes equally: holders' terms are not applied." : protectedCount ? `Everyone dilutes equally except ${protectedCount} holder${protectedCount === 1 ? "" : "s"} with protection terms; what applied is under each name.` : "Everyone dilutes equally: no holder has protection terms (set them on a stakeholder's page).";
    const conv = r.conversions.map(c => `<tr><td>${esc(c.kind.toUpperCase())} ${esc(c.investor)}</td><td class="n">${money(c.amount)}</td><td class="n">${c.conversion_price ? price(c.conversion_price) : ""}</td><td class="n">${n(c.shares)}</td></tr>`);
    const explain = `Explain what raising ${money(r.investment)} at a ${money(r.pre_money)} pre-money with a ${r.pool_percent || 0}% pool does to the founders, the investors and the SAFE and note holders.`;
    $("#scout").innerHTML = `<div class="row" style="margin-bottom:12px"><button class="btn" type="button" data-ask="${esc(explain)}">Ask AI to explain this round</button></div><div class="totals"><div><span>Price per share</span><strong>${price(r.price_per_share)}</strong></div><div><span>Post-money</span><strong>${money(r.post_money)}</strong></div><div><span>New money shares</span><strong>${n(r.new_money_shares)}</strong></div><div><span>Pool top-up</span><strong>${n(r.pool_top_up)}</strong></div><div><span>Post-money shares</span><strong>${n(r.post_money_shares)}</strong></div></div>
      <p class="muted">${esc(termsLine)}</p>
      <div class="stack"><section class="panel"><header><h2>Today and after the round</h2><span class="muted">Fully diluted</span></header>${table([{ label: "Holder" }, { label: "Today", n: 1 }, { label: "%", n: 1 }, { label: "After", n: 1 }, { label: "%", n: 1 }, { label: "Change", n: 1 }], rows, "")}</section>
      ${(r.series_adjustments || []).length ? `<section class="panel"><header><h2>Preferred series below their issue price</h2><span class="muted">Tested series by series</span></header>${table([{ label: "Series" }, { label: "Provision" }, { label: "Issued at", n: 1 }, { label: "Conversion price after", n: 1 }, { label: "Shares", n: 1 }, { label: "Extra common", n: 1 }], r.series_adjustments.map(a => `<tr><td>${esc(a.share_class)}${a.holder_terms.length ? `<div class="muted" style="font-size:12px">Own terms: ${esc(a.holder_terms.join(", "))}</div>` : ""}</td><td>${esc((ANTI_DILUTION.find(x => x[0] === a.provision) || ["", a.provision])[1])}</td><td class="n">${price(a.original_issue_price)}</td><td class="n">${price(a.conversion_price_after)}</td><td class="n">${n(a.shares_outstanding)}</td><td class="n">${n(a.extra_shares)}</td></tr>`), "")}</section>` : ""}
      ${conv.length ? `<section class="panel"><header><h2>SAFEs and notes converting</h2></header>${table([{ label: "Security" }, { label: "Amount", n: 1 }, { label: "Price", n: 1 }, { label: "Shares", n: 1 }], conv, "")}</section>` : ""}</div>`;
  };
  const showExit = (w, v) => {
    const rows = w.distribution.map(d => `<tr><td>${esc(d.name)}</td><td>${esc(d.type)}</td><td class="n">${n(d.shares)}</td><td class="n">${d.preference ? money(d.preference) : ""}</td><td>${d.type === "preferred" ? (d.converted ? "Converts" : "Takes preference") : ""}</td><td class="n">${money(d.proceeds) || "$0"}</td><td class="n">${d.per_share ? price(d.per_share) : ""}</td></tr>`);
    const paid = w.distribution.reduce((a, d) => a + d.proceeds, 0);
    $("#scout").innerHTML = `<div class="totals"><div><span>Exit value</span><strong>${money(w.total_proceeds)}</strong></div><div><span>Price per common share</span><strong>${price(w.price_per_common_share)}</strong></div><div><span>Paid out</span><strong>${money(paid)}</strong></div><div><span>Basis</span><strong>${v.investment ? "After the round" : "Today"}</strong></div></div>
      <section class="panel"><header><h2>Who gets what</h2><span class="muted">Non-participating preferences, paid pari passu; options net of exercise price</span></header>${table([{ label: "Holder" }, { label: "Type" }, { label: "Shares", n: 1 }, { label: "Preference", n: 1 }, { label: "" }, { label: "Proceeds", n: 1 }, { label: "Per share", n: 1 }], rows, "No holders.")}</section>`;
  };
  f.requestSubmit();
};

pages.reports = async main => {
  main.innerHTML = skeleton(4);
  const reports = await api("/api/reports");
  main.innerHTML = `<p class="lead">Excel workbooks as of ${dateText(state.asOf)} (change the date at the top). Totals and percentages are formulas, so the files keep working when you edit them.</p>
    <section class="panel">${reports.map(r => `<div class="task"><span class="bar" style="background:var(--accent)"></span><span><span class="t">${esc(r.title)}</span><span class="muted" style="display:block;font-size:13px">${esc(r.description)}</span></span><a class="btn small" href="/api/companies/${cid()}/reports/${r.name}.xlsx?${q()}">Download .xlsx</a></div>`).join("")}</section>
    <p class="muted">Also: <a href="/api/companies/${cid()}/ocf.zip">the whole cap table as OCF</a> for another tool, and <a href="#/compliance">Form 3921 data</a> on the Compliance page.</p>
    <section class="panel" style="margin-top:20px"><header><h2>Stock compensation expense (ASC 718)</h2></header><div class="body" id="a718"></div><div id="a718out"></div></section>`;
  const year = state.asOf.slice(0, 4);
  const fields = [
    { name: "start", label: "From", type: "date", required: true, value: `${year}-01-01` },
    { name: "end", label: "To", type: "date", required: true, value: `${year}-12-31` },
    { name: "period", label: "By", type: "select", required: true, value: "quarter", options: [["month", "Month"], ["quarter", "Quarter"], ["year", "Year"]].map(([value, label]) => ({ value, label })) },
    { name: "volatility", label: "Volatility", type: "number", step: "any", min: 0, value: 0.6, help: "A fraction: 0.6 for 60%, usually from public peers" },
    { name: "rate", label: "Risk-free rate", type: "number", step: "any", value: 0.04, help: "Treasury yield for the expected term" },
    { name: "contractual_years", label: "Contractual term (years)", type: "number", step: "any", min: 0, value: 10, help: "Used when a grant has no expiry date" },
  ];
  const f = form(fields, "Work out the expense", async v => {
    const r = await post(`/api/companies/${cid()}/asc718`, v);
    const head = [{ label: "Grant" }, { label: "Fair value", n: 1 }, ...r.periods.map(p => ({ label: p.end, n: 1 })), { label: "Total", n: 1 }];
    const rows = r.expense.map(e => `<tr><td>${esc(e.holder)} ${esc(e.type)}<div class="mono">${esc(e.grant_id)}</div></td><td class="n">${money(e.fair_value)}</td>${e.by_period.map(x => `<td class="n">${x ? money(x) : ""}</td>`).join("")}<td class="n">${money(e.by_period.reduce((a, b) => a + b, 0))}</td></tr>`);
    if (rows.length) rows.push(`<tr class="total"><td>Total</td><td></td>${r.totals.map(x => `<td class="n">${money(x)}</td>`).join("")}<td class="n">${money(r.totals.reduce((a, b) => a + b, 0))}</td></tr>`);
    const qs = new URLSearchParams(Object.fromEntries(Object.entries(v).map(([k, x]) => [k, String(x)])));
    $("#a718out").innerHTML = `${r.problems.length ? `<div class="body" style="color:var(--required)">${r.problems.map(esc).join("<br>")}</div>` : ""}${table(head, rows, "No grants to expense.")}<div class="body"><a class="btn small" href="/api/companies/${cid()}/asc718.xlsx?${qs}">Download .xlsx with each grant's inputs</a> <span class="muted">Black-Scholes with the simplified-method term for options; FMV for RSUs and restricted stock; straight line over vesting, never below the vested share; forfeitures when they happen.</span></div>`;
  });
  $("#a718").append(f);
};

pages.valuations = async (main, arg) => {
  main.innerHTML = skeleton(4);
  const [{ valuations }, history, c] = await Promise.all([lists("valuations"), api(`/api/companies/${cid()}/valuations/history`), api(`/api/companies/${cid()}/captable?${q()}`)]);
  const hist = Object.fromEntries(history.map(h => [h.id, h]));
  const sorted = [...valuations].sort((a, b) => a.date < b.date ? 1 : -1);
  const age = v => { const a = new Date(v.date + "T00:00:00"), b = new Date(state.asOf + "T00:00:00"); return (b.getFullYear() - a.getFullYear()) * 12 + b.getMonth() - a.getMonth() - (b.getDate() < a.getDate() ? 1 : 0); };
  const rows = sorted.map((v, i) => {
    const m = age(v), h = hist[v.id] || {};
    const badge = i ? "" : m >= 12 ? '<span class="badge required">Stale</span>' : m >= 9 ? '<span class="badge attention">Due soon</span>' : '<span class="badge ok">Current</span>';
    const shares = h.shares_valued ? `${n(h.shares_valued)}${h.shares_recorded ? "" : `<div class="muted" style="font-size:12px" title="Not recorded on the valuation: the cap table's fully diluted shares on its date">from the cap table</div>`}` : "";
    const value = h.equity_value ? `${money(h.equity_value)}<div class="muted" style="font-size:12px">${price(h.equity_value_per_share)} a share</div>` : `<span class="muted">Not recorded</span>`;
    return `<tr><td>${dateText(v.date)} ${badge}</td><td class="n">${price(v.fmv_per_share)}</td><td class="n">${shares}</td><td class="n">${value}</td><td>${h.change ? esc(h.change.explanation) : '<span class="muted">First valuation</span>'}</td><td>${esc(v.provider)}</td><td>${esc(v.methodology)}</td><td class="n">${m >= 0 ? m + " months" : "after the as-of date"}</td>${rowActions("valuations", v)}</tr>`;
  });
  main.innerHTML = `<p class="lead">The latest 409A on or before a grant date sets the lowest exercise price for options. It is due after 9 months and stale after 12, or after a priced round. Record the shares the report valued and the value it concluded for the whole company with each one: then a lower FMV per share can be told apart into the company being worth less and the same value spread over more shares.</p>`;
  main.append(addPanel("409A valuations", "Add valuation", [
    { name: "fmv_per_share", label: "FMV per share", type: "number", step: "any", min: 0, required: true, help: "The fair market value of one common share the report concluded" },
    { name: "valuation_date", label: "Valuation date", type: "date", required: true, value: state.asOf },
    { name: "shares_valued", label: "Shares valued", type: "number", min: 0, value: c.total_fully_diluted || "", help: "The fully diluted shares in the report. Filled in from today's cap table; change it to the report's number" },
    { name: "equity_value", label: "Company equity value", type: "number", step: "any", min: 0, help: "The value of all the company's equity in the report, before it is split between preferred and common" },
    { name: "provider", label: "Provider" },
    { name: "methodology", label: "Method", type: "select", options: VALUATION_METHODS.map(([value]) => ({ value, label: value })), help: "What each method means is below" },
  ], "Add valuation", async v => { await post(`/api/companies/${cid()}/records/valuations`, v); toast("Valuation added"); location.hash = "#/valuations"; render(); }, arg === "~new" || !valuations.length));
  const p = document.createElement("section"); p.className = "panel"; p.style.marginTop = "20px";
  p.innerHTML = table([{ label: "Date" }, { label: "FMV per share", n: 1 }, { label: "Shares valued", n: 1 }, { label: "Company value", n: 1 }, { label: "Change from the one before" }, { label: "Provider" }, { label: "Method" }, { label: "Age", n: 1 }, { label: "" }], rows, "<strong>No 409A recorded</strong>Option grants need one on or before their grant date.");
  main.append(p);
  const methods = document.createElement("details"); methods.className = "panel"; methods.style.marginTop = "20px";
  methods.innerHTML = `<summary class="body"><strong>What the valuation methods mean</strong></summary><div class="body"><dl class="methods">${VALUATION_METHODS.map(([name, text]) => `<dt>${esc(name)}</dt><dd>${esc(text)}</dd>`).join("")}</dl></div>`;
  main.append(methods);
};

// The methods a 409A report uses, in plain words. The order is the most common for a venture-backed startup first.
const VALUATION_METHODS = [
  ["OPM backsolve", "Starts from the price investors just paid for preferred stock in a round. It solves for the value of the whole company that makes an option-pricing model give that price to the preferred, then reads the common share's value from the same model. Common comes out lower than preferred because preferred is paid first in a sale. Used for most startups within about a year of a priced round."],
  ["Option pricing model (OPM)", "Treats each class of stock as a call option on the company's value, with the liquidation preferences as strike prices. Needs a company value from another method (market or income), then splits it between preferred and common."],
  ["PWERM", "Probability-weighted expected return: values the company under a few exits (an IPO, a sale, a wind-down), weights each by how likely it is, and pays each class what it would get in each. Used when an exit is in sight."],
  ["Hybrid (PWERM and OPM)", "PWERM for a near exit that is specific enough to model, and an OPM for everything else, weighted together."],
  ["Market approach (comparable companies)", "Values the company from what similar companies are valued at, usually as a multiple of revenue."],
  ["Income approach (DCF)", "Values the company from the cash it is expected to generate, discounted to today. Mostly for companies with steady revenue."],
  ["Asset approach", "Values the company at what its assets are worth less its debts. Used for very early companies with no revenue and no recent round."],
];

pages.health = async main => {
  main.innerHTML = skeleton(5);
  const h = await api(`/api/companies/${cid()}/health?${q()}`);
  const section = (title, items, level, empty) => `<section class="panel"><header><h2>${title}</h2><span class="badge ${items.length ? level : "ok"}">${items.length}</span></header>${items.length ? items.map(f => `<div class="finding"><div>${esc(f.message)}<div><code>${esc(f.code)}</code></div></div>${f.grant_id ? `<a class="btn small" href="#/securities/grants">Open grants</a>` : f.safe_id ? `<a class="btn small" href="#/securities/convertibles">Open SAFEs</a>` : f.stakeholder_id ? `<a class="btn small" href="#/stakeholders/${encodeURIComponent(f.stakeholder_id)}">Open</a>` : ""}</div>`).join("") : `<div class="empty">${empty}</div>`}</section>`;
  main.innerHTML = `<p class="lead">These checks are done by code on ${dateText(state.asOf)}: 409A coverage and age, exercise prices against the 409A, ISOs to non-employees, board approvals, expired grants, duplicates, SAFEs without terms and plans granted past their size.</p>
    <div class="stack">${section("Required", h.required, "required", "No required fixes.")}${section("Recommended", h.recommended, "attention", "Nothing recommended.")}${section("Notes", h.notes, "neutral", "No notes.")}
    <section class="panel"><header><h2>AI notes</h2><button class="btn small" id="ai">Ask the configured model</button></header><div class="body muted" id="ai-out">Optional. The model sees stakeholders as labels, never names, and adds notes on top of the checks above. Nothing is changed.</div></section></div>`;
  $("#ai", main).onclick = async e => {
    e.target.disabled = true; $("#ai-out").textContent = "Asking the model...";
    try {
      const body = new URLSearchParams({ company_id: state.company });
      const r = await api("/api/check-compliance", { method: "POST", body });
      $("#ai-out").innerHTML = r.ai_notes && r.ai_notes.length ? "<ul>" + r.ai_notes.map(x => `<li>${esc(x)}</li>`).join("") + "</ul>" : esc(r.ai_error || "The model added no notes.");
    } catch (err) { $("#ai-out").textContent = err.message; } finally { e.target.disabled = false; }
  };
};

pages.activity = async main => {
  main.innerHTML = skeleton(5);
  const rows = (await api(`/api/changes/${cid()}?limit=200`)).map(c => {
    let data = {}; try { data = typeof c.data === "string" ? JSON.parse(c.data) : (c.data || {}); } catch (e) {}
    const what = data.name || (data.quantity ? n(data.quantity) + (data.kind ? " " + data.kind : "") : "") || (data.amount ? money(data.amount) : "")
      || (data.principal ? money(data.principal) : "") || (data.fmv_per_share ? "FMV " + price(data.fmv_per_share) : "");
    return `<tr><td>${esc(String(c.changed_at).replace("T", " ").slice(0, 19))}</td><td>${esc(c.source)}</td><td>${esc(c.action)} ${esc(c.entity.replace("_", " "))}</td><td>${esc(what)}</td><td class="mono">${esc(c.entity_id)}</td></tr>`;
  });
  main.innerHTML = `<p class="lead">Every write, latest first, with where it came from: the web app, the CLI or an AI client over MCP. Yoraito AI changes nothing itself: grants it proposes are saved when you apply them, from the web app.</p><section class="panel">${table(["When", "From", "Change", "What", "ID"], rows, "No changes recorded yet.")}</section>`;
};

pages.settings = async (main, arg) => {
  main.innerHTML = skeleton(5);
  const l = await lists("share-classes", "plans", "rounds");
  main.innerHTML = '<div class="stack" id="set"></div>';
  const set = $("#set", main);
  set.append(addPanel("Share classes", "Add share class", [
    { name: "name", label: "Name", required: true, placeholder: "Common, Class B Common, Series A-1 Preferred", help: "Any name. The type sets how the class counts" },
    { name: "type", label: "Type", type: "select", required: true, value: "common", options: ["common", "preferred", "option", "rsu", "rsa", "warrant"].map(x => ({ value: x, label: x })) },
    { name: "authorized_shares", label: "Authorized shares", type: "number", min: 0 },
    { name: "issue_price", label: "Original issue price", type: "number", step: "any", min: 0, help: "Preferred: the liquidation preference is per share at this price" },
    { name: "liquidation_pref", label: "Preference multiple", type: "number", step: "any", min: 0, value: 1 },
    { name: "conversion_ratio", label: "Conversion ratio", type: "number", step: "any", min: 0, value: 1, help: "Common shares per preferred share" },
    { name: "anti_dilution", label: "Anti-dilution", type: "select", required: true, value: "none", options: [["none", "None"], ["broad_weighted_average", "Broad-based weighted average"], ["narrow_weighted_average", "Narrow-based weighted average"], ["full_ratchet", "Full ratchet"]].map(([value, label]) => ({ value, label })), help: "The series' charter provision, tested against its issue price: only a round priced below it adjusts the series" },
  ], "Add class", async v => { await post(`/api/companies/${cid()}/records/share-classes`, v); toast("Class added"); render(); }, arg === "class" && l["share-classes"].length > 0, true));
  if (!l["share-classes"].length) {
    const quick = document.createElement("section"); quick.className = "panel";
    quick.innerHTML = `<div class="body row spread"><span>Most companies start with <strong>Common</strong> stock and an <strong>Options</strong> class for the plan's grants. Add preferred when you raise a priced round.</span><button class="btn primary" type="button" id="quickclasses">Add Common and Options</button></div>`;
    set.append(quick);
    $("#quickclasses", quick).onclick = async e => {
      e.target.disabled = true;
      try {
        await post(`/api/companies/${cid()}/records/share-classes`, { name: "Common", type: "common" });
        await post(`/api/companies/${cid()}/records/share-classes`, { name: "Options", type: "option" });
        toast("Common and Options added"); render();
      } catch (err) { toast(err.message); e.target.disabled = false; }
    };
  }
  const classForm = set.querySelector("details.add form");
  if (classForm) {
    // Preference, original price and conversion are terms of preferred stock: shown for preferred only.
    const preferredOnly = ["issue_price", "liquidation_pref", "conversion_ratio", "anti_dilution"].map(name => classForm.querySelector(`[data-name="${name}"]`));
    const toggle = () => preferredOnly.forEach(el => { if (el) el.hidden = classForm.elements.type.value !== "preferred"; });
    classForm.elements.type.addEventListener("change", toggle); toggle();
    if (arg === "class") classForm.closest("details").open = true;
  }
  const cls = document.createElement("section"); cls.className = "panel";
  cls.innerHTML = table([{ label: "Class" }, { label: "Type" }, { label: "Authorized", n: 1 }, { label: "Issue price", n: 1 }, { label: "Preference", n: 1 }, { label: "Conversion", n: 1 }, { label: "Anti-dilution" }, { label: "ID" }, { label: "" }],
    l["share-classes"].map(c => `<tr><td><span class="dot" style="background:${color(c.name)}"></span>${esc(c.name)}</td><td>${esc(c.type)}</td><td class="n">${n(c.authorized_shares || "")}</td><td class="n">${c.issue_price ? price(c.issue_price) : ""}</td><td class="n">${c.liquidation_pref}x</td><td class="n">${c.conversion_ratio}</td><td>${c.type === "preferred" ? esc((ANTI_DILUTION.find(a => a[0] === (c.anti_dilution === "weighted_average" ? "broad_weighted_average" : c.anti_dilution)) || ["", "None"])[1]) : ""}</td><td class="mono">${esc(c.id)}</td>${rowActions("share-classes", c)}</tr>`), "No share classes yet.");
  set.append(cls);
  set.append(addPanel("Equity plans (option pools)", "Add plan", [
    { name: "name", label: "Name", required: true, placeholder: "2026 Equity Incentive Plan" },
    { name: "authorized_shares", label: "Authorized shares", type: "number", min: 1, required: true },
    { name: "share_class_id", label: "Class issued on exercise", type: "select", options: opts(l["share-classes"].filter(c => c.type === "common")) },
    { name: "board_approval_date", label: "Board approval date", type: "date" },
  ], "Add plan", async v => { await post(`/api/companies/${cid()}/records/plans`, v); toast("Plan added"); render(); }, arg === "plan"));
  const plans = document.createElement("section"); plans.className = "panel";
  plans.innerHTML = table([{ label: "Plan" }, { label: "Authorized", n: 1 }, { label: "Outstanding", n: 1 }, { label: "Exercised", n: 1 }, { label: "Returned", n: 1 }, { label: "Available", n: 1 }, { label: "" }],
    l.plans.map(p => `<tr><td>${esc(p.name)}</td><td class="n">${n(p.authorized)}</td><td class="n">${n(p.outstanding)}</td><td class="n">${n(p.exercised)}</td><td class="n">${n(p.returned)}</td><td class="n">${p.available < 0 ? `<span class="badge required">${n(p.available)}</span>` : n(p.available)}</td>${rowActions("plans", p)}</tr>`), "No equity plan yet. Grants drawn from a plan cannot exceed what it has left.");
  set.append(plans);
  set.append(addPanel("Financing rounds", "Add round", [
    { name: "name", label: "Name", required: true, placeholder: "Series A" },
    { name: "close_date", label: "Close date", type: "date", required: true, value: state.asOf },
    { name: "price_per_share", label: "Price per share", type: "number", step: "any", min: 0 },
    { name: "pre_money", label: "Pre-money valuation", type: "number", step: "any", min: 0 },
    { name: "share_class_id", label: "Class issued", type: "select", options: opts(l["share-classes"].filter(c => c.type === "preferred")) },
  ], "Add round", async v => { await post(`/api/companies/${cid()}/records/rounds`, v); toast("Round added"); render(); }, arg === "round"));
  const rounds = document.createElement("section"); rounds.className = "panel";
  rounds.innerHTML = table([{ label: "Round" }, { label: "Closed" }, { label: "Price", n: 1 }, { label: "Pre-money", n: 1 }, { label: "" }],
    l.rounds.map(r => `<tr><td>${esc(r.name)}</td><td>${dateText(r.close_date)}</td><td class="n">${price(r.price_per_share)}</td><td class="n">${money(r.pre_money)}</td>${rowActions("rounds", r)}</tr>`), "No rounds yet.");
  set.append(rounds);
};

/* ---------- shell ---------- */
const titles = { reports: "Reports", scenarios: "Scenarios", compliance: "Compliance", import: "Import a cap table", issue: "Issue equity", dashboard: "Dashboard", captable: "Cap table", stakeholders: "Stakeholders", securities: "Securities", valuations: "Valuations (409A)", health: "Health checks", activity: "Activity", settings: "Share classes, plans and rounds" };
function setTitle(text) { const h = $("#title"); if (h) h.textContent = text; document.title = `${text} - yoraito-captable`; }

function welcome(main) {
  main.innerHTML = `<div class="welcome"><h1>Set up your first company</h1><p class="lead">The cap table is kept on this computer, in your own data folder. Add the company first; a checklist then takes you through its share classes, the people who hold equity and what they hold. Already have a cap table in a spreadsheet or another tool? Add the company, then use Import.</p><div class="panel"><div class="body" id="w"></div></div></div>`;
  $("#w").append(createCompanyForm());
}
function createCompanyForm() {
  return form([
    { name: "name", label: "Company name", required: true },
    { name: "incorporation_date", label: "Incorporation date", type: "date" },
    { name: "jurisdiction", label: "Jurisdiction", type: "select", required: true, value: "US", options: [{ value: "US", label: "United States" }], help: "US only for now: the compliance checks (409A, ISO limits, Rule 701) and US dollar amounts follow US rules" },
  ], "Create company", async v => {
    const body = new URLSearchParams(v);
    const created = await api("/api/companies", { method: "POST", body });
    state.company = created.id; toast(`Created ${created.name}`); await loadCompanies(); location.hash = "#/dashboard"; render();
  });
}

async function loadCompanies() {
  state.companies = await api("/api/companies");
  if (!state.companies.find(c => c.id === state.company)) state.company = state.companies[0]?.id || null;
  try { if (state.company) localStorage.setItem("captable.company", state.company); } catch (e) {}
  const sel = $("#company");
  sel.innerHTML = state.companies.map(c => `<option value="${esc(c.id)}"${c.id === state.company ? " selected" : ""}>${esc(c.name)}</option>`).join("") + '<option value="__new">New company...</option>';
}

async function refreshHealthCount() {
  const badge = $("#health-count");
  try { const h = await api(`/api/companies/${cid()}/health?${q()}`); badge.textContent = h.required.length; badge.hidden = !h.required.length; } catch (e) { badge.hidden = true; }
}

async function render() {
  const main = $("#main");
  const [, page = "dashboard", arg] = location.hash.split("/");
  document.querySelectorAll("#nav a").forEach(a => a.toggleAttribute("aria-current", a.dataset.page === page || (page === "stakeholder" && a.dataset.page === "stakeholders")));
  document.querySelectorAll("#nav a[aria-current]").forEach(a => a.setAttribute("aria-current", "page"));
  if (!state.company) { welcome(main); return; }
  if (page === "new") {
    main.innerHTML = `<div class="top"><h1 id="title">New company</h1></div><div class="panel"><div class="body" id="w"></div></div>`;
    $("#w").append(createCompanyForm()); return;
  }
  const name = page === "stakeholders" && arg && arg !== "~new" ? "stakeholder" : page;
  const handler = pages[name] || pages.dashboard;
  main.innerHTML = "";
  const top = document.createElement("div"); top.className = "top";
  top.innerHTML = `<h1 id="title">${esc(titles[page] || "Dashboard")}</h1><label class="asof">As of <input type="date" id="asof" value="${state.asOf}"></label>`;
  const body = document.createElement("div");
  main.append(top, body);
  setTitle(titles[page] || "Dashboard");
  $("#asof").onchange = e => { if (e.target.value) { state.asOf = e.target.value; render(); } };
  try { await handler(body, arg); }
  catch (e) { body.innerHTML = `<div class="panel empty" role="alert"><strong>Could not load this page</strong>${esc(e.message)}</div>`; }
  refreshHealthCount();
}

/* Assistant: questions about the cap table, answered by the configured model from the app's own calculations.
   Each answer lists what it looked at (links to the same pages) and any number that is not in that data. */
const chat = { log: {}, busy: false, model: null };
const SUGGESTIONS = ["Who owns the most of the company?", "What needs doing?", "How much has each employee vested?",
  "If we raise $5M at a $25M pre-money with a 12% pool, what do the founders keep?", "Grant Ana Ruiz 30,000 ISOs"];
function chatLog() { return chat.log[state.company] || (chat.log[state.company] = []); }
function markdown(text) {
  const lines = esc(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").split(/\n/);
  let html = "", list = false;
  for (const raw of lines) {
    const line = raw.trim();
    const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (item) { if (!list) { html += "<ul>"; list = true; } html += `<li>${item[1]}</li>`; continue; }
    if (list) { html += "</ul>"; list = false; }
    if (line) html += `<p>${line}</p>`;
  }
  return html + (list ? "</ul>" : "");
}
function drawChat() {
  const log = $("#asklog");
  const items = chatLog();
  if (!items.length) {
    log.innerHTML = `<p class="muted" style="margin:0">Ask about ${esc((state.companies.find(c => c.id === state.company) || {}).name || "this company")}'s equity in your own words. Yoraito AI reads the cap table through the same calculations as the pages, lists what it looked at, and checks every number in its answer against that data. Ask it for grants and it proposes them for you to apply.</p><div class="sugg">${SUGGESTIONS.map(s => `<button type="button" data-ask="${esc(s)}">${esc(s)}</button>`).join("")}</div>`;
    return;
  }
  log.innerHTML = items.map((m, i) => {
    if (m.role === "user") return `<div class="msg user">${esc(m.content)}</div>`;
    if (m.thinking) return `<div class="msg ai thinking"><div class="who">Yoraito AI</div><div class="text">Reading the cap table...</div></div>`;
    if (m.error) return `<div class="msg ai error"><div class="who">Yoraito AI</div><div class="text">${esc(m.error)}</div></div>`;
    const steps = m.steps && m.steps.length ? `<div class="steps">Looked at ${m.steps.map(s => s.ok ? `<a href="${esc(s.href)}">${esc(s.label)}</a>` : `<span class="miss">${esc(s.label)}</span>`).join("")}</div>` : "";
    const check = !m.steps || !m.steps.length ? `<div class="check attention">Answered without reading the cap table; treat it as general information.</div>`
      : m.unchecked && m.unchecked.length ? `<div class="check attention">Not in the data it read: ${esc(m.unchecked.join(", "))}. Check before relying on ${m.unchecked.length > 1 ? "them" : "it"}.</div>`
      : `<div class="check ok">Every number and date above is in the data it read.</div>`;
    return `<div class="msg ai"><div class="who">Yoraito AI <span class="badge neutral">AI answer</span></div><div class="text">${markdown(m.content)}</div>${steps}${check}${proposalCard(m, i)}</div>`;
  }).join("");
  log.scrollTop = log.scrollHeight;
}
/* A proposal: the grants as checked (nothing saved). Apply puts them in a new draft through the normal draft
   endpoints, as if typed in; the person then checks and issues the draft as any other. */
function proposalCard(m, i) {
  const p = m.proposal;
  if (!p) return "";
  const rows = p.rows.map(r => `<tr><td>${esc(r.stakeholder)}</td><td>${esc(String(r.grant_type).toUpperCase())}</td><td class="n">${n(r.quantity)}</td><td class="n">${r.exercise_price ? price(r.exercise_price) : ""}</td><td>${dateText(r.grant_date)}</td></tr>`).join("");
  const pools = (p.pools || []).map(x => `${esc(x.name)} available ${n(x.available_before)} &rarr; ${n(x.available_after)}`).join("; ");
  const action = m.applied ? `<span class="row" style="gap:8px"><span class="badge ok">Applied</span><a class="btn small" href="#/issue/${encodeURIComponent(m.applied)}">Open the draft</a></span>`
    : `<span class="row" style="gap:8px"><button class="btn small primary" type="button" data-apply="${i}">Apply: put in a new draft</button><span class="muted">Nothing is saved until you apply it</span></span>`;
  return `<div class="proposal"><header><span>Proposed grants</span><span class="badge ${p.ok ? "ok" : "required"}">${p.ok ? "Check passed" : p.errors.length + " error" + (p.errors.length === 1 ? "" : "s")}</span></header>
    <div class="tablewrap"><table><thead><tr><th>Holder</th><th>Type</th><th class="n">Shares</th><th class="n">Price</th><th>Granted</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="foot">${p.errors.map(e => `<span class="e">${esc(e)}</span>`).join("")}${p.warnings.map(w => `<span class="w">${esc(w)}</span>`).join("")}<span class="muted">Fully diluted ${n(p.fully_diluted_before)} &rarr; ${n(p.fully_diluted_after)}${pools ? "; " + pools : ""}</span>${action}</div></div>`;
}
async function applyProposal(i) {
  const m = chatLog()[i];
  if (!m || !m.proposal || m.applied) return;
  try {
    const d = await post(`/api/companies/${cid()}/drafts`, { name: m.proposal.name, plan_id: m.proposal.plan_id });
    await post(`/api/companies/${cid()}/drafts/${encodeURIComponent(d.id)}/rows`, { rows: m.proposal.rows });
    m.applied = d.id; drawChat(); toast("Put in a new draft"); location.hash = `#/issue/${d.id}`;
  } catch (e) { toast(e.message); drawChat(); }
}

async function showModel() {
  try { chat.model = await api("/api/assistant"); } catch (e) { chat.model = { configured: false }; }
  const m = chat.model;
  $("#askmodel").innerHTML = !m.configured ? "No model configured. Open AI settings to choose Ollama or add an API key."
    : m.local ? `Model <b>${esc(m.model)}</b>, running on this computer. Nothing leaves it.`
    : `Model <b>${esc(m.model)}</b> (${esc(m.provider)}). Stakeholder names are sent as labels and put back here.`;
}
function openAsk(question) {
  if (!state.company) return;
  $("#ask").hidden = false; document.body.classList.add("asking");
  if (!chat.model) showModel();
  drawChat();
  if (question) { $("#askq").value = question; askNow(); } else $("#askq").focus();
}
function closeAsk() { $("#ask").hidden = true; document.body.classList.remove("asking"); }
async function askNow() {
  const question = $("#askq").value.trim();
  if (!question || chat.busy) return;
  const log = chatLog();
  log.push({ role: "user", content: question });
  const pending = { role: "assistant", thinking: true }; log.push(pending);
  $("#askq").value = ""; chat.busy = true; $("#asksend").disabled = true; drawChat();
  const company = state.company;
  try {
    const messages = log.filter(m => !m.thinking && !m.error && m.content).map(m => ({ role: m.role, content: m.content }));
    const r = await post(`/api/companies/${encodeURIComponent(company)}/assistant`, { messages, as_of_date: state.asOf });
    Object.assign(pending, { thinking: false, content: r.answer, error: r.error, steps: r.steps, unchecked: r.unchecked, proposal: r.proposal });
  } catch (e) { Object.assign(pending, { thinking: false, error: e.message }); }
  finally { chat.busy = false; $("#asksend").disabled = false; if (state.company === company) drawChat(); }
}
async function refreshAiStatus() {
  try {
    const s = await api("/api/ai/settings");
    const badge = $("#ai-status");
    if (badge) badge.textContent = s.configured ? "AI: on" : "AI: off";
  } catch (e) { /* keep the plain off label */ }
}
function syncAiSettingsFields() {
  const p = $("#ai-provider").value;
  const off = p === "off";
  $("#ai-model").disabled = off;
  $("#ai-key").disabled = off;
  $("#ai-base").disabled = off || p === "anthropic";
  $("#ai-base-field").hidden = off || p === "anthropic";
  $("#ai-base").placeholder = p === "ollama" ? "http://localhost:11434/v1" : "https://api.openai.com/v1";
}
async function showAiSettings() {
  let s;
  try { s = await api("/api/ai/settings"); } catch (e) { toast(e.message); return; }
  $("#ai-provider").value = s.provider || "auto";
  $("#ai-model").value = s.provider === "off" ? "" : (s.model || "");
  $("#ai-base").value = s.base_url || "";
  $("#ai-key").value = "";
  $("#ai-key").placeholder = s.api_key_saved ? "Saved - leave blank to keep it" : (s.provider === "ollama" ? "Not needed for Ollama" : "Paste API key");
  $("#ai-msg").textContent = s.configured ? `AI is on (${s.active_provider || s.provider}${s.model ? " - " + s.model : ""}).` : (s.hint || "");
  syncAiSettingsFields();
  $("#ai-dialog").showModal();
}
$("#ai-settings-btn").onclick = showAiSettings;
$("#ai-provider").onchange = syncAiSettingsFields;
$("#ai-close").onclick = () => $("#ai-dialog").close();
$("#ai-cancel").onclick = () => $("#ai-dialog").close();
$("#ai-form").onsubmit = async e => {
  e.preventDefault();
  const button = $("#ai-save"); button.disabled = true; $("#ai-msg").textContent = "Saving...";
  try {
    const s = await post("/api/ai/settings", {
      provider: $("#ai-provider").value, model: $("#ai-model").value.trim(),
      base_url: $("#ai-base").value.trim(), api_key: $("#ai-key").value,
    });
    $("#ai-dialog").close(); chat.model = null; await refreshAiStatus();
    toast(s.configured ? "AI settings saved" : "AI is off");
    if (!$("#ask").hidden) await showModel();
  } catch (err) { $("#ai-msg").textContent = err.message; }
  finally { button.disabled = false; }
};
$("#askmodel").onclick = () => { if (chat.model && !chat.model.configured) showAiSettings(); };

$("#askbtn").onclick = () => $("#ask").hidden ? openAsk() : closeAsk();
$("#askclose").onclick = closeAsk;
$("#asknew").onclick = () => { chat.log[state.company] = []; drawChat(); $("#askq").focus(); };
$("#askform").onsubmit = e => { e.preventDefault(); askNow(); };
$("#askq").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); askNow(); } if (e.key === "Escape") closeAsk(); };
document.addEventListener("click", e => {
  const b = e.target.closest("[data-ask]"); if (b) { e.preventDefault(); openAsk(b.dataset.ask); return; }
  const a = e.target.closest("[data-apply]"); if (a) { a.disabled = true; applyProposal(+a.dataset.apply); }
});
document.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); $("#ask").hidden ? openAsk() : closeAsk(); } });

/* Go to: pages and people by name, from anywhere (Ctrl+K or the button). */
function goTo() {
  if (!state.company || document.querySelector("#gotoq")) return;
  let items = Object.entries(titles).map(([k, t]) => ({ label: t, hint: "Page", href: `#/${k}` }));
  const dlg = document.createElement("dialog");
  dlg.className = "panel"; dlg.style.cssText = "padding:0;max-width:520px;width:calc(100% - 32px);color:var(--text);background:var(--surface);margin-top:12vh";
  dlg.innerHTML = `<div class="body"><input id="gotoq" type="search" placeholder="A page or a person" aria-label="Go to" autocomplete="off" style="width:100%;padding:9px 10px;border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--surface)"></div><div id="gotolist" role="listbox" style="max-height:50vh;overflow:auto;border-top:1px solid var(--line)"></div>`;
  document.body.append(dlg); dlg.showModal();
  const input = $("#gotoq", dlg);
  let pick = 0, shown = items;
  const filter = () => { const t = input.value.toLowerCase(); shown = items.filter(x => x.label.toLowerCase().includes(t)); pick = Math.min(pick, Math.max(shown.length - 1, 0)); };
  const draw = () => { $("#gotolist", dlg).innerHTML = shown.slice(0, 30).map((x, i) => `<a href="${x.href}" role="option" aria-selected="${i === pick}" style="display:flex;justify-content:space-between;gap:12px;padding:9px 16px;color:var(--text);text-decoration:none;${i === pick ? "background:var(--accent-soft)" : ""}"><span>${esc(x.label)}</span><span class="muted">${esc(x.hint)}</span></a>`).join("") || '<div class="empty">Nothing matches.</div>'; };
  input.oninput = () => { pick = 0; filter(); draw(); };
  input.onkeydown = e => {
    if (e.key === "ArrowDown") { pick = Math.min(pick + 1, shown.length - 1); draw(); e.preventDefault(); }
    if (e.key === "ArrowUp") { pick = Math.max(pick - 1, 0); draw(); e.preventDefault(); }
    if (e.key === "Enter" && shown[pick]) { location.hash = shown[pick].href; dlg.close(); }
  };
  dlg.addEventListener("click", e => { if (e.target.closest("a")) dlg.close(); });
  dlg.addEventListener("close", () => dlg.remove());
  draw(); input.focus();
  api(`/api/companies/${cid()}/records/stakeholders`).then(people => {
    items = items.concat(people.map(p => ({ label: p.name, hint: cap(p.type), href: `#/stakeholders/${encodeURIComponent(p.id)}` })));
    filter(); draw();
  }).catch(() => {});
}
$("#goto").onclick = goTo;
refreshAiStatus();
document.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); goTo(); } });

$("#company").onchange = e => {
  if (e.target.value === "__new") { location.hash = "#/new"; render(); return; }
  state.company = e.target.value;
  try { localStorage.setItem("captable.company", state.company); } catch (err) {}
  if (!$("#ask").hidden) drawChat();
  render();
};
window.addEventListener("hashchange", render);
loadCompanies().then(render).catch(e => { $("#main").innerHTML = `<div class="panel empty" role="alert"><strong>Could not reach the cap table service</strong>${esc(e.message)}</div>`; });
