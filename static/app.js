"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const pct = (v, d = 1) => v == null ? "–" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(d)}%`;
const share = (v) => v == null ? "–" : `${(v * 100).toFixed(0)}%`;
const gbp = (v) => v == null ? "–" : new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(v);
const quote = (q) => !q ? "–" : q.currency === "GBp" ? `${q.value.toFixed(1)}p` : `${q.currency === "USD" ? "$" : "£"}${q.value.toFixed(2)}`;
const COLORS = ["var(--accent)", "var(--watch)", "var(--buy)"];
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

function row(s) {
  const flags = [s.check === "conflict" ? "Price sources disagree. Check before trading." : "",
    s.price_date !== state.as_of ? `Last price ${s.price_date}` : ""].filter(Boolean).map((f) => `<div class="WATCH">${esc(f)}</div>`).join("");
  return `<tr><td class="action ${s.action}">${s.action}</td><td>${stockLink(s.ticker, s.name)}</td><td class="num">${quote(s.price)}</td>
    <td class="num">${pct(s.forecast)}</td><td class="num">${(s.cost * 100).toFixed(2)}%</td><td class="num">${s.past ? share(s.past.hit) : "–"}</td>
    <td class="num">${s.amount ? gbp(s.amount) : "–"}</td><td class="num">${quote(s.stop)}</td><td>${esc(s.reason)}${flags}</td></tr>`;
}

const HEADS = ["Action", "Stock", "#Last close", "#10-day forecast", "#Round-trip cost", "#Past hit rate", "#Amount", "#Stop price", "Why"];

const views = {
  signals() {
    const act = state.signals.filter((s) => s.action === "BUY" || s.action === "SELL"), rest = state.signals.filter((s) => !act.includes(s));
    const failed = Object.entries(state.errors);
    return `<div class="banner ${state.verdict.edge ? "" : "warn"}">${esc(state.verdict.text)}</div>
      <h2>To do at the next market open</h2>
      ${act.length ? table(HEADS, act.map(row)) : "<p>Nothing to buy or sell. Staying in cash is a valid position.</p>"}
      <p class="muted">Sell if the price falls to the stop, the forecast turns negative, or after ${state.settings.max_hold} trading days. The stop rises as the price rises. Amounts follow the paper portfolio.
      Past hit rate is how often similarly strong forecasts were followed by a gain.</p>
      <details ${WIDE.matches ? "open" : ""}><summary><h2>Everything else (${rest.length})</h2></summary>${table(HEADS, rest.map(row))}</details>
      ${failed.length ? `<details><summary>${failed.length} stocks could not be loaded</summary><ul>${failed.map(([t, e]) => `<li>${esc(t)}: ${esc(e)}</li>`).join("")}</ul></details>` : ""}`;
  },
  backtest() {
    const b = state.backtest, k = state.skill;
    if (!b) return "<p>There is not enough price history to run a historical test.</p>";
    const rows = Object.entries(b.stats).map(([n, s]) => `<tr><td>${esc(n)}</td><td class="num">${gbp(s.final)}</td><td class="num">${pct(s.total)}</td><td class="num">${pct(s.annual)}</td><td class="num">${pct(s.drawdown)}</td><td class="num">${s.sharpe.toFixed(2)}</td></tr>`);
    const buckets = k.buckets.map((q, i) => `<tr><td>${["Weakest 20%", "Weak", "Middle", "Strong", "Strongest 20%"][i]}</td><td class="num">${pct(q.avg, 2)}</td><td class="num">${share(q.hit)}</td></tr>`);
    return `<div class="banner ${state.verdict.edge ? "" : "warn"}">${esc(state.verdict.text)}</div>
      <h2>If you had started with ${gbp(state.settings.capital)}</h2>${chart(b.dates, b.curves, gbp, "Portfolio value over time compared with buy and hold")}
      <h2>Results after costs</h2>${table(["", "#Final value", "#Total return", "#Per year", "#Worst fall", "#Sharpe ratio"], rows)}
      ${figures([["Completed trades", b.trades], ["Profitable trades", share(b.win_rate)], ["Costs paid", gbp(b.costs)]])}
      ${b.halted_on ? `<p class="banner warn">The drawdown limit stopped all buying on ${esc(b.halted_on)}, so the strategy sold up and stayed in cash from then on.</p>` : ""}
      <h2>Do stronger forecasts lead to better returns?</h2>
      ${buckets.length ? table(["Forecast strength", "#Average 10-day return", "#Rose"], buckets) : "<p>Not enough data.</p>"}
      <p class="muted">A useful model shows returns rising down this table. Rank correlation: ${k.ic == null ? "–" : k.ic.toFixed(3)} (t-statistic ${k.t_stat == null ? "–" : k.t_stat.toFixed(1)}; above 2 suggests more than luck).</p>
      <p class="muted">Each forecast used only earlier data. Results are still flattering, because the stock list contains companies that are large today. The world index ETF is the fairer comparison.</p>`;
  },
  paper() {
    const p = state.paper, value = p.equity.at(-1)[1];
    const pos = p.positions.map((x) => `<tr><td>${stockLink(x.ticker, x.name)}</td><td>${esc(x.since)}</td><td class="num">${gbp(x.spent)}</td><td class="num">${gbp(x.value)}</td><td class="num">${pct(x.value / x.spent - 1)}</td><td class="num">${quote(x.stop)}</td><td class="num">${x.days}</td></tr>`);
    const trades = p.trades.map((t) => `<tr><td>${esc(t.ticker)}</td><td>${esc(t.bought)}</td><td>${esc(t.sold)}</td><td class="num">${gbp(t.spent)}</td><td class="num">${gbp(t.received)}</td><td class="num">${pct(t.return)}</td><td>${esc(t.reason)}</td></tr>`);
    return `<p class="muted">Pretend money that follows every signal automatically from ${esc(p.equity[0][0])}. This is the honest test of the model: let it run for several months before risking real money.</p>
      ${p.halted ? `<div class="banner warn">Buying paused on ${esc(p.halted_on)} because the portfolio reached its drawdown limit. ${STATIC ? remote("resume", "resume buying") : '<button data-do="resume">Resume buying</button>'}</div>` : ""}
      ${figures([["Value", gbp(value)], ["Return", pct(value / p.capital - 1)], ["Cash", gbp(p.cash)], ["Costs paid", gbp(p.costs)]])}
      ${p.equity.length > 1 ? chart(p.equity.map((e) => e[0]), { "Paper portfolio": p.equity.map((e) => e[1]) }, gbp, "Paper portfolio value over time") : ""}
      <h2>Open positions</h2>${pos.length ? table(["Stock", "Bought", "#Paid", "#Value", "#Return", "#Stop price", "#Days held"], pos) : "<p>None yet. Orders fill at the next market open and appear once that day's prices are published.</p>"}
      <h2>Completed trades</h2>${trades.length ? table(["Stock", "Bought", "Sold", "#Paid", "#Received", "#Return", "Why sold"], trades) : "<p>None yet.</p>"}
      <h2>Start again</h2><p>${STATIC ? remote("reset", "start again") : `<button data-do="reset">Reset paper portfolio to ${gbp(state.settings.capital)}</button>`}</p>`;
  },
  settings() {
    if (STATIC) return `${table(["Setting", "#Value"], FIELDS.map(([k, label, , scale]) => `<tr><td>${label}</td><td class="num">${+(state.settings[k] * scale).toFixed(4)}</td></tr>`))}
      <p>To change these, edit ${state.repo_url ? `<a href="${esc(state.repo_url)}/edit/main/state/live/settings.json">settings.json</a>` : "settings.json"} on GitHub. Write percentages as decimals, so 1% is 0.01. The page updates a few minutes after you save.</p>`;
    return `<form id="form">${FIELDS.map(([k, label, help, scale, step]) => `<label>${label}<small>${help}</small>
      <input name="${k}" type="number" required step="${step}" value="${+(state.settings[k] * scale).toFixed(4)}"></label>`).join("")}
      <div class="actions"><button class="primary">Save settings</button> <span id="saved" role="status" class="muted"></span></div></form>
      <p class="muted">Saving reruns the historical test. The paper portfolio keeps its history and uses new settings from the next trading day. A new starting amount applies when you reset it.
      Adjusting settings until the historical result looks good usually makes future results worse.</p>`;
  },
};

const FIELDS = [
  ["capital", "Starting amount (£)", "Used for the historical test and new paper portfolios", 1, "any"],
  ["risk_per_trade", "Risk per trade (%)", "Portfolio share lost if the stop is hit", 100, "any"],
  ["max_drawdown", "Drawdown limit (%)", "Stop buying after falling this far from the peak", 100, "any"],
  ["max_positions", "Maximum positions", "Stocks held at once", 1, 1],
  ["max_position_pct", "Largest position (%)", "Portfolio share in one stock", 100, "any"],
  ["min_order", "Smallest order (£)", "Your broker's minimum", 1, "any"],
  ["commission", "Commission per trade (£)", "Fixed broker fee. Even £1 is large on small trades", 1, "any"],
  ["fx_fee", "Currency fee (%)", "Charged each way on US stocks", 100, "any"],
  ["stamp_duty", "UK stamp duty (%)", "Charged when buying UK shares, not ETFs", 100, "any"],
  ["slippage", "Spread and slippage (%)", "Estimated price disadvantage each way", 100, "any"],
  ["min_edge", "Extra profit required (%)", "Forecast needed beyond costs", 100, "any"],
  ["atr_stop", "Stop distance", "Multiple of the average daily price range", 1, "any"],
  ["max_hold", "Longest hold (trading days)", "Sell after this many days", 1, 1],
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
    const news = s.news.length ? `<ul>${s.news.map((n) => `<li><a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a> <span class="muted">${esc(n.date.slice(0, 10))}</span></li>`).join("")}</ul>` : `<p class="muted">${esc(s.news_error || "No recent news found.")}</p>`;
    body = `<div class="top"><h2>${esc(s.name)} (${esc(s.ticker)})</h2><button data-do="close">Close</button></div>
      ${chart(s.dates, { "Price": s.close, "200-day average": s.sma200 }, (v) => quote({ value: v, currency: s.currency }), `${s.name} price over the past year`)}
      <h2>Recent news</h2><p class="muted">For context only. News does not affect the forecast.</p>${news}`;
  } catch (e) { body = `<div class="top"><p>${esc(e.message)}</p><button data-do="close">Close</button></div>`; }
  d.innerHTML = body;
}

const actions = {
  close: () => $("detail").close(),
  resume: async () => { state = await api("/api/paper/resume", "POST"); render(true); },
  reset: async () => { if (confirm("Delete the paper portfolio's history and start again?")) { state = await api("/api/paper/reset", "POST"); render(true); } },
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
