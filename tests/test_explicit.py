# Copyright 2026 MSPbots.ai
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Generated tools ship switched off: listed and run only for requests that carry the explicit header.

Everything is offline: httpx.AsyncClient.send is replaced, nothing reaches the vendor.
"""
import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from asana_mcp import __main__ as entry
from asana_mcp.config import Settings
from asana_mcp.server import create_mcp_server
from asana_mcp.tools import explicit
from asana_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
CREDS = {"X-Asana-Access-Token": "tok"}


def _result(response):
    if response.headers["content-type"].startswith("text/event-stream"):  # the transport answers as one SSE message
        data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
        return json.loads(data[-1])["result"]
    return response.json()["result"]


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        return httpx.Response(200, json={"data": [], "next_page": None}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    app = entry.build_app()[0]
    with TestClient(app) as client:

        def call(method, params=None, headers=None):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                headers={"Accept": "application/json, text/event-stream", **CREDS, **(headers or {})},
            )
            assert r.status_code == 200, r.text
            return _result(r)

        call.sent = sent
        yield call


def tools(result):
    return {t["name"]: t for t in result["tools"]}


def _served(cls):
    return [op["name"] for op in OPS if op["cls"] == cls]


def _args(op):
    vals = {"string": "v1", "integer": 7, "number": 1.5, "boolean": True}
    return {p["py"]: ([vals.get(p["item"], "v1")] if p["type"] == "array" else p["enum"][0] if p.get("enum") else vals.get(p["type"], "v1"))
            for p in op["params"] if p["req"]}


def test_listed_only_with_the_header(rpc):
    plain = tools(rpc("tools/list"))
    opened = tools(rpc("tools/list", headers=OPEN))
    original = {t.name for t in asyncio.run(create_mcp_server(Settings()).list_tools())}
    assert set(plain) == original  # without the header: exactly the tools there were before
    new = set(opened) - set(plain)
    assert new == {o["name"] for o in OPS} and new  # every served class, changes included
    assert all(opened[n]["_meta"][explicit.MARK] is True for n in new)
    assert {n: opened[n] for n in plain} == plain
    assert set(tools(rpc("tools/list"))) == set(plain)


def test_a_new_tool_is_refused_without_the_header(rpc):
    op = next(o for o in OPS if o["cls"] == "read")
    refused = rpc("tools/call", {"name": op["name"], "arguments": _args(op)})
    assert refused["isError"] and "Unknown tool" in refused["content"][0]["text"]
    assert not rpc.sent  # nothing went to the vendor


def test_a_new_tool_runs_with_the_header(rpc):
    op = next(o for o in OPS if o["cls"] == "read")
    result = rpc("tools/call", {"name": op["name"], "arguments": _args(op)}, OPEN)
    assert not result.get("isError"), result
    assert len(rpc.sent) == 1


@pytest.mark.parametrize("cls", ["write", "high_risk", "restricted_read"])
def test_changing_and_restricted_tools_listed_with_header_only_and_annotated(rpc, cls):
    names = _served(cls)
    assert names
    assert not set(names) & set(tools(rpc("tools/list")))
    opened = tools(rpc("tools/list", headers=OPEN))
    assert set(names) <= set(opened)
    by = {o["name"]: o for o in OPS}
    for n in names:
        t = opened[n]
        assert t["_meta"][explicit.MARK] is True
        ann = t["annotations"]
        assert ann["readOnlyHint"] is (cls == "restricted_read")
        if by[n]["method"] == "DELETE":
            assert ann["destructiveHint"] is True


@pytest.mark.parametrize("cls", ["write", "high_risk", "restricted_read"])
def test_changing_and_restricted_tools_refused_without_header(rpc, cls):
    for name in _served(cls)[:5]:
        assert rpc("tools/call", {"name": name, "arguments": {}})["isError"]
    assert not rpc.sent


def test_changes_have_no_confirm_parameter(rpc):
    assert not any('"confirm"' in json.dumps(t["inputSchema"]) for t in tools(rpc("tools/list", headers=OPEN)).values())


def test_production_entry_passes_the_gate(monkeypatch):
    seen = {}
    real = entry.create_mcp_server

    def spy(settings, check_grant=None):
        seen["check_grant"] = check_grant
        return real(settings, check_grant=check_grant)

    monkeypatch.setattr(entry, "create_mcp_server", spy)
    entry.build_app()
    assert seen["check_grant"] is explicit.opened
