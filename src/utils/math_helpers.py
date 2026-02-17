"""Mathematical helpers for odds conversion and arbitrage calculations."""

from __future__ import annotations

from src.config.constants import POLY_FEE_RATE


def american_to_implied_prob(odds: int) -> float:
    """Convert American odds to implied probability (0-1).

    Positive odds (underdog): prob = 100 / (odds + 100)
    Negative odds (favorite): prob = |odds| / (|odds| + 100)
    """
    if odds > 0:
        return 100.0 / (odds + 100.0)
    elif odds < 0:
        return abs(odds) / (abs(odds) + 100.0)
    return 0.5


def decimal_to_implied_prob(odds: float) -> float:
    """Convert decimal odds to implied probability (0-1).

    prob = 1 / decimal_odds
    """
    if odds <= 0:
        return 0.0
    return 1.0 / odds


def fractional_to_implied_prob(numerator: float, denominator: float) -> float:
    """Convert fractional odds (e.g., 5/2) to implied probability."""
    if numerator + denominator <= 0:
        return 0.0
    return denominator / (numerator + denominator)


def remove_vig(probs: list[float]) -> list[float]:
    """Remove bookmaker vig/juice from a set of implied probabilities.

    Normalizes probabilities so they sum to 1.0.
    """
    total = sum(probs)
    if total <= 0:
        return probs
    return [p / total for p in probs]


def calculate_intra_market_profit(
    yes_ask: float, no_ask: float, fee_rate: float = POLY_FEE_RATE
) -> float:
    """Calculate guaranteed profit from buying both YES and NO shares.

    Cost = yes_ask + no_ask
    Revenue = $1.00 (guaranteed, one side wins)
    Fee = fee_rate on the winning side (applied to $1 payout - cost of winning side)
    Net profit = 1.0 - cost - fee_on_winner

    Since we don't know which side wins, use worst case:
    fee applies to the cheaper side (which has higher profit).
    """
    cost = yes_ask + no_ask
    if cost >= 1.0:
        return -(cost - 1.0)  # No arb, negative profit

    # Fee is charged on profit of the winning leg
    # Worst case: the cheaper leg wins (higher profit margin, higher fee)
    cheaper = min(yes_ask, no_ask)
    winning_profit = 1.0 - cheaper
    fee = fee_rate * winning_profit
    return 1.0 - cost - fee


def calculate_cross_platform_edge(
    poly_price: float,
    external_implied_prob: float,
    fee_rate: float = POLY_FEE_RATE,
) -> float:
    """Calculate edge of buying on Polymarket vs external probability.

    If external probability > poly_price, there's value in buying YES.
    Edge accounts for Polymarket's winner fee.

    Args:
        poly_price: Polymarket share price (0-1), e.g. 0.45.
        external_implied_prob: Vig-free probability from sportsbooks.
        fee_rate: Polymarket winner fee rate.

    Returns:
        Net edge as a fraction. Positive = profitable opportunity.
    """
    # Expected value of buying at poly_price:
    # Win: (1 - fee_rate) * 1.0 with probability external_implied_prob
    # Lose: 0 with probability (1 - external_implied_prob)
    # Cost: poly_price
    expected_return = external_implied_prob * (1.0 - fee_rate)
    return expected_return - poly_price


def calculate_neg_risk_profit(prices: list[float], fee_rate: float = POLY_FEE_RATE) -> float:
    """Calculate profit from NegRisk multi-outcome arbitrage.

    For N mutually exclusive outcomes, buying all NO shares should cost N-1.
    If sum(no_prices) < N-1, there's an arb.

    Args:
        prices: List of NO share prices for all outcomes in the event.
        fee_rate: Polymarket winner fee rate.

    Returns:
        Net profit per dollar deployed.
    """
    n = len(prices)
    if n < 2:
        return 0.0
    cost = sum(prices)
    fair_value = n - 1  # All NO shares sum should equal N-1
    gross_profit = fair_value - cost
    # Fee on winning: one NO share will pay $1, fee on that
    fee = fee_rate * 1.0
    return gross_profit - fee


def optimal_arb_size(
    edge: float,
    wallet_balance: float,
    max_fraction: float,
    kelly_fraction: float = 0.25,
) -> float:
    """Calculate optimal trade size using fractional Kelly criterion.

    Args:
        edge: Net edge as a fraction.
        wallet_balance: Available USDC balance.
        max_fraction: Maximum wallet fraction per trade.
        kelly_fraction: Kelly fraction (0.25 = quarter Kelly, conservative).

    Returns:
        Recommended trade size in USD.
    """
    if edge <= 0:
        return 0.0
    # Full Kelly: f* = edge / odds
    # For binary at even odds: f* ≈ edge
    kelly_size = edge * kelly_fraction * wallet_balance
    max_size = wallet_balance * max_fraction
    return min(kelly_size, max_size)
