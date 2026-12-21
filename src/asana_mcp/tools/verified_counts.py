"""Cross-check Asana task counts against a complete, directly visible project page."""
from .. import errors
from ..api_client import AsanaError
from ..pagination import dump
from .visible_search import GID, verify

COUNTS = ("num_tasks", "num_completed_tasks", "num_incomplete_tasks")


def checked(data, workspace, project):
    verify(data, workspace, project)
    if any(key in data for key in ("tenantId", "tenant_id", "account_id", "accountId", "organizationId", "organization_id")):
        raise ValueError


def register(mcp, client_factory):
    @mcp.tool(
        annotations={"readOnlyHint":True, "idempotentHint":True, "destructiveHint":False},
        meta={"operationId":"getTaskCountsForProject", "tags":["asana","progress"],
              "category":"projects", "requiresExplicitGrant":False},
    )
    async def asana_verified_project_progress(workspace_gid:str, project_gid:str) -> str:
        """Cross-check completed and open project tasks. Only complete pages up to 100 tasks.
        Milestones count once as tasks. No traversal of subtasks. Requires project and task read access.
        The upstream counts endpoint has a stricter rate limit.
        """
        if not GID.fullmatch(workspace_gid) or not GID.fullmatch(project_gid):
            return errors.envelope("invalid_argument","Invalid project or workspace ID")
        client=client_factory()
        if client is None:
            return errors.envelope("not_configured","Asana is not configured")
        try:
            root=f"/projects/{project_gid}"
            project=await client.visible_page(root,{"opt_fields":"workspace.gid"})
            checked(project,workspace_gid,project_gid)
            record=project["data"]
            checked(record,workspace_gid,project_gid)
            if record["gid"]!=project_gid or record["workspace"]["gid"]!=workspace_gid:
                raise ValueError
            tasks=await client.visible_page("/tasks",{"project":project_gid,"limit":100,"opt_fields":"completed"})
            checked(tasks,workspace_gid,project_gid)
            if tasks.get("next_page") is not None:
                return errors.envelope("invalid_argument","A single complete task page is required")
            rows=tasks["data"]
            if type(rows) is not list or len(rows)>100:
                raise ValueError
            ids=set()
            completed=0
            for task in rows:
                checked(task,workspace_gid,project_gid)
                if (not GID.fullmatch(task["gid"]) or task["gid"] in ids
                        or task.get("resource_type","task")!="task" or type(task["completed"]) is not bool):
                    raise ValueError
                ids.add(task["gid"])
                completed+=int(task["completed"])
            expected=dict(zip(COUNTS,(len(ids),completed,len(ids)-completed)))
            counts=await client.visible_page(root+"/task_counts",{"opt_fields":",".join(COUNTS)})
            checked(counts,workspace_gid,project_gid)
            data=counts["data"]
            checked(data,workspace_gid,project_gid)
            if any(type(data[k]) is not int or data[k]!=n for k,n in expected.items()):
                raise ValueError
            return dump(expected)
        except (KeyError, TypeError, ValueError, AsanaError):
            return errors.envelope("upstream_error","Project progress could not be verified",False)
        finally:
            await client.aclose()
