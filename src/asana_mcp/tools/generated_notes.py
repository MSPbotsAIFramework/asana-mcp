"""Vendor settings for the generated tools: what each change does, what each sensitive read returns."""
from .generated_ops import OPS

WRITE_KWARGS = {"once": True}
EMPTY_WRITE_UNKNOWN = True  # Asana always answers a change with a data object; a blank answer confirms nothing
NEVER_SERVED = frozenset()  # no Asana call returns a password, key or token in plain text (webhook secrets travel in headers only)

_TRASH = ("Deleted items go to the Asana trash, where an admin or owner can restore them in the app for a limited time; "
          "this API cannot restore them.")
_NO_UNDO = "Deletion cannot be undone through this API."

_SENSITIVE = (
    (("audit_log", "events", "notifications"), "returns who did what and when (actor and resource names); text and links are withheld."),
    (("webhooks",), "returns webhook targets' ids and filters; URLs and secrets are withheld."),
    (("budgets", "rates", "allocations", "time_tracking", "timesheet"), "returns work and time records tied to people; cost, rate and money figures are withheld."),
    (("stories", "story"), "returns activity on a record (who, when, kind); comment text and links are withheld."),
    (("attachments", "attachment"), "returns file names, sizes and owners; download links are withheld."),
    (("custom_field", "records", "table", "tickets", "ticket", "todo", "agent", "command_coding", "status", "brief"),
     "returns structure and names; free text, custom field values and links are withheld."),
    (("users", "user", "membership", "roles", "role", "teams_for_user", "typeahead", "ooo", "access_requests", "ai_studio", "favorites",
      "user_task_list"), "returns people and their access (names, ids, roles); email addresses, photos and links are withheld."),
    (("job", "export"), "returns job status; the download link is withheld."),
)


def _sensitive(name: str) -> str:
    for keys, text in _SENSITIVE:
        if any(k in name for k in keys):
            return text
    return "returns account or security-related details; secrets, text, links and money figures are withheld."


def _change(name: str, method: str, cls: str) -> str:
    n = name.removeprefix("asana_")
    if n == "create_batch_request":
        return ("Runs up to 10 actions in one call and changes whatever they change. Each action has its own status in the answer: "
                "some can succeed while others fail, so read every result and do not resend the whole batch.")
    if n in ("duplicate_project", "duplicate_task", "duplicate_portfolio", "instantiate_project", "instantiate_task", "project_save_as_template") \
            or "export" in n:
        return ("Starts an asynchronous job and creates new records; the answer holds the job id. Use asana_get_job to follow it. "
                "Sending it again creates another copy or export.")
    if n.startswith("delete_"):
        trash = n.split("_", 1)[1] in ("task", "project", "portfolio", "goal", "section", "tag", "project_template", "task_template")
        return "Deletes the record. " + (_TRASH if trash else _NO_UNDO)
    if n in ("approve_access_request", "reject_access_request"):
        return "Decides a pending access request; it cannot be undone through this API."
    if n == "trigger_rule":
        return "Runs an automation rule now; whatever the rule does is done and cannot be undone through this API."
    if n.startswith("mark_notifications"):
        return "Changes the read state of the user's notifications; can be reversed with the opposite tool."
    if n.startswith(("add_", "insert_", "set_")):
        return "Adds a link, member, follower or item to an existing record; the opposite remove tool undoes it."
    if n.startswith("remove_"):
        return "Removes a link, member, follower or item from a record; the opposite add tool can put it back."
    if n.startswith("create_"):
        return "Creates a new record on every call; sending it twice creates two. Delete the extra one if that happens."
    if n.startswith(("update_", "rollup_")) or method in ("PUT", "PATCH"):
        return "Overwrites the fields sent in the body on the existing record; fields not sent stay as they are. The old values are not kept."
    return "Changes data in Asana; check the result before sending it again."


EFFECTS = {}
for _op in OPS:
    if _op["cls"] in ("write", "high_risk"):
        EFFECTS[_op["name"]] = _change(_op["name"], _op["method"], _op["cls"])
    elif _op["cls"] == "restricted_read":
        EFFECTS[_op["name"]] = "This tool " + _sensitive(_op["name"].removeprefix("asana_"))
