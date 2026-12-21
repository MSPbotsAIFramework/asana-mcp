from unittest.mock import AsyncMock
import json
import pytest
from mcp.server.fastmcp import FastMCP
from asana_mcp.tools.verified_counts import register, COUNTS
from asana_mcp.api_client import AsanaError


@pytest.mark.asyncio
@pytest.mark.parametrize("mode",["ok","empty","no_auth","wrong_id","wrong_workspace","unsafe","row","dup","overflow",
                                 "next","child","bool","changed","identity","rate","denied","hundred","bad_task","invalid"])
async def test_counts(mode):
    c=AsyncMock()
    m=FastMCP("test")
    register(m,lambda:None if mode=="no_auth" else c)
    args={"workspace_gid":"1","project_gid":"2"}
    project={"data":{"gid":"2","workspace":{"gid":"1"}}}
    tasks={"data":[{"gid":"11","completed":True,"resource_subtype":"milestone"},
                   {"gid":"12","completed":False,"parent":{"gid":"11"}}],"next_page":None}
    counts={"data":dict(zip(COUNTS,(2,1,1)))}
    if mode in ("empty","hundred"):
        n=0 if mode=="empty" else 100
        tasks["data"]=[{"gid":str(i+10),"completed":False}for i in range(n)]
        counts["data"]=dict(zip(COUNTS,(n,0,n)))
    if mode=="invalid":args["workspace_gid"]="../"
    if mode=="wrong_id":project["data"]["gid"]="7"
    if mode=="wrong_workspace":project["data"]["workspace"]["gid"]="7"
    if mode=="unsafe":tasks["data"][0]["completed"]=1
    if mode=="row":tasks["data"][0]["project_id"]="8"
    if mode=="dup":tasks["data"][1]["gid"]="11"
    if mode=="overflow":tasks["data"]*=51
    if mode=="next":tasks["next_page"]={"offset":"sentinel"}
    if mode=="child":counts["data"]["num_tasks"]=3
    if mode=="bool":counts["data"]["num_completed_tasks"]=True
    if mode=="changed":counts["data"]["num_completed_tasks"]=0
    if mode=="identity":counts["workspace_gid"]="7"
    if mode=="bad_task":tasks["data"][0]["resource_type"]="other"
    expected=counts["data"].copy()
    counts["data"]["private"]="sentinel"
    if mode in ("rate","denied"):counts=AsanaError(429 if mode=="rate" else 403,"sentinel")
    c.visible_page.side_effect=[project,tasks,counts]
    output=(await m.call_tool("asana_verified_project_progress",args))[0][0].text
    assert "sentinel" not in output
    if mode in ("ok","empty","hundred"):
        assert json.loads(output)==expected
        assert c.visible_page.await_args.args==("/projects/2/task_counts",{"opt_fields":",".join(COUNTS)})
    else:assert "error" in json.loads(output)
    if mode in ("wrong_id","wrong_workspace"):assert c.visible_page.await_count==1
    if mode in ("dup","next","overflow","bad_task"):assert c.visible_page.await_count==2
    if mode in ("no_auth","invalid"):c.visible_page.assert_not_called()
