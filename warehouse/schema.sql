-- Football data warehouse schema: team / player / manager performance, 2020-present.
-- Star schema: dim_* are dimensions, fact_* are match-grain facts, v_* are analytical views.

CREATE TABLE IF NOT EXISTS dim_league (
    league_code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    country TEXT
);

CREATE TABLE IF NOT EXISTS dim_team (
    team_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT,
    abbr TEXT,
    logo_url TEXT
);

CREATE TABLE IF NOT EXISTS dim_player (
    player_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT
);

CREATE TABLE IF NOT EXISTS dim_manager (
    manager_id SERIAL PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS manager_tenure (
    id SERIAL PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES dim_team(team_id),
    manager_id INT NOT NULL REFERENCES dim_manager(manager_id),
    start_date DATE NOT NULL,
    end_date DATE,
    source TEXT
);

CREATE TABLE IF NOT EXISTS fact_match (
    match_id TEXT PRIMARY KEY,
    league_code TEXT NOT NULL REFERENCES dim_league(league_code),
    season_label TEXT NOT NULL,
    match_date TIMESTAMPTZ NOT NULL,
    venue TEXT,
    home_team_id TEXT NOT NULL REFERENCES dim_team(team_id),
    away_team_id TEXT NOT NULL REFERENCES dim_team(team_id),
    home_score INT,
    away_score INT,
    state TEXT,
    status_detail TEXT,
    attendance INT,
    referee TEXT,
    loaded_details BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fact_match_team_stats (
    match_id TEXT NOT NULL REFERENCES fact_match(match_id),
    team_id TEXT NOT NULL REFERENCES dim_team(team_id),
    home_away TEXT,
    fouls_committed INT,
    yellow_cards INT,
    red_cards INT,
    offsides INT,
    corners INT,
    saves INT,
    possession_pct NUMERIC,
    total_shots INT,
    shots_on_target INT,
    total_passes INT,
    accurate_passes INT,
    total_crosses INT,
    accurate_crosses INT,
    total_tackles INT,
    interceptions INT,
    total_clearance INT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (match_id, team_id)
);

CREATE TABLE IF NOT EXISTS fact_match_event (
    id SERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES fact_match(match_id),
    team_id TEXT REFERENCES dim_team(team_id),
    event_type TEXT NOT NULL,
    period INT,
    minute_display TEXT,
    player_id TEXT REFERENCES dim_player(player_id),
    secondary_player_id TEXT REFERENCES dim_player(player_id),
    text TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fact_match_lineup (
    match_id TEXT NOT NULL REFERENCES fact_match(match_id),
    team_id TEXT NOT NULL REFERENCES dim_team(team_id),
    player_id TEXT NOT NULL REFERENCES dim_player(player_id),
    position TEXT,
    jersey TEXT,
    starter BOOLEAN NOT NULL DEFAULT FALSE,
    formation TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (match_id, player_id)
);

CREATE INDEX IF NOT EXISTS idx_fact_match_home_team ON fact_match(home_team_id);
CREATE INDEX IF NOT EXISTS idx_fact_match_away_team ON fact_match(away_team_id);
CREATE INDEX IF NOT EXISTS idx_fact_match_league_season ON fact_match(league_code, season_label);
CREATE INDEX IF NOT EXISTS idx_fact_match_pending ON fact_match(loaded_details) WHERE NOT loaded_details;
CREATE INDEX IF NOT EXISTS idx_fact_match_event_match ON fact_match_event(match_id);
CREATE INDEX IF NOT EXISTS idx_fact_match_event_player ON fact_match_event(player_id);
CREATE INDEX IF NOT EXISTS idx_fact_match_lineup_player ON fact_match_lineup(player_id);
CREATE INDEX IF NOT EXISTS idx_manager_tenure_team ON manager_tenure(team_id);

-- Per-player, per-match aggregated performance (goals / assists / cards).
CREATE OR REPLACE VIEW v_player_match_stats AS
SELECT
    l.match_id,
    l.team_id,
    l.player_id,
    p.name AS player_name,
    l.starter,
    l.position,
    COUNT(*) FILTER (WHERE e.event_type IN ('goal', 'penalty-kick-scored') AND e.player_id = l.player_id) AS goals,
    COUNT(*) FILTER (WHERE e.event_type IN ('goal', 'penalty-kick-scored') AND e.secondary_player_id = l.player_id) AS assists,
    COUNT(*) FILTER (WHERE e.event_type = 'yellow-card' AND e.player_id = l.player_id) AS yellow_cards,
    COUNT(*) FILTER (WHERE e.event_type = 'red-card' AND e.player_id = l.player_id) AS red_cards
FROM fact_match_lineup l
JOIN dim_player p ON p.player_id = l.player_id
LEFT JOIN fact_match_event e
    ON e.match_id = l.match_id
    AND (e.player_id = l.player_id OR e.secondary_player_id = l.player_id)
GROUP BY l.match_id, l.team_id, l.player_id, p.name, l.starter, l.position;

-- Per-team-pair, per-season head-to-head record.
CREATE OR REPLACE VIEW v_team_head_to_head AS
SELECT
    m.season_label,
    m.league_code,
    m.home_team_id AS team_id,
    m.away_team_id AS opponent_id,
    m.match_id,
    m.match_date,
    m.home_score AS goals_for,
    m.away_score AS goals_against,
    CASE
        WHEN m.home_score IS NULL OR m.away_score IS NULL THEN NULL
        WHEN m.home_score > m.away_score THEN 'W'
        WHEN m.home_score < m.away_score THEN 'L'
        ELSE 'D'
    END AS result
FROM fact_match m
WHERE m.state = 'post'
UNION ALL
SELECT
    m.season_label,
    m.league_code,
    m.away_team_id AS team_id,
    m.home_team_id AS opponent_id,
    m.match_id,
    m.match_date,
    m.away_score AS goals_for,
    m.home_score AS goals_against,
    CASE
        WHEN m.home_score IS NULL OR m.away_score IS NULL THEN NULL
        WHEN m.away_score > m.home_score THEN 'W'
        WHEN m.away_score < m.home_score THEN 'L'
        ELSE 'D'
    END AS result
FROM fact_match m
WHERE m.state = 'post';

-- One row per (match, team) with everything needed for form/stat aggregation: goals (incl.
-- first/second-half split from events - own-goal events are already attributed by ESPN to the
-- benefiting team, so no special-casing needed), plus every fact_match_team_stats column.
CREATE OR REPLACE VIEW v_team_match_full AS
SELECT
    m.match_id, m.league_code, m.season_label, m.match_date, m.state,
    m.home_team_id AS team_id,
    m.home_score AS goals_for, m.away_score AS goals_against,
    COALESCE(g.first_half_goals, 0) AS first_half_goals,
    COALESCE(g.second_half_goals, 0) AS second_half_goals,
    ts.corners, ts.offsides, ts.fouls_committed, ts.shots_on_target, ts.total_shots,
    ts.yellow_cards, ts.red_cards, ts.possession_pct, ts.total_passes, ts.accurate_passes,
    ts.total_crosses, ts.accurate_crosses, ts.total_tackles, ts.interceptions, ts.total_clearance, ts.saves
FROM fact_match m
LEFT JOIN fact_match_team_stats ts ON ts.match_id = m.match_id AND ts.team_id = m.home_team_id
LEFT JOIN (
    SELECT match_id, team_id,
        count(*) FILTER (WHERE period = 1) AS first_half_goals,
        count(*) FILTER (WHERE period = 2) AS second_half_goals
    FROM fact_match_event
    WHERE event_type IN ('goal', 'penalty-kick-scored', 'own-goal')
    GROUP BY match_id, team_id
) g ON g.match_id = m.match_id AND g.team_id = m.home_team_id
WHERE m.state = 'post'

UNION ALL

SELECT
    m.match_id, m.league_code, m.season_label, m.match_date, m.state,
    m.away_team_id AS team_id,
    m.away_score AS goals_for, m.home_score AS goals_against,
    COALESCE(g.first_half_goals, 0) AS first_half_goals,
    COALESCE(g.second_half_goals, 0) AS second_half_goals,
    ts.corners, ts.offsides, ts.fouls_committed, ts.shots_on_target, ts.total_shots,
    ts.yellow_cards, ts.red_cards, ts.possession_pct, ts.total_passes, ts.accurate_passes,
    ts.total_crosses, ts.accurate_crosses, ts.total_tackles, ts.interceptions, ts.total_clearance, ts.saves
FROM fact_match m
LEFT JOIN fact_match_team_stats ts ON ts.match_id = m.match_id AND ts.team_id = m.away_team_id
LEFT JOIN (
    SELECT match_id, team_id,
        count(*) FILTER (WHERE period = 1) AS first_half_goals,
        count(*) FILTER (WHERE period = 2) AS second_half_goals
    FROM fact_match_event
    WHERE event_type IN ('goal', 'penalty-kick-scored', 'own-goal')
    GROUP BY match_id, team_id
) g ON g.match_id = m.match_id AND g.team_id = m.away_team_id
WHERE m.state = 'post';

-- Per-manager match record, derived by joining matches to whichever tenure row covers that date.
CREATE OR REPLACE VIEW v_manager_match_record AS
SELECT
    mt.manager_id,
    dm.name AS manager_name,
    mt.team_id,
    h2h.match_id,
    h2h.match_date,
    h2h.season_label,
    h2h.league_code,
    h2h.opponent_id,
    h2h.goals_for,
    h2h.goals_against,
    h2h.result
FROM v_team_head_to_head h2h
JOIN manager_tenure mt
    ON mt.team_id = h2h.team_id
    AND h2h.match_date::date >= mt.start_date
    AND (mt.end_date IS NULL OR h2h.match_date::date <= mt.end_date)
JOIN dim_manager dm ON dm.manager_id = mt.manager_id;
