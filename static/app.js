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
    const res = await fetch("/api/matches");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to load matches");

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
    const res = await fetch(
      `/api/match?league=${encodeURIComponent(leagueCode)}&event=${encodeURIComponent(eventId)}`
    );
    const detail = await res.json();
    if (!res.ok) throw new Error(detail.error || "Failed to load match details");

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

function renderModalHeader(d) {
  els.modalLeague.textContent = d.leagueName || d.leagueCode;
  const homeScore = d.home?.score ?? "-";
  const awayScore = d.away?.score ?? "-";
  const statusLabel = d.state === "in" ? (d.clock || d.statusDetail || "LIVE") : (d.statusDetail || "Scheduled");

  els.modalScoreboard.innerHTML = `
    <div class="sb-team">
      ${d.home?.logo ? `<img class="sb-logo" src="${escapeHtml(d.home.logo)}" alt="" />` : ""}
      <div class="sb-name">${escapeHtml(d.home?.name || "Home")}</div>
    </div>
    <div class="sb-center">
      ${getStatusBadge({ state: d.state, clock: d.clock, statusDetail: statusLabel, date: d.date })}
      <div class="sb-score">${escapeHtml(homeScore)} : ${escapeHtml(awayScore)}</div>
      <div class="sb-meta">${escapeHtml(formatLocalTime(d.date))}${d.venue ? ` · ${escapeHtml(d.venue)}` : ""}</div>
    </div>
    <div class="sb-team">
      ${d.away?.logo ? `<img class="sb-logo" src="${escapeHtml(d.away.logo)}" alt="" />` : ""}
      <div class="sb-name">${escapeHtml(d.away?.name || "Away")}</div>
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

// Initial fetch on page load
fetchMatches();
