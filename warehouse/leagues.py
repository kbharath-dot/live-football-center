"""League config and season-labeling shared by the warehouse ETL scripts."""

from datetime import datetime

LEAGUES = [
    {"code": "eng.1", "name": "Premier League", "country": "England"},
    {"code": "ita.1", "name": "Serie A", "country": "Italy"},
    {"code": "esp.1", "name": "La Liga", "country": "Spain"},
    {"code": "por.1", "name": "Primeira Liga", "country": "Portugal"},
    {"code": "ger.1", "name": "Bundesliga", "country": "Germany"},
    {"code": "fra.1", "name": "Ligue 1", "country": "France"},
    {"code": "ned.1", "name": "Eredivisie", "country": "Netherlands"},
]

FIRST_YEAR = 2020


def discovery_years(through_year: int) -> list[int]:
    return list(range(FIRST_YEAR, through_year + 1))


def season_label(match_date: datetime) -> str:
    """European league seasons run ~Jul-Jun; label by the year the season started."""
    year = match_date.year
    start_year = year if match_date.month >= 7 else year - 1
    return f"{start_year}-{start_year + 1}"
