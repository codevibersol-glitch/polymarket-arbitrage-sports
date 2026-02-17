# Polymarket Sports Arbitrage Bot

A fully automated arbitrage bot that detects and exploits pricing discrepancies between Polymarket prediction markets and traditional sportsbook odds from The Odds API.

## Features

- **Cross-Platform Arbitrage**: Detects mispricing between Polymarket markets and sportsbook consensus odds
- **Intra-Market Arbitrage**: Finds opportunities where YES + NO shares cost less than $1
- **Real-Time Price Feeds**: WebSocket subscriptions for live order book updates
- **Fuzzy Market Matching**: Uses thefuzz library to match Polymarket events to sportsbook events
- **Risk Management**: Kelly criterion sizing, exposure limits, cooldown periods
- **Dry-Run Mode**: Test the bot without executing real trades
- **Notifications**: Telegram and email alerts for opportunities and executions
- **Backtesting**: Record and replay market data for strategy testing

## Requirements

- Python 3.9.10+ (required for py-clob-client)
- Polymarket account with USDC on Polygon
- The Odds API key (free tier available)
- Optional: Telegram bot for notifications

## Installation

```bash
# Clone the repository
git clone <your-repo-url>
cd polymarket_arbitrage_sports

# Create virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -e .

# For Polymarket trading, also install py-clob-client (requires Python 3.9.10+)
pip install py-clob-client
```

## Configuration

1. Copy the example environment file:
```bash
cp .env.example .env
```

2. Edit `.env` with your credentials:
```env
# Required
PRIVATE_KEY=your_polygon_wallet_private_key
WALLET_ADDRESS=0xYourWalletAddress
ODDS_API_KEY=your_odds_api_key

# Execution mode: dry_run, live, backtest
EXECUTION_MODE=dry_run

# Risk parameters
MIN_EDGE_THRESHOLD=0.022  # 2.2% minimum edge
MAX_WALLET_FRACTION_PER_TRADE=0.10  # 10% max per trade
MAX_TOTAL_EXPOSURE_FRACTION=0.50  # 50% max total exposure
```

## Usage

### Dry Run Mode (Recommended First)
Test the bot without executing real trades:
```bash
polyarb --mode dry_run
```

### Live Mode
Execute real trades on Polymarket:
```bash
polyarb --mode live
```

### Custom Sports
Scan specific sports only:
```bash
polyarb --sports basketball_nba,americanfootball_nfl
```

### Custom Scan Interval
```bash
polyarb --interval 30  # Scan every 30 seconds
```

### Backtesting
Replay recorded market data:
```bash
polyarb --backtest data/recordings/session_20240101.jsonl --speed 10
```

## Architecture

```
src/
├── arb_logic/          # Arbitrage detection logic
│   ├── opportunity.py  # Data structures for opportunities
│   └── detector.py     # Cross-platform and intra-market detection
├── risk/               # Risk management
│   └── manager.py      # Position sizing, exposure limits
├── execution/          # Trade execution
│   └── executor.py     # Order placement, dry-run simulation
├── data_fetch/         # Market data fetching
│   ├── odds_api.py     # The Odds API client
│   ├── polymarket_client.py  # Polymarket CLOB client
│   ├── polymarket_ws.py      # WebSocket price feeds
│   ├── market_matcher.py     # Fuzzy matching
│   └── cache.py        # In-memory price caching
├── notifications/      # Alert system
│   └── notifier.py     # Telegram/email notifications
├── backtesting/        # Strategy testing
│   └── recorder.py     # Record and replay market data
├── logging_/           # Logging utilities
│   ├── app_logger.py   # Console/file logging
│   └── csv_logger.py   # Trade CSV logging
├── config/             # Configuration
│   ├── settings.py     # Pydantic settings from .env
│   └── constants.py    # Contract addresses, sport mappings
└── main.py             # CLI entry point
```

## How It Works

1. **Data Fetch**: Fetches odds from The Odds API and market data from Polymarket Gamma API
2. **Matching**: Uses fuzzy string matching to pair Polymarket events with sportsbook events
3. **Detection**: Calculates vig-free consensus probabilities and identifies pricing discrepancies
4. **Risk Check**: Validates opportunities against risk parameters (edge threshold, exposure, liquidity)
5. **Execution**: Places market orders on Polymarket when opportunities pass risk checks
6. **Notification**: Sends alerts via Telegram/email for opportunities and trade results

## Risk Management

- **Minimum Edge**: Only trade when edge exceeds threshold (default 2.2%)
- **Position Sizing**: Uses fractional Kelly criterion (25% Kelly)
- **Exposure Limits**: Maximum fraction of wallet per trade and total
- **Liquidity Requirements**: Minimum liquidity in Polymarket market
- **Cooldown Period**: Time between trades to prevent over-trading
- **Daily Loss Limit**: Stops trading after losing specified amount

## API Costs

- **The Odds API**: Free tier includes 500 requests/month; paid plans available
- **Polymarket**: No API costs; network gas fees on Polygon are minimal (~$0.01-0.10)

## Disclaimer

This bot is for educational purposes. Sports betting and prediction market trading involve risk. Only trade with funds you can afford to lose. The authors are not responsible for any financial losses.

## License

MIT License