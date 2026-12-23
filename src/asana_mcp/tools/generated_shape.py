"""Vendor hooks for the generated read tools: page-size limit and "how to get the next page" notes."""
import json
import re

from . import generated as G
from .generated import error_envelope
from .generated_ops import OPS


async def guard(op, kw, client):
    """Runs before any Asana call. A page larger than what is returned would silently skip rows."""
    limit = kw.get("limit")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= G.MAX_ITEMS):
        return error_envelope("invalid_argument", f"limit must be between 1 and {G.MAX_ITEMS}.")
    offset = kw.get("offset")
    if offset is not None and not (isinstance(offset, str) and offset.strip()):
        return error_envelope("invalid_argument", "offset must be the next_page.offset value of the previous response.")
    return None


# Paged reads send an explicit page size, so a page never holds more rows than are shown.
_LIMIT_PATHS = [re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(o["path"])) + "$")
                for o in OPS if o["cls"] in ("read", "restricted_read") and o["method"] == "GET" and any(p["py"] == "limit" for p in o["params"])]


class DefaultLimitClient:
    """Wraps the client of generated tools: adds limit=50 to a paged GET when the caller gave none."""

    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        return getattr(self._client, name)

    async def request(self, method, path, *, params=None, **kw):
        if method == "GET" and any(r.match(path) for r in _LIMIT_PATHS) and "limit" not in (params or {}):
            params = {**(params or {}), "limit": G.MAX_ITEMS}
        return await self._client.request(method, path, params=params, **kw)


def with_default_limit(client_factory):
    def factory():
        client = client_factory()
        return None if client is None else DefaultLimitClient(client)
    return factory


def shape(op, kw, data):
    """Returns the rendered text with a note on how to continue; None when the answer is complete."""
    if op["cls"] in G.CHANGING:
        if op["name"] == "asana_create_batch_request" and isinstance(data, (dict, list)):
            rows = data.get("data", data) if isinstance(data, dict) else data
            if isinstance(rows, list):
                out = []
                for r in rows:
                    b = r.get("body") if isinstance(r, dict) and isinstance(r.get("body"), dict) else {}
                    d = b.get("data") if isinstance(b.get("data"), dict) else {}
                    out.append({"status_code": r.get("status_code") if isinstance(r, dict) else None, "gid": d.get("gid"),
                                "errors": [e.get("message") for e in b.get("errors", []) if isinstance(e, dict)]})
                return json.dumps({"results": out})
        if isinstance(data, dict) and not data.get("data") and not data.get("errors"):
            return json.dumps({"ok": True, "note": "Asana confirmed the change and returned no record."})
        return None
    if op["cls"] not in ("read", "restricted_read"):
        return None
    text = G.render(data)
    obj = json.loads(text)
    nxt = data.get("next_page") if isinstance(data, dict) else None
    offset = nxt.get("offset") if isinstance(nxt, dict) else None
    cut = (isinstance(obj, dict) and obj.get("truncated") is True and "partial" in obj) or '"_truncated"' in text
    if not cut and not offset:
        return None
    names = {p["py"] for p in op["params"]}
    if isinstance(obj, dict) and obj.get("truncated") is True:
        how = "The answer was too long and was cut. Call again with a smaller limit (for example 10)."
        if offset and "offset" in names:
            how += f" To continue after this page use offset={offset}."
    elif offset and "offset" in names:
        how = f"More rows exist. Call again with the same arguments and offset={offset} (limit at most {G.MAX_ITEMS})."
    else:
        how = "Not all rows are shown and this endpoint has no paging. Narrow the result with the tool's filters."
    if isinstance(obj, dict):
        obj["_how_to_continue"] = how
    else:
        obj = {"items": obj, "_how_to_continue": how}
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
