"""Contract addresses, API constants, and sport key mappings."""

# -- Polygon Smart Contracts --
CTF_EXCHANGE = "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E"
CONDITIONAL_TOKENS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
NEG_RISK_CTF_EXCHANGE = "0xC5d563A36AE78145C45a50134d48A1215220f80a"
NEG_RISK_ADAPTER = "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
USDC_E = "0x2791Bca1f2de4661ED88A30c99A7a9449Aa84174"

POLYGON_CHAIN_ID = 137

# -- Polymarket fee --
POLY_FEE_RATE = 0.02  # 2% winner fee
PERFECT_SUM = 1.0     # YES + NO should sum to $1

# -- Odds API sport keys -> Polymarket search terms --
SPORT_KEY_MAP: dict[str, list[str]] = {
    "basketball_nba": ["NBA", "National Basketball Association"],
    "americanfootball_nfl": ["NFL", "National Football League", "Super Bowl"],
    "baseball_mlb": ["MLB", "Major League Baseball", "World Series"],
    "icehockey_nhl": ["NHL", "National Hockey League", "Stanley Cup"],
    "soccer_epl": ["EPL", "English Premier League", "Premier League"],
    "soccer_uefa_champs_league": ["Champions League", "UCL"],
    "mma_mixed_martial_arts": ["UFC", "MMA"],
    "americanfootball_ncaaf": ["NCAAF", "College Football", "CFP"],
    "basketball_ncaab": ["NCAAB", "March Madness", "College Basketball"],
}

# -- Rate limiting --
POLY_MAX_ORDERS_PER_MINUTE = 60
ODDS_API_MAX_REQUESTS_PER_SECOND = 30
