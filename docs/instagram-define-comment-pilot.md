# DEFINE comment-to-CRM pilot

Scope: the main Instagram account and the DEFINE reel published December 5, 2026
(`DgkhrBPuCM2`). This pilot does not change paid ads, other organic forms or the
existing Instagram inbound setup.

## Operator workflow

1. In the executive Animated Agents room, open the main Instagram account. The
   DEFINE pilot detail has a dedicated consultation form URL and the post URL.
2. Verify the form in the production domain over HTTPS before sharing it. For
   an eligible, recent commenter, check the existing DM and comment history.
   Only if a private reply is permitted by Meta and not already sent, provide
   the consultation invitation and this form link. Do not ask for a phone number
   in a public comment. Do not send bulk unsolicited messages, duplicate replies,
   or messages after opt-out. If private replies are not available, use the
   existing staff-assisted inbox workflow; do not claim that a DM was sent.
3. The form requires explicit consent and routes newly registered,
   deduplicated leads through existing Instagram assignment.
4. View the count of unique registered leads, currently assigned leads, leads
   with an appointment record (including cancelled and no-show records), leads
   with arrived/completed visits and leads currently marked won. The counts are
   cumulative for this one canonical campaign link, not all commenters.
   They may change as staff updates the records.

No dollar/toman revenue, comment-to-DM delivery, or campaign-specific DM
attribution is assumed. Financial attribution requires a verified payment-to-lead
link. DM delivery must be verified separately with the provider, and the public
form URL is a campaign source, not evidence that each submitter came from a
specific commenter. No contact data, credentials, actual account metrics or
production report files are committed.

## Acceptance before activation

- Run Django tests: `python manage.py test core.tests.test_instagram_comment_campaign core.tests.test_instagram_growth_room core.tests.test_animated_room`, and the normal Staff CI.
- Verify the authorized dashboard and the consent form visually on mobile and
  desktop; test a synthetic form submission in staging only.
- Confirm the production release, live form URL, private-reply permission,
  message deduplication and opt-out handling before enabling any outbound DM.
- Verify the existing Instagram assignment and Friday attendance routing.
- Keep the pilot limited to this campaign until there is measured conversion.

This change implements the tagged lead intake and executive CRM measurement.
It is not an automated message sender and does not establish production
deployment or a revenue feed.
