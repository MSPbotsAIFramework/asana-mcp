import json
from unittest.mock import AsyncMock
import pytest
from mcp.server.fastmcp import FastMCP
from asana_mcp.tools.visible_search import register
from asana_mcp.api_client import AsanaClient, AsanaError


@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["projects","tasks"])
@pytest.mark.parametrize("mode",["ok","moved","none","malformed","empty","gid","stale","out","extra","bool",
                                 "duplicate","page","tenant","top","payment","notfound","long","filter","invalid"])
async def test_intersection(kind,mode):
    task = kind=="tasks"
    name = "asana_rank_visible_project_tasks" if task else "asana_rank_visible_projects"
    args={"workspace_gid":"10","limit":2}
    if task:args.update(project_gid="11",completed=False)
    p={"gid":"11","name":"shown","archived":False}
    t={"gid":"13","name":"shown","due_on":None,"completed":False}
    original=t if task else p
    row=original|{"notes":"sentinel"}
    payload={"data":[row]}
    client=AsyncMock()
    datasets=[{"data":[p]}]+([{"data":[t]}] if task else [])
    if mode=="empty":datasets[0]={"data":[]}
    if mode=="malformed":args["workspace_gid"]="../"
    if mode=="gid":row["gid"]=True
    if mode=="stale":row["name"]="changed"
    if mode=="out":row["gid"]="999"
    if mode=="extra":row.update(email="sentinel",raw={"nested":"sentinel"})
    if mode=="bool":row["completed" if task else "archived"]=0
    if mode=="duplicate":payload["data"]*=2
    if mode=="page":payload["data"]*=3
    if mode=="tenant":row.update(workspace={"gid":"90"})
    if mode=="top":payload["workspace_gid"]="88"
    if mode=="payment":payload=AsanaError(402,"sentinel")
    if mode=="notfound":datasets[0]["data"][0]["gid"]="21"
    if mode=="long":row["name"]="x"*257
    if mode=="filter":row["completed" if task else "archived"]=True
    if mode=="moved":row["project_gid" if task else "workspace_gid"]="22"
    if mode=="invalid":datasets[0]["data"][0]["workspace_id"]="88"
    client.visible_page.side_effect=datasets+[payload]
    m=FastMCP("test")
    register(m,lambda:None if mode=="none" else client)
    result=(await m.call_tool(name,args))[0][0].text
    assert "sentinel" not in result
    data=json.loads(result)
    if mode in ("ok","extra"):
        assert data[kind]==[original]
        url,params=client.visible_page.await_args.args
        assert url==f"/workspaces/10/{kind}/search"
        assert params["sort_by"]=="modified_at" and params["sort_ascending"] is False
        if task:
            assert params["projects.any"]=="11" and params["completed"] is False
    elif mode in ("out","filter","stale") or (not task and mode in ("empty","notfound")):
        assert not data[kind]
    else:assert "error" in data
    if mode in ["malformed","none"]:client.visible_page.assert_not_called()
    else:client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_origin_and_isolation(monkeypatch):
    import httpx
    cls=httpx.AsyncClient
    seen=[]
    def respond(request):
        seen.append(request.headers.get("cookie"))
        if len(seen)==2:
            return httpx.Response(302,headers={"location":"https://example.invalid"})
        return httpx.Response(200,json={"data":[]},headers={"Set-Cookie":"x=sentinel; Path=/"})
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kwargs:cls(transport=httpx.MockTransport(respond),**kwargs))
    client=AsanaClient("mock","https://app.asana.com/api/1.0")
    await client.visible_page("/projects",{})
    with pytest.raises(AsanaError):
        await client.visible_page("/tasks",{})
    await client.aclose()
    assert seen==[None,None]
