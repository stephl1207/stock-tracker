"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const pct = (v, d = 1) => v == null ? "–" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(d)}%`;
const share = (v) => v == null ? "–" : `${(v * 100).toFixed(0)}%`;
const gbp = (v) => v == null ? "–" : new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(v);
const pounds = (v) => `£${Math.round(v).toLocaleString("en-GB")}`;
const quote = (q) => !q ? "–" : q.currency === "GBp" ? `${q.value.toFixed(1)}p` : `${q.currency === "USD" ? "$" : "£"}${q.value.toFixed(2)}`;
const COLORS = ["var(--accent)", "var(--watch)", "var(--buy)", "var(--sell)"];
const RULES = { steady: "Steady", momentum: "One sector", news: "With news", index: "S&P 500 fund" };
const STATIC = "static" in document.documentElement.dataset; // published read-only copy
const WIDE = matchMedia("(min-width: 641px)");
let state = null, tab = "signals", timer = null, drawn = "";

async function api(path, method = "GET", body) {
  if (STATIC) path = `${path.replace("/api/", "data/")}.json`;
  const res = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-Requested-With": "stock-signals" },
    body: body && JSON.stringify(body) });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(Array.isArray(json.detail) ? json.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ") : json.detail || `Error ${res.status}`);
  return json;
}

function chart(dates, series, fmt, label) {
  const W = WIDE.matches ? 900 : 360, H = WIDE.matches ? 300 : 230, L = 70, R = 14, T = 14, B = 28;
  const all = Object.values(series).flat().filter((v) => v != null);
  let lo = Math.min(...all), hi = Math.max(...all);
  if (lo === hi) { lo *= 0.99; hi *= 1.01; }
  const x = (i) => L + (W - L - R) * i / Math.max(dates.length - 1, 1), y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  let svg = "";
  for (let k = 0; k < 5; k++) {
    const v = lo + (hi - lo) * k / 4;
    svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${esc(fmt(v))}</text>`;
  }
  const ticks = [...new Set((WIDE.matches ? [0, 1, 2, 3, 4] : [0, 2, 4]).map((k) => Math.round((dates.length - 1) * k / 4)))];
  ticks.forEach((i, k) => { svg += `<text x="${x(i)}" y="${H - 8}" text-anchor="${k === 0 ? "start" : k === ticks.length - 1 ? "end" : "middle"}">${esc(dates[i])}</text>`; });
  Object.values(series).forEach((vals, s) => {
    let d = "", pen = "M";
    vals.forEach((v, i) => { if (v == null) { pen = "M"; return; } d += `${pen}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = "L"; });
    svg += `<path d="${d}" fill="none" stroke="${COLORS[s]}" stroke-width="2"/>`;
  });
  const legend = Object.keys(series).map((n, s) => `<span><i style="background:${COLORS[s]}"></i>${esc(n)}</span>`).join("");
  return `<div class="legend">${legend}</div><div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${svg}</svg></div>`;
}

const figures = (rows) => `<dl class="figures">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
const table = (heads, rows) => `<div class="scroll"><table><thead><tr>${heads.map((h) => `<th${h[0] === "#" ? ' class="num"' : ""}>${h.replace("#", "")}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
const stockLink = (t, name) => `<button class="link" data-stock="${esc(t)}">${esc(name)}</button><div class="muted">${esc(t)}</div>`;

const name = (t) => state.names[t] || t;
const tone = (n) => !n || !n.count ? "–" : n.score > 0.03 ? "Good" : n.score < -0.03 ? "Bad" : "Mixed";
const failed = () => Object.entries(state.errors).map(([t, e]) => `<li>${esc(name(t))} (${esc(t)}): ${esc(e)}</li>`).join("");
const caution = () => `<div class="banner warn">Pretend money only. In past tests the main signal fell much less than the US market in crashes, but earned less in long rises. It is not proven to make more than an index fund.</div>`;

function orders(o) {
  const line = (word, list) => list.length ? `<b class="${word}">${word}</b> ${list.map((t) => `${esc(name(t))} (${esc(t)})${word !== "SELL" && o.shares[t] < 1 ? `, ${share(o.shares[t])}` : ""}`).join("; ")}` : "";
  const parts = [line("SELL", o.sell), line("BUY", o.buy), line("HOLD", o.hold)].filter(Boolean);
  const even = o.pending && o.hold.length && Object.keys(o.shares).length > 1 ? "<br>Adjust each fund to the share shown." : "";
  return parts.length ? parts.join("<br>") + even : "Stay in cash";
}

function row(s) {
  const flags = [s.check === "conflict" ? "Price sources disagree. Check before trading." : s.check === "unavailable" ? "Price from one source only." : "",
    s.price_date !== state.as_of ? `Last price ${s.price_date}` : ""].filter(Boolean).map((f) => `<div class="WATCH">${esc(f)}</div>`).join("");
  return `<tr><td class="action ${s.action}">${s.action}</td><td>${stockLink(s.ticker, s.name)}${flags}</td><td class="num">${pct(s.past3m)}</td><td class="num">${pct(s.past12m)}</td>
    <td>${tone(s.news)}${s.news && s.news.count ? ` <span class="muted">(${s.news.count} headlines)</span>` : ""}</td><td class="num">${quote(s.price)}</td></tr>`;
}

const statRows = (stats) => Object.entries(stats).map(([n, s]) => `<tr><td>${esc(n)}</td><td class="num">${gbp(s.final)}</td><td class="num">${pct(s.annual)}</td><td class="num">${pct(s.drawdown)}</td></tr>`);
const STATS = ["", "#Final value", "#Per year", "#Worst fall"];

const views = {
  signals() {
    const p = state.paper, bad = failed(), t = state.trend;
    return `${caution()}
      <h2>Main signal: at the next market open</h2>
      <p class="order">${orders(p.steady.orders)}</p>
      <p class="muted">Hold a third each in the three sector funds that rose most over the past 3 months. If the US market is below its 200-day average, hold cash instead. It is checked once, at the first close of each month.</p>
      ${t == null ? "" : `<p>The US market is ${pct(Math.abs(t)).replace("+", "")} ${t > 0 ? "above" : "below"} its 200-day average.</p>`}
      <h2>All sectors</h2>${table(["Main signal", "Fund", "#Past 3 months", "#Past 12 months", "News mood", "#Last close"], state.signals.map(row))}
      ${bad ? `<details open><summary>Some funds could not be loaded, so the ranking is incomplete</summary><ul>${bad}</ul></details>` : ""}`;
  },
  backtest() {
    const b = state.backtest, y = state.study, n = y.news, year = (d) => d.slice(0, 4);
    return `${caution()}
      <h2>£100 from 1990 to 2021</h2>${chart(y.dates, y.curves, pounds, "Long-run value of the strategy compared with the US market")}
      ${table(STATS, statRows(y.stats))}
      <p class="muted"><b>Steady</b> is the main signal. It was picked using ${year(y.design[0])}–${year(y.design[1])} only, from rules that spread money over three or more sectors and can move to cash. It was then run once on these years, though the idea of lowering risk came after seeing how far One sector fell. Returns cover all listed US companies, including ones that later failed. Costs are included, tax and currency changes are not.</p>
      <p>Steady made about the same as the market, but its worst fall was ${share(-y.stats.Steady.drawdown)} instead of ${share(-y.stats["US market"].drawdown)}. It was behind the market in both the 1990s and the 2010s, and well ahead in the 2000s.</p>
      <p>From ${esc(y.recent.from)} to ${esc(y.recent.to)}, £100 became about ${pounds(y.recent.steady)} with Steady, ${pounds(y.recent.one_sector)} with One sector and ${pounds(y.recent.market)} with the market. This check uses approximate sector data.</p>
      <p class="muted"><b>One sector</b> was the earlier main signal. Its first test reached ${pounds(y.with_durables)}, but much of that came from a cars and durables group in 2020–21 that no London fund matches, so the group was removed after seeing that result.</p>
      <h2>The funds you can buy</h2>
      ${b ? `${chart(b.dates, b.curves, gbp, "Value of the strategy using UK-listed funds")}${table(STATS, statRows(b.stats))}
      ${figures([["Completed trades (Steady)", b.trades], ["Costs paid (Steady)", gbp(b.costs)]])}
      ${b.limit_hit ? `<p class="banner warn">Steady first fell past your ${share(state.settings.max_drawdown)} limit on ${esc(b.limit_hit)}. This test carries on regardless, but the pretend portfolios would have stopped buying.</p>` : ""}` : "<p>There is not enough price history yet.</p>"}
      <h2>Does news help?</h2>
      ${table(["Test on real past news", "#Without news", "#Best news rule", "#Rules tried"], [["Newspaper mood", n.A], ["Company headlines", n.B]].map(([l, r]) => `<tr><td>${l}, ${year(r.period[0])}–${year(r.period[1])}</td><td class="num">${gbp(r.without)}</td><td class="num">${gbp(r.best)}</td><td class="num">${r.tried}</td></tr>`))}
      <p class="muted">What £100 became.</p>
      ${n.B.exam ? `<p>The best headline rule looked better at first, then lost on years it had not seen (${year(n.B.exam.period[0])}–${year(n.B.exam.period[1])}): ${gbp(n.B.exam.best)} against ${gbp(n.B.exam.without)} without news. So news does not change the main signal. The Live trial tab keeps testing it live.</p>` : ""}`;
  },
  paper() {
    const p = state.paper, days = p.index.equity.length - 1, end = (a) => a.equity.at(-1)[1], w = state.study.week;
    const fall = (a) => { let top = a.capital, worst = 0; a.equity.forEach(([, v]) => { top = Math.max(top, v); worst = Math.min(worst, v / top - 1); }); return worst; };
    const lead = (a) => end(a) / a.capital - end(p.index) / p.index.capital;
    const part = ([k, title]) => {
      const a = p[k], held = Object.entries(a.positions);
      return `<h2>${esc(title)}</h2>
      ${a.halted ? `<div class="banner warn">Buying paused on ${esc(a.halted_on)} because the portfolio fell to its limit. ${STATIC ? remote("resume", "resume buying") : '<button data-do="resume">Resume buying</button>'}</div>` : ""}
      <p>${held.length ? held.map(([t, h]) => `${esc(name(t))}: ${gbp(h.value)}`).join("<br>") : "Holding cash"}</p>
      ${a.orders.pending ? `<p>Next open:<br>${orders(a.orders)}</p>` : ""}
      ${a.trades.length ? `<details><summary>Completed trades: ${a.trades.length}</summary>${table(["Fund", "Bought", "Sold", "#Paid", "#Received", "#Return"], a.trades.map((t) => `<tr><td>${esc(name(t.ticker))}</td><td>${esc(t.bought)}</td><td>${esc(t.sold)}</td><td class="num">${gbp(t.spent)}</td><td class="num">${gbp(t.received)}</td><td class="num">${pct(t.return)}</td></tr>`))}</details>` : ""}`;
    };
    const rules = Object.entries(RULES);
    return `<h2>Live trial: day ${days}</h2>
      <p>Four pretend portfolios of ${gbp(p.index.capital)} started on ${esc(p.index.equity[0][0])} and use real prices from then on. To be worth using, a rule has to beat the S&P 500 fund, or match it with smaller falls.</p>
      ${table(["Portfolio", "#Value", "#Return", "#Worst fall", "#Against S&P 500 fund", "#Costs"], rules.map(([k, t]) => `<tr><td>${esc(t)}</td><td class="num">${gbp(end(p[k]))}</td><td class="num">${pct(end(p[k]) / p[k].capital - 1)}</td><td class="num">${pct(fall(p[k]))}</td><td class="num">${k === "index" ? "–" : pct(lead(p[k]))}</td><td class="num">${gbp(p[k].costs)}</td></tr>`))}
      ${days ? chart(p.index.equity.map((e) => e[0]), Object.fromEntries(rules.map(([k, t]) => [t, p[k].equity.map((e) => e[1])])), gbp, "Value of the four pretend portfolios") : ""}
      <div class="banner"><b>What one week can show:</b> that prices arrive, trades happen and costs are counted. It cannot show that a rule makes money. In a normal week Steady finishes about ${(w.swing * 100).toFixed(1)}% above or below the market by chance, and in past tests it was ahead in ${share(w.ahead)} of weeks.</div>
      ${rules.map(part).join("")}
      <h2>Start again</h2><p>${STATIC ? remote("reset", "start again") : `<button data-do="reset">Reset all to ${gbp(state.settings.capital)}</button>`}</p>`;
  },
  settings() {
    if (STATIC) return `${table(["Setting", "#Value"], FIELDS.map(([k, label, , scale]) => `<tr><td>${label}</td><td class="num">${+(state.settings[k] * scale).toFixed(4)}</td></tr>`))}
      <p>To change these, edit ${state.repo_url ? `<a href="${esc(state.repo_url)}/edit/main/state/live/settings.json">settings.json</a>` : "settings.json"} on GitHub. Write percentages as decimals, so 1% is 0.01. The page updates a few minutes after you save.</p>`;
    return `<form id="form">${FIELDS.map(([k, label, help, scale, step]) => `<label>${label}<small>${help}</small>
      <input name="${k}" type="number" required step="${step}" value="${+(state.settings[k] * scale).toFixed(4)}"></label>`).join("")}
      <div class="actions"><button class="primary">Save settings</button> <span id="saved" role="status" class="muted"></span></div></form>
      <p class="muted">Saving reruns the historical test. The pretend portfolios keep their history and use new settings from the next trading day. A new starting amount applies when you reset them.</p>`;
  },
};

const FIELDS = [
  ["capital", "Starting amount (£)", "Used for the historical test and new pretend portfolios", 1, "any"],
  ["max_drawdown", "Fall limit (%)", "Pretend portfolios stop buying after falling this far from their peak", 100, "any"],
  ["trade_cost", "Spread and slippage (%)", "Estimated price disadvantage each way", 100, "any"],
  ["fx_fee", "Currency fee (%)", "Charged each way on funds priced in dollars", 100, "any"],
  ["commission", "Commission per trade (£)", "Fixed broker fee. Even £1 is large on small trades", 1, "any"],
];

function remote(action, purpose) {
  const where = state.repo_url ? `<a href="${esc(state.repo_url)}/actions/workflows/update.yml">Update workflow</a>` : "Update workflow";
  return `To ${purpose}, run the ${where} on GitHub with the action “${action}”.`;
}

function render(force) {
  $("demo").hidden = !state.demo;
  const { state: st, message, error } = state.status, running = st === "running";
  $("status").hidden = !running && !error;
  $("status").className = `banner${error ? " error" : ""}`;
  $("status").textContent = running ? `${message}…` : error ? `${error}. ${state.ready ? "Showing the last loaded prices." : "Check your internet connection, then select Update prices."}` : "";
  $("refresh").hidden = STATIC;
  $("refresh").disabled = running;
  const age = STATIC && state.ready ? Math.floor((Date.now() - new Date(state.generated)) / 864e5) : 0;
  if (age >= 4) showError(`These signals are ${age} days old because the daily update has stopped. Do not act on them.`);
  $("asof").textContent = state.ready ? `Prices to close of ${state.as_of}` : "";
  document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
  // Avoid wiping half-edited settings or scroll position while polling.
  const key = JSON.stringify([tab, { ...state, status: 0, generated: 0 }]);
  if (force || key !== drawn) { $("main").innerHTML = state.ready ? views[tab]() : `<p class="muted">${running ? "The first load can take a few minutes." : "No price data yet."}</p>`; drawn = key; labelCells($("main")); }
}

// On phones each table row becomes a card, so every cell needs its column name.
function labelCells(root) {
  root.querySelectorAll("table").forEach((t) => {
    const heads = [...t.querySelectorAll("th")].map((h) => h.textContent);
    t.querySelectorAll("tbody tr").forEach((r) => [...r.cells].forEach((c, i) => { c.dataset.label = heads[i]; }));
  });
}

async function poll() {
  clearTimeout(timer);
  try { state = await api("/api/state"); render(); }
  catch (e) { showError(`Could not load the latest signals: ${e.message}`); }
  timer = setTimeout(poll, state?.status.state === "running" ? 1500 : STATIC ? 1800000 : 60000);
}
function showError(text) { $("status").hidden = false; $("status").className = "banner error"; $("status").textContent = text; }

async function openStock(ticker) {
  const d = $("detail");
  d.innerHTML = '<p class="muted">Loading…</p>';
  d.showModal();
  let body;
  try {
    const s = await api(`/api/stock/${encodeURIComponent(ticker)}`);
    const news = s.news.length ? `<ul>${s.news.map((n) => `<li><a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a> <span class="muted">${n.tone > 0 ? "Good · " : n.tone < 0 ? "Bad · " : ""}${esc(n.date.slice(0, 10))}</span></li>`).join("")}</ul>` : `<p class="muted">${esc(s.news_error || "No recent news found.")}</p>`;
    body = `<div class="top"><h2>${esc(s.name)} (${esc(s.ticker)})</h2><button data-do="close">Close</button></div>
      ${chart(s.dates, { "Price": s.close, "200-day average": s.sma200 }, (v) => quote({ value: v, currency: s.currency }), `${s.name} price over the past year`)}
      <h2>Recent news</h2><p class="muted">Used by the “With news” portfolio only. Words are counted automatically, so sarcasm and context are missed.</p>${news}`;
  } catch (e) { body = `<div class="top"><p>${esc(e.message)}</p><button data-do="close">Close</button></div>`; }
  d.innerHTML = body;
}

const actions = {
  close: () => $("detail").close(),
  resume: async () => { state = await api("/api/paper/resume", "POST"); render(true); },
  reset: async () => { if (confirm("Delete all pretend portfolios' history and start again?")) { state = await api("/api/paper/reset", "POST"); render(true); } },
};
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.tab) { tab = b.dataset.tab; if (state) render(true); }
  else if (b.dataset.stock) openStock(b.dataset.stock);
  else if (b.dataset.do) Promise.resolve(actions[b.dataset.do]()).catch((err) => showError(err.message));
  else if (b.id === "refresh") api("/api/refresh", "POST").then(poll).catch((err) => showError(err.message));
});
document.addEventListener("submit", async (e) => {
  if (e.target.id !== "form") return;
  e.preventDefault();
  const button = e.target.querySelector("button"), values = {};
  FIELDS.forEach(([k, , , scale]) => { values[k] = +(e.target.elements[k].value / scale).toFixed(8); });
  button.disabled = true; $("saved").textContent = "Saving…";
  try { state = await api("/api/settings", "PUT", values); render(true); $("saved").textContent = "Saved."; }
  catch (err) { button.disabled = false; $("saved").textContent = err.message; }
});
WIDE.addEventListener("change", () => { if (state && !(tab === "settings" && !STATIC)) render(true); });
poll();
