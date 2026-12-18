"""Net-profit trailing calculations; broker updates must be acknowledged."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class TrailUpdate:
    active: bool
    proposed_stop: Optional[float]
    reason: str


def propose_stop(*, side: str, entry: float, mark: float, current_stop: float,
                 volume: float, contract_size: float, estimated_costs: float,
                 activation_net: float = 0.50, distance_net: float = 0.25) -> TrailUpdate:
    """Propose a monotonic stop using net estimated P/L in account currency.

    Costs must include spread, commission and swap known at evaluation time.
    This does not modify a broker position; callers must confirm the server
    response before recording the new stop as active.
    """
    side = side.upper()
    if side not in ("BUY", "SELL") or min(volume, contract_size) <= 0 or estimated_costs < 0:
        return TrailUpdate(False, None, "INVALID_POSITION_OR_COSTS")
    direction = 1 if side == "BUY" else -1
    net = (mark - entry) * direction * volume * contract_size - estimated_costs
    if net < activation_net:
        return TrailUpdate(False, None, "NET_PROFIT_BELOW_ACTIVATION")
    offset = distance_net / (volume * contract_size)
    candidate = mark - direction * offset
    improves = candidate > current_stop if side == "BUY" else candidate < current_stop
    if not improves:
        return TrailUpdate(True, None, "STOP_WOULD_NOT_IMPROVE")
    return TrailUpdate(True, candidate, "BROKER_CONFIRMATION_REQUIRED")


def acknowledge_stop(update: TrailUpdate, broker_reply: Optional[Dict[str, Any]]) -> bool:
    """Only treat a stop as updated after positive broker acknowledgement."""
    return bool(update.proposed_stop is not None and broker_reply and
                broker_reply.get("accepted") is True and
                broker_reply.get("stop_loss") is not None and
                abs(float(broker_reply["stop_loss"]) - update.proposed_stop) < 1e-8)
