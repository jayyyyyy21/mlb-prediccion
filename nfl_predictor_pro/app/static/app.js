/* NFL Predictor Pro — interfaz */
"use strict";

const S = { status: null, teams: {}, season: null, week: null, charts: {}, lastView: "dashboard" };

// ---------------------------------------------------------------- utilidades
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toFixed(d));
const pct = (v, d = 0) => (v === null || v === undefined ? "—" : (v * 100).toFixed(d) + "%");
const sign = (v, d = 1) => (v === null || v === undefined ? "—" : (v > 0 ? "+" : "") + Number(v).toFixed(d));

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* sin cuerpo JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

function teamColor(t) { return (S.teams[t] && S.teams[t].color) || "#334155"; }
function teamName(t) { return (S.teams[t] && S.teams[t].name) || t; }
function badge(t) {
  const info = S.teams[t] || {};
  if (S.status && S.status.show_logos && info.logo) {
    return `<span class="badge" style="background:${esc(info.color)}"><img alt="${esc(t)}" src="${esc(info.logo)}"></span>`;
  }
  return `<span class="badge" style="background:${esc(info.color || "#334155")};border-color:${esc(info.color2 || "#fff3")}">${esc(t)}</span>`;
}
function alertsHtml(list) {
  return (list || []).map((a) => `<div class="alert ${esc(a.level)}">${esc(a.text)}</div>`).join("");
}
function confPill(c) { return `<span class="pill ${esc((c || "").toLowerCase())}">Confianza: ${esc(c)}</span>`; }
function statusPill(s) {
  const cls = s === "Confirmado" ? "conf" : s && s.startsWith("Finalizado") ? "final" : "prelim";
  return `<span class="pill ${cls}">${esc(s)}</span>`;
}
function fmtDate(g) {
  if (!g.kickoff_utc) return esc(g.gameday || "");
  const d = new Date(g.kickoff_utc);
  return d.toLocaleString("es", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function destroyChart(id) { if (S.charts[id]) { S.charts[id].destroy(); delete S.charts[id]; } }
function chart(id, cfg) {
  destroyChart(id);
  const el = document.getElementById(id);
  if (!el || !window.Chart) return;
  Chart.defaults.color = "#8b98b3";
  Chart.defaults.borderColor = "#26324a";
  S.charts[id] = new Chart(el, cfg);
}

// ---------------------------------------------------------------- navegación
function show(view) {
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  if (view !== "game") S.lastView = view;
  window.scrollTo(0, 0);
  if (view === "history") loadHistory();
  if (view === "method") loadMethod();
  if (view === "radar") loadRadar();
  if (view === "market") loadMarket();
  if (view === "audit") loadAudit();
}
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => {
  show(b.dataset.view);
  history.replaceState(null, "", "#" + b.dataset.view);
}));

// ---------------------------------------------------------------- arranque
async function init() {
  try {
    [S.status, S.teams] = await Promise.all([api("/api/status"), api("/api/teams")]);
  } catch (e) {
    $("#global-alerts").innerHTML = alertsHtml([{ level: "error", text: "No se pudo cargar el estado: " + e.message }]);
    return;
  }
  renderStatus();
  S.season = S.status.season;
  const seasonOpts = S.status.seasons.slice().reverse().map((s) => `<option value="${s}">Temporada ${s}</option>`).join("");
  $("#season-select").innerHTML = seasonOpts;
  $("#cmp-season").innerHTML = seasonOpts;
  const teamOpts = Object.keys(S.teams).sort().map((t) => `<option value="${t}">${esc(teamName(t))}</option>`).join("");
  ["#cmp-a", "#cmp-b", "#sim-home", "#sim-away"].forEach((s) => ($(s).innerHTML = teamOpts));
  $("#cmp-a").value = "KC"; $("#cmp-b").value = "BUF";
  $("#sim-home").value = "KC"; $("#sim-away").value = "BUF";
  await loadWeeks(S.season, S.status.default_week);
  const hash = location.hash.replace("#", "");
  if (hash.startsWith("game/")) openGame(hash.slice(5));
  else if (["compare", "simulator", "history", "method", "radar", "market", "audit"].includes(hash)) show(hash);
}

function renderStatus() {
  const st = S.status;
  const upd = st.last_update ? new Date(st.last_update).toLocaleString("es") : "nunca";
  $("#updated").innerHTML = `Datos actualizados: <b>${esc(upd)}</b><button class="btn secondary" id="btn-update" title="Descargar datos nuevos">Actualizar</button>`;
  $("#btn-update").addEventListener("click", runUpdate);
  $("#global-alerts").innerHTML = alertsHtml(st.alerts);
}

async function runUpdate() {
  const btn = $("#btn-update");
  btn.disabled = true; btn.textContent = "Actualizando…";
  try {
    await api("/api/update", { method: "POST" });
    for (let i = 0; i < 120; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      const st = await api("/api/status");
      if (!st.update.running) { S.status = st; break; }
    }
    renderStatus();
    loadWeek();
  } catch (e) {
    alert("Error al actualizar: " + e.message);
    btn.disabled = false;
  }
}

async function loadWeeks(season, selected) {
  const weeks = await api(`/api/weeks?season=${season}`);
  $("#week-select").innerHTML = weeks.map((w) =>
    `<option value="${w.week}">${esc(w.label)} · ${w.played}/${w.games} jugados</option>`).join("");
  $("#week-select").value = selected || weeks[weeks.length - 1].week;
  $("#season-select").value = season;
  syncMirrors();
  await loadWeek();
}

$("#season-select").addEventListener("change", async (e) => {
  S.season = +e.target.value;
  const weeks = await api(`/api/weeks?season=${S.season}`);
  const pending = weeks.find((w) => w.played < w.games);
  loadWeeks(S.season, pending ? pending.week : weeks[weeks.length - 1].week);
});
$("#week-select").addEventListener("change", () => { syncMirrors(); loadWeek(); });
function syncMirrors() {
  document.querySelectorAll(".wk-mirror").forEach((m) => { m.innerHTML = $("#week-select").innerHTML; m.value = $("#week-select").value; });
}
document.querySelectorAll(".wk-mirror").forEach((m) => m.addEventListener("change", () => {
  $("#week-select").value = m.value; syncMirrors(); loadWeek();
  if (m.dataset.target === "radar") loadRadar(); else loadMarket();
}));
const nSims = () => ((S.status && S.status.n_sims) || 50000).toLocaleString("es");
$("#export-csv").addEventListener("click", () => { location.href = `/api/export?season=${S.season}&week=${$("#week-select").value}&fmt=csv`; });
$("#export-json").addEventListener("click", () => { location.href = `/api/export?season=${S.season}&week=${$("#week-select").value}&fmt=json`; });

// ---------------------------------------------------------------- dashboard
async function loadWeek() {
  const week = +$("#week-select").value;
  S.week = week;
  $("#games").innerHTML = `<div class="loading">Calculando pronósticos (${nSims()} simulaciones por partido)…</div>`;
  try {
    const data = await api(`/api/predictions?season=${S.season}&week=${week}`);
    const games = data.games;
    const played = games.filter((g) => g.game.played);
    let summary = `${games.length} partidos.`;
    if (played.length) {
      const hits = played.filter((g) => {
        const p = g.projection, gm = g.game;
        if (gm.home_score === gm.away_score) return false;
        return (p.p_home >= p.p_away) === (gm.home_score > gm.away_score);
      }).length;
      const mae = played.reduce((s, g) => s + Math.abs(g.projection.home_points - g.game.home_score) + Math.abs(g.projection.away_points - g.game.away_score), 0) / (2 * played.length);
      summary += ` Partidos jugados: ${played.length} · favorito acertado en ${hits} · error absoluto medio ${mae.toFixed(1)} pts (pronóstico retrospectivo con datos previos a la semana).`;
    }
    $("#week-summary").innerHTML = `${esc(summary)}<div class="small" style="margin-top:4px">${upsetLegend(games)}</div>`;
    $("#games").innerHTML = games.map(gameCard).join("") || `<div class="muted">Sin partidos.</div>`;
    document.querySelectorAll(".game").forEach((el) => el.addEventListener("click", () => openGame(el.dataset.id)));
  } catch (e) {
    $("#games").innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

function gameCard(r) {
  const g = r.game, p = r.projection;
  const real = g.played ? `<span class="real">Final: ${esc(g.away)} ${g.away_score} - ${g.home_score} ${esc(g.home)}</span>` : "";
  const u = r.upset_risk || {};
  const star = (t) => (u.flag && u.favorite === t ? `<span class="upset-star" title="${esc(u.reasons.join(" · "))}">*</span>` : "");
  const row = (t, pts, pr) => `<div class="team-row"><div class="team">${badge(t)}<span class="team-name">${esc(teamName(t))}</span></div>
      <div class="pts">${fmt(pts)}</div><div class="pct">${pct(pr)}${star(t)}</div></div>`;
  return `<div class="card game" data-id="${esc(g.game_id)}" role="button" tabindex="0">
    <div class="game-head"><span>${esc(fmtDate(g))}${g.neutral ? " · sede neutral" : ""}</span><span>${esc(g.stadium || "")}</span></div>
    ${row(g.away, p.away_points, p.p_away)}
    ${row(g.home, p.home_points, p.p_home)}
    <div class="probbar"><div style="width:${p.p_away * 100}%;background:${esc(teamColor(g.away))}"></div><div style="width:${p.p_tie * 100}%;background:#64748b"></div><div style="width:${p.p_home * 100}%;background:${esc(teamColor(g.home))}"></div></div>
    <div class="game-foot">${confPill(r.confidence)} ${statusPill(r.status)}${u.flag ? ` <span class="pill upset">* Puede perder ${esc(u.favorite)}</span>` : ""}
      <span>Marcador: ${esc(g.away)} ${p.score_away}-${p.score_home} ${esc(g.home)} · Total ${fmt(p.total)}</span>${real}</div>
    ${p.p_final != null && (p.p_final >= 0.5) !== (p.home_points >= p.away_points) ? `<div class="game-foot v2line"><span class="pill upset">Marcador y probabilidad final no coinciden</span></div>` : ""}
    ${p.p_final != null ? `<div class="game-foot v2line"><span>P(${esc(g.home)}): deportiva ${pct(p.p_sport)} · mercado ${pct(p.p_market)} · final ${pct(p.p_final)}</span>${vulnChip(r)}${r.v2 && r.v2.sport && r.v2.sport.rain && r.v2.sport.rain.total ? `<span class="pill" title="${esc(r.v2.sport.rain.text)}">Lluvia ${pct(r.v2.sport.rain.p_rain)} · total ${sign(r.v2.sport.rain.total, 1)}</span>` : ""}</div>` : ""}
  </div>`;
}

function upsetLegend(games) {
  const u = (games.find((g) => g.upset_risk) || {}).upset_risk;
  if (!u) return "";
  const n = games.filter((g) => g.upset_risk && g.upset_risk.flag).length;
  const hist = u.hist_loss_below != null
    ? ` En la validación histórica, cuando el favorito tenía menos de ${pct(u.threshold)} perdió el ${pct(u.hist_loss_below)} de las veces (contra ${pct(u.hist_loss_above)} en el resto).` : "";
  return `<span class="upset-star">*</span> Puede perder el favorito (${n} de ${games.length} partidos): su probabilidad es menor a ${pct(u.threshold)} o el QB titular de algún equipo está en duda.${hist}`;
}

// ---------------------------------------------------------------- detalle
async function openGame(id) {
  show("game");
  history.replaceState(null, "", "#game/" + id);
  const view = $("#view-game");
  view.innerHTML = `<div class="loading">Analizando partido…</div>`;
  try {
    const r = await api(`/api/game/${encodeURIComponent(id)}`);
    view.innerHTML = `<button class="btn secondary back" id="back">← Volver</button>
      <button class="btn secondary back" onclick="location.href='/api/export/game/${encodeURIComponent(id)}'">Exportar análisis (JSON)</button>
      <button class="btn secondary back" onclick="window.print()">Imprimir / PDF</button>
      <div id="game-detail"></div>`;
    $("#back").addEventListener("click", () => { show(S.lastView); history.replaceState(null, "", "#" + S.lastView); });
    renderPrediction($("#game-detail"), r, "gd");
  } catch (e) {
    view.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

function contribHtml(items, color) {
  const max = Math.max(1, ...items.map((i) => Math.abs(i.points)));
  return `<div class="contrib">${items.map((i) => {
    const w = (Math.abs(i.points) / max) * 50;
    const left = i.points >= 0 ? 50 : 50 - w;
    return `<div class="row"><span>${esc(i.label)}</span><div class="bar"><span style="left:${left}%;width:${w}%;background:${i.points >= 0 ? color : "#f87171"}"></span><i class="mid"></i></div><span class="val">${sign(i.points, 2)}</span></div>`;
  }).join("")}</div>`;
}

function splitsTable(summary, side) {
  const s = summary && summary[side];
  if (!s) return `<div class="muted small">Sin datos.</div>`;
  const cols = [["temporada", "Temporada"], ["ult3", "Últ. 3"], ["ult5", "Últ. 5"], ["ult10", "Últ. 10"], ["local", "Local"], ["visitante", "Visitante"]];
  const rows = side === "offense"
    ? [["Puntos/partido", "ppg", 1], ["Yardas pase/p", "pass_ypg", 0], ["Yardas carrera/p", "rush_ypg", 0], ["EPA/jugada", "epa_play", 3],
       ["Success rate", "success_rate", "%"], ["TD en zona roja", "rz_td_pct", "%"], ["Pérdidas/p", "turnovers_pg", 1],
       ["Capturas permitidas/p", "sacks_pg", 1], ["3er down", "third_pct", "%"], ["Posesiones/p", "drives_pg", 1], ["Jugadas/p", "plays_pg", 1]]
    : [["Puntos permitidos/p", "ppg", 1], ["Yardas pase perm./p", "pass_ypg", 0], ["Yardas carrera perm./p", "rush_ypg", 0], ["EPA/jugada perm.", "epa_play", 3],
       ["Success rate perm.", "success_rate", "%"], ["TD zona roja perm.", "rz_td_pct", "%"], ["Capturas/p", "sacks_pg", 1],
       ["Golpes al QB/p", "qb_hits_pg", 1], ["Intercepciones/p", "ints_pg", 2], ["Balones recuperados/p", "turnovers_pg", 1],
       ["% blitz (FTN)", "blitz_rate", "%"], ["3er down perm.", "third_pct", "%"]];
  const cell = (v, d) => (d === "%" ? pct(v, 1) : fmt(v, d));
  return `<div class="table-wrap"><table><thead><tr><th></th>${cols.map((c) => `<th>${c[1]}<div class="muted small">${s[c[0]] ? s[c[0]].games : 0} PJ</div></th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${r[0]}</td>${cols.map((c) => `<td>${s[c[0]] && s[c[0]].games ? cell(s[c[0]][r[1]], r[2]) : "—"}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function injuriesHtml(inj) {
  if (!inj) return `<div class="muted small">Sin información de lesiones aplicable (partido jugado o temporada sin reportes).</div>`;
  const q = inj.qb;
  const qb = q ? `<div class="small" style="margin-bottom:6px">QB titular esperado: <b>${esc(q.expected)}</b>
    (nivel ${fmt(q.expected_epa_db, 3)} EPA/dropback; los partidos anteriores del equipo reflejan ${fmt(q.ratings_epa_db, 3)}; ${fmt(q.dropbacks_pg, 0)} dropbacks/p).
    ${q.replacement ? `Sustituye a <b>${esc(q.starter)}</b> (${fmt(q.starter_epa_db, 3)}): ${sign(q.impact)} pts.` : ""}
    ${q.recent_differs && q.recent ? `Los partidos recientes los jugó sobre todo ${esc(q.recent)}.` : ""}
    <span class="muted">Fuente del titular: ${esc(q.source)}.</span></div>` : "";
  const all = (inj.players || []).filter((p) => p.category !== "disponible");
  // Jugadores en reserva que no jugaban recientemente: sin impacto (los ratings ya reflejan su ausencia).
  const quiet = all.filter((p) => p.category === "confirmada" && !p.impact && !p.snap_share && p.position !== "QB");
  const rows = all.filter((p) => !quiet.includes(p)).slice(0, 25);
  const catEs = { confirmada: "Baja confirmada", probable: "Baja probable (no confirmada)", cuestionable: "Cuestionable", simulada: "Baja simulada" };
  return `${qb}<div class="small muted" style="margin-bottom:6px">${inj.report_stage === "final" ? "Reporte oficial final publicado." : inj.report_stage === "practica" ? "Sólo hay reporte oficial de prácticas; las designaciones finales (Out/Questionable) aún no se publican. Mientras tanto se usan listas de reserva y reportes de ESPN (no oficiales)." : "Reporte oficial de la semana aún no publicado: se usan listas de reserva y reportes de ESPN (no oficiales)."}
    Ajuste aplicado por bajas (sin contar al QB): ofensiva ${sign(inj.off_adj)} pts · defensa ${sign(inj.def_adj)} pts permitidos.</div>
    ${rows.length ? `<div class="table-wrap"><table><thead><tr><th>Jugador</th><th>Pos.</th><th>Estado</th><th>Snaps recientes</th><th>Impacto (pts)</th><th>Aplicado</th></tr></thead><tbody>
    ${rows.map((p) => `<tr><td class="wrap">${esc(p.name)}<div class="muted small">${esc(p.source)}${p.detail ? " · " + esc(p.detail) : ""}</div></td><td>${esc(p.position)}</td><td class="wrap">${esc(catEs[p.category] || p.category)}<div class="muted small">${esc(p.status)}</div></td><td>${p.snap_share != null ? pct(p.snap_share) : "—"}</td><td>${sign(p.impact, 2)}</td><td>${p.applied ? "Sí" : "No (escenario)"}</td></tr>`).join("")}
    </tbody></table></div>` : `<div class="muted small">Sin bajas relevantes reportadas.</div>`}
    ${quiet.length ? `<div class="small muted" style="margin-top:6px">Además, ${quiet.length} jugadores en lista de reserva sin snaps recientes (sin impacto adicional): ${quiet.slice(0, 12).map((p) => esc(p.name) + " (" + esc(p.position) + ")").join(", ")}${quiet.length > 12 ? "…" : ""}.</div>` : ""}`;
}

function matchupsHtml(list, off, def) {
  if (!list || !list.length) return `<div class="muted small">Sin datos suficientes.</div>`;
  return list.map((m) => {
    const color = m.advantage ? teamColor(m.advantage) : "#475569";
    const sig = m.se != null ? ` <span class="tag">${m.significant ? "diferencia significativa" : "dentro del margen de incertidumbre"}</span>` : "";
    return `<div class="matchup" style="border-left-color:${esc(color)}"><b>${esc(m.title)} — ${esc(m.summary)}${sig}</b>
      <span class="small muted">${esc(m.description)}. ${esc(m.detail || "")}</span></div>`;
  }).join("");
}

function haTable(ha, team) {
  if (!ha) return "";
  const row = (lbl, d) => d ? `<tr><td>${lbl}</td><td>${d.games}</td><td>${esc(d.record || "—")}</td><td>${fmt(d.ppg)}</td><td>${fmt(d.papg)}</td><td>${sign(d.margin)}</td><td>${sign(d.opp_quality)}</td></tr>` : "";
  return `<div class="table-wrap"><table><thead><tr><th>${esc(team)} (3 temp.)</th><th>PJ</th><th>Récord</th><th>PF/p</th><th>PC/p</th><th>Dif.</th><th>Calidad rival</th></tr></thead><tbody>
    ${row("Local", ha.local)}${row("Visitante", ha.visitante)}
    ${ha.estadio_cerrado ? `<tr><td>Estadio cerrado</td><td>${ha.estadio_cerrado.games}</td><td></td><td>${fmt(ha.estadio_cerrado.ppg)}</td><td>${fmt(ha.estadio_cerrado.papg)}</td><td></td><td></td></tr>` : ""}
    ${ha.aire_libre ? `<tr><td>Aire libre</td><td>${ha.aire_libre.games}</td><td></td><td>${fmt(ha.aire_libre.ppg)}</td><td>${fmt(ha.aire_libre.papg)}</td><td></td><td></td></tr>` : ""}
    </tbody></table></div><div class="small muted">Efecto local propio: bruto ${sign(ha.home_edge_raw)} · encogido ${sign(ha.home_edge_shrunk)} pts. ${esc(ha.sample_note || "")}</div>`;
}

function renderPrediction(el, r, key) {
  const g = r.game, p = r.projection, sim = r.simulation, ex = r.explanation || {};
  const home = g.home, away = g.away;
  const fav = p.p_home >= p.p_away ? home : away;
  const favP = Math.max(p.p_home, p.p_away);
  const wx = r.weather || {};
  const wxTxt = wx.outdoor
    ? (wx.known ? `${fmt(wx.temp, 0)}°F, viento ${fmt(wx.wind, 0)} mph${wx.precip_prob != null ? `, precipitación ${fmt(wx.precip_prob, 0)}%` : ""} (${esc(wx.source)})` : "Clima no disponible")
    : "Estadio cerrado";
  el.innerHTML = `
  <div class="card">
    <div class="game-head"><span>${esc(g.game_type_es || "")} · ${esc(fmtDate(g))}${g.neutral ? " · sede neutral" : ""}</span><span>${esc(g.stadium || "")}</span></div>
    <div class="hero">
      <div class="side">${badge(away)}<div class="big" style="--tc:${esc(teamColor(away))}">${fmt(p.away_points)}</div><div class="nm">${esc(teamName(away))}</div><div class="muted">${pct(p.p_away, 1)}</div></div>
      <div class="vs">@</div>
      <div class="side">${badge(home)}<div class="big" style="--tc:${esc(teamColor(home))}">${fmt(p.home_points)}</div><div class="nm">${esc(teamName(home))}</div><div class="muted">${pct(p.p_home, 1)}</div></div>
    </div>
    <div class="probbar" style="height:12px"><div style="width:${p.p_away * 100}%;background:${esc(teamColor(away))}"></div><div style="width:${p.p_tie * 100}%;background:#64748b"></div><div style="width:${p.p_home * 100}%;background:${esc(teamColor(home))}"></div></div>
    <div class="game-foot">${confPill(r.confidence)} ${statusPill(r.status)} ${r.confidence_reasons && r.confidence_reasons.length ? `<span>Reduce la confianza: ${esc(r.confidence_reasons.join(", "))}</span>` : ""}
      ${g.played ? `<span class="real">Resultado real: ${esc(away)} ${g.away_score} - ${g.home_score} ${esc(home)}</span>` : ""}</div>
    <div class="kpis">
      <div class="kpi"><div class="l">Marcador estimado</div><div class="v">${esc(away)} ${p.score_away} - ${p.score_home} ${esc(home)}</div></div>
      <div class="kpi"><div class="l">Diferencia proyectada</div><div class="v">${esc(fav)} ${sign(Math.abs(p.spread_home))}</div></div>
      <div class="kpi"><div class="l">Total proyectado</div><div class="v">${fmt(p.total)} pts</div></div>
      <div class="kpi"><div class="l">Prob. empate</div><div class="v">${pct(p.p_tie, 1)}</div></div>
      <div class="kpi"><div class="l">Rango 80% margen (${esc(home)})</div><div class="v">${sign(sim.margin_p10, 0)} a ${sign(sim.margin_p90, 0)}</div></div>
      <div class="kpi"><div class="l">Rango 80% total</div><div class="v">${fmt(sim.total_p10, 0)}–${fmt(sim.total_p90, 0)}</div></div>
      <div class="kpi"><div class="l">Clima</div><div class="v" style="font-size:13px">${wxTxt}</div></div>
      <div class="kpi"><div class="l">Simulaciones</div><div class="v">${sim.n_sims.toLocaleString("es")}</div></div>
    </div>
    ${r.v2 && r.v2.sport && r.v2.sport.rain ? `<div class="alert info" style="margin-top:10px"><b>Clima en la proyección:</b> ${esc(r.v2.sport.rain.text)}</div>` : ""}
    ${r.historical_bucket ? `<div class="small muted" style="margin-top:10px">${esc(r.historical_bucket.text)}</div>` : ""}
    ${r.upset_risk && r.upset_risk.flag ? `<div class="alert warn" style="margin-top:10px"><b><span class="upset-star">*</span> Puede perder ${esc(r.upset_risk.favorite)}.</b> ${esc(r.upset_risk.reasons.join(". "))}.${r.upset_risk.hist_loss_below != null ? ` Históricamente, favoritos con menos de ${pct(r.upset_risk.threshold)} perdieron el ${pct(r.upset_risk.hist_loss_below)} de las veces.` : ""}</div>` : ""}
  </div>
  <div class="alerts section">${alertsHtml(r.alerts)}</div>
  ${r.v2 ? v2Html(r) : ""}

  <div class="grid g2 section">
    <div class="card"><h2>Distribución del margen (${esc(home)} − ${esc(away)})</h2><div class="chart-box"><canvas id="${key}-margin"></canvas></div></div>
    <div class="card"><h2>Distribución del total de puntos</h2><div class="chart-box"><canvas id="${key}-total"></canvas></div>
      <div class="small muted">Marcadores más probables: ${sim.top_scores.slice(0, 5).map((s) => `${esc(away)} ${s.b}-${s.a} ${esc(home)} (${pct(s.p, 1)})`).join(" · ")}</div></div>
  </div>

  ${ex.home_baseline ? `
  <div class="card section"><h2>¿Por qué se proyectan esos puntos?</h2>
    <div class="grid g2">
      <div><h3>${esc(teamName(away))}: ${fmt(p.away_points)} pts</h3><p>${esc(ex.away_baseline)}</p>
        <p class="small muted">Con el QB titular y sin bajas: ${fmt(p.away_points_base)} pts · ajuste por bajas ${sign(p.away_injury_adj)} pts. Aporte de cada factor respecto a un partido promedio:</p>
        ${contribHtml(ex.away_contributions.slice(0, 12), teamColor(away))}</div>
      <div><h3>${esc(teamName(home))}: ${fmt(p.home_points)} pts</h3><p>${esc(ex.home_baseline)}</p>
        <p class="small muted">Con el QB titular y sin bajas: ${fmt(p.home_points_base)} pts · ajuste por bajas ${sign(p.home_injury_adj)} pts. Aporte de cada factor respecto a un partido promedio:</p>
        ${contribHtml(ex.home_contributions.slice(0, 12), teamColor(home))}</div>
    </div>
    <p class="small muted">Las variables están correlacionadas entre sí (p. ej. puntos y EPA): interprete los aportes en conjunto. Coeficientes calibrados con temporadas anteriores.</p>
  </div>

  <div class="grid g2 section">
    <div class="card"><h2>Ofensiva ${esc(away)} vs defensa ${esc(home)}</h2>${matchupsHtml(ex.matchups.away_offense)}
      ${ex.similar_opponents.home_def_vs_away_style ? `<p class="small muted">${esc(ex.similar_opponents.home_def_vs_away_style.note)}</p>` : ""}</div>
    <div class="card"><h2>Ofensiva ${esc(home)} vs defensa ${esc(away)}</h2>${matchupsHtml(ex.matchups.home_offense)}
      ${ex.similar_opponents.away_def_vs_home_style ? `<p class="small muted">${esc(ex.similar_opponents.away_def_vs_home_style.note)}</p>` : ""}</div>
  </div>

  <div class="grid g2 section">
    <div class="card"><h2>Lesiones · ${esc(teamName(away))}</h2>${injuriesHtml(r.injuries && r.injuries.away)}</div>
    <div class="card"><h2>Lesiones · ${esc(teamName(home))}</h2>${injuriesHtml(r.injuries && r.injuries.home)}</div>
  </div>

  <div class="card section"><h2>Localía y viaje</h2><p>${esc(ex.home_away.text)}</p>
    <div class="grid g2">${haTable(ex.home_away.away, away)}${haTable(ex.home_away.home, home)}</div>
    <p class="small muted">Contexto: ${esc(away)} viaja ${fmt(ex.context.away.miles, 0)} millas (cambio horario ${sign(ex.context.away.tz_shift, 0)} h).
      Diferencia de descanso local−visitante: ${sign(ex.context.home.rest_diff, 0)} días.</p></div>

  <div class="grid g2 section">
    <div class="card"><h2>Ofensiva · puntos anotados y estadísticas</h2><h3>${esc(away)}</h3>${splitsTable(ex.away_summary, "offense")}<h3 class="section">${esc(home)}</h3>${splitsTable(ex.home_summary, "offense")}</div>
    <div class="card"><h2>Defensa · puntos y yardas permitidas</h2><h3>${esc(away)}</h3>${splitsTable(ex.away_summary, "defense")}<h3 class="section">${esc(home)}</h3>${splitsTable(ex.home_summary, "defense")}</div>
  </div>

  <div class="card section"><h2>Factores de mayor incertidumbre</h2><ul class="clean">${ex.uncertainty.map((u) => `<li>${esc(u)}</li>`).join("") || "<li>Sin factores especiales.</li>"}</ul></div>` : ""}
  `;
  const labels = sim.margin_hist.edges.slice(0, -1).map((e) => `${e}`);
  chart(`${key}-margin`, {
    type: "bar",
    data: { labels, datasets: [{ data: sim.margin_hist.counts.map((c) => c * 100), backgroundColor: sim.margin_hist.edges.slice(0, -1).map((e) => (e + 1.5 > 0 ? teamColor(home) : teamColor(away))) }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.raw.toFixed(1)}% de los escenarios` } } },
      scales: { y: { title: { display: true, text: "% escenarios" } }, x: { title: { display: true, text: `Margen ${home}` } } } },
  });
  chart(`${key}-total`, {
    type: "bar",
    data: { labels: sim.total_hist.edges.slice(0, -1).map((e) => `${e}`), datasets: [{ data: sim.total_hist.counts.map((c) => c * 100), backgroundColor: "#3fa7ff" }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
      scales: { y: { title: { display: true, text: "% escenarios" } }, x: { title: { display: true, text: "Total de puntos" } } } },
  });
  v2Charts(r);
}

// ---------------------------------------------------------------- versión 2: detalle
function vulnChip(r) {
  const v = r.v2 && r.v2.vulnerability;
  if (!v) return "";
  const cls = v.index >= 42 ? "bajo" : v.index >= 30 ? "moderado" : "alto";
  return `<span class="pill ${cls}" title="Probabilidad final de que gane ${esc(v.underdog)}">Vulnerabilidad ${fmt(v.index, 0)} · ${esc(v.label)}</span>`;
}
function uncPill(level) {
  const cls = level === "Alta" ? "bajo" : level === "Media" ? "moderado" : "alto";
  return `<span class="pill ${cls}">Incertidumbre ${esc(level)}</span>`;
}
const signedLine = (x) => (x == null ? "—" : x === 0 ? "PK" : (x > 0 ? "−" : "+") + Math.abs(x).toFixed(1));
function booksTable(books, home) {
  if (!books || !books.length) return `<div class="muted small">Sin líneas en vivo guardadas para este partido.</div>`;
  return `<div class="table-wrap"><table><thead><tr><th>Casa</th><th>Spread ${esc(home)} (apertura → actual)</th><th>Total (apertura → actual)</th><th>Moneyline L/V</th><th>P(${esc(home)}) sin margen (apertura → actual)</th><th>Margen</th><th>Números clave cruzados</th><th>Captura</th></tr></thead><tbody>
    ${books.map((b) => `<tr><td>${esc(b.provider)}<div class="muted small">${esc(b.source)}</div></td>
      <td>${signedLine(b.open_spread_home)} → ${signedLine(b.spread_home)}</td><td>${fmt(b.open_total)} → ${fmt(b.total)}</td>
      <td>${b.ml_home != null ? sign(b.ml_home, 0) : "—"} / ${b.ml_away != null ? sign(b.ml_away, 0) : "—"}</td>
      <td>${pct(b.open_p_home, 1)} → ${pct(b.p_home, 1)}</td><td>${pct(b.vig, 1)}</td>
      <td class="wrap">${(b.spread_keys_crossed || []).length ? "spread: " + b.spread_keys_crossed.join(", ") : ""}${(b.total_keys_crossed || []).length ? " · total: " + b.total_keys_crossed.join(", ") : ""}</td>
      <td>${esc(new Date(b.fetched_at).toLocaleString("es"))}</td></tr>`).join("")}</tbody></table></div>
    <p class="small muted">Spread con signo de apuesta: −7 = ${esc(home)} favorito por 7. Probabilidad sin margen = normalización proporcional de los moneylines.</p>`;
}
function v2Html(r) {
  const g = r.game, p = r.projection, v = r.v2, home = g.home, away = g.away;
  const vul = v.vulnerability || {}, cr = v.critic, unc = v.uncertainty, mk = v.market || {};
  const o = r.original || {};
  const probRow = (lbl, ph, note) => `<tr><td class="wrap">${lbl}${note ? `<div class="muted small">${note}</div>` : ""}</td><td>${ph == null ? "—" : pct(1 - ph, 1)}</td><td>${pct(ph, 1)}</td></tr>`;
  const oP = o.p_home != null ? o.p_home + (o.p_tie || 0) / 2 : null;
  const scen = (v.scenarios || []).filter((s) => s.prob < 0.995);
  const impacts = [];
  for (const [side, team] of [["away", away], ["home", home]]) {
    const imp = (v.player_impacts || {})[side] || {};
    for (const pl of ((r.injuries || {})[side] || {}).players || []) {
      const i = imp[pl.gsis_id];
      if (!i || (Math.abs(i.points_own) + Math.abs(i.points_opp)) < 0.05) continue;
      impacts.push({ team, ...pl, ...i });
    }
  }
  impacts.sort((a, b) => (Math.abs(b.points_own) + Math.abs(b.points_opp)) - (Math.abs(a.points_own) + Math.abs(a.points_opp)));
  const dq = v.data_quality || {};
  return `
  <div class="grid g2 section">
    <div class="card"><h2>Probabilidades de victoria</h2>
      <div class="table-wrap"><table><thead><tr><th>Fuente</th><th>${esc(away)}</th><th>${esc(home)}</th></tr></thead><tbody>
        ${probRow("Modelo original (v1) · referencia", oP)}
        ${probRow("Modelo deportivo v2", p.p_sport, "No usa cuotas: ratings, QB, bajas individuales, clima y contexto.")}
        ${probRow("Mercado sin margen", p.p_market, esc(mk.p_home_source || "Sin líneas disponibles"))}
        ${probRow("<b>Probabilidad final calibrada</b>", p.p_final, esc(p.final_source))}
      </tbody></table></div>
      <p class="small muted">Empate: ${pct(p.p_tie, 2)} (simulación). Ganador proyectado: <b>${esc(p.p_final >= 0.5 ? home : away)}</b>.
        ${uncPill(unc ? unc.level : "—")}${unc && unc.reasons.length ? " " + esc(unc.reasons.join(" · ")) : ""}</p>
      ${(p.p_final >= 0.5) !== (p.home_points >= p.away_points) ? `<div class="alert warn">El marcador proyectado (modelo deportivo) favorece a ${esc(p.home_points >= p.away_points ? home : away)}, pero la probabilidad final (deportivo + mercado) favorece a ${esc(p.p_final >= 0.5 ? home : away)}. Las fuentes no coinciden: trátelo como partido abierto.</div>` : ""}
      ${unc && unc.level === "Alta" ? `<div class="alert warn">Partido incierto: ninguna de las probabilidades permite señalar un ganador con seguridad.</div>` : ""}
    </div>
    <div class="card"><h2>Índice de vulnerabilidad del favorito</h2>
      <div class="kpis" style="margin-top:0">
        <div class="kpi"><div class="l">Favorito</div><div class="v">${esc(vul.favorite)} ${pct(vul.p_favorite, 1)}</div></div>
        <div class="kpi"><div class="l">Índice (0–100)</div><div class="v">${fmt(vul.index, 1)}</div></div>
        <div class="kpi"><div class="l">Clasificación</div><div class="v" style="font-size:14px">${esc(vul.label)}</div></div>
      </div>
      ${vul.historical_band ? `<p class="small muted">Históricamente (validación), favoritos con probabilidad similar perdieron ${pct(vul.historical_band.favorite_lost, 1)} de ${vul.historical_band.n} partidos.</p>` : ""}
      ${(vul.detector_factors || []).length ? `<p class="small">Factores medibles que empujan hacia la sorpresa (contexto, no validado): ${vul.detector_factors.map((f) => esc(f.factor)).join(" · ")}.</p>` : ""}
      <p class="small muted">${esc(vul.note || "")}</p>
      ${scen.length ? `<h3 class="section">Escenarios de disponibilidad</h3><ul class="clean">${scen.map((s) => `<li>${esc(s.label)}: ${pct(s.prob, 0)} · efecto ${esc(home)} ${sign(s.delta_home, 1)} / ${esc(away)} ${sign(s.delta_away, 1)} pts</li>`).join("")}</ul>` : ""}
    </div>
  </div>

  ${cr ? `<div class="card section"><h2>Agente crítico: argumentos y contraargumentos</h2>
    <p><b>${esc(cr.verdict)}</b> <span class="muted small">${esc(cr.note)}</span></p>
    <div class="grid g2">
      ${[away, home].map((t) => `<div><h3>A favor de ${esc(t)}${t === cr.favorite ? " (favorito)" : ""}</h3><ul class="clean">${(cr.for[t] || []).map((x) => `<li>${esc(x)}</li>`).join("") || "<li class='muted'>Sin factores destacados.</li>"}</ul></div>`).join("")}
    </div>
    ${cr.contradictions.length ? `<h3 class="section">Contradicciones</h3><ul class="clean">${cr.contradictions.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${cr.flip_conditions.length ? `<h3 class="section">Qué tendría que pasar para que cambie el ganador</h3><ul class="clean">${cr.flip_conditions.map((x) => `<li>${esc(typeof x === "string" ? x : x.text || JSON.stringify(x))}</li>`).join("")}</ul>` : ""}
    ${cr.missing.length ? `<h3 class="section">Información faltante</h3><ul class="clean">${cr.missing.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
  </div>` : ""}

  <div class="card section"><h2>Mercado: líneas y movimiento</h2>
    ${booksTable(mk.books, home)}
    ${mk.nflverse ? `<p class="small muted">Consenso nflverse: spread ${esc(home)} ${signedLine(mk.nflverse.spread_home == null ? null : -mk.nflverse.spread_home)} · total ${fmt(mk.nflverse.total)} · P(${esc(home)}) sin margen ${pct(mk.nflverse.p_home, 1)}.</p>` : ""}
    ${(mk.history || []).length > 1 ? `<div class="chart-box"><canvas id="mk-hist-${esc(g.game_id)}"></canvas></div>` : `<p class="small muted">Historial: ${(mk.history || []).length} captura(s) guardada(s). El historial crece con cada actualización de la app.</p>`}
    <p class="small muted">${esc(mk.limits || "")}</p>
  </div>

  ${impacts.length ? `<div class="card section"><h2>Impacto individual de jugadores en duda o fuera</h2>
    <div class="table-wrap"><table><thead><tr><th>Jugador</th><th>Equipo</th><th>Estado</th><th>Prob. de jugar</th><th>Pts propios si no juega</th><th>Pts del rival si no juega</th></tr></thead><tbody>
      ${impacts.slice(0, 20).map((i) => `<tr><td class="wrap">${esc(i.name)} <span class="muted small">${esc(i.position)}</span></td><td>${esc(i.team)}</td><td class="wrap">${esc(i.status)}<div class="muted small">${esc(i.source)}</div></td><td>${pct(i.p_play, 0)}</td><td>${sign(i.points_own, 2)}</td><td>${sign(i.points_opp, 2)}</td></tr>`).join("")}
    </tbody></table></div>
    <p class="small muted">Valor de cada jugador = participación reciente (snaps, objetivos, acarreos, presiones, coberturas) × coeficientes calibrados fuera de muestra sobre la diferencia con su suplente habitual. La probabilidad de jugar es la tasa histórica medida para su designación y unidad (reportes oficiales 2016–2026).</p>
  </div>` : ""}

  <div class="card section"><h2>Calidad de datos y fuentes</h2>
    <p>Calidad: <b>${esc(dq.quality || "—")}</b>${(dq.stale || []).length ? ` · desactualizado: ${esc(dq.stale.join(", "))}` : ""} · modelo ${esc(r.model_version || "")} entrenado ${esc(v.model_created_at ? new Date(v.model_created_at).toLocaleString("es") : "—")}</p>
    <div class="table-wrap"><table><thead><tr><th>Fuente</th><th>Actualizado</th><th>Antigüedad</th><th>Estado</th><th class="wrap">Nota</th></tr></thead><tbody>
      ${(dq.sources || []).filter((s) => s.stale || !/^nflverse_(pbp|player_stats|snap|ftn|injuries)_\d{4}$/.test(s.source)).map((s) => `<tr><td>${esc(s.source)}</td><td>${esc(new Date(s.updated_at).toLocaleString("es"))}</td><td>${s.age_hours != null ? fmt(s.age_hours, 1) + " h" : "—"}</td><td>${s.stale ? "⚠ revisar" : "ok"}</td><td class="wrap">${esc(s.message || "")}</td></tr>`).join("")}
    </tbody></table></div>
    <p class="small">Fuentes verificables: ${(v.sources || []).map((s) => `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>`).join(" · ")}</p>
  </div>`;
}
function v2Charts(r) {
  const mk = r.v2 && r.v2.market;
  if (!mk || !(mk.history || []).length || mk.history.length < 2) return;
  const h = mk.history;
  chart(`mk-hist-${r.game.game_id}`, {
    type: "line",
    data: { labels: h.map((x) => new Date(x.fetched_at).toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })),
      datasets: [{ label: `Spread ${r.game.home}`, data: h.map((x) => (x.spread_home == null ? null : -x.spread_home)), borderColor: "#3fa7ff", yAxisID: "y" },
                 { label: `P(${r.game.home}) sin margen %`, data: h.map((x) => (x.p_home == null ? null : x.p_home * 100)), borderColor: "#fbbf24", yAxisID: "y1" }] },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } },
      scales: { y: { title: { display: true, text: "Spread" } }, y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "%" } } } },
  });
}

// ---------------------------------------------------------------- Radar de Underdogs
async function loadRadar() {
  const out = $("#radar-out");
  out.innerHTML = `<div class="loading">Calculando…</div>`;
  try {
    const d = await api(`/api/radar?season=${S.season}&week=${$("#week-select").value}`);
    const val = d.validation || {};
    const rate = (x) => (x ? `${x.alerts} alertas · recall ${pct(x.recall, 0)} · precisión ${pct(x.precision, 0)} · falsas alarmas ${pct(x.false_alarm_rate, 0)}` : "—");
    out.innerHTML = `
      <p class="small muted">${esc(d.note)}</p>
      <div class="games">${d.games.map((g) => `<div class="card game radar" data-id="${esc(g.game_id)}" role="button" tabindex="0">
        <div class="game-head"><span>${esc(g.away)} @ ${esc(g.home)} · ${esc(g.gameday)}</span><span>${esc(g.status)}</span></div>
        <div class="team-row"><div class="team">${badge(g.underdog)}<span class="team-name">${esc(teamName(g.underdog))} (no favorito)</span></div><div class="pts">${fmt(g.index, 0)}</div><div class="pct">${pct(g.p_underdog, 1)}</div></div>
        <div class="probbar"><div style="width:${g.index}%;background:${g.index >= 42 ? "#f87171" : g.index >= 30 ? "#fbbf24" : "#34d399"}"></div></div>
        <div class="game-foot"><span class="pill ${g.index >= 42 ? "bajo" : g.index >= 30 ? "moderado" : "alto"}">${esc(g.label)}</span>${g.flag_60 ? `<span class="pill upset">* regla 60%</span>` : ""}${g.uncertain ? `<span class="pill">Partido incierto</span>` : ""}
          <span>Favorito ${esc(g.favorite)} ${pct(g.p_favorite, 1)} · deportivo ${pct(g.p_underdog_sport, 0)} / mercado ${pct(g.p_underdog_market, 0)} para ${esc(g.underdog)}</span>
          ${g.played ? `<span class="real">Final: ${esc(g.away)} ${g.away_score}-${g.home_score} ${esc(g.home)}</span>` : ""}</div>
        ${g.signals.length ? `<ul class="clean small section">${g.signals.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : `<div class="small muted section">Sin señales adicionales medibles.</div>`}
        ${g.detector_factors.length ? `<div class="small muted">Contexto (detector no validado): ${g.detector_factors.map((f) => esc(f.factor)).join(" · ")}</div>` : ""}
      </div>`).join("") || `<div class="muted">Sin partidos.</div>`}</div>
      <div class="card section"><h2>¿Funciona la detección de sorpresas? (temporadas de prueba, ${val.games || "—"} partidos)</h2>
        <ul class="clean">
          <li>Regla "favorito &lt; 60%": ${rate(val.rule_60)}.</li>
          <li>Detector de factores adicionales: ${rate(val.detector)}.</li>
          <li>Log-loss de la probabilidad calibrada ${fmt(val.logloss_model_implied, 4)} vs detector ${fmt(val.logloss_detector, 4)} (menor es mejor) → ${val.detector_adds_value ? "el detector aporta" : "el detector NO aporta información adicional; no se usa para cambiar probabilidades"}.</li>
          ${val.fav60_alerted ? `<li>Favoritos ≥60% con alerta del detector perdieron ${pct(val.fav60_alerted.upset_rate, 1)} (esperado ${pct(val.fav60_alerted.expected, 1)}, n=${val.fav60_alerted.n}); sin alerta ${pct(val.fav60_not_alerted.upset_rate, 1)} (esperado ${pct(val.fav60_not_alerted.expected, 1)}, n=${val.fav60_not_alerted.n}).</li>` : ""}
        </ul></div>`;
    out.querySelectorAll(".game").forEach((el) => el.addEventListener("click", () => openGame(el.dataset.id)));
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- Inteligencia de Mercado
async function loadMarket() {
  const out = $("#market-out");
  out.innerHTML = `<div class="loading">Calculando…</div>`;
  try {
    const d = await api(`/api/market?season=${S.season}&week=${$("#week-select").value}`);
    const cmp = d.comparison || {};
    out.innerHTML = `
      <div class="card"><h2>Modelo deportivo vs mercado · semana ${d.week}</h2>
        <div class="table-wrap"><table><thead><tr><th>Partido</th><th>P(local) original</th><th>Deportiva v2</th><th>Mercado sin margen</th><th>Final</th><th>Diferencia dep.−mercado</th><th>Spread mercado (local)</th><th>Spread modelo (local)</th><th>Total mercado / modelo</th><th>Movimiento spread</th></tr></thead><tbody>
          ${d.games.map((g) => { const b = (g.books || [])[0] || {}; const mv = (g.movement || {}).spread_change_home;
            return `<tr class="click" data-id="${esc(g.game_id)}"><td>${esc(g.away)} @ ${esc(g.home)}</td><td>${pct(g.p_original == null ? null : g.p_original, 1)}</td><td>${pct(g.p_sport, 1)}</td><td>${pct(g.p_market, 1)}</td><td><b>${pct(g.p_final, 1)}</b></td>
              <td style="color:${g.gap_sport_market != null && Math.abs(g.gap_sport_market) >= 0.08 ? "var(--warn)" : "inherit"}">${g.gap_sport_market == null ? "—" : sign(g.gap_sport_market * 100, 1) + " pp"}</td>
              <td>${signedLine(b.spread_home != null ? b.spread_home : (g.nflverse ? g.nflverse.spread_home : null))}</td><td>${signedLine(g.model_spread_home == null ? null : Math.round(g.model_spread_home * 2) / 2)}</td>
              <td>${fmt(b.total != null ? b.total : (g.nflverse || {}).total)} / ${fmt(g.model_total)}</td><td>${mv == null ? "—" : sign(mv, 1)}</td></tr>`; }).join("")}
        </tbody></table></div>
        <p class="small muted">Spreads en notación de apuesta (−3 = el local es favorito por 3). Diferencias ≥ 8 puntos porcentuales en amarillo. En partidos ya jugados el mercado es la línea de cierre (consenso nflverse). Movimiento: cambio del spread a favor del local desde la apertura (positivo = el mercado se movió hacia el local). Clic en un partido para ver casas e historial.</p></div>
      <div class="card section"><h2>¿Quién pronostica mejor? (mismos ${((cmp.original || {}).games) || "—"} partidos de prueba, información previa al juego)</h2>
        <div class="table-wrap"><table><thead><tr><th>Modelo</th><th>Brier</th><th>Log-loss</th><th>Acierto</th></tr></thead><tbody>
          ${Object.values(cmp).map((m) => `<tr><td>${esc(m.label)}</td><td>${fmt(m.brier, 4)}</td><td>${fmt(m.log_loss, 4)}</td><td>${pct(m.accuracy, 1)}</td></tr>`).join("")}
        </tbody></table></div>
        <p class="small muted">Combinación final: logit(p) = ${fmt((d.combiner || {}).intercept, 3)} + ${fmt((d.combiner || {}).w_sport, 3)}·logit(deportiva) + ${fmt((d.combiner || {}).w_market, 3)}·logit(mercado), ajustada sólo con temporadas de validación. Como los pesos suman más de 1, la probabilidad final puede quedar más extrema que la deportiva y la de mercado cuando ambas apuntan al mismo lado (es lo que estimó la regresión en las temporadas de validación).
          ${d.use_market ? "Se eligió en las temporadas de validación porque mejoró al modelo deportivo. En las temporadas de prueba la mejora tiene la misma dirección, pero no alcanza significancia estadística, y el mercado solo rindió igual o algo mejor (diferencia no significativa). Ver Auditoría." : "No se usa: no mejoró fuera de muestra."}
          The Odds API: ${d.odds_api_enabled ? "activa" : "desactivada (defina NFLPP_ODDS_API_KEY para más casas)"}.</p></div>
      <div class="card section"><h2>Método y límites</h2><ul class="clean">${d.method.map((m) => `<li>${esc(m)}</li>`).join("")}<li>${esc(d.limits)}</li></ul></div>
      ${d.games.filter((g) => (g.books || []).length).map((g) => `<div class="card section"><h2>${esc(g.away)} @ ${esc(g.home)}</h2>${booksTable(g.books, g.home)}
        <p class="small muted">Historial guardado: ${(g.history || []).length} captura(s). ${esc((g.sources || []).join(" · "))}</p></div>`).join("")}`;
    out.querySelectorAll("tr.click").forEach((el) => el.addEventListener("click", () => openGame(el.dataset.id)));
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- Auditoría
async function loadAudit() {
  const out = $("#audit-out");
  out.innerHTML = `<div class="loading">Cargando…</div>`;
  try {
    const d = await api("/api/audit");
    const ev = d.evaluation || {}, tt = ev.test_table || {}, vt = ev.val_table || {}, up = ev.upset || {}, lk = ev.leak || {};
    const dec = Object.fromEntries((d.decisions || []).map((x) => [x.model, x]));
    const row = (k, m) => `<tr><td class="wrap">${esc(m.label || k)}</td><td>${m.games}</td><td>${pct(m.accuracy, 1)}</td><td>${fmt(m.brier, 4)}</td><td>${fmt(m.log_loss, 4)}</td><td>${fmt(m.mae_points, 2)}</td><td>${fmt(m.rmse_points, 2)}</td>
      <td>${vt[k] ? fmt(vt[k].log_loss, 4) : "—"}</td><td class="wrap">${k === "original" ? "Referencia" : dec[k] ? esc(dec[k].verdict) + ` (Δ log-loss ${sign(dec[k].d_log_loss * 1000, 1)} milésimas${dec[k].z != null ? ", z = " + fmt(dec[k].z, 2) : ""})` : ""}</td></tr>`;
    const live = d.live || {};
    const ver = live.by_version || {};
    const same = live.same_games_v2;
    const urow = (lbl, x) => (x ? `<tr><td>${lbl}</td><td>${x.alerts}</td><td>${pct(x.recall, 1)}</td><td>${pct(x.precision, 1)}</td><td>${pct(x.false_alarm_rate, 1)}</td></tr>` : "");
    out.innerHTML = `
      <div class="alert info">${esc(d.separation)}</div>
      <div class="card section"><h2>Evaluación fuera de muestra · temporadas ${esc((ev.test_seasons || []).join(", "))} (${ev.n_same_games || "—"} partidos idénticos para todos)</h2>
        <div class="table-wrap"><table><thead><tr><th>Modelo</th><th>Partidos</th><th>Acierto</th><th>Brier</th><th>Log-loss</th><th>MAE pts</th><th>RMSE pts</th><th>Log-loss validación</th><th class="wrap">Veredicto vs original</th></tr></thead><tbody>
          ${Object.entries(tt).map(([k, m]) => row(k, m)).join("")}
        </tbody></table></div>
        <p class="small muted">Validación (selección de modelos): ${esc((ev.validation_seasons || []).join(", "))}. Modelo final elegido: <b>${esc(ev.final_model || "—")}</b>. Ensamble elegido en validación: ${esc(Object.keys(ev.ensemble_weights || {}).join(" + "))} — en prueba no superó al original, por eso no se usa. Una mejora sólo se declara superior si la prueba pareada partido a partido en las temporadas de prueba da |z| ≥ 1.96 (≈ 5% de significancia).</p>
        ${(d.paired || []).length ? `<h3 class="section">Comparaciones clave (prueba pareada de log-loss)</h3><ul class="clean">${d.paired.map((x) => `<li>${esc(x.label)}: Δ ${sign(x.d * 1000, 1)} milésimas, z = ${fmt(x.z, 2)} → ${Math.abs(x.z) >= 1.96 ? (x.d < 0 ? "mejor (significativo)" : "peor (significativo)") : "diferencia no significativa"}</li>`).join("")}</ul>` : ""}
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Calibración (prueba)</h2><div class="chart-box tall"><canvas id="audit-calib"></canvas></div></div>
        <div class="card"><h2>Brier por temporada</h2><div class="table-wrap"><table><thead><tr><th>Temporada</th><th>Original</th><th>Deportivo v2</th><th>Ensamble</th><th>Mercado</th><th>Combinado</th></tr></thead><tbody>
          ${Object.entries(ev.by_season || {}).map(([s, x]) => `<tr><td>${s}</td><td>${fmt(x.original, 4)}</td><td>${fmt(x.ridge_inj, 4)}</td><td>${fmt(x.deportivo_cal, 4)}</td><td>${fmt(x.market, 4)}</td><td>${fmt(x.combinado, 4)}</td></tr>`).join("")}
        </tbody></table></div>
        <h3 class="section">Corrección de fuga de información (modelo original)</h3>
        <div class="table-wrap"><table><thead><tr><th>Backtest</th><th>Brier</th><th>Log-loss</th><th>Acierto</th></tr></thead><tbody>
          <tr><td>Anterior (QB y clima reales, retrospectivo)</td><td>${fmt((lk.retrospectiva || {}).brier, 4)}</td><td>${fmt((lk.retrospectiva || {}).log_loss, 4)}</td><td>${pct((lk.retrospectiva || {}).accuracy, 1)}</td></tr>
          <tr><td>Estricto (sólo información previa)</td><td>${fmt((lk.estricta || {}).brier, 4)}</td><td>${fmt((lk.estricta || {}).log_loss, 4)}</td><td>${pct((lk.estricta || {}).accuracy, 1)}</td></tr>
        </tbody></table></div><p class="small muted">Las métricas publicadas antes eran algo optimistas; las de esta página usan el backtest estricto.</p></div>
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Detección de sorpresas (prueba)</h2>
          <div class="table-wrap"><table><thead><tr><th>Método</th><th>Alertas</th><th>Recall</th><th>Precisión</th><th>Falsas alarmas</th></tr></thead><tbody>
            ${urow("Regla: favorito &lt; 60%", up.rule_60)}${urow("Detector de factores", up.detector)}</tbody></table></div>
          <p class="small muted">Tasa de sorpresas: ${pct(up.upset_rate, 1)} en ${up.games || "—"} partidos. Log-loss probabilidad calibrada ${fmt(up.logloss_model_implied, 4)} vs detector ${fmt(up.logloss_detector, 4)} → ${up.adds_value ? "aporta" : "no aporta valor; se muestra sólo como contexto"}.</p></div>
        <div class="card"><h2>Bajas individuales: coeficientes y disponibilidad</h2>
          <div class="table-wrap"><table><thead><tr><th>Variable</th><th>Puntos por unidad</th></tr></thead><tbody>
            ${Object.entries(ev.injury_coef || {}).map(([k, c]) => `<tr><td class="wrap">${esc((d.inj_labels || {})[k] || k)}</td><td>${sign(c, 3)}</td></tr>`).join("")}</tbody></table></div>
          <p class="small muted">Disponibilidad medida (${((ev.availability || {})["_n|*"] || 0).toLocaleString("es")} designaciones 2016–2026): Questionable juega ${pct((ev.availability || {})["Questionable|*"], 1)} (QB ${pct((ev.availability || {})["Questionable|qb"], 1)}), Doubtful ${pct((ev.availability || {})["Doubtful|*"], 1)}, Out ${pct((ev.availability || {})["Out|*"], 2)}.</p></div>
      </div>
      ${d.weather_effect ? `<div class="card section"><h2>Clima: efecto de la lluvia en los puntos</h2>
        <p>Con lluvia, el total real quedó <b>${sign(d.weather_effect.coef_total, 1)} ± ${fmt(d.weather_effect.coef_se, 1)} pts</b> respecto a la proyección del modelo deportivo (${d.weather_effect.n_rain} partidos al aire libre, ${d.weather_effect.seasons.join("–")}); sin precipitación, ${sign(d.weather_effect.dry_mean_res, 2)}.</p>
        <ul class="clean"><li>Coeficiente estimado sólo en validación: ${sign(d.weather_effect.coef_validation, 1)} pts (${d.weather_effect.n_validation} partidos).</li>
          <li>Prueba (${d.weather_effect.test.games} partidos con lluvia): error absoluto del total ${fmt(d.weather_effect.test.mae_total_base, 1)} → ${fmt(d.weather_effect.test.mae_total_adj, 1)} pts (z = ${fmt(d.weather_effect.test.z, 2)}) → ${d.weather_effect.adopted ? "adoptado" : "no adoptado"}.</li>
          <li>Nieve: ${d.weather_effect.snow.n} partidos, residuo ${sign(d.weather_effect.snow.mean_res, 1)} ± ${fmt(d.weather_effect.snow.se, 1)} pts → sin efecto medible, no se ajusta.</li>
          <li>El ajuste se reparte igual entre ambos equipos: mueve el total, no el margen (un ajuste proporcional empeoró la probabilidad de victoria).</li>
          <li>${esc(d.weather_effect.note)}</li></ul></div>` : ""}
      <div class="card section"><h2>Pronósticos en vivo (guardados antes del inicio)</h2>
        <div class="table-wrap"><table><thead><tr><th>Versión</th><th>Pronósticos guardados</th><th>Partidos</th><th>Finalizados</th><th>Acierto</th><th>Brier</th><th>Log-loss</th><th>MAE pts</th></tr></thead><tbody>
          ${Object.entries(ver).map(([k, x]) => `<tr><td>${esc(k)}</td><td>${x.forecasts}</td><td>${x.games}</td><td>${x.finished}</td><td>${pct(x.accuracy, 1)}</td><td>${fmt(x.brier, 4)}</td><td>${fmt(x.log_loss, 4)}</td><td>${fmt(x.mae_points, 2)}</td></tr>`).join("")}
        </tbody></table></div>
        ${same && same.games ? `<h3 class="section">Mismos partidos en vivo (v2: ${same.games})</h3><div class="table-wrap"><table><thead><tr><th>Modelo</th><th>Acierto</th><th>Brier</th><th>Log-loss</th></tr></thead><tbody>
          ${Object.values(same.models).map((m) => `<tr><td>${esc(m.label)}</td><td>${pct(m.accuracy, 1)}</td><td>${fmt(m.brier, 4)}</td><td>${fmt(m.log_loss, 4)}</td></tr>`).join("")}</tbody></table></div>`
          : `<p class="small muted">Todavía no hay partidos finalizados pronosticados por la versión 2. La comparación en vivo de original, deportivo, mercado y final se llenará automáticamente.</p>`}
      </div>
      <div class="card section"><h2>Versiones de cada pronóstico</h2>
        <div class="table-wrap"><table><thead><tr><th>Partido</th><th>Semana</th><th>Versiones</th><th>Primera</th><th>Última</th><th>P(local) primera → última</th><th>Modelos</th></tr></thead><tbody>
          ${(live.versions || []).slice(0, 40).map((x) => `<tr class="click" data-id="${esc(x.game_id)}"><td>${esc(x.away)} @ ${esc(x.home)}</td><td>${x.week}</td><td>${x.n}</td><td>${esc(new Date(x.first_at).toLocaleString("es"))}</td><td>${esc(new Date(x.last_at).toLocaleString("es"))}</td><td>${pct(x.p_first, 1)} → ${pct(x.p_last, 1)}</td><td>${esc(x.model_versions.join(", "))}</td></tr>`).join("")}
        </tbody></table></div>
        <div id="audit-versions" class="section"></div>
        <p class="small muted">Cada cambio en los datos (lesiones, QB, clima, líneas) genera una versión nueva con fecha y hora; para medir la precisión se usa la última versión guardada antes del inicio. Clic en un partido para ver todas sus versiones.</p></div>
      <div class="card section"><h2>Calidad de los datos</h2><p>Estado: <b>${esc((d.data_quality || {}).quality)}</b>${((d.data_quality || {}).stale || []).length ? " · revisar: " + esc(d.data_quality.stale.join(", ")) : ""}</p></div>`;
    out.querySelectorAll("tr.click").forEach((el) => el.addEventListener("click", () => auditVersions(el.dataset.id)));
    const colors = { original: "#8b98b3", ridge_inj: "#3fa7ff", market: "#fbbf24", combinado: "#34d399" };
    chart("audit-calib", {
      type: "line",
      data: { datasets: [...Object.entries(colors).filter(([k]) => tt[k]).map(([k, c]) => ({ label: tt[k].label, data: (tt[k].calibration || []).map((b) => ({ x: b.pred * 100, y: b.obs * 100 })), borderColor: c, backgroundColor: c })),
        { label: "Perfecta", data: [{ x: 50, y: 50 }, { x: 100, y: 100 }], borderColor: "#475569", borderDash: [4, 4], pointRadius: 0 }] },
      options: { maintainAspectRatio: false, parsing: false, plugins: { legend: { position: "bottom" } },
        scales: { x: { type: "linear", min: 50, max: 100, title: { display: true, text: "Prob. predicha del favorito (%)" } }, y: { min: 40, max: 100, title: { display: true, text: "Frecuencia observada (%)" } } } },
    });
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}
async function auditVersions(id) {
  const box = $("#audit-versions");
  box.innerHTML = `<div class="loading">Cargando…</div>`;
  try {
    const d = await api(`/api/audit/game/${encodeURIComponent(id)}`);
    box.innerHTML = `<h3>${esc(id)}</h3><div class="table-wrap"><table><thead><tr><th>Guardado</th><th>Versión</th><th>Estado</th><th>Proyección L-V</th><th>P(local) publicada</th><th>Deportiva</th><th>Mercado</th><th>Original</th><th>Antes del inicio</th></tr></thead><tbody>
      ${d.versions.map((x) => `<tr><td>${esc(new Date(x.created_at).toLocaleString("es"))}</td><td>${esc(x.model_version)}</td><td>${esc(x.status)}</td><td>${fmt(x.pred_home)}-${fmt(x.pred_away)}</td><td>${pct(x.p_home, 1)}</td><td>${pct(x.p_sport, 1)}</td><td>${pct(x.p_market, 1)}</td><td>${pct(x.p_original, 1)}</td><td>${x.pregame ? "Sí" : "No"}</td></tr>`).join("")}
    </tbody></table></div>`;
  } catch (e) {
    box.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- comparador
$("#cmp-go").addEventListener("click", loadCompare);
async function loadCompare() {
  const a = $("#cmp-a").value, b = $("#cmp-b").value, season = $("#cmp-season").value || S.season;
  const out = $("#compare-out");
  out.innerHTML = `<div class="loading">Cargando…</div>`;
  try {
    const d = await api(`/api/compare?a=${a}&b=${b}&season=${season}`);
    const adjRows = [["Puntos (ofensiva)", "pts_off", 1], ["Puntos permitidos (defensa)", "pts_def", 1], ["EPA/jugada ofensiva", "epa_off", 3],
      ["EPA/jugada permitido", "epa_def", 3], ["EPA pase ofensiva", "pepa_off", 3], ["EPA pase permitido", "pepa_def", 3],
      ["EPA carrera ofensiva", "repa_off", 3], ["EPA carrera permitido", "repa_def", 3], ["Success rate ofensiva", "sr_off", 3], ["Success rate permitido", "sr_def", 3]];
    out.innerHTML = `
      <div class="grid g2">
        <div class="card"><h2>${badge(a)} ${esc(teamName(a))} <span class="muted">${esc(d.a.summary.record || "")}</span></h2>
          <div class="chart-box"><canvas id="cmp-log-a"></canvas></div></div>
        <div class="card"><h2>${badge(b)} ${esc(teamName(b))} <span class="muted">${esc(d.b.summary.record || "")}</span></h2>
          <div class="chart-box"><canvas id="cmp-log-b"></canvas></div></div>
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Perfil ajustado por rival (percentil, 100 = mejor)</h2><div class="chart-box tall"><canvas id="cmp-radar"></canvas></div></div>
        <div class="card"><h2>Ratings ajustados por rival</h2><div class="table-wrap"><table><thead><tr><th>Métrica</th><th>${esc(a)}</th><th>Puesto</th><th>${esc(b)}</th><th>Puesto</th></tr></thead><tbody>
          ${adjRows.map((r) => { const x = d.a.adjusted[r[1]] || {}, y = d.b.adjusted[r[1]] || {}; return `<tr><td>${r[0]}</td><td>${fmt(x.value, r[2])}</td><td>${x.rank || "—"}</td><td>${fmt(y.value, r[2])}</td><td>${y.rank || "—"}</td></tr>`; }).join("")}
          </tbody></table></div><p class="small muted">Puesto 1 = mejor de la liga. Ajustado por la calidad de los rivales y ponderando más lo reciente.</p></div>
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Ofensiva ${esc(a)} vs defensa ${esc(b)}</h2>${matchupsHtml(d.matchups.a_offense)}</div>
        <div class="card"><h2>Ofensiva ${esc(b)} vs defensa ${esc(a)}</h2>${matchupsHtml(d.matchups.b_offense)}</div>
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Ofensiva</h2><h3>${esc(a)}</h3>${splitsTable(d.a.summary, "offense")}<h3 class="section">${esc(b)}</h3>${splitsTable(d.b.summary, "offense")}</div>
        <div class="card"><h2>Defensa</h2><h3>${esc(a)}</h3>${splitsTable(d.a.summary, "defense")}<h3 class="section">${esc(b)}</h3>${splitsTable(d.b.summary, "defense")}</div>
      </div>
      <div class="card section"><h2>Local / visitante</h2><div class="grid g2">${haTable(d.a.home_away, a)}${haTable(d.b.home_away, b)}</div></div>
      ${d.injuries ? `<div class="grid g2 section"><div class="card"><h2>Lesiones · ${esc(a)}</h2>${injuriesHtml(d.injuries.a)}</div><div class="card"><h2>Lesiones · ${esc(b)}</h2>${injuriesHtml(d.injuries.b)}</div></div>` : ""}
    `;
    for (const [id, t, s] of [["cmp-log-a", a, d.a.summary], ["cmp-log-b", b, d.b.summary]]) {
      const log = s.games_log || [];
      chart(id, {
        type: "line",
        data: { labels: log.map((g) => `S${g.week} ${g.loc === 1 ? "vs" : "@"} ${g.opp}`),
          datasets: [{ label: "Puntos anotados", data: log.map((g) => g.pf), borderColor: teamColor(t), backgroundColor: teamColor(t), tension: 0.25 },
                     { label: "Puntos permitidos", data: log.map((g) => g.pa), borderColor: "#f87171", backgroundColor: "#f87171", borderDash: [5, 4], tension: 0.25 }] },
        options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } }, scales: { y: { beginAtZero: true } } },
      });
    }
    const keys = [["pts_off", "Puntos"], ["epa_off", "EPA of."], ["pepa_off", "Pase of."], ["repa_off", "Carrera of."], ["sr_off", "Éxito of."],
      ["pts_def", "Puntos def."], ["epa_def", "EPA def."], ["pepa_def", "Pase def."], ["repa_def", "Carrera def."], ["sr_def", "Éxito def."]];
    const pctl = (x) => (x && x.rank ? Math.round(((32 - x.rank) / 31) * 100) : null);
    chart("cmp-radar", {
      type: "radar",
      data: { labels: keys.map((k) => k[1]), datasets: [
        { label: a, data: keys.map((k) => pctl(d.a.adjusted[k[0]])), borderColor: teamColor(a), backgroundColor: teamColor(a) + "33" },
        { label: b, data: keys.map((k) => pctl(d.b.adjusted[k[0]])), borderColor: teamColor(b), backgroundColor: teamColor(b) + "33" }] },
      options: { maintainAspectRatio: false, scales: { r: { min: 0, max: 100, grid: { color: "#26324a" }, angleLines: { color: "#26324a" }, pointLabels: { color: "#c7d0e0" }, ticks: { display: false } } } },
    });
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- simulador
$("#sim-swap").addEventListener("click", () => {
  const h = $("#sim-home").value; $("#sim-home").value = $("#sim-away").value; $("#sim-away").value = h;
  $("#sim-players").innerHTML = "";
});
$("#sim-load").addEventListener("click", () => runSim(true));
$("#sim-run").addEventListener("click", () => runSim(false));

function simBody() {
  const num = (id) => ($(id).value === "" ? null : +$(id).value);
  const out = (side) => Array.from(document.querySelectorAll(`#sim-players input[data-side=${side}]:checked`)).map((i) => i.value);
  return {
    home: $("#sim-home").value, away: $("#sim-away").value, neutral: $("#sim-neutral").value === "1",
    roof: $("#sim-roof").value || null, temp: num("#sim-temp"), wind: num("#sim-wind"), rest_diff: num("#sim-rest"),
    include_probable: $("#sim-prob").checked, out_home: out("home"), out_away: out("away"),
  };
}

async function runSim(onlyPlayers) {
  const body = simBody();
  if (body.home === body.away) { alert("Elija dos equipos distintos."); return; }
  const outEl = $("#sim-out");
  outEl.innerHTML = `<div class="loading">Simulando ${nSims()} partidos…</div>`;
  try {
    const r = await api("/api/simulate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const kp = r.key_players || {};
    const prev = new Set([...body.out_home.map((x) => "home:" + x), ...body.out_away.map((x) => "away:" + x)]);
    const list = (side, team) => `<div><h3>${esc(teamName(team))}: marcar ausencias</h3><div class="players">${(kp[side] || []).map((p) =>
      `<label><input type="checkbox" data-side="${side}" value="${esc(p.gsis_id)}" ${prev.has(side + ":" + p.gsis_id) ? "checked" : ""}>
        <b>${esc(p.position)}</b> ${esc(p.name)} <span class="muted small">${p.snap_share != null ? pct(p.snap_share) + " snaps" : esc(p.note)}</span></label>`).join("") || `<span class="muted small">Sin datos de jugadores.</span>`}</div></div>`;
    $("#sim-players").innerHTML = list("away", body.away) + list("home", body.home);
    if (onlyPlayers && !body.out_home.length && !body.out_away.length) {
      outEl.innerHTML = `<div class="muted small">Jugadores cargados. Marque ausencias y ejecute el pronóstico.</div>`;
      return;
    }
    renderPrediction(outEl, r, "sim");
  } catch (e) {
    outEl.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- historial
async function loadHistory() {
  const out = $("#history-out");
  try {
    const h = await api("/api/history");
    const bt = h.backtest || {};
    const m = (x) => x || {};
    const metricRow = (name, x) => `<tr><td>${esc(name)}</td><td>${x.games ?? "—"}</td><td>${fmt(x.mae_points, 2)}</td><td>${fmt(x.mae_margin, 2)}</td><td>${fmt(x.mae_total, 2)}</td><td>${fmt(x.brier, 4)}</td><td>${fmt(x.log_loss, 4)}</td><td>${pct(x.accuracy, 1)}</td></tr>`;
    const live = h.live || {};
    out.innerHTML = `
      <div class="card"><h2>Pronósticos guardados antes de cada partido</h2>
        ${live.games ? `<div class="kpis"><div class="kpi"><div class="l">Partidos evaluados</div><div class="v">${live.games}</div></div>
          <div class="kpi"><div class="l">Error absoluto medio (pts)</div><div class="v">${fmt(live.mae_points, 2)}</div></div>
          <div class="kpi"><div class="l">Brier score</div><div class="v">${fmt(live.brier, 4)}</div></div>
          <div class="kpi"><div class="l">Acierto del favorito</div><div class="v">${pct(live.accuracy, 1)}</div></div></div>`
        : `<p class="muted">Aún no hay partidos finalizados con pronóstico guardado previamente. Cada vez que se consulta un partido futuro se registra el pronóstico con fecha y hora; al terminar el partido se compara aquí con el resultado real.</p>`}
        ${(live.rows || []).length ? `<div class="table-wrap section"><table><thead><tr><th>Partido</th><th>Semana</th><th>Guardado</th><th>Proyección</th><th>P(local)</th><th>Real</th><th>Estado</th></tr></thead><tbody>
          ${live.rows.slice().reverse().slice(0, 60).map((r) => `<tr><td>${esc(r.away)} @ ${esc(r.home)}</td><td>${r.week}</td><td>${esc(new Date(r.created_at).toLocaleString("es"))}</td><td>${fmt(r.pred_away)}-${fmt(r.pred_home)}</td><td>${pct(r.p_home)}</td><td>${r.home_score != null ? `${r.away_score}-${r.home_score}` : "pendiente"}</td><td>${esc(r.status)}</td></tr>`).join("")}
          </tbody></table></div>` : ""}
      </div>
      <div class="card section"><h2>Validación histórica fuera de muestra (walk-forward)</h2>
        <p class="small muted">Validación (selección de hiperparámetros): ${esc((bt.validation_seasons || []).join(", "))} · Prueba (no usada en ninguna decisión): ${esc((bt.test_seasons || []).join(", "))} · ${bt.n_sims ? bt.n_sims.toLocaleString("es") : "—"} simulaciones por partido · calibrado ${esc(bt.created_at ? new Date(bt.created_at).toLocaleString("es") : "—")}</p>
        <div class="table-wrap"><table><thead><tr><th>Modelo</th><th>Partidos</th><th>MAE pts/equipo</th><th>MAE margen</th><th>MAE total</th><th>Brier</th><th>Log-loss</th><th>Acierto</th></tr></thead><tbody>
          ${metricRow("NFL Predictor Pro · prueba", m(bt.test))}
          ${metricRow("NFL Predictor Pro · validación", m(bt.validation))}
          ${metricRow("Referencia: promedio de la liga", m((bt.baselines_test || {}).promedio_liga))}
          ${metricRow("Referencia: promedios simples PF/PC", m((bt.baselines_test || {}).promedios_simples))}
        </tbody></table></div>
        <p class="small muted">Brier score: error cuadrático de la probabilidad (0 = perfecto, 0.25 = moneda al aire). Menor es mejor en todas las columnas excepto Acierto.</p>
      </div>
      <div class="grid g2 section">
        <div class="card"><h2>Calibración (temporadas de prueba)</h2><div class="chart-box tall"><canvas id="calib"></canvas></div>
          <p class="small muted">Cada punto compara la probabilidad predicha del favorito con la frecuencia real de victoria. Sobre la diagonal = el favorito gana más de lo predicho.</p></div>
        <div class="card"><h2>Por temporada</h2><div class="table-wrap"><table><thead><tr><th>Temporada</th><th>Partidos</th><th>MAE pts</th><th>Brier</th><th>Acierto</th></tr></thead><tbody>
          ${Object.entries(bt.by_season || {}).map(([s, x]) => `<tr><td>${s}${(bt.test_seasons || []).includes(+s) ? "" : " (val.)"}</td><td>${x.games}</td><td>${fmt(x.mae_points, 2)}</td><td>${fmt(x.brier, 4)}</td><td>${pct(x.accuracy, 1)}</td></tr>`).join("")}
        </tbody></table></div></div>
      </div>`;
    const cal = bt.calibration_test || [];
    chart("calib", {
      type: "scatter",
      data: { datasets: [
        { label: "Observado", data: cal.map((c) => ({ x: c.pred * 100, y: c.obs * 100, n: c.n })), backgroundColor: "#3fa7ff", pointRadius: cal.map((c) => 4 + Math.sqrt(c.n) / 3) },
        { label: "Calibración perfecta", type: "line", data: [{ x: 50, y: 50 }, { x: 100, y: 100 }], borderColor: "#8b98b3", borderDash: [4, 4], pointRadius: 0 }] },
      options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: (c) => `pred ${c.raw.x.toFixed(0)}% · obs ${c.raw.y.toFixed(0)}%${c.raw.n ? " · n=" + c.raw.n : ""}` } } },
        scales: { x: { min: 50, max: 100, title: { display: true, text: "Probabilidad predicha (%)" } }, y: { min: 40, max: 100, title: { display: true, text: "Frecuencia observada (%)" } } } },
    });
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

// ---------------------------------------------------------------- metodología
async function loadMethod() {
  const out = $("#method-out");
  try {
    const [m, st] = await Promise.all([api("/api/methodology"), api("/api/status")]);
    out.innerHTML = `
      ${m.sections.map((s) => `<div class="card section"><h2>${esc(s.title)}</h2><ul class="clean">${s.body.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></div>`).join("")}
      <div class="card section"><h2>Coeficientes del modelo en producción</h2><div class="table-wrap"><table><thead><tr><th>Variable</th><th>Coef. (pts por 1 DE)</th><th>Pts por unidad</th><th>Media</th></tr></thead><tbody>
        ${m.coefficients.map((c) => `<tr><td class="wrap">${esc(c.label)} <span class="tag">${esc(c.feature)}</span></td><td>${sign(c.coef_std, 3)}</td><td>${sign(c.per_unit, 4)}</td><td>${fmt(c.mean, 3)}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="small muted">Hiperparámetros: ${esc(Object.entries(m.params).map(([k, v]) => `${k}=${v}`).join(" · "))}</p></div>
      <div class="card section"><h2>Fuentes de datos y última actualización</h2><div class="table-wrap"><table><thead><tr><th>Fuente</th><th>Actualizado (UTC)</th><th>Filas</th><th>Estado</th><th class="wrap">Nota</th></tr></thead><tbody>
        ${st.sources.map((s) => `<tr><td>${esc(s.source)}</td><td>${esc(s.updated_at)}</td><td>${s.rows}</td><td>${esc(s.status)}</td><td class="wrap">${esc(s.message || "")}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="small muted">Ninguna fuente requiere API key. Variables de entorno opcionales: NFLPP_SHOW_LOGOS (mostrar escudos sólo con autorización), NFLPP_WEATHER, NFLPP_N_SIMS, NFLPP_SEASON, NFLPP_DATA_DIR. Ver README.</p></div>`;
  } catch (e) {
    out.innerHTML = alertsHtml([{ level: "error", text: e.message }]);
  }
}

init();
