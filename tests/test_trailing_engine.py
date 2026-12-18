import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from execution.trailing import acknowledge_stop, propose_stop  # noqa: E402


def test_buy_trail_never_moves_stop_backwards():
    update = propose_stop(side="BUY", entry=100, mark=101, current_stop=100.8,
                         volume=1, contract_size=1, estimated_costs=0.1)
    assert update.active and update.proposed_stop is None
    assert update.reason == "STOP_WOULD_NOT_IMPROVE"


def test_sell_trail_improves_only_after_net_activation():
    blocked = propose_stop(side="SELL", entry=100, mark=99.9, current_stop=100.2,
                           volume=1, contract_size=1, estimated_costs=0.5)
    assert not blocked.active
    update = propose_stop(side="SELL", entry=100, mark=98.0, current_stop=100.2,
                          volume=1, contract_size=1, estimated_costs=0.2)
    assert update.active
    assert update.proposed_stop == 98.25
    assert acknowledge_stop(update, {"accepted": True, "stop_loss": 98.25})


def test_failed_broker_update_does_not_count_as_applied():
    update = propose_stop(side="BUY", entry=100, mark=101, current_stop=99,
                          volume=1, contract_size=1, estimated_costs=0.1)
    assert update.proposed_stop is not None
    assert not acknowledge_stop(update, None)
    assert not acknowledge_stop(update, {"accepted": False, "stop_loss": update.proposed_stop})
