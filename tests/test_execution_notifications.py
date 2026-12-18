import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.notify import notify_emergency_stop, notify_scalp_signal, scalp_signal_message


def test_scalp_telegram_message_is_signal_only():
    signal = {"direction": "BUY", "timeframe": 1, "entry": 2000,
              "stop_loss": 1998, "take_profit": 2003, "risk_reward_net": 1.6}
    message = scalp_signal_message(signal)
    assert "candidate" in message and "order yuborilmadi" in message
    seen = []
    assert notify_scalp_signal(signal, seen.append) is True
    assert len(seen) == 1
    assert notify_scalp_signal({"direction": "NO TRADE"}, seen.append) is False


def test_emergency_stop_telegram_event():
    seen = []
    assert notify_emergency_stop(True, seen.append)
    assert "Emergency Stop YOQILDI" in seen[0]
