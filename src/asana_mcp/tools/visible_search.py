"""Advanced Asana searches, narrowed to the original first 100 visible records."""
from datetime import date
import re
from typing import Annotated, Literal

from pydantic import Field, StrictBool

from .. import errors
from ..api_client import AsanaError
from ..pagination import dump

GID = re.compile(r"[1-9][0-9]{0,31}")
Limit = Annotated[int, Field(strict=True, ge=1, le=100)]
Order = Literal["created_at", "modified_at"]
FIELDS = {"tasks": "name,completed,due_on", "projects": "name,archived"}


def verify(obj, workspace, project):
    if type(obj) is not dict or obj.get("error") or obj.get("errors"):
        raise ValueError
    for k, expected in (("workspace", workspace), ("project", project)):
        if expected is None:
            continue
        if k in obj and (type(obj[k]) is not dict or obj[k].get("gid") != expected):
            raise ValueError
        for alias in (k + "_gid", k + "Gid", k + "_id", k + "Id"):
            if obj.get(alias, expected) != expected:
                raise ValueError


def page(payload, workspace, project, kind, limit):
    verify(payload, workspace, project)
    rows = payload["data"]
    if type(rows) is not list or len(rows) > limit:
        raise ValueError
    result = {}
    for row in rows:
        verify(row, workspace, project)
        gid = row["gid"]
        if not GID.fullmatch(gid) or gid in result:
            raise ValueError
        if row.get("resource_type", kind[:-1]) != kind[:-1]:
            raise ValueError
        name = row["name"]
        if type(name) is not str or len(name) > 256 or any(ord(ch) < 32 for ch in name):
            raise ValueError
        flag = "completed" if kind == "tasks" else "archived"
        if type(row[flag]) is not bool:
            raise ValueError
        item = {"gid":gid, "name":name, flag:row[flag]}
        if kind == "tasks":
            due = row["due_on"]
            if due is not None and date.fromisoformat(due).isoformat() != due:
                raise ValueError
            item["due_on"] = due
        result[gid] = item
    return result


def register(mcp, client_factory):
    async def lookup(workspace, project, order, ascending, limit, completed=None):
        if not GID.fullmatch(workspace) or (project is not None and not GID.fullmatch(project)):
            return errors.envelope("invalid_argument", "Invalid workspace or project")
        client = client_factory()
        if client is None:
            return errors.envelope("not_configured", "Asana is not configured")
        kind = "tasks" if project else "projects"
        try:
            projects = page(await client.visible_page("/projects", {
                "workspace":workspace, "opt_fields":FIELDS["projects"], "limit":100,
            }), workspace, None, "projects", 100)
            visible = projects
            query = {"sort_by":order, "sort_ascending":ascending, "opt_fields":FIELDS[kind], "limit":limit}
            if project:
                if project not in projects:
                    return errors.envelope("not_found", "Project not visible in the first page")
                visible = page(await client.visible_page("/tasks", {
                    "project":project, "opt_fields":FIELDS[kind], "limit":100,
                }), workspace, project, kind, 100)
                query["projects.any"] = project
                if completed is not None:
                    query["completed"] = completed
            if not visible:
                return dump({kind:[]})
            matches = page(await client.visible_page(
                f"/workspaces/{workspace}/{kind}/search", query
            ), workspace, project, kind, limit)
            result = [item for gid,item in matches.items()
                      if visible.get(gid) == item and (completed is None or item["completed"] is completed)]
            return dump({kind:result})
        except AsanaError as exc:
            if exc.status_code in (401,402,403):
                return errors.envelope("unauthorized", "Check Asana access and existing Premium eligibility")
            return errors.envelope("upstream_error", "Asana search unavailable")
        except (ValueError, TypeError, KeyError):
            return errors.envelope("upstream_error", "Asana search unavailable")
        finally:
            await client.aclose()

    def tool(kind):
        return mcp.tool(
            annotations={"readOnlyHint":True,"destructiveHint":False,"idempotentHint":True},
            meta={"category":kind,"tags":["asana",kind],"requiresExplicitGrant":False,
                  "operationId":"search"+kind.title()+"ForWorkspace"},
        )

    @tool("projects")
    async def asana_rank_visible_projects(
        workspace_gid: str, sort_by: Order = "modified_at", ascending: StrictBool = False, limit: Limit = 20
    ) -> str:
        """Rank visible projects by time. Requires existing Premium access. Only matches in the first 100 projects."""
        return await lookup(workspace_gid, None, sort_by, ascending, limit)

    @tool("tasks")
    async def asana_rank_visible_project_tasks(
        workspace_gid: str, project_gid: str, completed: StrictBool | None = None,
        sort_by: Order = "modified_at", ascending: StrictBool = False, limit: Limit = 20
    ) -> str:
        """Rank tasks by time with optional completion filter. Premium only. Matches limited to first 100 projects and tasks."""
        return await lookup(workspace_gid, project_gid, sort_by, ascending, limit, completed)
