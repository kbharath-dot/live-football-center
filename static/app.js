// Matches server.py's LEAGUES list. Fetched directly from ESPN's public site API
// (https://site.api.espn.com/...) in the browser - no backend needed, since ESPN sends
// permissive CORS headers (access-control-allow-origin: *) on these endpoints.
const LEAGUES = [
  { code: "uefa.champions", name: "Champions League", country: "Europe", flag: "🏆" },
  { code: "eng.1", name: "Premier League", country: "England", flag: "🏴󠁧󠁢󠁥󠁮󠁧󠁿" },
  { code: "ita.1", name: "Serie A", country: "Italy", flag: "🇮🇹" },
  { code: "esp.1", name: "La Liga", country: "Spain", flag: "🇪🇸" },
  { code: "por.1", name: "Primeira Liga", country: "Portugal", flag: "🇵🇹" },
  { code: "ger.1", name: "Bundesliga", country: "Germany", flag: "🇩🇪" },
  { code: "fra.1", name: "Ligue 1", country: "France", flag: "🇫🇷" },
  { code: "ned.1", name: "Eredivisie", country: "Netherlands", flag: "🇳🇱" },
];

async function fetchEspnJson(url) {
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(`ESPN request failed (${res.status})`);
  return res.json();
}

// Season / last-5-match team stat aggregates, precomputed from the warehouse DB and published
// as a static JSON file (see warehouse/export_team_stats.py) since this static site has no
// backend to query the database live. Keyed by "<teamId>|<leagueCode>".
let teamStatsCache = null;
async function getTeamStats(teamId, leagueCode) {
  if (!teamStatsCache) {
    try {
      teamStatsCache = await fetchEspnJson("./data/team_stats.json");
    } catch (err) {
      teamStatsCache = {};
    }
  }
  return teamStatsCache[`${teamId}|${leagueCode}`] || null;
}

// Head-to-head / venue match history, precomputed the same way (see warehouse/export_h2h.py).
let h2hCache = null;
async function getH2H() {
  if (!h2hCache) {
    try {
      h2hCache = await fetchEspnJson("./data/h2h.json");
    } catch (err) {
      h2hCache = { pairs: {}, venues: {} };
    }
  }
  return h2hCache;
}

function resultForTeam(match, teamId) {
  const id = String(teamId);
  if (String(match.homeId) === id) {
    if (match.homeScore > match.awayScore) return "W";
    if (match.homeScore < match.awayScore) return "L";
    return "D";
  }
  if (String(match.awayId) === id) {
    if (match.awayScore > match.homeScore) return "W";
    if (match.awayScore < match.homeScore) return "L";
    return "D";
  }
  return null;
}

function opponentNameFor(match, teamId) {
  return String(match.homeId) === String(teamId) ? match.awayName : match.homeName;
}

// Builds the three head-to-head circle rows, all from the home team's perspective (it's their
// stadium, and the comparison is against the current match's away team): head-to-head at this
// venue (last 5), this venue overall / any opponent (last 10), and head-to-head overall (last
// 10). Each list is mapped into the same {result, score, opponent} shape renderFormCircles()
// already expects so the existing circle UI is reused as-is.
function buildHeadToHead(h2h, currentMatchId, homeId, awayId, venue) {
  if (!homeId || !awayId) return null;
  const pairKey = [String(homeId), String(awayId)].sort().join("_");
  const pairHistory = (h2h.pairs[pairKey] || []).filter((m) => String(m.matchId) !== String(currentMatchId));
  const venueHistory = (venue ? h2h.venues[venue] || [] : []).filter(
    (m) => String(m.matchId) !== String(currentMatchId) && String(m.homeId) === String(homeId)
  );

  const h2hAtVenue = pairHistory.filter((m) => m.venue === venue).slice(0, 5);
  const h2hOverall = pairHistory.slice(0, 10);
  const venueOverall = venueHistory.slice(0, 10);

  return {
    h2hAtVenue: h2hAtVenue.map((m) => toFormEntry(m, homeId)),
    h2hOverall: h2hOverall.map((m) => toFormEntry(m, homeId)),
    venueOverall: venueOverall.map((m) => toFormEntry(m, homeId)),
  };
}

function toFormEntry(match, teamId) {
  return {
    result: resultForTeam(match, teamId),
    score: `${match.homeScore}-${match.awayScore}`,
    opponent: opponentNameFor(match, teamId),
  };
}

function parseEspnEvent(ev, leagueInfo) {
  const comp = (ev.competitions || [{}])[0];
  const competitors = comp.competitors || [];
  const home = competitors.find((c) => c.homeAway === "home") || {};
  const away = competitors.find((c) => c.homeAway === "away") || {};

  const statusObj = ev.status || {};
  const statusType = statusObj.type || {};
  const state = statusType.state || "pre";

  const homeTeam = home.team || {};
  const awayTeam = away.team || {};

  return {
    id: ev.id,
    leagueCode: leagueInfo.code,
    leagueName: leagueInfo.name,
    leagueFlag: leagueInfo.flag,
    date: ev.date,
    name: ev.name,
    venue: (comp.venue || {}).fullName,
    state,
    statusDetail: statusType.shortDetail || statusType.description || "",
    clock: statusObj.displayClock || "",
    home: {
      id: homeTeam.id,
      name: homeTeam.shortDisplayName || homeTeam.displayName || "Home",
      fullName: homeTeam.displayName || "Home",
      abbr: homeTeam.abbreviation || "",
      logo: homeTeam.logo || "",
      score: state !== "pre" ? home.score : null,
      winner: home.winner || false,
    },
    away: {
      id: awayTeam.id,
      name: awayTeam.shortDisplayName || awayTeam.displayName || "Away",
      fullName: awayTeam.displayName || "Away",
      abbr: awayTeam.abbreviation || "",
      logo: awayTeam.logo || "",
      score: state !== "pre" ? away.score : null,
      winner: away.winner || false,
    },
  };
}

async function fetchLeagueMatches(leagueInfo, dates) {
  const eventsById = new Map();
  const errors = [];
  for (const d of dates) {
    const url = `https://site.api.espn.com/apis/site/v2/sports/soccer/${leagueInfo.code}/scoreboard?dates=${d}&limit=100`;
    try {
      const data = await fetchEspnJson(url);
      for (const ev of data.events || []) {
        if (ev.id && !eventsById.has(ev.id)) {
          eventsById.set(ev.id, parseEspnEvent(ev, leagueInfo));
        }
      }
    } catch (err) {
      errors.push(`${leagueInfo.code} (${d}): ${err.message}`);
    }
  }
  return { matches: Array.from(eventsById.values()), errors };
}

function ymd(date) {
  return date.toISOString().slice(0, 10).replace(/-/g, "");
}

async function getAllMatches() {
  const nowUtc = new Date();
  const dates = [
    ymd(new Date(nowUtc.getTime() - 86400000)),
    ymd(nowUtc),
    ymd(new Date(nowUtc.getTime() + 86400000)),
  ];

  const results = await Promise.all(LEAGUES.map((lg) => fetchLeagueMatches(lg, dates)));
  const allMatches = results.flatMap((r) => r.matches);
  const errors = results.flatMap((r) => r.errors);

  const filtered = allMatches.filter((m) => {
    if (m.state === "in") return true;
    const kickoff = new Date(m.date);
    if (Number.isNaN(kickoff.getTime())) return true;
    const diffHours = (kickoff.getTime() - nowUtc.getTime()) / 3600000;
    return diffHours >= -12 && diffHours <= 24;
  });

  const stateRank = { in: 0, pre: 1, post: 2 };
  filtered.sort((a, b) => {
    const r = (stateRank[a.state] ?? 3) - (stateRank[b.state] ?? 3);
    return r !== 0 ? r : (a.date || "").localeCompare(b.date || "");
  });

  return { fetchedAt: nowUtc.toISOString(), leagues: LEAGUES, matches: filtered, errors };
}

function parseRosterTeam(rosterEntry) {
  const team = rosterEntry.team || {};
  const playersRaw = rosterEntry.roster || [];
  const starters = [];
  const subs = [];

  for (const p of playersRaw) {
    const athlete = p.athlete || {};
    const pos = p.position || {};
    const playerObj = {
      id: athlete.id,
      name: athlete.displayName || athlete.shortName || "Player",
      shortName: athlete.shortName || athlete.displayName || "Player",
      jersey: p.jersey || "",
      position: pos.abbreviation || pos.displayName || "",
      starter: Boolean(p.starter),
      active: p.active !== undefined ? Boolean(p.active) : true,
      subbedIn: Boolean(p.subbedIn),
      subbedOut: Boolean(p.subbedOut),
    };
    (playerObj.starter ? starters : subs).push(playerObj);
  }

  return {
    homeAway: rosterEntry.homeAway,
    teamId: team.id,
    teamName: team.displayName || "",
    logo: team.logo || "",
    formation: rosterEntry.formation || "",
    starters,
    substitutes: subs,
    lineupAvailable: starters.length > 0,
  };
}

async function getMatchSummary(leagueCode, eventId) {
  const url = `https://site.api.espn.com/apis/site/v2/sports/soccer/${leagueCode}/summary?event=${encodeURIComponent(eventId)}`;
  const data = await fetchEspnJson(url);

  const header = data.header || {};
  const comp = (header.competitions || [{}])[0];
  const statusObj = comp.status || {};
  const statusType = statusObj.type || {};
  const state = statusType.state || "pre";

  const competitors = {};
  for (const c of comp.competitors || []) {
    const t = c.team || {};
    competitors[c.homeAway] = {
      id: t.id,
      name: t.displayName || t.shortDisplayName || "",
      abbr: t.abbreviation || "",
      logo: (t.logos || [{}])[0].href || t.logo || "",
      score: state !== "pre" ? c.score : null,
    };
  }

  // Last five results (W/D/L) per team, as ESPN returns them - most recent first.
  const lastFiveById = new Map(
    (data.lastFiveGames || []).map((block) => [
      block.team && block.team.id,
      (block.events || []).map((ev) => ({
        result: ev.gameResult || "",
        score: ev.score || "",
        opponent: (ev.opponent || {}).abbreviation || (ev.opponent || {}).displayName || "",
      })),
    ])
  );
  for (const side of ["home", "away"]) {
    if (competitors[side]) {
      competitors[side].lastFive = lastFiveById.get(competitors[side].id) || [];
    }
  }

  // League table position, when this competition has a table (knockout cups won't).
  const standingsEntries = (((data.standings || {}).groups || [])[0] || {}).standings?.entries || [];
  const standingsById = new Map(
    standingsEntries.map((e) => {
      const stats = Object.fromEntries((e.stats || []).map((s) => [s.name, s.displayValue]));
      return [
        e.id,
        {
          rank: stats.rank,
          points: stats.points,
          played: stats.gamesPlayed,
          wins: stats.wins,
          draws: stats.ties,
          losses: stats.losses,
        },
      ];
    })
  );
  for (const side of ["home", "away"]) {
    if (competitors[side]) {
      competitors[side].standing = standingsById.get(competitors[side].id) || null;
    }
  }

  const rosters = (data.rosters || []).map(parseRosterTeam);

  const statsBySide = { home: [], away: [] };
  for (const teamBox of (data.boxscore || {}).teams || []) {
    const side = teamBox.homeAway;
    if (side in statsBySide) {
      statsBySide[side] = (teamBox.statistics || []).map((s) => ({
        name: s.name,
        label: s.label || s.name,
        value: s.displayValue || "0",
      }));
    }
  }
  const awayLookup = new Map(statsBySide.away.map((s) => [s.name, s]));
  const pairedStats = statsBySide.home.map((hs) => ({
    name: hs.name,
    label: hs.label,
    home: hs.value,
    away: (awayLookup.get(hs.name) || {}).value || "0",
  }));

  const events = (data.keyEvents || []).map((ke) => {
    const keType = ke.type || {};
    const clock = ke.clock || {};
    const team = ke.team || {};
    return {
      id: ke.id,
      type: keType.type || "",
      typeText: keType.text || "",
      text: ke.text || "",
      clock: clock.displayValue || "",
      period: (ke.period || {}).number,
      scoringPlay: Boolean(ke.scoringPlay),
      teamId: team.id,
    };
  });

  const venue = ((data.gameInfo || {}).venue || {}).fullName;
  const leagueInfo = LEAGUES.find((lg) => lg.code === leagueCode) || {};

  return {
    fetchedAt: new Date().toISOString(),
    eventId,
    leagueCode,
    leagueName: leagueInfo.name || leagueCode,
    date: comp.date,
    venue,
    state,
    statusDetail: statusType.shortDetail || statusType.description || "",
    clock: statusObj.displayClock || "",
    home: competitors.home || {},
    away: competitors.away || {},
    rosters,
    stats: pairedStats,
    keyEvents: events,
  };
}

const state = {
  leagues: [],
  matches: [],
  selectedLeague: "all",
  selectedStatus: "all",
  activeMatch: null,
  activeDetail: null,
  activeTab: "stats",
};

const els = {
  refreshAllBtn: document.getElementById("refresh-all-btn"),
  lastUpdated: document.getElementById("last-updated"),
  leagueFilters: document.getElementById("league-filters"),
  statusFilters: document.getElementById("status-filters"),
  errorBanner: document.getElementById("error-banner"),
  matchesContainer: document.getElementById("matches-container"),
  modal: document.getElementById("match-modal"),
  modalBackdrop: document.getElementById("modal-backdrop"),
  closeModalBtn: document.getElementById("close-modal-btn"),
  refreshMatchBtn: document.getElementById("refresh-match-btn"),
  modalLeague: document.getElementById("modal-league"),
  modalScoreboard: document.getElementById("modal-scoreboard"),
  modalBody: document.getElementById("modal-body"),
};

function formatLocalTime(isoDate) {
  if (!isoDate) return "";
  const d = new Date(isoDate);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function minutesUntilKickoff(isoDate) {
  if (!isoDate) return Infinity;
  return (new Date(isoDate).getTime() - Date.now()) / 60000;
}

function isLineupWindow(match) {
  if (match.state !== "pre") return false;
  const mins = minutesUntilKickoff(match.date);
  return mins <= 65 && mins >= -15;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function fetchMatches() {
  els.refreshAllBtn.disabled = true;
  els.refreshAllBtn.classList.add("spinning");
  els.errorBanner.classList.add("hidden");

  try {
    const data = await getAllMatches();

    state.leagues = data.leagues || [];
    state.matches = data.matches || [];

    const ts = new Date(data.fetchedAt || Date.now());
    els.lastUpdated.textContent = `Updated ${ts.toLocaleTimeString()}`;

    if (data.errors && data.errors.length > 0) {
      els.errorBanner.textContent = `Partial feed warning: ${data.errors.join(" | ")}`;
      els.errorBanner.classList.remove("hidden");
    }

    renderLeagueFilters();
    renderMatches();
  } catch (err) {
    els.errorBanner.textContent = `Error: ${err.message}`;
    els.errorBanner.classList.remove("hidden");
  } finally {
    els.refreshAllBtn.disabled = false;
    els.refreshAllBtn.classList.remove("spinning");
  }
}

function renderLeagueFilters() {
  const counts = {};
  for (const m of state.matches) {
    counts[m.leagueCode] = (counts[m.leagueCode] || 0) + 1;
  }

  const buttons = [
    `<button class="pill ${state.selectedLeague === "all" ? "active" : ""}" data-league="all" type="button">All Leagues (${state.matches.length})</button>`,
  ];

  for (const lg of state.leagues) {
    const c = counts[lg.code] || 0;
    const active = state.selectedLeague === lg.code ? "active" : "";
    buttons.push(
      `<button class="pill ${active}" data-league="${lg.code}" type="button">${lg.flag} ${escapeHtml(lg.name)} (${c})</button>`
    );
  }

  els.leagueFilters.innerHTML = buttons.join("");
}

function filterMatches() {
  return state.matches.filter((m) => {
    if (state.selectedLeague !== "all" && m.leagueCode !== state.selectedLeague) {
      return false;
    }
    if (state.selectedStatus === "in") return m.state === "in";
    if (state.selectedStatus === "pre") return m.state === "pre";
    if (state.selectedStatus === "post") return m.state === "post";
    if (state.selectedStatus === "pre1h") return isLineupWindow(m);
    return true;
  });
}

function getStatusBadge(m) {
  if (m.state === "in") {
    const clock = m.clock || m.statusDetail || "LIVE";
    return `<span class="badge badge-live">${escapeHtml(clock)}</span>`;
  }
  if (m.state === "post") {
    return `<span class="badge badge-post">${escapeHtml(m.statusDetail || "FT")}</span>`;
  }
  if (isLineupWindow(m)) {
    const mins = Math.max(0, Math.round(minutesUntilKickoff(m.date)));
    return `<span class="badge badge-lineup">Lineups Window · ${mins}m</span>`;
  }
  return `<span class="badge badge-pre">Scheduled</span>`;
}

function renderMatches() {
  const filtered = filterMatches();
  if (filtered.length === 0) {
    els.matchesContainer.innerHTML = `
      <div class="empty-state">
        <p>No matches found for this filter in the current 24-hour window.</p>
      </div>
    `;
    return;
  }

  // Group by league in configured order
  const byLeague = new Map();
  for (const lg of state.leagues) {
    byLeague.set(lg.code, { league: lg, items: [] });
  }
  for (const m of filtered) {
    if (!byLeague.has(m.leagueCode)) {
      byLeague.set(m.leagueCode, {
        league: { code: m.leagueCode, name: m.leagueName, flag: m.leagueFlag || "" },
        items: [],
      });
    }
    byLeague.get(m.leagueCode).items.push(m);
  }

  const sections = [];
  for (const group of byLeague.values()) {
    if (group.items.length === 0) continue;
    const cards = group.items
      .map((m) => {
        const homeScore = m.home.score ?? "-";
        const awayScore = m.away.score ?? "-";
        return `
          <article class="match-card" data-league="${m.leagueCode}" data-event="${m.id}">
            <div class="match-card-top">
              ${getStatusBadge(m)}
              <span class="match-time">${escapeHtml(formatLocalTime(m.date))}</span>
            </div>
            <div class="team-row">
              <div class="team-info">
                ${m.home.logo ? `<img class="team-logo" src="${escapeHtml(m.home.logo)}" alt="" loading="lazy" />` : ""}
                <span class="team-name">${escapeHtml(m.home.name)}</span>
              </div>
              <span class="team-score">${escapeHtml(homeScore)}</span>
            </div>
            <div class="team-row">
              <div class="team-info">
                ${m.away.logo ? `<img class="team-logo" src="${escapeHtml(m.away.logo)}" alt="" loading="lazy" />` : ""}
                <span class="team-name">${escapeHtml(m.away.name)}</span>
              </div>
              <span class="team-score">${escapeHtml(awayScore)}</span>
            </div>
            <div class="match-card-foot">
              <span>${escapeHtml(m.venue || "Venue TBD")}</span>
              <span>Stats &amp; Lineups →</span>
            </div>
          </article>
        `;
      })
      .join("");

    sections.push(`
      <section class="league-section">
        <div class="league-header">
          <h2 class="league-title">${group.league.flag || ""} ${escapeHtml(group.league.name)}</h2>
          <span class="league-count">${group.items.length} match${group.items.length === 1 ? "" : "es"}</span>
        </div>
        <div class="matches-grid">${cards}</div>
      </section>
    `);
  }

  els.matchesContainer.innerHTML = sections.join("");
}

async function openMatchModal(leagueCode, eventId) {
  state.activeMatch = { leagueCode, eventId };
  els.modal.classList.remove("hidden");
  await loadMatchDetail();
}

function closeMatchModal() {
  els.modal.classList.add("hidden");
  state.activeMatch = null;
  state.activeDetail = null;
}

async function loadMatchDetail() {
  if (!state.activeMatch) return;
  const { leagueCode, eventId } = state.activeMatch;

  els.refreshMatchBtn.disabled = true;
  els.refreshMatchBtn.classList.add("spinning");
  els.modalBody.innerHTML = `<div class="empty-state">Loading match stats &amp; lineups...</div>`;

  try {
    const detail = await getMatchSummary(leagueCode, eventId);
    const [homeForm, awayForm, h2h] = await Promise.all([
      detail.home?.id ? getTeamStats(detail.home.id, leagueCode) : null,
      detail.away?.id ? getTeamStats(detail.away.id, leagueCode) : null,
      getH2H(),
    ]);
    detail.teamForm = { home: homeForm, away: awayForm };
    detail.headToHead = buildHeadToHead(h2h, eventId, detail.home?.id, detail.away?.id, detail.venue);

    state.activeDetail = detail;
    renderModalHeader(detail);
    renderModalTab();
  } catch (err) {
    els.modalBody.innerHTML = `<div class="error-banner">Failed to load match: ${escapeHtml(err.message)}</div>`;
  } finally {
    els.refreshMatchBtn.disabled = false;
    els.refreshMatchBtn.classList.remove("spinning");
  }
}

function ordinal(n) {
  const num = parseInt(n, 10);
  if (Number.isNaN(num)) return n;
  const rem100 = num % 100;
  if (rem100 >= 11 && rem100 <= 13) return `${num}th`;
  switch (num % 10) {
    case 1: return `${num}st`;
    case 2: return `${num}nd`;
    case 3: return `${num}rd`;
    default: return `${num}th`;
  }
}

function renderStandingBadge(standing) {
  if (!standing || !standing.rank) return "";
  const record = [standing.wins, standing.draws, standing.losses].every((v) => v !== undefined)
    ? ` (${standing.wins}W-${standing.draws}D-${standing.losses}L)`
    : "";
  return `<div class="sb-standing">${escapeHtml(ordinal(standing.rank))} · ${escapeHtml(standing.points ?? "-")} pts${escapeHtml(record)}</div>`;
}

function renderFormCircles(lastFive) {
  if (!lastFive || lastFive.length === 0) return "";
  const circles = lastFive
    .map((g) => {
      const letter = (g.result || "").toUpperCase();
      const cls = letter === "W" ? "form-w" : letter === "L" ? "form-l" : "form-d";
      const title = `${letter || "?"}${g.score ? ` ${g.score}` : ""}${g.opponent ? ` vs ${g.opponent}` : ""}`;
      return `<span class="form-circle ${cls}" title="${escapeHtml(title)}">${escapeHtml(letter || "?")}</span>`;
    })
    .join("");
  return `<div class="form-circles">${circles}</div>`;
}

function renderHeadToHead(d) {
  const hh = d.headToHead;
  const homeName = d.home?.name || "Home";
  const awayName = d.away?.name || "Away";
  const venue = d.venue || "this venue";
  if (!hh || (hh.h2hAtVenue.length === 0 && hh.h2hOverall.length === 0 && hh.venueOverall.length === 0)) {
    return "";
  }
  const row = (label, entries) =>
    entries.length
      ? `
        <div class="h2h-row">
          <div class="h2h-label">${escapeHtml(label)}</div>
          ${renderFormCircles(entries)}
        </div>
      `
      : "";
  return `
    <div class="h2h-section">
      <div class="h2h-title">${escapeHtml(homeName)} vs ${escapeHtml(awayName)} &middot; head-to-head</div>
      ${row(`Last ${hh.h2hAtVenue.length} H2H at ${venue}`, hh.h2hAtVenue)}
      ${row(`Last ${hh.venueOverall.length} at ${venue} (any opponent)`, hh.venueOverall)}
      ${row(`Last ${hh.h2hOverall.length} H2H overall`, hh.h2hOverall)}
    </div>
  `;
}

function renderModalHeader(d) {
  els.modalLeague.textContent = d.leagueName || d.leagueCode;
  const homeScore = d.home?.score ?? "-";
  const awayScore = d.away?.score ?? "-";
  const statusLabel = d.state === "in" ? (d.clock || d.statusDetail || "LIVE") : (d.statusDetail || "Scheduled");

  els.modalScoreboard.innerHTML = `
    <div class="sb-team">
      ${d.home?.logo ? `<img class="sb-logo" src="${escapeHtml(d.home.logo)}" alt="" />` : ""}
      <div class="sb-name">${escapeHtml(d.home?.name || "Home")}</div>
      ${renderStandingBadge(d.home?.standing)}
      ${renderFormCircles(d.home?.lastFive)}
    </div>
    <div class="sb-center">
      ${getStatusBadge({ state: d.state, clock: d.clock, statusDetail: statusLabel, date: d.date })}
      <div class="sb-score">${escapeHtml(homeScore)} : ${escapeHtml(awayScore)}</div>
      <div class="sb-meta">${escapeHtml(formatLocalTime(d.date))}${d.venue ? ` · ${escapeHtml(d.venue)}` : ""}</div>
    </div>
    <div class="sb-team">
      ${d.away?.logo ? `<img class="sb-logo" src="${escapeHtml(d.away.logo)}" alt="" />` : ""}
      <div class="sb-name">${escapeHtml(d.away?.name || "Away")}</div>
      ${renderStandingBadge(d.away?.standing)}
      ${renderFormCircles(d.away?.lastFive)}
    </div>
  `;
}

function renderModalTab() {
  const d = state.activeDetail;
  if (!d) return;

  if (state.activeTab === "stats") {
    if (!d.stats || d.stats.length === 0) {
      els.modalBody.innerHTML = `
        <div class="empty-state">
          Match statistics are not available yet. Click <strong>Refresh Match</strong> once the match kicks off.
        </div>
      `;
      return;
    }

    els.modalBody.innerHTML = d.stats
      .map((s) => {
        const hNum = parseFloat(String(s.home).replace("%", "")) || 0;
        const aNum = parseFloat(String(s.away).replace("%", "")) || 0;
        const total = hNum + aNum;
        const hPct = total > 0 ? Math.round((hNum / total) * 100) : 50;
        const aPct = 100 - hPct;
        return `
          <div class="stat-row">
            <div class="stat-labels">
              <span class="stat-val">${escapeHtml(s.home)}</span>
              <span class="stat-name">${escapeHtml(s.label)}</span>
              <span class="stat-val away">${escapeHtml(s.away)}</span>
            </div>
            <div class="stat-bar">
              <div class="stat-bar-home" style="width:${hPct}%"></div>
              <div class="stat-bar-away" style="width:${aPct}%"></div>
            </div>
          </div>
        `;
      })
      .join("");
    return;
  }

  if (state.activeTab === "form") {
    const { home, away } = d.teamForm || {};
    if (!home && !away) {
      els.modalBody.innerHTML = `
        <div class="empty-state">
          No season form data available for this competition yet.
        </div>
      `;
      return;
    }

    const sections = [
      { key: "goals", label: "Goals" },
      { key: "firstHalfGoals", label: "Goals - 1st Half" },
      { key: "secondHalfGoals", label: "Goals - 2nd Half" },
      { key: "corners", label: "Corners" },
      { key: "offsides", label: "Offsides" },
      { key: "fouls", label: "Fouls" },
      { key: "shotsOnTarget", label: "Shots on Target" },
      { key: "totalShots", label: "Total Shots" },
      { key: "yellowCards", label: "Yellow Cards" },
      { key: "possession", label: "Possession %" },
    ];

    function statRow(scope, scopeLabel, section) {
      const h = (home && home[scope] && home[scope][section.key]) || {};
      const a = (away && away[scope] && away[scope][section.key]) || {};
      const hVal = h.avg ?? "-";
      const aVal = a.avg ?? "-";
      const hNum = parseFloat(hVal) || 0;
      const aNum = parseFloat(aVal) || 0;
      const total = hNum + aNum;
      const hPct = total > 0 ? Math.round((hNum / total) * 100) : 50;
      const aPct = 100 - hPct;
      const totalsNote =
        h.total !== undefined && a.total !== undefined ? ` (${h.total} / ${a.total} total)` : "";
      return `
        <div class="stat-row">
          <div class="stat-labels">
            <span class="stat-val">${escapeHtml(hVal)}</span>
            <span class="stat-name">${escapeHtml(section.label)} &middot; ${escapeHtml(scopeLabel)}${escapeHtml(totalsNote)}</span>
            <span class="stat-val away">${escapeHtml(aVal)}</span>
          </div>
          <div class="stat-bar">
            <div class="stat-bar-home" style="width:${hPct}%"></div>
            <div class="stat-bar-away" style="width:${aPct}%"></div>
          </div>
        </div>
      `;
    }

    const matchesNote = `
      <div class="form-meta">
        ${home ? `${escapeHtml(home.season?.matches ?? 0)} season matches / ${escapeHtml(home.last5?.matches ?? 0)} last-5 on record for home side` : "No home-side data"} &middot;
        ${away ? `${escapeHtml(away.season?.matches ?? 0)} season matches / ${escapeHtml(away.last5?.matches ?? 0)} last-5 on record for away side` : "No away-side data"}
      </div>
    `;

    const rows = sections
      .map((section) => statRow("season", "Season Avg", section) + statRow("last5", "Last 5 Avg", section))
      .join("");

    els.modalBody.innerHTML = renderHeadToHead(d) + matchesNote + rows;
    return;
  }

  if (state.activeTab === "lineups") {
    const rosters = d.rosters || [];
    const anyAvailable = rosters.some((r) => r.lineupAvailable);
    if (!anyAvailable) {
      els.modalBody.innerHTML = `
        <div class="empty-state">
          Lineups have not been announced yet. They are usually released ~1 hour before kickoff — click <strong>Refresh Match</strong> closer to kickoff.
        </div>
      `;
      return;
    }

    const cols = rosters
      .map((r) => {
        const startersHtml = r.starters
          .map(
            (p) => `
              <div class="player-item">
                <div class="player-left">
                  <span class="jersey">${escapeHtml(p.jersey || "-")}</span>
                  <span>${escapeHtml(p.name)}${p.subbedOut ? " 🔻" : ""}</span>
                </div>
                <span class="pos-tag">${escapeHtml(p.position || "")}</span>
              </div>
            `
          )
          .join("");

        const subsHtml = r.substitutes
          .map(
            (p) => `
              <div class="player-item">
                <div class="player-left">
                  <span class="jersey">${escapeHtml(p.jersey || "-")}</span>
                  <span>${escapeHtml(p.name)}${p.subbedIn ? " 🔺" : ""}</span>
                </div>
                <span class="pos-tag">${escapeHtml(p.position || "")}</span>
              </div>
            `
          )
          .join("");

        return `
          <div class="lineup-col">
            <div class="lineup-head">
              <span>${escapeHtml(r.teamName)}</span>
              ${r.formation ? `<span class="formation-tag">${escapeHtml(r.formation)}</span>` : ""}
            </div>
            <div class="lineup-subhead">Starting XI</div>
            ${startersHtml || "<div class='match-time'>No starters listed</div>"}
            <div class="lineup-subhead">Substitutes</div>
            ${subsHtml || "<div class='match-time'>No substitutes listed</div>"}
          </div>
        `;
      })
      .join("");

    els.modalBody.innerHTML = `<div class="lineups-grid">${cols}</div>`;
    return;
  }

  if (state.activeTab === "events") {
    const events = d.keyEvents || [];
    if (events.length === 0) {
      els.modalBody.innerHTML = `<div class="empty-state">No key match events recorded yet.</div>`;
      return;
    }

    els.modalBody.innerHTML = events
      .map((ev) => {
        const cls = ev.scoringPlay ? "event-goal" : "";
        return `
          <div class="event-item">
            <span class="event-clock">${escapeHtml(ev.clock || "•")}</span>
            <div class="${cls}">
              <strong>${escapeHtml(ev.typeText || "")}</strong>
              ${ev.text ? ` — ${escapeHtml(ev.text)}` : ""}
            </div>
          </div>
        `;
      })
      .join("");
  }
}

// Event Listeners
els.refreshAllBtn.addEventListener("click", fetchMatches);
els.refreshMatchBtn.addEventListener("click", loadMatchDetail);
els.closeModalBtn.addEventListener("click", closeMatchModal);
els.modalBackdrop.addEventListener("click", closeMatchModal);

els.leagueFilters.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-league]");
  if (!btn) return;
  state.selectedLeague = btn.dataset.league;
  renderLeagueFilters();
  renderMatches();
});

els.statusFilters.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-status]");
  if (!btn) return;
  state.selectedStatus = btn.dataset.status;
  els.statusFilters.querySelectorAll(".pill").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  renderMatches();
});

els.matchesContainer.addEventListener("click", (e) => {
  const card = e.target.closest(".match-card");
  if (!card) return;
  openMatchModal(card.dataset.league, card.dataset.event);
});

document.querySelector(".modal-tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;
  state.activeTab = btn.dataset.tab;
  document.querySelectorAll(".tab-btn").forEach((t) => t.classList.remove("active"));
  btn.classList.add("active");
  renderModalTab();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !els.modal.classList.contains("hidden")) {
    closeMatchModal();
  }
});

// Initial fetch is triggered by lock.js once the PIN gate is passed (or immediately if this
// browser already unlocked previously) - see lock.js's reveal().
