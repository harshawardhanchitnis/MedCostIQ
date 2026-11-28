"""Grounded actuarial copilot.

Provider-agnostic: ``LLM_PROVIDER=none`` (default) uses a deterministic, market-aware explainer that only
restates numbers supplied in the request context. ``ollama|gemini|openai`` send the same grounded facts as a
system prompt; any provider failure falls back to the deterministic answer.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

from ...core.config import Settings
from ...core.metrics import COPILOT_REQUESTS
from ...core.money import format_compact_inr, format_money

log = structlog.get_logger("medcostiq.copilot")

DISCLAIMER = {
    "US": ("Educational, non-binding actuarial explanation grounded only in the numbers shown. Not medical, legal, "
           "tax or insurance advice; confirm plan details with the issuer or HealthCare.gov."),
    "IN": ("Educational, non-binding actuarial explanation grounded only in the numbers shown. Not medical, legal, "
           "tax or insurance advice; policy wordings filed with IRDAI and your insurer's terms prevail."),
}

KNOWLEDGE = {
    "US": {
        ("moop", "out-of-pocket", "maximum", "cap"): (
            "Under the ACA your in-network out-of-pocket maximum (MOOP) caps what you pay for covered care in a year; "
            "above it the plan pays 100%."),
        ("deductible",): ("You pay covered costs up to the deductible, then coinsurance applies until the MOOP. "
                          "Low expected spend favours low premiums; high tail risk (P90) favours lower deductibles."),
        ("hsa", "tax"): ("HSA-eligible high-deductible plans let you contribute pre-tax (2026 limits $4,400 self / "
                         "$8,750 family); the tax saving lowers your effective total cost."),
        ("bronze", "silver", "gold", "platinum", "metal", "tier"): (
            "Metal tiers trade premium for cost-sharing: Bronze ≈ 60% actuarial value, Silver 70%, Gold 80%, "
            "Platinum 90%. The cheapest tier at expected spend is often not the cheapest at P90 spend."),
        ("smok", "tobacco"): ("ACA rating allows a tobacco surcharge of up to 50% of premium; quitting also lowers "
                              "predicted medical spend."),
    },
    "IN": {
        ("room", "rent", "proportionate"): (
            "If you choose a room above the policy's room-rent limit, insurers apply a proportionate deduction to "
            "associated charges (room, nursing, surgeon, OT). ICU charges, medicines, implants and diagnostics are "
            "exempt from proportionate deduction under IRDAI rules."),
        ("top-up", "topup", "super"): (
            "A super top-up pays once your total admissible claims in the year cross its deductible; pairing a "
            "₹5 L base with a ₹20–25 L super top-up is often far cheaper than a single large base policy."),
        ("ped", "pre-existing", "waiting"): (
            "IRDAI's 2024 Master Circular caps the pre-existing disease waiting period at 36 months, and after 60 "
            "months of continuous cover (moratorium) a claim cannot be contested except for proven fraud."),
        ("80d", "tax", "deduction"): (
            "Under the old tax regime Section 80D allows ₹25,000 for self/family (₹50,000 if a senior citizen) plus "
            "₹25,000/₹50,000 for parents; there is no 80D deduction under the new regime."),
        ("gst",): ("Retail individual, family-floater and senior-citizen health policies carry 0% GST (exempt since "
                   "22 Sep 2025); corporate group (GMC) policies still attract 18% GST."),
        ("floater", "family", "parent", "senior"): (
            "A family floater is priced on the eldest member's age, so adding senior parents can inflate the whole "
            "family's premium; a separate senior policy is often cheaper."),
        ("co-pay", "copay"): ("A co-payment makes you share a fixed % of every admissible claim; senior or "
                              "zone-upgrade co-pays apply when older or treated in a costlier city zone."),
    },
}


def _fmt(v: Any, market: str) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    s = format_money(x, market)
    return f"{s} ({format_compact_inr(x)})" if market == "IN" and abs(x) >= 1e5 else s


def grounded_facts(market: str, context: dict[str, Any]) -> list[str]:
    facts: list[str] = []
    pred = context.get("prediction") or {}
    if pred:
        if pred.get("expected_cost") is not None:
            facts.append(f"Expected annual cost: {_fmt(pred['expected_cost'], market)} "
                         f"(model {pred.get('mode', '')}, risk tier {pred.get('risk_tier', 'n/a')}).")
        q = pred.get("quantiles") or {}
        if q:
            facts.append("Spend range: " + ", ".join(f"{k.upper()} {_fmt(v, market)}" for k, v in q.items()) + ".")
        contribs = ((pred.get("shap") or {}).get("contributions") or [])[:4]
        for c in contribs:
            sign = "adds" if float(c.get("contribution", 0)) >= 0 else "reduces"
            facts.append(f"{c.get('label', c.get('feature'))} = {c.get('value')} {sign} "
                         f"{_fmt(abs(float(c.get('contribution', 0))), market)}.")
        for b in (pred.get("service_breakdown") or [])[:5]:
            facts.append(f"{b.get('label')}: {_fmt(b.get('amount'), market)}.")
    plans = context.get("plans") or []
    if isinstance(plans, dict):
        plans = plans.get("plans", [])
    for p in plans[:3]:
        tco = p.get("tco") or {}
        line = f"Plan {p.get('plan_name', p.get('plan_code'))}: premium {_fmt(p.get('annual_premium'), market)}"
        if tco:
            line += f", total cost at expected {_fmt(tco.get('expected'), market)}, at P90 {_fmt(tco.get('p90'), market)}"
        if p.get("badges"):
            line += f" [{', '.join(p['badges'][:3])}]"
        facts.append(line + ".")
        india = p.get("india") or {}
        pen = (india.get("proportionate_deduction_penalty_inr") or {}).get("expected")
        if pen:
            facts.append(f"Room-rent proportionate deduction at expected spend: {_fmt(pen, market)}.")
    return facts


def deterministic_answer(market: str, question: str, context: dict[str, Any]) -> tuple[str, list[str]]:
    facts = grounded_facts(market, context)
    q = question.lower()
    notes = [text for keys, text in KNOWLEDGE[market].items() if any(k in q for k in keys)]
    parts: list[str] = []
    if facts:
        parts.append("Here is what your MedCostIQ numbers show:")
        parts.extend(f"• {f}" for f in facts)
    else:
        parts.append("I don't have an estimate or plan comparison in context yet — run the estimator or plan "
                     "optimiser and ask again for a grounded explanation.")
    pred = context.get("prediction") or {}
    qn = pred.get("quantiles") or {}
    if qn.get("p90") and pred.get("expected_cost"):
        ratio = float(qn["p90"]) / max(float(pred["expected_cost"]), 1.0)
        parts.append(f"Tail risk: your P90 spend is {ratio:.1f}× the expected cost, so plan for the bad year, "
                     "not just the average one.")
    if notes:
        parts.append("Relevant rules:")
        parts.extend(f"• {n}" for n in notes)
    elif not facts:
        parts.extend(f"• {n}" for n in list(KNOWLEDGE[market].values())[:2])
    return "\n".join(parts), facts


def _system_prompt(market: str, facts: list[str]) -> str:
    cur = "USD ($)" if market == "US" else "INR (₹, Indian digit grouping, lakhs/crores)"
    rules = "\n".join(f"- {t}" for t in KNOWLEDGE[market].values())
    return (f"You are MedCostIQ's actuarial copilot for the {'United States' if market == 'US' else 'India'} market. "
            f"Answer in {cur}. Use ONLY these grounded facts; never invent numbers, never give medical advice.\n"
            f"FACTS:\n" + "\n".join(f"- {f}" for f in facts) + f"\nMARKET RULES:\n{rules}\n"
            "Keep the answer under 180 words and end with a reminder that this is non-binding.")


async def _call_llm(settings: Settings, market: str, question: str, facts: list[str],
                    transport: httpx.AsyncBaseTransport | None = None) -> str:
    system = _system_prompt(market, facts)
    timeout = httpx.Timeout(settings.llm_timeout_seconds)
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        if settings.llm_provider == "ollama":
            r = await client.post(f"{settings.ollama_url.rstrip('/')}/api/chat", json={
                "model": settings.ollama_model, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]})
            r.raise_for_status()
            return str(r.json()["message"]["content"])
        if settings.llm_provider == "gemini":
            if settings.gemini_api_key is None:
                raise RuntimeError("GEMINI_API_KEY not configured")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
            r = await client.post(url, headers={"x-goog-api-key": settings.gemini_api_key.get_secret_value()}, json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": question}]}]})
            r.raise_for_status()
            return str(r.json()["candidates"][0]["content"]["parts"][0]["text"])
        if settings.llm_provider == "openai":
            if settings.openai_api_key is None:
                raise RuntimeError("OPENAI_API_KEY not configured")
            r = await client.post(f"{settings.openai_base_url.rstrip('/')}/chat/completions",
                                  headers={"Authorization": f"Bearer {settings.openai_api_key.get_secret_value()}"},
                                  json={"model": settings.openai_model, "temperature": 0.2,
                                        "messages": [{"role": "system", "content": system},
                                                     {"role": "user", "content": question}]})
            r.raise_for_status()
            return str(r.json()["choices"][0]["message"]["content"])
    raise RuntimeError(f"Unsupported provider {settings.llm_provider}")


async def explain(settings: Settings, market: str, question: str, context: dict[str, Any],
                  transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    answer, facts = deterministic_answer(market, question, context)
    provider = "none"
    if settings.llm_provider != "none":
        try:
            answer = await _call_llm(settings, market, question, facts, transport)
            provider = settings.llm_provider
        except Exception as exc:
            log.warning("copilot_llm_failed_fallback", provider=settings.llm_provider, error=type(exc).__name__)
            provider = "none (fallback)"
    COPILOT_REQUESTS.labels(market, provider).inc()
    return {"answer": answer, "provider": provider, "grounded_facts": facts, "disclaimer": DISCLAIMER[market],
            "market": market}
