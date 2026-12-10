# Executive Premium Dark review — 2026-12-10

PR: #479. Status: **draft; owner approval required before merging into main or deploying**.

## Baseline and integration

The original review at `d86a1b7eead99c760c2aa637ac1287030c4ae2ba` recorded 54 menu URLs. Its seven pull-request workflow runs succeeded, but did not provide viewport or interaction validation. Empty body classes in that scan were not proof of a visual pass.

The branch was 11 commits behind main. Main `f718d2bbbb8b108f35279df8f1b3667c9a1b6136` was incorporated into the PR branch without textual conflicts. Main itself was not changed. Upstream Instagram growth and payments changes are retained; they are not new changes introduced by this UI review.

## Expected presentation

| Context | Expected result |
| --- | --- |
| Administrator / established executive identity, premium workspace | KPI-based dark surfaces |
| Employee, call center, consultant, doctor, reception, QC, other operational roles | Existing theme unchanged |
| Patient 360, including appointment and lead entry points | Existing explicit light workspace unchanged |
| Customer portal | Independent presentation unchanged |
| Standalone operational customer-request / Me call-center desks | Existing light workspace retained |
| Diet sample previews inside treatment-content management | Preview colors retained |
| Print media | This stylesheet contributes no styles |

Every rule requires `body.gl-executive-dark-surfaces.gl-premium-dark` and is inside `@media screen`. The server-rendered role/executive gate is unchanged. No authentication, authorization, routes, database models, business actions or outbound-message behavior was changed.

## Changes prepared

| Area | Correction |
| --- | --- |
| Notifications | Dark heading/cards and alert-center link; read/unread distinction retained; remove inherited fixed header height that overlapped the action button |
| Instagram manual lead | Additional-phone fields/buttons, validation alert, error text, success/warning text and keyboard focus; existing POST and validation behavior retained |
| Internal messages / chat drawer | Dark conversations, controls and stream on management screens, including mobile drawer; incoming/outgoing and selected states retained |
| Settings and tables | Scoped headers on API, SMS, referral and monthly-network tables; readable API headings; dark website-integration side card |
| Other management cards | Dark KPI side panel, QC side panel, empty blackboard row, device filters and Camp quick links |
| Mobile/tablet layout | Prevent language selector overlapping search; responsive topbar; natural-height content headings; contain wide referral tables and Camp chart; fit website settings, SMS, shift, report and action-center layouts; stack the message composer in narrow management columns so its fields and send button remain visible |
| Regression protection | Narrow the former blanket `thead th` override to the four audited management route classes; add role/patient template tests to existing PR CI |
| Asset cache | Bump the shared stylesheet query version to 2 in both loading templates |

KPI reference inspected: `core/templates/core/kpi_list.html`. Reused surface `#0d1f2c`, raised surface `#102331`, border `#254153`, text `#f8fbff`, muted text `#b7c7d4`, with distinct green/purple/error/warning states.

## Validation performed

- Local Django test application with a separately migrated SQLite database and synthetic staff, notifications, messages and patient fixtures. No production data or production session was used.
- All **54 original URLs at 390, 820 and 1440 px**: **162 successful HTTP 200 renderings**. Redirect destinations are recorded rather than counted as independent content. No document-width overflow beyond the two-pixel rounding tolerance in the final scan; wide tables/tabs keep local scrolling.
- Automated computed-style/light-surface scans across all 162 renderings. Remaining bright surfaces are the explicitly light operational desks and patient-facing diet preview samples described above.
- Screenshot inspection of manual-lead, notifications, messaging, API/SMS settings and guidelines at mobile/tablet/desktop sizes; additional focused inspection of mobile chat, invalid form and added-phone states. This is not a claim of manually inspecting every pixel on all 162 pages.
- Open/close chat drawer, open navigation, add/edit an additional phone field, submit an invalid local form, and inspect its validation state at all three widths. The shared chat stream is checked separately from the drawer shell.
- **54 computed-style/dimension comparisons** with the new stylesheet enabled versus disabled: notification/message pages for eight operational roles, plus admin-viewed patient 360 and customer login, at three widths. No differences. All remaining role choices and guests are also covered by server-rendered class tests.
- **22 Django tests passed** across executive theme isolation, notifications readability, operational mobile chat, consultant mobile style, patient 360 and Instagram source forms. `manage.py check` passed.
- CSS parsing/declaration checks passed: **72 scoped rules**, all screen-only. Whitespace checked with CRLF-aware Git settings.
- New isolation tests are included in the existing role-regressions CI job. The seven historical CI successes belong to the old head; use the PR Checks tab for the updated head's result.

Raw route/viewport evidence: [executive-surfaces-reviewed.json](executive-surfaces-reviewed.json). Original production scan retained as [executive-surfaces-before.json](executive-surfaces-before.json).

## Limits and release gate

This verifies a local proposed build in Chromium at the stated widths. It does not verify the current production release, physical devices, Safari/iOS, every data-dependent modal, every pagination state, or full production-data density. Existing permission and patient tests passed; no claim of exhaustive application regression coverage is made.

Production merge and deployment remain pending the owner's explicit approval. Keep the PR in draft until that decision. After approved deployment, verify the deployed commit and repeat the focused visual checks on the real release.
