"""Read-only aggregate checks. Run python3 scripts/operations_counts.py.
Configure either service with HTTPS origin, dedicated least-privilege token
and (Chatwoot only) numeric account ID. Environment variables below.
Missing integrations never report zero. No message or task content logged.
"""
import base64
import json
import os
import re
import sys
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(origin, path, headers):
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError()
    req = Request(origin.rstrip("/") + path, headers=headers)
    with build_opener(NoRedirect()).open(req, timeout=8) as response:
        return json.loads(response.read(1048576))


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError()
    return value


def chatwoot(env, fetch):
    account = env["CHATWOOT_ACCOUNT_ID"]
    if not re.fullmatch("[1-9][0-9]*", account):
        raise ValueError()
    data = fetch(env["CHATWOOT_URL"],
                 f"/api/v1/accounts/{account}/conversations/meta?status=open&assignee_type=all",
                 {"api_access_token": env["CHATWOOT_TOKEN"]})
    meta = data["meta"]
    return {"open": count(meta["all_count"]),
            "unassigned": count(meta["unassigned_count"])}


def openproject(env, fetch):
    token = base64.b64encode(("apikey:" + env["OPENPROJECT_TOKEN"]).encode()).decode()
    filters = [{"status_id": {"operator": "o", "values": None}}]
    query = urlencode({"pageSize": 1, "filters": json.dumps(filters)})
    data = fetch(env["OPENPROJECT_URL"], "/api/v3/work_packages?" + query,
                 {"Authorization": "Basic " + token})
    return {"open": count(data["total"])}


def report(env, fetch=get):
    result = {}
    for service, keys in [(chatwoot, ("URL", "TOKEN", "ACCOUNT_ID")),
                          (openproject, ("URL", "TOKEN"))]:
        name = service.__name__
        if not all(env.get(name.upper() + "_" + key) for key in keys):
            result[name] = {"status": "unconfigured"}
            continue
        try:
            result[name] = {"status": "ok", **service(env, fetch)}
        except (OSError, ValueError, KeyError, TypeError):
            result[name] = {"status": "error"}
    return result


if __name__ == "__main__":
    output = report(os.environ)
    print(json.dumps(output))
    sys.exit(1 if any(v["status"] == "error" for v in output.values())
             else 0 if any(v["status"] == "ok" for v in output.values()) else 2)
