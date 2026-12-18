"""Small local web dashboard (Flask)."""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, request, send_file

from .store import Store

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coop monitor</title>
<style>
  :root {
    --surface-0: #f6f6f4; --surface-1: #ffffff; --text-primary: #191919; --text-secondary: #666666;
    --grid: #e6e6e6; --series-1: #257de0; --series-2: #f47230;
    --good: #0aac23; --warning: #fbb315; --critical: #dc3c3d;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --surface-0: #111111; --surface-1: #191919; --text-primary: #efefef; --text-secondary: #9c9c9c;
      --grid: #333333; --series-1: #338ced; --series-2: #e76624;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 15px/1.45 system-ui, sans-serif; background: var(--surface-0); color: var(--text-primary); }
  header { padding: 16px 24px; display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; }
  header h1 { font-size: 20px; margin: 0; }
  header .sub { color: var(--text-secondary); }
  main { display: grid; gap: 16px; padding: 0 24px 24px; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); }
  @media (max-width: 900px) { main { grid-template-columns: 1fr; } }
  .card { background: var(--surface-1); border-radius: 10px; padding: 16px; }
  .card h2 { font-size: 14px; margin: 0 0 12px; color: var(--text-secondary); font-weight: 600; text-transform: uppercase; letter-spacing: .04em; }
  img.frame { width: 100%; border-radius: 6px; display: block; background: #000; min-height: 120px; }
  .tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
  .tile .v { font-size: 30px; font-weight: 650; }
  .tile .l { color: var(--text-secondary); font-size: 13px; }
  .summary { margin-top: 10px; }
  .badge { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; font-weight: 600; padding: 1px 8px; border-radius: 99px; border: 1px solid currentColor; }
  .badge.urgent { color: var(--critical); } .badge.watch { color: #b07a00; } .badge.info { color: var(--text-secondary); }
  @media (prefers-color-scheme: dark) { .badge.watch { color: var(--warning); } }
  ul.list { list-style: none; padding: 0; margin: 0; }
  ul.list li { padding: 8px 0; border-top: 1px solid var(--grid); }
  ul.list li:first-child { border-top: 0; }
  .muted { color: var(--text-secondary); font-size: 13px; }
  form.eggs { display: flex; gap: 8px; align-items: center; margin-top: 12px; }
  form.eggs input { width: 70px; padding: 6px; }
  button { padding: 6px 12px; border-radius: 6px; border: 1px solid var(--grid); background: var(--surface-0); color: var(--text-primary); cursor: pointer; }
  .chart-wrap { position: relative; }
  svg text { fill: var(--text-secondary); font-size: 11px; }
  .tip { position: absolute; pointer-events: none; background: var(--surface-1); border: 1px solid var(--grid); border-radius: 6px; padding: 6px 8px; font-size: 12px; box-shadow: 0 2px 8px rgba(0,0,0,.15); display: none; white-space: nowrap; }
  .legend { display: flex; gap: 16px; font-size: 13px; margin-bottom: 6px; }
  .legend span::before { content: ""; display: inline-block; width: 12px; height: 2px; vertical-align: middle; margin-right: 6px; background: var(--c); }
  details { margin-top: 10px; } table { border-collapse: collapse; width: 100%; font-size: 13px; }
  td, th { text-align: left; padding: 3px 6px; border-bottom: 1px solid var(--grid); }
  .disclaimer { padding: 0 24px 24px; color: var(--text-secondary); font-size: 12px; }
</style>
</head>
<body>
<header><h1>Coop monitor</h1><span class="sub" id="updated">Loading…</span></header>
<main>
  <section class="card">
    <h2>Latest frame</h2>
    <img class="frame" id="frame" alt="Latest analysed frame from the coop camera">
    <div class="summary" id="summary"></div>
  </section>
  <section class="card">
    <h2>Now</h2>
    <div class="tiles">
      <div class="tile"><div class="v" id="feed">–</div><div class="l">Feed</div></div>
      <div class="tile"><div class="v" id="water">–</div><div class="l">Water</div></div>
      <div class="tile"><div class="v" id="eggs">–</div><div class="l">Eggs today</div></div>
      <div class="tile"><div class="v" id="birds">–</div><div class="l">Birds in view</div></div>
    </div>
    <form class="eggs" method="post" action="/eggs">
      <label for="egg-count">Eggs collected:</label>
      <input id="egg-count" name="count" type="number" min="0" max="99" required>
      <button type="submit">Log</button>
    </form>
    <h2 style="margin-top:18px">Findings in latest frame</h2>
    <ul class="list" id="findings"></ul>
  </section>
  <section class="card">
    <h2>Feed and water, last 48 hours</h2>
    <div class="legend"><span style="--c:var(--series-2)">Feed %</span><span style="--c:var(--series-1)">Water %</span></div>
    <div class="chart-wrap" id="chart-wrap"><svg id="chart" width="100%" height="220" role="img" aria-label="Feed and water level over the last 48 hours"></svg><div class="tip" id="tip"></div></div>
    <details><summary>Show as table</summary><table id="table"></table></details>
  </section>
  <section class="card">
    <h2>Recent alerts</h2>
    <ul class="list" id="alerts"></ul>
  </section>
</main>
<p class="disclaimer">AI-generated observations from camera images. Not a veterinary diagnosis: check birds by hand and contact a vet for anything urgent.</p>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const pct = v => v === null || v === undefined ? "–" : v + "%";
const badge = s => `<span class="badge ${s}">${s === "urgent" ? "⚠" : s === "watch" ? "●" : "○"} ${s}</span>`;

async function refresh() {
  const st = await (await fetch("/api/status")).json();
  const o = st.latest;
  $("updated").textContent = o ? "Last check " + o.ts.replace("T", " ") : "No observations yet";
  if (o) {
    $("frame").src = "/frame/latest?t=" + encodeURIComponent(o.ts);
    $("feed").textContent = pct(o.feed_pct);
    $("water").textContent = pct(o.water_pct);
    $("birds").textContent = o.chickens;
    $("summary").textContent = o.summary;
    const d = o.data;
    const items = [
      ...d.health_findings.map(f => `<li>${badge(f.severity)} <b>${esc(f.sign.replaceAll("_"," "))}</b>: ${esc(f.bird)}<div class="muted">${esc(f.details)} Possible: ${esc(f.possible_conditions.join(", "))}</div></li>`),
      ...d.practice_issues.map(p => `<li>${badge(p.severity)} <b>${esc(p.issue)}</b><div class="muted">${esc(p.fix)}</div></li>`)
    ];
    $("findings").innerHTML = items.join("") || '<li class="muted">Nothing of note</li>';
  }
  $("eggs").textContent = st.today.egg_estimate;
  $("alerts").innerHTML = st.alerts.map(a => `<li>${badge(a.severity)} <b>${esc(a.title)}</b> <span class="muted">${esc(a.ts.replace("T"," ").slice(0,16))}${a.sent_sms ? " · texted" : ""}${a.sent_email ? " · emailed" : ""}</span><div class="muted">${esc(a.body)}</div></li>`).join("") || '<li class="muted">No alerts</li>';
  drawChart(st.history);
}

function drawChart(rows) {
  const svg = $("chart"), W = svg.clientWidth || 600, H = 220, m = {l: 34, r: 52, t: 10, b: 22};
  const pts = rows.filter(r => r.feed_pct !== null || r.water_pct !== null).map(r => ({t: new Date(r.ts), feed: r.feed_pct, water: r.water_pct}));
  $("table").innerHTML = "<tr><th>Time</th><th>Feed</th><th>Water</th></tr>" + pts.slice(-200).reverse().map(p => `<tr><td>${p.t.toLocaleString()}</td><td>${pct(p.feed)}</td><td>${pct(p.water)}</td></tr>`).join("");
  if (pts.length < 2) { svg.innerHTML = `<text x="${m.l}" y="${H/2}">Not enough data yet</text>`; return; }
  const t0 = pts[0].t.getTime(), t1 = pts[pts.length - 1].t.getTime();
  const x = t => m.l + (t - t0) / Math.max(t1 - t0, 1) * (W - m.l - m.r);
  const y = v => m.t + (100 - v) / 100 * (H - m.t - m.b);
  let g = "";
  for (const v of [0, 25, 50, 75, 100]) g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/><text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${v}%</text>`;
  for (let i = 0; i <= 4; i++) { const t = t0 + (t1 - t0) * i / 4; const d = new Date(t); g += `<text x="${x(t)}" y="${H - 6}" text-anchor="middle">${d.toLocaleDateString([], {weekday: "short"})} ${d.getHours().toString().padStart(2, "0")}:00</text>`; }
  const line = (k, c, label) => {
    const p = pts.filter(q => q[k] !== null);
    if (!p.length) return "";
    const last = p[p.length - 1];
    return `<path d="${p.map((q, i) => (i ? "L" : "M") + x(q.t.getTime()).toFixed(1) + "," + y(q[k]).toFixed(1)).join("")}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>` +
           `<text x="${x(last.t.getTime()) + 6}" y="${y(last[k]) + 4}" style="fill:var(--text-primary)">${label}</text>`;
  };
  svg.innerHTML = g + line("feed", "var(--series-2)", "Feed") + line("water", "var(--series-1)", "Water") +
    `<line id="xh" y1="${m.t}" y2="${H - m.b}" stroke="var(--text-secondary)" stroke-width="1" visibility="hidden"/>` +
    `<rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent" id="hit"/>`;
  const tip = $("tip"), xh = svg.querySelector("#xh");
  svg.querySelector("#hit").onmousemove = e => {
    const r = svg.getBoundingClientRect(), mx = e.clientX - r.left;
    let best = pts[0];
    for (const p of pts) if (Math.abs(x(p.t.getTime()) - mx) < Math.abs(x(best.t.getTime()) - mx)) best = p;
    const bx = x(best.t.getTime());
    xh.setAttribute("x1", bx); xh.setAttribute("x2", bx); xh.setAttribute("visibility", "visible");
    tip.style.display = "block";
    tip.innerHTML = `<b>${best.t.toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit"})}</b><br>Feed ${pct(best.feed)} · Water ${pct(best.water)}`;
    tip.style.left = Math.min(bx + 10, W - 160) + "px"; tip.style.top = "10px";
  };
  svg.querySelector("#hit").onmouseleave = () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); };
}

refresh(); setInterval(refresh, 30000);
window.addEventListener("resize", refresh);
</script>
</body>
</html>
"""


def create_app(store: Store) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index():
        return PAGE

    @app.get("/api/status")
    def status():
        latest = store.latest_observation()
        if latest:
            latest["data"] = json.loads(latest["data"])
        s = store.day_summary(date.today())
        return jsonify({
            "latest": latest,
            "today": {"egg_estimate": s.egg_estimate, "peak_eggs_seen": s.peak_eggs_seen,
                      "eggs_collected": s.eggs_collected, "checks": s.checks},
            "alerts": store.recent_alerts(15),
            "history": store.history(48),
        })

    @app.get("/frame/latest")
    def latest_frame():
        latest = store.latest_observation()
        if not latest or not latest["frame_path"]:
            abort(404)
        path = Path(latest["frame_path"]).resolve()
        if store.frames_dir.resolve() not in path.parents or not path.exists():
            abort(404)
        return send_file(path, mimetype="image/jpeg")

    @app.post("/eggs")
    def log_eggs():
        try:
            count = int(request.form.get("count", ""))
        except ValueError:
            abort(400)
        if not 0 <= count <= 99:
            abort(400)
        store.add_egg_collection(datetime.now(), count)
        return redirect("/")

    return app


def start_in_background(store: Store, host: str, port: int) -> threading.Thread:
    app = create_app(store)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    t = threading.Thread(target=lambda: app.run(host=host, port=port, use_reloader=False),
                         daemon=True, name="dashboard")
    t.start()
    return t
