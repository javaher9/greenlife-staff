"""Collect account-level Instagram metrics for the private Staff dashboard."""
import json
import os
import sys
import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.instagram_growth_room import GROWTH_HANDLES  # noqa: E402

TEHRAN = ZoneInfo("Asia/Tehran")
API = "https://backend.composio.dev/api/v3.1/tools/execute/"
METRICS = {
    "views": "views",
    "reach": "reach",
    "total_interactions": "interactions",
    "profile_views": "profile_views",
    "profile_links_taps": "profile_links_taps",
}


class NoRedirect(HTTPRedirectHandler):
    """Keep the project credential on the configured API origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def execute(api_key, account, tool, arguments):
    request = Request(
        API + tool,
        method="POST",
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        data=json.dumps({
            "connected_account_id": account, "version": "latest", "arguments": arguments,
        }).encode(),
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            result = json.loads(response.read(262144))
    except HTTPError as exc:
        raise ValueError(f"{tool}: HTTP {exc.code}") from None
    except (TimeoutError, URLError, ValueError):
        raise ValueError(f"{tool}: response unavailable") from None
    if not isinstance(result, dict) or result.get("successful") is not True:
        raise ValueError(f"{tool}: provider rejected the request")
    if not isinstance(result.get("data"), dict):
        raise ValueError(f"{tool}: provider returned invalid data")
    return result["data"]


def collect(api_key, accounts, now):
    if not isinstance(accounts, dict) or set(accounts) != GROWTH_HANDLES:
        raise ValueError("The account map must contain exactly the eight Staff handles.")
    if any(not isinstance(a, str) or not a.strip() for a in accounts.values()):
        raise ValueError("Each account must have a connected account identifier.")
    if len(set(accounts.values())) != len(accounts):
        raise ValueError("Connected accounts must be unique.")
    today = now.astimezone(TEHRAN).date()
    start, end = today - timedelta(days=7), today - timedelta(days=1)
    since = int(datetime.combine(start, time.min, TEHRAN).timestamp())
    until = int(datetime.combine(today, time.min, TEHRAN).timestamp()) - 1
    reports = {}
    for handle, account in sorted(accounts.items()):
        try:
            profile = execute(api_key, account, "INSTAGRAM_GET_USER_INFO", {
                "ig_user_id": "me", "fields": "id,username,followers_count",
            })
            if str(profile.get("username", "")).casefold() != handle[1:]:
                raise ValueError("connected profile does not match the Staff handle")
            user_id = str(profile.get("id", ""))
            if not user_id.isascii() or not user_id.isdecimal():
                raise ValueError("Instagram account identifier is unavailable")
            insight = execute(api_key, account, "INSTAGRAM_GET_USER_INSIGHTS", {
                "ig_user_id": user_id, "since": since, "until": until,
                "period": "day", "metric_type": "total_value", "metric": list(METRICS),
            })
            metrics = {}
            for row in insight.get("data", []):
                name = METRICS.get(row.get("name"))
                value = (row.get("total_value") or {}).get("value")
                if name and type(value) is int and value >= 0:
                    metrics[name] = value
            if not metrics:
                raise ValueError("account insights returned no usable metrics")
            followers = profile.get("followers_count")
            if type(followers) is int and followers >= 0:
                metrics["followers"] = followers
            reports[handle] = {
                "checked_at": now.isoformat(), "period_start": start.isoformat(),
                "period_end": end.isoformat(), **metrics,
            }
        except (ValueError, TypeError, AttributeError) as exc:
            detail = str(exc) if type(exc) is ValueError else "invalid provider response"
            raise ValueError(f"{handle}: {detail}") from None
    return reports


def write_snapshot(path, reports):
    if not path.is_absolute():
        raise ValueError("The report path must be absolute.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as output:
            temporary = Path(output.name)
            json.dump(reports, output, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    names = ("COMPOSIO_API_KEY", "GREENLIFE_IG_COMPOSIO_ACCOUNTS_FILE",
             "GREENLIFE_IG_GROWTH_FILE")
    if any(not os.environ.get(key) for key in names):
        print("Instagram growth collector configuration is incomplete.", file=sys.stderr)
        return 1
    try:
        with Path(os.environ[names[1]]).open(encoding="utf-8") as source:
            accounts = json.load(source)
        reports = collect(os.environ[names[0]], accounts, datetime.now(TEHRAN))
        write_snapshot(Path(os.environ[names[2]]), reports)
    except (OSError, ValueError) as exc:
        detail = str(exc) if type(exc) is ValueError else "private report or account file unavailable"
        print(f"Instagram growth collector: {detail}", file=sys.stderr)
        return 1
    print(f"Refreshed private Instagram growth report for {len(reports)} accounts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
