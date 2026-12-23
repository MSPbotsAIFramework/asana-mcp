"""Review rules of the generated tools: withheld fields, paging, write-once, descriptions."""
import json

import httpx
import pytest
import respx
from mcp.server.fastmcp import FastMCP

import asana_mcp.api_client as api
from asana_mcp.api_client import AsanaClient, SpecClient
from asana_mcp.tools import generated as G
from asana_mcp.tools import generated_shape as GS
from asana_mcp.tools.generated_ops import OPS

ROOT = "https://app.asana.com/api/1.0"
ALL = ("read", "restricted_read", "write", "high_risk")
BY = {o["name"]: o for o in OPS}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    async def _no_sleep(_s):
        return None

    monkeypatch.setattr(api.asyncio, "sleep", _no_sleep)


def _app(served=ALL):
    mcp = FastMCP("t")
    factory = GS.with_default_limit(lambda: SpecClient(AsanaClient("tok", ROOT)))
    G.register(mcp, factory, check_grant=lambda n: True, guard=GS.guard, shape=GS.shape, served=served)
    return mcp


async def _call(mcp, name, args):
    content, _ = await mcp.call_tool(name, args)
    return content[0].text


def test_withheld_keys_in_every_spelling():
    for k in ("notes", "html_notes", "customFields", "custom-fields", "Custom Fields", "permalink_url", "download_url", "userName",
              "user-name", "emailAddress", "e-mail", "phone_number", "mobile", "billRate", "bill-rate", "budget", "api-key", "apiKey",
              "webhook_secret", "html_text", "photo", "ipAddress", "failReason", "last_failure_content", "behavior_guidance"):
        assert G.slim({k: "x", "gid": "1"}) == {"gid": "1"}, k
    keep = {"gid": "1", "name": "n", "resource_subtype": "t", "exchange_rate": 1.1, "tax_rate": 7, "cost_centre": "cc", "currency_code": "USD"}
    assert G.slim(keep) == keep
    assert G.slim({"data": [{"name": "Custom Field", "value": "secret", "gid": "1"}]}) == {"data": [{"name": "Custom Field", "gid": "1"}]}


def test_classes_and_gating_defaults():
    assert G.SERVED == ("read", "restricted_read", "write", "high_risk")
    assert G.UNTESTED is True
    for name in ("asana_get_story", "asana_get_budget", "asana_get_webhooks", "asana_get_custom_field", "asana_search_records_for_workspace"):
        assert BY[name]["cls"] == "restricted_read", name
    assert not any(p["py"] == "confirm" for o in OPS for p in o["params"])
    assert not any(p["py"] == "opt_pretty" for o in OPS for p in o["params"])
    assert "text" not in {p["py"] for p in BY["asana_search_tasks_for_workspace"]["params"]}
    for o in OPS:
        for p in o["params"]:
            if p["py"] == "opt_fields" and p.get("enum"):
                assert not any(e.split(".")[0] in ("notes", "html_notes", "custom_fields", "permalink_url") for e in p["enum"]), o["name"]


@pytest.mark.asyncio
async def test_all_served_classes_registered_by_default_and_marked_untested():
    mcp = FastMCP("t")
    G.register(mcp, lambda: None, check_grant=lambda n: True, guard=GS.guard, shape=GS.shape)
    tools = {t.name: t for t in await mcp.list_tools()}
    assert set(tools) == {o["name"] for o in OPS}
    assert all("[not yet tested with a live account]" in t.description and t.meta["requiresExplicitGrant"] is True for t in tools.values())
    assert all("confirm" not in json.dumps(t.inputSchema) for t in tools.values())


@pytest.mark.asyncio
async def test_descriptions_say_write_or_delete():
    tools = {t.name: t for t in await _app().list_tools()}
    assert "Creates a new record on every call" in tools["asana_create_task_full"].description
    assert tools["asana_delete_task"].annotations.destructiveHint is True and tools["asana_create_task_full"].annotations.readOnlyHint is False
    assert "can be undone" in tools["asana_delete_task"].description or "cannot restore" in tools["asana_delete_task"].description or "restore" in tools["asana_delete_task"].description
    assert "[not yet tested with a live account]" in tools["asana_delete_task"].description


@respx.mock
@pytest.mark.asyncio
async def test_list_gets_default_limit_and_next_page_note():
    route = respx.get(f"{ROOT}/projects").mock(return_value=httpx.Response(200, json={
        "data": [{"gid": "1", "name": "P", "notes": "secret", "permalink_url": "http://x"}],
        "next_page": {"offset": "abc", "path": "/projects?offset=abc", "uri": "https://x/y"}}))
    out = json.loads(await _call(_app(), "asana_get_projects", {"workspace": "9"}))
    assert route.calls.last.request.url.params["limit"] == "50"
    assert out["data"] == [{"gid": "1", "name": "P"}]
    assert "offset=abc" in out["_how_to_continue"] and out["next_page"]["offset"] == "abc"
    await _call(_app(), "asana_get_projects", {"workspace": "9", "limit": 10, "offset": "abc"})
    p = route.calls.last.request.url.params
    assert p["limit"] == "10" and p["offset"] == "abc"


@respx.mock
@pytest.mark.asyncio
async def test_limit_above_50_is_refused_before_any_call():
    route = respx.get(f"{ROOT}/projects").mock(return_value=httpx.Response(200, json={"data": []}))
    out = json.loads(await _call(_app(), "asana_get_projects", {"workspace": "9", "limit": 100}))
    assert out["error"]["code"] == "invalid_argument" and route.call_count == 0


@respx.mock
@pytest.mark.asyncio
async def test_long_list_in_one_page_says_how_to_continue():
    rows = [{"gid": str(i)} for i in range(60)]
    respx.get(f"{ROOT}/tasks/1/subtasks").mock(return_value=httpx.Response(200, json={"data": rows}))
    out = json.loads(await _call(_app(), "asana_get_subtasks_for_task", {"task_gid": "1"}))
    assert "_how_to_continue" in out


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status,known", [(500, False), (503, False), (302, False)])
async def test_write_unknown_outcome_is_not_retryable_and_sent_once(status, known):
    route = respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(status, headers={"Location": "https://e/x"}, json={}))
    err = json.loads(await _call(_app(), "asana_create_task_full", {"body": {"data": {"name": "x"}}}))["error"]
    assert route.call_count == 1 and err["retryable"] is False and "may already have been carried out" in err["message"]


@respx.mock
@pytest.mark.asyncio
async def test_write_empty_answer_is_unknown_and_timeout_too():
    respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(200, content=b""))
    err = json.loads(await _call(_app(), "asana_create_task_full", {"body": {"data": {"name": "x"}}}))["error"]
    assert err["retryable"] is False and "may already have been carried out" in err["message"]
    respx.put(f"{ROOT}/tasks/1").mock(side_effect=httpx.ReadTimeout("t"))
    err = json.loads(await _call(_app(), "asana_update_task_full", {"task_gid": "1", "body": {"data": {}}}))["error"]
    assert err["retryable"] is False and "may already have been carried out" in err["message"]


@respx.mock
@pytest.mark.asyncio
async def test_write_429_not_executed_and_4xx_real_reason():
    route = respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(429, json={"errors": [{"message": "slow"}]}))
    err = json.loads(await _call(_app(), "asana_create_task_full", {"body": {"data": {"name": "x"}}}))["error"]
    assert err["retryable"] is True and "Not carried out" in err["message"] and route.call_count == 1
    respx.post(f"{ROOT}/tasks").mock(return_value=httpx.Response(400, json={"errors": [{"message": "name: Missing input"}]}))
    err = json.loads(await _call(_app(), "asana_create_task_full", {"body": {"data": {}}}))["error"]
    assert "name: Missing input" in err["message"] and err["retryable"] is False


@respx.mock
@pytest.mark.asyncio
async def test_delete_ok_with_empty_data_block():
    respx.delete(f"{ROOT}/tasks/1").mock(return_value=httpx.Response(200, json={"data": {}}))
    assert "error" not in json.loads(await _call(_app(), "asana_delete_task", {"task_gid": "1"}))


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 500, 302])
@pytest.mark.parametrize("name,method,path,args", [
    ("asana_create_task_full", "post", "/tasks", {"body": {"data": {"name": "x"}}}),
    ("asana_update_task_full", "put", "/tasks/1", {"task_gid": "1", "body": {"data": {}}}),
    ("asana_delete_task", "delete", "/tasks/1", {"task_gid": "1"}),
])
async def test_changes_send_exactly_one_request(status, name, method, path, args):
    route = getattr(respx, method)(f"{ROOT}{path}").mock(return_value=httpx.Response(status, headers={"Location": "https://e/x"}, json={}))
    await _call(_app(), name, args)
    assert route.call_count == 1


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("response", [httpx.Response(204), httpx.Response(200, content=b""), httpx.Response(200, content=b"  ")])
async def test_blank_answer_to_a_change_is_unknown(response):
    route = respx.post(f"{ROOT}/tasks").mock(return_value=response)
    err = json.loads(await _call(_app(), "asana_create_task_full", {"body": {"data": {"name": "x"}}}))["error"]
    assert route.call_count == 1 and err["retryable"] is False and "may already have been carried out" in err["message"]


@pytest.mark.asyncio
async def test_every_changing_tool_has_untested_note_and_annotations():
    tools = {t.name: t for t in await _app().list_tools()}
    changing = [o for o in OPS if o["cls"] in ("write", "high_risk")]
    assert changing
    for o in changing:
        t = tools[o["name"]]
        assert "[not yet tested with a live account]" in t.description, o["name"]
        assert t.annotations.readOnlyHint is False, o["name"]
        assert t.annotations.destructiveHint is (o["method"] == "DELETE") or t.annotations.destructiveHint is True, o["name"]
        if o["method"] == "DELETE":
            assert t.annotations.destructiveHint is True, o["name"]
    for o in OPS:
        if o["cls"] in ("read", "restricted_read"):
            assert tools[o["name"]].annotations.readOnlyHint is True


@pytest.mark.asyncio
async def test_sample_delete_descriptions_say_whether_undoable():
    tools = {t.name: t for t in await _app().list_tools()}
    for n in ("asana_delete_task", "asana_delete_project"):
        if n in tools:
            d = tools[n].description.lower()
            assert "restore" in d or "undo" in d or "cannot be undone" in d or "permanent" in d, n


@respx.mock
@pytest.mark.asyncio
async def test_webhook_target_event_values_external_withheld_and_batch_keeps_reasons():
    respx.get(f"{ROOT}/webhooks").mock(return_value=httpx.Response(200, json={"data": [
        {"gid": "1", "target": "https://h.example/p?k=1", "external": {"gid": "e", "data": "EXTDATA"}}]}))
    out = await _call(_app(), "asana_get_webhooks", {"workspace": "9"})
    assert "h.example" not in out and "EXTDATA" not in out
    respx.get(f"{ROOT}/events").mock(return_value=httpx.Response(200, json={"data": [
        {"action": "changed", "change": {"field": "notes", "new_value": "SECRETVAL", "new_value2": 1,
                                         "display_value": "SECRETVAL"}}], "sync": "s"}))
    out = await _call(_app(), "asana_get_events", {"resource": "1"})
    assert "SECRETVAL" not in out
    respx.post(f"{ROOT}/batch").mock(return_value=httpx.Response(200, json={"data": [
        {"status_code": 404, "body": {"errors": [{"message": "not found reason"}]}},
        {"status_code": 200, "body": {"data": {"gid": "5"}}}]}))
    out = await _call(_app(), "asana_create_batch_request", {"body": {"data": {"actions": []}}})
    assert "not found reason" in out and '"5"' in out
