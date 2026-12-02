from __future__ import annotations

import json

import httpx
import pytest

from medcostiq_api.modules.copilot import service as copilot


async def test_copilot_us_grounded(client: httpx.AsyncClient) -> None:
    est = (await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                                                   "inputs": {"age": 50, "sex": "male", "smoker": True}})).json()
    plans = (await client.post("/api/v1/plans/optimize", json={
        "market": "US", "region": "TX", "age": 50, "spend": {"expected": est["expected_cost"], **{
            k: est["quantiles"][k] for k in ("p50", "p80", "p90")}}})).json()
    r = await client.post("/api/v1/copilot/explain", json={"market": "US", "question": "Should I pick a bronze or gold plan given my MOOP and HSA?",
                                                           "context": {"prediction": est, "plans": plans}})
    assert r.status_code == 200
    b = r.json()
    assert b["provider"] == "none" and "non-binding" in b["disclaimer"]
    assert "$" in b["answer"] and "MOOP" in b["answer"] and "HSA" in b["answer"]
    assert any("Expected annual cost" in f for f in b["grounded_facts"])
    assert "₹" not in b["answer"]


async def test_copilot_india_rules_and_empty_context(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/copilot/explain", json={
        "market": "IN", "question": "How does room rent and super top-up work with 80D and PED waiting and GST?",
        "context": {"prediction": {"expected_cost": 485000, "quantiles": {"p50": 120000, "p90": 1500000}, "market": "IN",
                                   "shap": {"contributions": [{"label": "Tobacco", "value": True, "contribution": 50000},
                                                              {"label": "Age", "value": 30, "contribution": -2000}]},
                                   "service_breakdown": [{"label": "Medicines", "amount": 100000}]},
                    "plans": [{"plan_name": "X", "annual_premium": 20000, "tco": {"expected": 30000, "p90": 90000},
                               "badges": ["GST_0_RETAIL"], "india": {"proportionate_deduction_penalty_inr": {"expected": 12000}}}]}})
    b = r.json()
    assert "₹4,85,000" in b["answer"] and "₹4.85 L" in b["answer"]
    for kw in ("proportionate deduction", "super top-up", "36 months", "Section 80D", "0% GST"):
        assert kw in b["answer"]
    empty = (await client.post("/api/v1/copilot/explain", json={"market": "IN", "question": "hello"})).json()
    assert "don't have an estimate" in empty["answer"]
    mismatch = await client.post("/api/v1/copilot/explain", json={"market": "US", "question": "x",
                                                                  "context": {"prediction": {"market": "IN"}}})
    assert mismatch.status_code == 422


@pytest.mark.parametrize("provider", ["ollama", "openai", "gemini"])
async def test_copilot_llm_providers_with_mock_transport(settings, provider: str) -> None:
    from pydantic import SecretStr

    settings.llm_provider = provider
    settings.openai_api_key = SecretStr("sk-test")
    settings.gemini_api_key = SecretStr("g-test")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        if provider == "ollama":
            return httpx.Response(200, json={"message": {"content": "LLM says hi"}})
        if provider == "openai":
            return httpx.Response(200, json={"choices": [{"message": {"content": "LLM says hi"}}]})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "LLM says hi"}]}}]})

    out = await copilot.explain(settings, "US", "What is my tail risk?",
                                {"prediction": {"expected_cost": 1000, "quantiles": {"p90": 5000}}},
                                transport=httpx.MockTransport(handler))
    assert out["answer"] == "LLM says hi" and out["provider"] == provider
    body = json.dumps(seen["body"])
    assert "Expected annual cost" in body and copilot.FACTS_OPEN in body
    # facts travel in the user turn; the system prompt holds only fixed instructions and market rules
    system = {"ollama": lambda b: b["messages"][0]["content"], "openai": lambda b: b["messages"][0]["content"],
              "gemini": lambda b: b["systemInstruction"]["parts"][0]["text"]}[provider](seen["body"])
    assert "Expected annual cost" not in system and "What is my tail risk" not in system
    limit = {"ollama": lambda b: b["options"]["num_predict"], "openai": lambda b: b["max_tokens"],
             "gemini": lambda b: b["generationConfig"]["maxOutputTokens"]}[provider](seen["body"])
    assert limit == copilot.MAX_OUTPUT_TOKENS


async def test_copilot_llm_failure_falls_back(settings) -> None:
    settings.llm_provider = "openai"
    settings.openai_api_key = None
    ctx = {"prediction": {"expected_cost": 50000, "quantiles": {"p90": 150000}}}
    out = await copilot.explain(settings, "IN", "gst?", ctx)
    assert out["provider"] == "none (fallback)" and "GST" in out["answer"]
    # no figures at all: the provider is not asked, the answer says there is nothing to explain yet
    empty = await copilot.explain(settings, "IN", "gst?", {})
    assert empty["provider"] == "none" and "don't have an estimate" in empty["answer"]

    settings.llm_provider = "ollama"

    def boom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    out2 = await copilot.explain(settings, "US", "deductible?", ctx, transport=httpx.MockTransport(boom))
    assert out2["provider"] == "none (fallback)"


async def test_admin_users_roles_and_audit(client: httpx.AsyncClient, admin: dict[str, str]) -> None:
    users = (await client.get("/api/v1/admin/users", headers=admin)).json()
    assert users["total"] >= 3
    member = next(u for u in users["items"] if u["email"] == "member@medcostiq.dev")
    search = (await client.get("/api/v1/admin/users", params={"q": "actuary", "role": "ACTUARY"}, headers=admin)).json()
    assert [u["email"] for u in search["items"]] == ["actuary@medcostiq.dev"]
    r = await client.patch(f"/api/v1/admin/users/{member['id']}/role", json={"role": "ACTUARY"}, headers=admin)
    assert r.status_code == 200 and r.json()["role"] == "ACTUARY"
    me = next(u for u in users["items"] if u["email"] == "admin@medcostiq.dev")
    self_demote = await client.patch(f"/api/v1/admin/users/{me['id']}/role", json={"role": "MEMBER"}, headers=admin)
    assert self_demote.status_code == 409
    assert (await client.patch("/api/v1/admin/users/00000000-0000-0000-0000-000000000000/role",
                               json={"role": "MEMBER"}, headers=admin)).status_code == 404
    assert (await client.patch(f"/api/v1/admin/users/{member['id']}/role", json={"role": "ROOT"},
                               headers=admin)).status_code == 422
    logs = (await client.get("/api/v1/admin/audit-logs", params={"action": "admin.role_change"}, headers=admin)).json()
    assert logs["total"] == 1 and logs["items"][0]["details"]["to"] == "ACTUARY"
    page = (await client.get("/api/v1/admin/audit-logs", params={"limit": 1, "offset": 0, "market": "US"},
                             headers=admin)).json()
    assert len(page["items"]) <= 1
