"""AI integration for yoraito-captable."""

from __future__ import annotations

import json
import os
from typing import Any

from yoraito_captable.llm import get_llm_call


def suggest_grant_size(role: str, level: str, company_stage: str) -> dict | None:
    """AI suggests an equity grant size based on role, level, and company stage."""
    llm = get_llm_call()
    if llm is None:
        return None
    prompt = f"""Suggest an equity grant for a {level} {role} at a {company_stage} startup.
Return JSON: {{"quantity": int, "vesting": "4y1c", "rationale": "..."}}"""
    try:
        result = llm("You are a compensation expert. Return only valid JSON.", prompt)
        import re
        m = re.search(r'\{[^}]+\}', result)
        if m:
            return json.loads(m.group())
    except Exception:
        pass
    return None


def check_compliance(company_data: dict) -> list[str]:
    """AI checks 409A and ASC 718 compliance."""
    llm = get_llm_call()
    if llm is None:
        return []
    prompt = f"""Review this cap table data for compliance issues:
{json.dumps(company_data, default=str)[:2000]}

Check for:
1. 409A valuation expired (>12 months)
2. Grants issued below FMV
3. Missing board approvals
4. Vesting schedule issues

Return a JSON array of issue descriptions. If none, return []."""
    try:
        result = llm("You are a compliance expert. Return only valid JSON array.", prompt)
        import re
        m = re.search(r'\[.*\]', result, re.DOTALL)
        if m:
            return json.loads(m.group())
    except Exception:
        pass
    return []


def explain_scenario(scenario_result: dict) -> str:
    """AI explains a dilution scenario in plain English."""
    llm = get_llm_call()
    if llm is None:
        return "AI not available. Scenario results shown above."
    prompt = f"""Explain this dilution scenario in plain English for a founder:
{json.dumps(scenario_result, default=str)[:2000]}

Be concise (3-4 sentences). Focus on ownership changes and what they mean."""
    try:
        return llm("You are a startup finance advisor. Be concise.", prompt)
    except Exception as e:
        return f"Could not generate explanation: {e}"


def detect_anomalies(cap_table_data: dict) -> list[str]:
    """AI detects unusual patterns in the cap table."""
    llm = get_llm_call()
    if llm is None:
        return []
    prompt = f"""Analyze this cap table for anomalies:
{json.dumps(cap_table_data, default=str)[:2000]}

Look for:
1. Unusual grant sizes
2. Missing vesting schedules
3. Expired grants
4. Concentration risk
5. Missing approvals

Return a JSON array of anomaly descriptions. If none, return []."""
    try:
        result = llm("You are an equity auditor. Return only valid JSON array.", prompt)
        import re
        m = re.search(r'\[.*\]', result, re.DOTALL)
        if m:
            return json.loads(m.group())
    except Exception:
        pass
    return []
