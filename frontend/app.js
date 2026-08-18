/* TicketPilot demo SPA: dashboard (FR-8), operator queue + ticket view, KB. */
"use strict";

const $ = (sel, el) => (el || document).querySelector(sel);
const main = $("#main");
const tip = $("#tip");
const cache = new Map();

async function api(url) {
  if (cache.has(url)) return cache.get(url);
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} → HTTP ${r.status}`);
  const data = await r.json();
  cache.set(url, data);
  return data;
}

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

const CATS = {
  billing:   {label: "Біллінг",    color: "var(--c1)"},
  technical: {label: "Технічна",   color: "var(--c2)"},
  delivery:  {label: "Доставка",   color: "var(--c3)"},
  return:    {label: "Повернення", color: "var(--c4)"},
  other:     {label: "Інше",       color: "var(--c5)"},
};
const ASSIST = {
  accepted: "прийнято", edited: "відредаговано", rejected: "відхилено",
  refused: "відмова системи", routed_human: "на людину", none: "без асиста",
};
const SIGNALS = {churn_threat: "відтік", legal_threat: "юр. загроза",
                 repeat_contact: "повторне", vip: "VIP"};
const CHANNELS = {email: "email", chat: "чат", web_form: "форма"};
const REASONS = {
  no_kb_article: "немає статті в KB", ambiguous_request: "неоднозначне питання",
  missing_data_access: "немає доступу до даних", low_confidence: "низька впевненість",
  emotional_escalation: "емоційне звернення",
};

let SIM = localStorage.getItem("tp_sim") === "1";

const fmtDT = s => s ? s.replace("T", " ").slice(0, 16) : "—";
const pct = (x, d = 1) => `${(x * 100).toFixed(d)}%`;

function catChip(cat, predicted) {
  const m = CATS[cat] || {label: cat, color: "var(--muted)"};
  const t = predicted ? " title=\"передбачено системою\"" : "";
  return `<span class="chip"${t}><span class="dot" style="background:${m.color}"></span>${m.label}${predicted ? " ·AI" : ""}</span>`;
}
const prioBadge = p => `<span class="badge ${p.toLowerCase()}">${p}</span>`;
const signalChips = sig => (sig || []).map(s =>
  `<span class="chip">${SIGNALS[s] || s}</span>`).join(" ");
const assistLabel = a => `<span class="assist ${a}">${ASSIST[a] || a}</span>`;
const confMeter = c => `<span class="conf-track"><span class="conf-fill" style="width:${Math.round(c * 100)}%"></span></span><span class="conf-num">${c.toFixed(2)}</span>`;

/* ---------------------------------------------------------------- tooltip */
function bindTips(root) {
  root.querySelectorAll("[data-tip]").forEach(el => {
    el.addEventListener("mousemove", e => {
      tip.innerHTML = el.dataset.tip;
      tip.hidden = false;
      const w = tip.offsetWidth, h = tip.offsetHeight;
      let x = e.clientX + 14, y = e.clientY - h - 10;
      if (x + w > innerWidth - 8) x = e.clientX - w - 14;
      if (y < 8) y = e.clientY + 16;
      tip.style.left = x + "px";
      tip.style.top = y + "px";
    });
    el.addEventListener("mouseleave", () => { tip.hidden = true; });
  });
}

/* ---------------------------------------------------------------- charts */
function roundTop(x, y, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h} L${x},${y + r} Q${x},${y} ${x + r},${y} L${x + w - r},${y} Q${x + w},${y} ${x + w},${y + r} L${x + w},${y + h} Z`;
}
function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (v <= m * p) return m * p;
  return 10 * p;
}

function barChart({labels, values, fmt, target, targetLabel}) {
  const W = 520, H = 210, L = 42, R = 10, T = 14, B = 26;
  const iw = W - L - R, ih = H - T - B;
  const max = niceMax(Math.max(...values, target || 0) * 1.1);
  const y = v => T + ih - (v / max) * ih;
  const n = values.length;
  const bw = Math.min(56, iw / n * 0.55);
  const step = iw / n;
  let s = "";
  for (const g of [0.5, 1]) {
    const gy = y(max * g);
    s += `<line x1="${L}" y1="${gy}" x2="${W - R}" y2="${gy}" stroke="var(--grid)" stroke-width="1"/>`;
    s += `<text class="ticks" x="${L - 6}" y="${gy + 3.5}" text-anchor="end">${fmt(max * g)}</text>`;
  }
  values.forEach((v, i) => {
    const x = L + step * i + (step - bw) / 2;
    s += `<path d="${roundTop(x, y(v), bw, T + ih - y(v), 4)}" fill="var(--series)"/>`;
    s += `<text class="ticks" x="${L + step * i + step / 2}" y="${y(v) - 5}" text-anchor="middle" fill="var(--ink-2)">${fmt(v)}</text>`;
    s += `<text class="axis-label" x="${L + step * i + step / 2}" y="${H - 8}" text-anchor="middle">${esc(labels[i])}</text>`;
    s += `<rect x="${L + step * i}" y="${T}" width="${step}" height="${ih}" fill="transparent" data-tip="${esc(labels[i])}: <b>${fmt(v)}</b>"/>`;
  });
  if (target != null) {
    const ty = y(target);
    s += `<line x1="${L}" y1="${ty}" x2="${W - R}" y2="${ty}" stroke="var(--baseline)" stroke-width="1.5" stroke-dasharray="5 4"/>`;
    s += `<text class="ticks" x="${W - R}" y="${ty - 4}" text-anchor="end">${esc(targetLabel || "ціль")}</text>`;
  }
  s += `<line x1="${L}" y1="${T + ih}" x2="${W - R}" y2="${T + ih}" stroke="var(--baseline)" stroke-width="1"/>`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img">${s}</svg>`;
}

function lineChart({labels, values, target, targetLabel, fmt}) {
  const W = 520, H = 210, L = 46, R = 12, T = 14, B = 26;
  const iw = W - L - R, ih = H - T - B;
  const max = niceMax(Math.max(...values, target || 0) * 1.15);
  const y = v => T + ih - (v / max) * ih;
  const x = i => L + (values.length === 1 ? iw / 2 : (iw * i) / (values.length - 1));
  let s = "";
  for (const g of [0.5, 1]) {
    const gy = y(max * g);
    s += `<line x1="${L}" y1="${gy}" x2="${W - R}" y2="${gy}" stroke="var(--grid)"/>`;
    s += `<text class="ticks" x="${L - 6}" y="${gy + 3.5}" text-anchor="end">${fmt(max * g)}</text>`;
  }
  if (target != null) {
    const ty = y(target);
    s += `<line x1="${L}" y1="${ty}" x2="${W - R}" y2="${ty}" stroke="var(--baseline)" stroke-width="1.5" stroke-dasharray="5 4"/>`;
    s += `<text class="ticks" x="${W - R}" y="${ty - 4}" text-anchor="end">${esc(targetLabel || "ціль")}</text>`;
  }
  const pts = values.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  s += `<polyline points="${pts}" fill="none" stroke="var(--series)" stroke-width="2" stroke-linejoin="round"/>`;
  values.forEach((v, i) => {
    s += `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="var(--series)" stroke="var(--surface)" stroke-width="2"/>`;
    s += `<text class="axis-label" x="${x(i)}" y="${H - 8}" text-anchor="middle">${esc(labels[i])}</text>`;
    s += `<rect x="${x(i) - 18}" y="${T}" width="36" height="${ih}" fill="transparent" data-tip="${esc(labels[i])}: <b>${fmt(v)}</b>"/>`;
  });
  s += `<line x1="${L}" y1="${T + ih}" x2="${W - R}" y2="${T + ih}" stroke="var(--baseline)"/>`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img">${s}</svg>`;
}

function histChart({bins, fmtX}) {
  const W = 520, H = 190, L = 36, R = 10, T = 12, B = 24;
  const iw = W - L - R, ih = H - T - B;
  const max = niceMax(Math.max(...bins.map(b => b.n)));
  const y = v => T + ih - (v / max) * ih;
  const bw = iw / bins.length;
  let s = `<line x1="${L}" y1="${y(max)}" x2="${W - R}" y2="${y(max)}" stroke="var(--grid)"/>` +
          `<text class="ticks" x="${L - 5}" y="${y(max) + 3.5}" text-anchor="end">${max}</text>`;
  bins.forEach((b, i) => {
    const x = L + i * bw;
    s += `<path d="${roundTop(x + 1, y(b.n), bw - 2, T + ih - y(b.n), 3)}" fill="var(--series)"/>`;
    s += `<rect x="${x}" y="${T}" width="${bw}" height="${ih}" fill="transparent" data-tip="впевненість ${fmtX(b.x0)}–${fmtX(b.x0 + 0.05)}: <b>${b.n}</b>"/>`;
    if (i % 2 === 0)
      s += `<text class="ticks" x="${x}" y="${H - 8}" text-anchor="middle">${fmtX(b.x0)}</text>`;
  });
  s += `<line x1="${L}" y1="${T + ih}" x2="${W - R}" y2="${T + ih}" stroke="var(--baseline)"/>`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img">${s}</svg>`;
}

function hbars({items, fmt}) {
  const W = 520, rowH = 30, L = 168, R = 54;
  const H = items.length * rowH + 6;
  const iw = W - L - R;
  const max = niceMax(Math.max(...items.map(i => i.value)));
  let s = "";
  items.forEach((it, i) => {
    const y = 3 + i * rowH, bh = 14;
    const w = Math.max(2, (it.value / max) * iw);
    s += `<text class="axis-label" x="${L - 8}" y="${y + bh - 1}" text-anchor="end">${esc(it.label)}</text>`;
    s += `<rect x="${L}" y="${y}" width="${w}" height="${bh}" rx="4" fill="var(--series)"/>`;
    s += `<text class="ticks" x="${L + w + 6}" y="${y + bh - 2}" fill="var(--ink-2)">${fmt(it.value)}</text>`;
    s += `<rect x="0" y="${y - 3}" width="${W}" height="${rowH}" fill="transparent" data-tip="${esc(it.label)}: <b>${fmt(it.value)}</b>"/>`;
  });
  return `<svg viewBox="0 0 ${W} ${H}" role="img">${s}</svg>`;
}

/* ---------------------------------------------------------------- views */
function setNav(route) {
  document.querySelectorAll("#nav a").forEach(a =>
    a.classList.toggle("active", a.dataset.route === route));
}

async function viewDashboard() {
  setNav("dashboard");
  main.innerHTML = `<div class="empty">Завантаження…</div>`;
  const s = await api("/api/summary");
  const exp = s.pilot.exp, ctrl = s.pilot.ctrl;
  const t = s.targets;
  const kpi = (label, value, targetText, ok) => `
    <div class="card kpi">
      <div class="kpi-label">${label}</div>
      <div class="kpi-value">${value}</div>
      <div class="kpi-target">${targetText}
        <span class="status ${ok ? "ok" : "bad"}">${ok ? "✓ ціль досягнуто" : "✗ нижче цілі"}</span>
      </div>
    </div>`;

  const reasons = Object.entries(s.drafts.refusal_reasons)
    .map(([k, v]) => ({label: REASONS[k] || k, value: v}))
    .sort((a, b) => b.value - a.value);
  const catsItems = Object.entries(s.categories)
    .map(([k, v]) => ({label: CATS[k]?.label || k, value: v}))
    .sort((a, b) => b.value - a.value);

  main.innerHTML = `
    <h1>Панель метрик</h1>
    <div class="page-sub">Пілот: ${s.meta.pilot_start}, ${s.meta.pilot_weeks} тижнів ·
      ${s.meta.tickets_pilot} звернень (baseline: ${s.meta.tickets_baseline} за
      ${s.meta.baseline_months} міс.) · A/B за операторами: exp ${exp.n} / ctrl ${ctrl.n}</div>

    <div class="grid kpis">
      ${kpi("AHT, exp-група", `${exp.aht.toFixed(1)} хв`,
            `ціль ≤ 19 · ctrl ${ctrl.aht.toFixed(1)} · baseline ${s.baseline.aht.toFixed(1)}`, t[0].ok)}
      ${kpi("Прийнято чернеток (<20% правок)", pct(s.actions.accept_rule_rate),
            "ціль ≥ 55%", t[1].ok)}
      ${kpi("Точність маршрутизації", pct(1 - exp.misroute),
            `ціль ≥ 94% · ctrl ${pct(1 - ctrl.misroute)}`, t[2].ok)}
      ${kpi("Вартість AI на звернення", `$${s.drafts.cost_mean.toFixed(4)}`,
            `${pct(s.drafts.cost_share, 2)} людської ($${s.drafts.human_cost.toFixed(2)}) · ціль ≤ 1.5%`, t[3].ok)}
    </div>

    <div class="grid charts-2 section-gap">
      <div class="card chart-card">
        <h2>AHT за групами</h2>
        <div class="chart-sub">середній час обробки, хв · пунктир — ціль 19 хв</div>
        <div class="chart">${barChart({
          labels: ["baseline", "control", "experiment"],
          values: [s.baseline.aht, ctrl.aht, exp.aht],
          fmt: v => v.toFixed(0), target: 19, targetLabel: "ціль 19"})}</div>
      </div>
      <div class="card chart-card">
        <h2>Прийняття чернеток по тижнях</h2>
        <div class="chart-sub">частка accepted-by-rule · крива довіри операторів</div>
        <div class="chart">${lineChart({
          labels: s.weekly.map(w => "т" + w.week),
          values: s.weekly.map(w => w.rate * 100),
          fmt: v => v.toFixed(0) + "%", target: 55, targetLabel: "ціль 55%"})}</div>
      </div>
      <div class="card chart-card">
        <h2>Розподіл впевненості класифікатора</h2>
        <div class="chart-sub">чернетки (n=${s.drafts.draft}) · для калібрування порога відмови</div>
        <div class="chart">${histChart({bins: s.confidence_hist, fmtX: v => v.toFixed(2)})}</div>
      </div>
      <div class="card chart-card">
        <h2>Причини відмов системи</h2>
        <div class="chart-sub">FR-6: явна відмова замість чернетки (n=${s.drafts.refuse})</div>
        <div class="chart">${hbars({items: reasons, fmt: v => v})}</div>
      </div>
    </div>

    <div class="grid tiles-4 section-gap">
      <div class="card kpi small"><div class="kpi-label">FRT, год</div>
        <div class="kpi-value">${exp.frt_h.toFixed(1)}</div>
        <div class="kpi-target">ctrl ${ctrl.frt_h.toFixed(1)} · baseline ${s.baseline.frt_h.toFixed(1)}</div></div>
      <div class="card kpi small"><div class="kpi-label">CSAT</div>
        <div class="kpi-value">${exp.csat.toFixed(2)}</div>
        <div class="kpi-target">ctrl ${ctrl.csat.toFixed(2)} <span class="status ${t[4].ok ? "ok" : "bad"}">${t[4].ok ? "✓" : "✗"}</span></div></div>
      <div class="card kpi small"><div class="kpi-label">Латентність чернетки</div>
        <div class="kpi-value">${(s.drafts.latency_p95 / 1000).toFixed(1)} с</div>
        <div class="kpi-target">p95 (NFR ≤ 4 с) · p50 ${(s.drafts.latency_p50 / 1000).toFixed(1)} с</div></div>
      <div class="card kpi small"><div class="kpi-label">Anti-метрика</div>
        <div class="kpi-value">${s.drafts.audit_flags}</div>
        <div class="kpi-target">прийнято з фактичною помилкою (всього помилок: ${s.drafts.errors})</div></div>
    </div>

    <div class="grid cols-2 section-gap">
      <div class="card chart-card">
        <h2>Звернення за категоріями</h2>
        <div class="chart-sub">період пілоту, фінальна категорія</div>
        <div class="chart">${hbars({items: catsItems, fmt: v => v})}</div>
      </div>
      <div class="card">
        <h2>Критерії приймання пілоту</h2>
        ${t.map(x => `<div class="alert ${x.ok ? "good" : "bad"}">
            ${x.ok ? "✓" : "✗"} ${esc(x.name)} — <b>${esc(x.value)}</b></div>`).join("")}
        <div class="ops-note">Рішення системи: чернетка ${s.drafts.draft} ·
          відмова ${s.drafts.refuse} · на людину ${s.drafts.route_human} ·
          дії операторів: ${s.actions.accepted} прийнято / ${s.actions.edited} правки /
          ${s.actions.rejected} відхилено</div>
      </div>
    </div>`;
  bindTips(main);
}

/* ---------------------------------------------------------------- queue */
function queueParams() {
  const h = location.hash;
  const qi = h.indexOf("?");
  return new URLSearchParams(qi >= 0 ? h.slice(qi + 1) : "");
}

async function viewQueue() {
  setNav("queue");
  const p = queueParams();
  const phase = p.get("phase") || "pilot";
  const cat = p.get("cat") || "";
  const st = p.get("st") || "";
  const q = p.get("q") || "";
  const page = parseInt(p.get("page") || "1", 10);

  main.innerHTML = `<div class="empty">Завантаження…</div>`;
  const data = await api(`/api/tickets?phase=${phase}&cat=${cat}&st=${st}&q=${encodeURIComponent(q)}&page=${page}`);
  const pages = Math.max(1, Math.ceil(data.total / data.size));

  const opt = (v, label, cur) => `<option value="${v}"${v === cur ? " selected" : ""}>${label}</option>`;
  main.innerHTML = `
    <h1>Черга звернень</h1>
    <div class="page-sub">${phase === "pilot" ? "період пілоту — з рішеннями системи" : "baseline — до впровадження"}</div>
    <div class="filters">
      <select id="fPhase">${opt("pilot", "Пілот", phase)}${opt("baseline", "Baseline", phase)}</select>
      <select id="fCat">${opt("", "Всі категорії", cat)}${Object.entries(CATS).map(([k, m]) => opt(k, m.label, cat)).join("")}</select>
      <select id="fSt">${opt("", "Всі статуси", st)}${Object.entries(ASSIST).map(([k, l]) => opt(k, l, st)).join("")}</select>
      <input type="search" id="fQ" placeholder="Пошук: id, тема, текст, клієнт…" value="${esc(q)}">
      <span class="count-note">${data.total} звернень</span>
    </div>
    <div class="card" style="padding:0 4px">
      <table class="list">
        <thead><tr>
          <th>Створено</th><th>Канал</th><th>Звернення</th><th>Клієнт</th>
          <th>Категорія</th><th>Пріо</th><th>Сигнали</th><th>Статус AI</th>
        </tr></thead>
        <tbody>
          ${data.rows.map(r => `
            <tr data-id="${r.ticket_id}">
              <td class="dt">${fmtDT(r.created_at)}</td>
              <td><span class="chip">${CHANNELS[r.channel]}</span></td>
              <td><div class="mono">${r.ticket_id}</div><div class="snippet">${esc(r.snippet)}</div></td>
              <td>${esc(r.customer)}${r.vip ? ' <span class="badge vip">VIP</span>' : ""}</td>
              <td>${catChip(r.category, r.predicted)}</td>
              <td>${prioBadge(r.priority)}</td>
              <td>${signalChips(r.signals)}</td>
              <td>${assistLabel(r.assist)}</td>
            </tr>`).join("") || `<tr><td colspan="8"><div class="empty">Нічого не знайдено</div></td></tr>`}
        </tbody>
      </table>
    </div>
    <div class="pager">
      <button id="prev" ${page <= 1 ? "disabled" : ""}>← Назад</button>
      <span>сторінка ${page} з ${pages}</span>
      <button id="next" ${page >= pages ? "disabled" : ""}>Далі →</button>
    </div>`;

  const nav = (np) => {
    const sp = new URLSearchParams();
    const vals = {phase: $("#fPhase").value, cat: $("#fCat").value, st: $("#fSt").value,
                  q: $("#fQ").value, page: np};
    for (const [k, v] of Object.entries(vals)) if (v && v !== "1") sp.set(k, v);
    location.hash = "#/queue?" + sp.toString();
  };
  ["fPhase", "fCat", "fSt"].forEach(id => $("#" + id).addEventListener("change", () => nav(1)));
  $("#fQ").addEventListener("keydown", e => { if (e.key === "Enter") nav(1); });
  $("#prev").addEventListener("click", () => nav(page - 1));
  $("#next").addEventListener("click", () => nav(page + 1));
  main.querySelectorAll("tr[data-id]").forEach(tr =>
    tr.addEventListener("click", () => { location.hash = "#/ticket/" + tr.dataset.id; }));
}

/* ---------------------------------------------------------------- ticket */
function highlightEntities(body, entities) {
  const spans = (entities || []).filter(e => e.field === "body")
    .sort((a, b) => a.start - b.start);
  let out = "", pos = 0;
  for (const s of spans) {
    if (s.start < pos) continue;
    out += esc(body.slice(pos, s.start));
    out += `<mark class="ent" title="${esc(s.type)}${s.corrupted ? " · пошкоджений (actual: " + esc(s.actual) + ")" : ""}">${esc(body.slice(s.start, s.end))}</mark>`;
    pos = s.end;
  }
  out += esc(body.slice(pos));
  return out;
}

function diffHtml(diff) {
  return `<div class="diff">${diff.split("\n").map(l => {
    let cls = "";
    if (l.startsWith("+++") || l.startsWith("---")) cls = "hunk";
    else if (l.startsWith("@@")) cls = "hunk";
    else if (l.startsWith("+")) cls = "add";
    else if (l.startsWith("-")) cls = "del";
    return `<div class="l ${cls}">${esc(l) || "&nbsp;"}</div>`;
  }).join("")}</div>`;
}

async function viewTicket(id) {
  setNav("queue");
  main.innerHTML = `<div class="empty">Завантаження…</div>`;
  const d = await api("/api/ticket/" + id);
  const {ticket: t, gold: g, ops, customer: c, draft, action, operator} = d;

  const bodyHtml = SIM ? highlightEntities(t.body, g.entities)
                       : esc(t.body);

  const aiPanel = () => {
    if (!draft) {
      const why = ops && ops.arm === "ctrl" ? "Контрольна група — AI вимкнено (A/B)"
        : ops && ops.arm === "none" ? "Оператор поза пілотом — AI вимкнено"
        : "Baseline-період — системи ще не було";
      return `<div class="card"><h2>AI-асист</h2><div class="empty">${why}</div></div>`;
    }
    const p = draft.predicted;
    let inner = `
      <div class="kv">
        <div class="k">Категорія</div><div>${catChip(p.category, true)} <span class="ops-note">${esc(p.subcategory)}</span></div>
        <div class="k">Впевненість</div><div>${confMeter(p.confidence)}</div>
        <div class="k">Пріоритет</div><div>${prioBadge(p.priority)}</div>
        <div class="k">Маршрут</div><div>${esc(p.route_group)} ${confMeter(p.routing_confidence)}</div>
        <div class="k">Латентність</div><div>${draft.latency_ms} мс · $${draft.cost_usd.toFixed(4)}</div>
      </div>`;
    if (draft.entities.length) {
      inner += `<h2 style="margin-top:14px">Сутності</h2><div class="kv">` +
        draft.entities.map(e => `<div class="k">${esc(e.type)}</div>
          <div><code>${esc(e.text)}</code>${e.norm && e.norm !== e.text ? ` → <code>${esc(e.norm)}</code>` : ""} ${confMeter(e.confidence)}</div>`).join("") +
        `</div>`;
    }
    return `<div class="card"><h2>AI-асист</h2>${inner}</div>`;
  };

  const draftPanel = () => {
    if (!draft) return "";
    if (draft.action !== "draft") {
      return `<div class="card refuse-card">
        <h2>${draft.action === "refuse" ? "Явна відмова (FR-6)" : "Маршрутизовано людині"}</h2>
        <p>${esc(draft.refuse_reason_text || REASONS[draft.refuse_reason] || draft.refuse_reason)}</p>
        <div class="ops-note">Оператор відповідає вручну; система показала категорію і посилання для пошуку.</div>
      </div>`;
    }
    let out = `<div class="card">
      <h2>Чернетка відповіді</h2>
      <div class="draft-text">${esc(draft.text)}</div>
      <div class="cite-row">${draft.citations.map(cid =>
        `<a class="chip solid" href="#/kb/${cid}">джерело ${cid}</a>`).join("")}</div>
    </div>`;
    if (action) {
      let extra = "";
      if (action.action === "edited") {
        extra = `<div class="kv" style="margin:8px 0">
            <div class="k">Частка правок</div><div>${pct(action.edit_ratio)} ${action.accepted_by_rule ? '<span class="status ok">✓ рахується прийнятою (&lt;20%)</span>' : ""}</div>
            <div class="k">Час рев'ю</div><div>${action.review_seconds} с</div>
          </div>` + diffHtml(action.diff || "");
      } else if (action.action === "rejected") {
        extra = `<div class="alert bad">Причина: ${esc(action.reject_reason)}</div>`;
      }
      out += `<div class="card">
        <h2>Дія оператора (FR-7)</h2>
        <div class="meta-row">${assistLabel(action.action)}
          <span class="ops-note">${esc(operator ? operator.name : action.operator_id)} · ${fmtDT(action.decided_at)}</span></div>
        ${extra}
      </div>`;
    }
    return out;
  };

  const simPanel = () => {
    if (!SIM) return "";
    let rows = `
      <div class="k">Голд-категорія</div><div>${catChip(g.category)} <span class="ops-note">${esc(g.subcategory)}</span></div>
      <div class="k">Очікувана дія</div><div>${esc(g.expected_action)}${g.refuse_reason ? ` (${esc(g.refuse_reason)})` : ""}</div>
      <div class="k">Ambiguous / emo</div><div>${g.ambiguous ? "так" : "ні"} / ${g.emotional ? "так" : "ні"}</div>
      <div class="k">KB покриття</div><div>${g.kb_article_ids.map(x => `<a href="#/kb/${x}">${x}</a>`).join(", ") || "—"}</div>`;
    let alerts = "";
    if (draft && draft._sim) {
      const s = draft._sim;
      if (s.factual_error)
        alerts += `<div class="alert bad">Фактична помилка в чернетці: ${esc(s.factual_error.type)} — ${esc(s.factual_error.detail)}</div>`;
      if (s.should_have_refused)
        alerts += `<div class="alert bad">Мала бути відмова, але система згенерувала чернетку</div>`;
      if (s.missed_emotional)
        alerts += `<div class="alert bad">Пропущене емоційне звернення</div>`;
      if (!s.category_correct)
        alerts += `<div class="alert bad">Класифікація не збігається з голдом</div>`;
    }
    if (action && action._sim && action._sim.audit_flag)
      alerts += `<div class="alert bad"><b>ANTI-МЕТРИКА:</b> помилку не помічено — чернетку прийнято</div>`;
    if (draft && draft._sim && !alerts) alerts = `<div class="alert good">Симуляція: без прихованих проблем</div>`;
    return `<div class="card sim-card"><div class="sim-title">_sim · синтетична правда (в реальній системі не існує)</div>
      <div class="kv">${rows}</div>${alerts}</div>`;
  };

  const opsPanel = () => {
    if (!ops) return "";
    return `<div class="card">
      <h2>Операційний лог</h2>
      <div class="kv">
        <div class="k">Група (призначено)</div><div>${esc(ops.assigned_group)}
          ${ops.misrouted ? '<span class="badge warn">мисрутинг</span>' : ""}</div>
        <div class="k">Група (фінальна)</div><div>${esc(ops.final_group)}</div>
        <div class="k">Оператор</div><div>${esc(operator ? operator.name : ops.operator_id)} <span class="chip">${ops.arm}</span></div>
        <div class="k">FRT / AHT / пошук</div><div>${(ops.frt_minutes / 60).toFixed(1)} год / ${ops.aht_minutes} хв / ${ops.search_minutes} хв</div>
        <div class="k">Ескалація L2</div><div>${ops.escalated_l2 ? "так" : "ні"}</div>
        <div class="k">CSAT</div><div>${ops.csat ?? "—"}</div>
      </div>
    </div>`;
  };

  main.innerHTML = `
    <a class="back" href="#/queue">← до черги</a>
    <h1>${t.ticket_id}</h1>
    <div class="meta-row">
      <span class="chip">${CHANNELS[t.channel]}</span>
      <span class="dt">${fmtDT(t.created_at)}</span>
      ${prioBadge(g.priority)}
      ${signalChips(g.signals)}
    </div>
    <div class="ticket-grid section-gap">
      <div>
        <div class="card">
          ${t.subject ? `<div class="msg-subject">${esc(t.subject)}</div>` : ""}
          <div class="msg-body">${bodyHtml}</div>
        </div>
        <div class="card">
          <h2>Клієнт</h2>
          <div class="kv">
            <div class="k">Ім'я</div><div>${esc(c.name)} ${c.segment === "vip" ? '<span class="badge vip">VIP</span>' : ""}</div>
            <div class="k">Email / тел.</div><div>${esc(c.email)} · ${esc(c.phone)}</div>
            <div class="k">Місто</div><div>${esc(c.city)}</div>
            <div class="k">Замовлення</div><div>${d.orders.map(o =>
              `<div><code>${o.order_id}</code> · ${esc(o.product)} · $${o.amount_usd} · ${o.status} <span class="dt">${o.order_date}</span></div>`).join("") || "—"}</div>
          </div>
        </div>
        ${d.prior.length ? `<div class="card"><h2>Попередні звернення</h2>${
          d.prior.map(p => `<div><a href="#/ticket/${p.ticket_id}" class="mono">${p.ticket_id}</a>
            <span class="dt">${fmtDT(p.created_at)}</span><div class="snippet">${esc(p.snippet)}</div></div>`).join("")
        }</div>` : ""}
        ${opsPanel()}
      </div>
      <div>
        ${aiPanel()}
        ${draftPanel()}
        ${simPanel()}
      </div>
    </div>`;
}

/* ---------------------------------------------------------------- kb */
async function viewKB(id) {
  setNav("kb");
  main.innerHTML = `<div class="empty">Завантаження…</div>`;
  if (id) {
    const a = await api("/api/kb/" + id);
    const stale = a.updated_at < "2024-06";
    main.innerHTML = `
      <a class="back" href="#/kb">← до бази знань</a>
      <h1>${esc(a.title)}</h1>
      <div class="meta-row">
        <span class="chip mono">${a.kb_id}</span>
        ${catChip(a.category)}
        <span class="chip">v${a.version} · оновлено ${a.updated_at}</span>
        ${stale ? '<span class="badge warn">давно не оновлювалась</span>' : ""}
      </div>
      <div class="card section-gap"><div class="kb-body">${esc(a.body)}</div></div>
      ${SIM && a._sim && a._sim.outdated ? `<div class="card sim-card">
        <div class="sim-title">_sim</div>
        <div class="alert bad">Стаття застаріла і суперечить <a href="#/kb/${a._sim.contradicts}">${a._sim.contradicts}</a>,
        але має status="active" — пастка з ризику 1.8</div></div>` : ""}`;
    return;
  }
  const {articles} = await api("/api/kb");
  main.innerHTML = `
    <h1>База знань</h1>
    <div class="page-sub">${articles.length} статей · джерела для чернеток (FR-5)</div>
    <div class="kb-list">
      ${articles.map(a => `
        <div class="card kb-item" data-id="${a.kb_id}">
          <div><span class="chip mono">${a.kb_id}</span> ${catChip(a.category)}
            ${a.updated_at < "2024-06" ? '<span class="badge warn">стара</span>' : ""}
            ${SIM && a._sim && a._sim.outdated ? '<span class="badge warn">_sim: застаріла</span>' : ""}</div>
          <h2 style="margin-top:8px">${esc(a.title)}</h2>
          <div class="snippet">${esc(a.body.slice(0, 140))}…</div>
          <div class="kb-meta">оновлено ${a.updated_at} · v${a.version}</div>
        </div>`).join("")}
    </div>`;
  main.querySelectorAll(".kb-item").forEach(el =>
    el.addEventListener("click", () => { location.hash = "#/kb/" + el.dataset.id; }));
}

/* ------------------------------------------------------------------ live */
/* The real Zammad flow: what the add-on proposed vs what the operator sent.
   Never cached and polled on a timer — the operator is working right now. */

const AI_ACTION = {
  draft: "чернетка", refuse: "відмова", route_human: "на людину",
};
const VERDICT = {
  accepted: "відправлено без змін", edited: "відредаговано", rejected: "переписано",
};
const MAILPIT_IN = "http://localhost:8026";
const MAILPIT_OUT = "http://localhost:8025";

let LIVE_TIMER = null;
let LIVE_OPEN = null;
let LIVE_AUTO = true;

function stopLive() {
  if (LIVE_TIMER) { clearTimeout(LIVE_TIMER); LIVE_TIMER = null; }
}

async function viewLive() {
  setNav("live");
  if (!$("#liveWrap")) main.innerHTML = `<div class="empty">Завантаження…</div>`;
  const r = await fetch("/api/live", {cache: "no-store"});
  if (!r.ok) throw new Error(`/api/live → HTTP ${r.status}`);
  renderLive(await r.json());
  stopLive();
  if (LIVE_AUTO) {
    LIVE_TIMER = setTimeout(() => {
      if (location.hash.startsWith("#/live")) viewLive().catch(() => {});
    }, 3000);
  }
}

function verdictCell(row) {
  const fb = row.feedback;
  if (row.action !== "draft") return `<span class="muted-cell">—</span>`;
  if (!fb) return `<span class="assist none">чекає на оператора</span>`;
  const rule = fb.accepted_by_rule && fb.action !== "accepted"
    ? ` <span class="badge ok" data-tip="правок менше 20% — за критерієм брифу рахується прийнятою">≈прийнято</span>` : "";
  return `<span class="assist ${fb.action}">${VERDICT[fb.action] || fb.action}</span>`
       + ` <span class="edit-pct">${pct(fb.edit_ratio, 0)} правок</span>${rule}`;
}

function shadowBlock(row) {
  // No shadow row for this ticket (shadow mode never ran, or hasn't reached it yet):
  // render nothing at all rather than an empty box -- absence here is the common case.
  const s = row.shadow;
  if (!s) return "";

  if (s.error) {
    return `<div class="kv section-gap">
      <div class="k">Тіньовий двигун</div>
      <div><span class="chip mono">${esc(s.engine)}</span>
        <span class="badge warn" data-tip="${esc(s.error)}">помилка тіньового прогону</span></div>
    </div>`;
  }

  const p = row.predicted, sp = s.predicted;
  const agree = row.action === s.action && p.category === sp.category
    && p.subcategory === sp.subcategory && p.route_group === sp.route_group
    && p.priority === sp.priority;
  const verdict = agree
    ? `<span class="assist accepted">згоден з основним</span>`
    : `<span class="assist rejected">розійшовся з основним</span>`;

  const editRow = ("edit_ratio" in s)
    ? `<div class="k">Правки (контрфакт.)</div>
       <div><span class="edit-pct">основний ${pct(row.feedback.edit_ratio, 0)}</span> ·
       <span class="edit-pct">тіньовий ${pct(s.edit_ratio, 0)}</span>
       <span class="hint">(порівняно з тим, що оператор реально надіслав)</span></div>`
    : "";

  return `<div class="kv section-gap">
    <div class="k">Тіньовий двигун</div>
    <div class="mono">${esc(s.engine)}</div>
    <div class="k">Тіньовий прогноз</div>
    <div>${catChip(sp.category)} ${esc(sp.subcategory)} ${confMeter(sp.confidence)} · ${verdict}</div>
    <div class="k">Тіньове рішення</div>
    <div>${AI_ACTION[s.action] || s.action} · ${esc(sp.route_group)} · ${prioBadge(sp.priority)}</div>
    ${editRow}
  </div>`;
}

function livePanel(row) {
  const fb = row.feedback;
  const p = row.predicted;
  const meta = `
    <div class="kv">
      <div class="k">Клієнт</div><div>${esc(row.customer_name || "—")} · ${esc(row.customer_email || "—")}</div>
      <div class="k">Класифікація</div><div>${catChip(p.category)} ${esc(p.subcategory)} ${confMeter(p.confidence)}</div>
      <div class="k">Маршрут</div><div>${esc(p.route_group)} · ${prioBadge(p.priority)}</div>
      <div class="k">Джерела</div><div>${(row.citations || []).map(c => `<a class="cite" href="#/kb/${c}">${c}</a>`).join(" ") || "—"}</div>
      <div class="k">Сутності</div><div>${(row.entities || []).map(e => `<span class="chip" data-tip="${esc(e.type)} · впевненість ${e.confidence}">${esc(e.text)}</span>`).join(" ") || "—"}</div>
      <div class="k">Модель</div><div class="mono">${esc(row.model_version)}</div>
      ${row.arm ? `<div class="k">Арм (A/B)</div><div><span class="chip mono">${esc(row.arm)}</span>
        <span class="hint">основний двигун для цього тікета</span></div>` : ""}
    </div>${shadowBlock(row)}`;

  if (row.action !== "draft") {
    return `<div class="live-panel">${meta}
      <div class="refusal">
        <b>Система не дала чернетки:</b> ${esc(REASONS[row.refuse_reason] || row.refuse_reason || "маршрут на людину")}<br>
        ${esc(row.refuse_reason_text || "Звернення емоційно заряджене — за політикою чернетка не генерується.")}
      </div></div>`;
  }

  const sent = fb ? `
      <div class="live-col">
        <h4>Що оператор відправив ${verdictCell(row)}</h4>
        <pre class="draft-text">${esc(fb.sent_text || "")}</pre>
      </div>` : `
      <div class="live-col">
        <h4>Що оператор відправив</h4>
        <div class="empty">Ще не відповів. Відкрий тікет у Zammad, натисни на текст чернетки
        у внутрішній нотатці, встав його у відповідь і надішли.</div>
      </div>`;

  const diff = fb && fb.action !== "accepted" && fb.diff
    ? `<h4>Що саме змінив оператор <span class="hint">(це і є навчальний матеріал для наступної версії)</span></h4>${diffHtml(fb.diff)}`
    : "";

  return `<div class="live-panel">${meta}
    <div class="live-cols">
      <div class="live-col">
        <h4>Чернетка системи</h4>
        <pre class="draft-text">${esc(row.text || "")}</pre>
      </div>
      ${sent}
    </div>
    ${diff}</div>`;
}

function renderLive(data) {
  const s = data.summary;
  const kpi = (label, value, sub) => `
    <div class="card kpi">
      <div class="kpi-label">${label}</div>
      <div class="kpi-value">${value}</div>
      <div class="kpi-target">${sub}</div>
    </div>`;

  main.innerHTML = `
    <div id="liveWrap">
      <h1>Живий потік із Zammad</h1>
      <div class="page-sub">
        Справжні тікети, справжні дії оператора. Оновлюється автоматично.
        Пошта: <a href="${MAILPIT_IN}" target="_blank">вхідна (від клієнтів)</a> ·
        <a href="${MAILPIT_OUT}" target="_blank">вихідна (до клієнтів)</a> ·
        <a href="http://localhost:8080" target="_blank">Zammad</a>
        <label class="sim-toggle" style="float:right">
          <input type="checkbox" id="liveAuto"${LIVE_AUTO ? " checked" : ""}> автооновлення
        </label>
      </div>

      <div class="kpis">
        ${kpi("Тікетів у роботі", s.tickets,
              `чернеток ${s.drafted} · відмов ${s.refused} · на людину ${s.routed_human}`)}
        ${kpi("Відповіли операторами", `${s.answered}<span class="of"> / ${s.drafted}</span>`,
              s.pending ? `${s.pending} чекає на відповідь` : "усі чернетки опрацьовані")}
        ${kpi("Відправлено без змін", s.answered ? pct(s.untouched_rate, 0) : "—",
              `${s.counts.accepted} з ${s.answered} · ціль ≥ 55%`)}
        ${kpi("Середній обсяг правок", s.answered ? pct(s.mean_edit_ratio, 0) : "—",
              `відредаговано ${s.counts.edited} · переписано ${s.counts.rejected}`)}
        ${s.shadow && s.shadow.tickets ? kpi("Згода з тіньовим двигуном",
              s.shadow.comparable ? pct(s.shadow.action_agree_rate, 0) : "—",
              `${s.shadow.comparable} з ${s.shadow.tickets} · ${esc(s.shadow.engine || "—")}`) : ""}
        ${Object.entries(s.arms || {}).map(([arm, v]) => kpi(`A/B · арм ${esc(arm)}`,
              v.n ? pct(v.mean_edit_ratio, 0) : "—",
              `n=${v.n} · прийнято ${v.n ? pct(v.accept_rate, 0) : "—"}`)).join("")}
      </div>

      <div class="card" style="padding:0 4px">
        <table class="list">
          <thead><tr>
            <th>Тікет</th><th>Клієнт</th><th>Тема</th><th>Рішення AI</th>
            <th>Категорія</th><th>Що зробив оператор</th>
          </tr></thead>
          <tbody>
            ${data.rows.map(r => `
              <tr data-zid="${r.zammad_id}" class="${LIVE_OPEN === r.zammad_id ? "open" : ""}">
                <td><div class="mono">#${esc(r.ticket_number)}</div><div class="dt">${fmtDT(r.created_at)}</div>
                  ${r.arm ? `<span class="chip mono" style="margin-top:3px" data-tip="основний двигун для цього тікета (--engine ab)">${esc(r.arm)}</span>` : ""}</td>
                <td>${esc(r.customer_name || r.customer_email || "—")}</td>
                <td><div class="snippet">${esc(r.title || "—")}</div></td>
                <td><span class="assist ${r.action === "draft" ? "accepted" : (r.action === "refuse" ? "refused" : "routed_human")}">${AI_ACTION[r.action] || r.action}</span></td>
                <td>${catChip(r.predicted.category, true)}</td>
                <td>${verdictCell(r)}</td>
              </tr>
              ${LIVE_OPEN === r.zammad_id ? `<tr class="panel-row"><td colspan="6">${livePanel(r)}</td></tr>` : ""}
            `).join("") || `<tr><td colspan="6"><div class="empty">
                Тікетів ще немає. Надішли листи:
                <code>python scripts/demo_inbox.py --login admin@technova.test --password ...</code>
              </div></td></tr>`}
          </tbody>
        </table>
      </div>
      <div class="ops-note">Клікни на рядок, щоб побачити чернетку, відправлений текст і різницю між ними.</div>
    </div>`;

  main.querySelectorAll("tr[data-zid]").forEach(tr =>
    tr.addEventListener("click", () => {
      const id = parseInt(tr.dataset.zid, 10);
      LIVE_OPEN = LIVE_OPEN === id ? null : id;
      renderLive(data);
    }));
  $("#liveAuto").addEventListener("change", e => {
    LIVE_AUTO = e.target.checked;
    if (LIVE_AUTO) viewLive().catch(() => {}); else stopLive();
  });
  bindTips(main);
}

/* ---------------------------------------------------------------- router */
async function route() {
  stopLive();
  const h = location.hash || "#/dashboard";
  try {
    if (h.startsWith("#/ticket/")) return await viewTicket(h.slice(9));
    if (h.startsWith("#/kb/")) return await viewKB(h.slice(5));
    if (h.startsWith("#/kb")) return await viewKB();
    if (h.startsWith("#/live")) return await viewLive();
    if (h.startsWith("#/queue")) return await viewQueue();
    return await viewDashboard();
  } catch (e) {
    main.innerHTML = `<div class="card"><h2>Помилка</h2><p>${esc(e.message)}</p>
      <p class="ops-note">Перевірте, що дані згенеровано: <code>python -m datagen generate --out data</code></p></div>`;
  }
}

window.addEventListener("hashchange", route);

const simToggle = $("#simToggle");
simToggle.checked = SIM;
simToggle.addEventListener("change", () => {
  SIM = simToggle.checked;
  localStorage.setItem("tp_sim", SIM ? "1" : "0");
  route();
});

api("/api/summary").then(s => {
  $("#footMeta").innerHTML =
    `seed ${s.meta.seed} · згенеровано ${s.meta.generated_at.slice(0, 10)}<br>` +
    `${s.meta.tickets_baseline + s.meta.tickets_pilot} тікетів`;
}).catch(() => {});

route();
