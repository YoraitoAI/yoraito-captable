"""Tests for yoraito-captable AI module."""

import sys
from pathlib import Path

sys.path.insert(0, "src")

from yoraito_captable.ai import suggest_grant_size, check_compliance, explain_scenario, detect_anomalies


def test_suggest_grant_size_no_llm():
    result = suggest_grant_size("engineer", "senior", "series_a")
    assert result is None


def test_check_compliance_no_llm():
    result = check_compliance({"company": "test"})
    assert result == []


def test_explain_scenario_no_llm():
    result = explain_scenario({"scenario": "Series A"})
    assert "AI not available" in result or "Could not" in result


def test_detect_anomalies_no_llm():
    result = detect_anomalies({"stakeholders": []})
    assert result == []
