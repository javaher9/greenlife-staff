# Private executive notebook (local candidate)

Eight sections: today, tasks/delegation, meetings/actions, payments, payroll,
calendar, staff/personal ideas, private notes. The app uses current authorized
source records, not the design mockup data. Each tab preserves the outer book
and both equal leaves; overflow scrolls inside the leaves. Each action uses a
real source route or explicit CSRF-protected POST.

- Executive username, active user/profile and no impersonation are required.
- Existing meeting permission is reused and meeting-backed tasks are not
  mutated in the standalone task board; their status remains with the meeting.
- Staff ideas reuse the existing permission-scoped idea inbox and idempotent
  referral-to-meeting/action workflow (internal manager as existing).
- Private future ideas/notes are isolated to the owner; explicit task conversion
  asks for the shared title and description, never copies the private note.
  A DB transaction/one-to-one link prevents duplicate conversion. Private
  means application-level, not encryption against DB administrators.
- Payment cards link to the existing review queue. No direct approvals or
  transfers. Active pending, approved and actual paid amounts remain separate.
- Payroll shows only actual closed snapshots. Paid/remaining are explicitly
  unknown until month/person-specific confirmed payments are linked and
  reconciled: no inference from general expenses or fake zeros.
- Calendar derives from owner tasks/delegations, valid meeting actions,
  meetings, pending/approved payment due dates and the owner's existing
  management events. It supports dates and creates tasks via the existing
  authorized form. A reminder notification engine is not added in this patch.
- New schema: additive ExecutiveFutureIdea table for owner-only ideas and
  private notes, not deployed. Recheck migration numbering against latest main.
- Local source base tree 4c8e997c0c4d30834d45615e1bf9fb3643e65c21 equals
  deployed main 90e9db97302c0bded5a4718a0059e01755f0c8ba at check time.
- 20 focused executive office/creative idea test methods passed on isolated
  SQLite; all 8 rendered tabs had identical geometry at 1366, 674 and 390 px.
  Related meeting suite: one pre-existing exact CSS-color test failed against
  unchanged meeting-dashboard template; do not silently alter unrelated CSS.
  Production Postgres, data migration and authenticated production visual
  verification still required after explicit publication/deployment approval.
