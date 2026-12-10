# Instagram growth pilot — executive room

Daily growth monitoring covers all eight connected accounts from 10 December 2026 (Tehran date), with the first seven scheduled reports on 11–17 December and ongoing daily reports thereafter.
The ChatGPT/Composio schedule and Staff's data handoff are separate systems. This
change does not create a publishing worker or claim the handoff is already configured.

## Server-local report
Set GREENLIFE_IG_GROWTH_FILE to an absolute path readable by the Staff service.
An authenticated analytics collector must write the report atomically (temporary
file in the same directory, then rename) using a restricted service account.
Never commit the real file to GitHub, put it in a static/media directory, or expose
credentials or customer information in it. Only executive/admin room users can
see the aggregate analytics.

The JSON object keys are the lowercase handles @greenlifeclinics, @greenlifeclinics.slim, @greenlife.rejim.ir, @greenlife.cafe, @greenlife.camp, @greenlifeclinics.tr, @drjavaherian and @greenlife.before.after. Each value
is an object with checked_at (ISO 8601 with UTC offset), period_start and period_end
(ISO dates, last completed dates in Tehran), and optional nonnegative integer
fields followers, views, reach, interactions, profile_views, profile_links_taps.
Omit unavailable metrics; zero means a verified zero. Followers is a snapshot at
checked_at, the other metrics cover the declared period. There are no sample
account metrics in this repository.

The growth motor spins only from the start date if the account's report was checked
within 36 hours and covers a recently completed day. Missing or stale data is
explicitly labeled. A fresh report is not evidence of continuous API connectivity,
publishing, lead assignment or attributed sales. Existing inbound-health labels
and CRM source counts remain independent.

## Validation before production
Run Django tests for core.tests.test_instagram_growth_room and
core.tests.test_animated_room, plus the normal Staff CI. Confirm nonexecutive
users cannot access growth analytics. Verify the configured private report file
on the actual Staff server, its permissions and freshness, and visually inspect
all eight motors on desktop and tablet. No production deployment is implied by
this branch.


## Weekly comparison and next step

An account may include a previous_period object with period_start, period_end and
the same optional aggregate fields. Supply the two preceding, adjacent complete
seven-day windows for that same handle; partial, overlapping or unmatched
windows are not compared. Only matching validated integer metrics get a signed
delta. To include a follower delta, each snapshot must explicitly declare
followers_as_of as its own period_end date. A live profile follower count can
still render as a snapshot, but it is never backdated. These deltas are not
follows, unfollows, leads or sales. Omit the baseline
until the collector can supply matched real data. Existing single snapshots
still render. A rule-based, read-only suggestion is shown for fresh data;
stale data asks for refresh and never implies live connectivity. No new
collector, external agent, publishing or outreach is introduced here.
