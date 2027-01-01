"""Non-domestic-league competitions: continental cups + domestic knockout cups.

These are only discovered for matches involving a team that already exists in dim_team
(i.e. a club that has played in one of the 5 tracked domestic leagues since 2020) - see
discover_cup_matches.py. This lets us capture e.g. Barcelona's Champions League games or
Arsenal's FA Cup run without ingesting every match of every competing club worldwide.
"""

EXTRA_COMPETITIONS = [
    {"code": "uefa.champions", "name": "UEFA Champions League", "country": "Europe"},
    {"code": "uefa.europa", "name": "UEFA Europa League", "country": "Europe"},
    {"code": "uefa.europa.conf", "name": "UEFA Conference League", "country": "Europe"},
    {"code": "eng.fa", "name": "FA Cup", "country": "England"},
    {"code": "eng.league_cup", "name": "EFL Cup", "country": "England"},
    {"code": "esp.copa_del_rey", "name": "Copa del Rey", "country": "Spain"},
    {"code": "ita.coppa_italia", "name": "Coppa Italia", "country": "Italy"},
    {"code": "ger.dfb_pokal", "name": "DFB-Pokal", "country": "Germany"},
    {"code": "fifa.cwc", "name": "FIFA Club World Cup", "country": "International"},
]
