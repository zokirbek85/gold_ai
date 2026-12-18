"""Preflight is diagnostic-only on unsupported hosts and never arms trading."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def test_mac_preflight_reports_unsupported_without_enabling_orders(monkeypatch):
    monkeypatch.delenv("MT5_DEMO_EXECUTION_ENABLED", raising=False)
    monkeypatch.delenv("MT5_DEMO_VALIDATION_SESSION", raising=False)
    from scripts.windows_mt5_preflight import run_preflight
    result = run_preflight()
    assert result["host"]["os"]
    assert result["checks"]["windows_11"]["passed"] is False
    assert result["live_execution"] is False
    assert os.getenv("MT5_DEMO_EXECUTION_ENABLED") is None


def test_preflight_output_never_contains_password_value(monkeypatch, tmp_path):
    monkeypatch.setenv("MT5_PASSWORD", "do-not-leak-this")
    monkeypatch.setenv("MT5_LOGIN", "123456")
    monkeypatch.setenv("MT5_SERVER", "Exness-Demo")
    from scripts.windows_mt5_preflight import run_preflight
    result = str(run_preflight())
    assert "do-not-leak-this" not in result


def test_markdown_report_is_secrets_safe_and_shows_live_off(monkeypatch):
    monkeypatch.setenv("MT5_PASSWORD", "never-print-this")
    from scripts.windows_mt5_preflight import render_markdown_report, run_preflight
    result = run_preflight()
    report = render_markdown_report(result)
    assert "Live execution: **OFF**" in report
    assert "never-print-this" not in report
    assert "windows_11" in report
