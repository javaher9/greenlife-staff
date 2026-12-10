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


## Executive intelligence deck

The new top deck is executive/admin-only, with competitor radar, 14-day trend
radar and strategy/profile reports above the existing social source plaques.
It reads the existing growth snapshot for eight-account coverage and separately
reads GREENLIFE_IG_INTELLIGENCE_FILE (or GREENLIFE_IG_GROWTH_FILE plus
.intelligence.json). The latter must be written atomically by an authorized
collector into a restricted, server-local location. It is never committed.

The separate JSON object has four optional section keys: competitors, trends,
own_reels, ideas. Each section contains checked_at (offset-aware ISO datetime)
and items (array). Each item has handle (including @), title, summary, and url
(a public Instagram post/reel permalink). For competitors, trends and own_reels
also supply published_at (offset-aware ISO datetime); trends and own_reels must
be within the previous 14 days. Optional integer metrics: views, likes,
comments, saves, shares (omit unknown values). Ideas must use one of the
eight GreenLife handles and a cta; url is the supporting source, not an
unpublished proposed post. Prefer three actionable ideas per account when
adequate evidence exists. Never invent sources, counts, or viral claims.

Fresh reports are at most 36 hours old; partial, stale and missing data are
labeled independently. Animation indicates a fresh received report, not
continuous network activity. Report content is text-only, links are restricted
to Instagram permalinks, unknown fields are ignored, and no publishing or
outreach action is performed. Production requires a verified private handoff
from the daily analysis job, CI, role checks and mobile/desktop inspection.
