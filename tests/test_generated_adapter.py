"""Adapter/registration tests for the spec-generated Asana tools (SpecClient, grant gate, retry rules)."""
import json

import httpx
import pytest
import respx

import asana_mcp.api_client as api
from asana_mcp.api_client import AsanaClient, AsanaError, SpecClient
from asana_mcp.config import Settings
from asana_mcp.server import _token_var, create_mcp_server
from asana_mcp.tools.generated_ops import OPS

ROOT = "https://app.asana.com/api/1.0"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    async def _no_sleep(_s):
        return None

    monkeypatch.setattr(api.asyncio, "sleep", _no_sleep)


def _spec():
    return SpecClient(AsanaClient("tok", ROOT))


@respx.mock
@pytest.mark.asyncio
async def test_spec_client_path_bearer_body_and_full_envelope():
    route = respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(201, json={"data": {"gid": "1"}, "next_page": None}))
    out = await _spec().request("POST", "/tasks", params={"opt_fields": "name"}, json_body={"data": {"name": "x"}}, headers={"Authorization": "evil", "X-Z": "1"})
    r = route.calls.last.request
    assert out == {"data": {"gid": "1"}, "next_page": None}
    assert r.url.params["opt_fields"] == "name" and r.headers["Authorization"] == "Bearer tok" and r.headers["X-Z"] == "1"
    assert json.loads(r.content) == {"data": {"name": "x"}}


@respx.mock
@pytest.mark.asyncio
async def test_write_retries_only_429():
    route = respx.put(f"{ROOT}/tasks/1").mock(side_effect=[httpx.Response(429), httpx.Response(429), httpx.Response(200, json={"data": {}})])
    await _spec().request("PUT", "/tasks/1", json_body={"data": {}})
    assert route.call_count == 3

    route = respx.delete(f"{ROOT}/tasks/1").mock(return_value=httpx.Response(503, json={"errors": [{"message": "down"}]}))
    with pytest.raises(AsanaError) as ei:
        await _spec().request("DELETE", "/tasks/1")
    assert ei.value.status_code == 503 and route.call_count == 1


@respx.mock
@pytest.mark.asyncio
async def test_get_still_retries_5xx():
    route = respx.get(f"{ROOT}/tasks/1").mock(side_effect=[httpx.Response(502), httpx.Response(200, json={"data": {"gid": "1"}})])
    assert (await _spec().request("GET", "/tasks/1"))["data"]["gid"] == "1" and route.call_count == 2


@pytest.mark.asyncio
async def test_generated_tools_hidden_without_grant_and_flagged_with_it():
    names = {t.name for t in await create_mcp_server(Settings()).list_tools()}
    assert "asana_search_tasks" in names and not any(o["name"] in names for o in OPS)
    gated = {t.name: t for t in await create_mcp_server(Settings(), check_grant=lambda n: True).list_tools()}
    served = [o for o in OPS if o["cls"] == "read"]
    assert served and all(o["name"] in gated and gated[o["name"]].meta["requiresExplicitGrant"] is True for o in served)
    assert not any(o["name"] in gated for o in OPS if o["cls"] != "read")  # only plain reads are registered


@respx.mock
@pytest.mark.asyncio
async def test_full_task_tool_keeps_all_spec_parameters_and_write_envelope():
    op = next(o for o in OPS if o["name"] == "asana_create_task_full")
    assert {"opt_fields"} <= {p["wire"] for p in op["params"]} and op["cls"] == "write"
    respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(429))
    tok = _token_var.set("tok")
    try:
        from mcp.server.fastmcp import FastMCP

        from asana_mcp.tools import generated

        mcp = FastMCP("t")
        generated.register(mcp, lambda: SpecClient(AsanaClient(_token_var.get(), ROOT)), check_grant=lambda n: True, served=("read", "restricted_read", "write", "high_risk"))
        content, _ = await mcp.call_tool("asana_create_task_full", {"body": {"data": {"name": "x"}}})
        err = json.loads(content[0].text)["error"]
        assert err["code"] == "rate_limited" and err["retryable"] is True and "Not carried out" in err["message"]
    finally:
        _token_var.reset(tok)
