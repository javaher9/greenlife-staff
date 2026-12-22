# Issue #236 – start-slimming Tehran pilot (draft, not installed)

Observed live WordPress plugin 1.0.0 and callback template on 2026-12-22. The current bridge does not forward branch/consent, and can cache unconfirmed success. The v2 bridge and template here are candidates, not a deployed plugin/theme. Never copy credentials into this repository. The existing configured HTTPS endpoint must be confirmed to be Staff /api/integrations/leads/ before rollout.

1. Review PR and hosted CI. Confirm existing production queue and backup/rollback.
2. After explicit approval, migrate Staff first; verify v2 with an authorized test on staging or approved production test numbers. Legacy v1 is unchanged during rollout; do not advertise the new pilot yet.
3. Back up exact live plugin and the WordPress snippet containing gl-callback-template; replace the plugin and template together under a controlled change window. The template is a candidate replacement for the actual observed template/script, not a whole-page replacement. Locate exact source in WordPress; do not replace rendered HTML blindly. Purge relevant caches and verify mobile/desktop.
4. Only accept successful response for positive integer lead_id and ok=true. Confirm both branch receipts in Staff and assignment via existing queue. No contact/SMS during tests; coordinate test isolation with call center. Existing lead/patient appointment history causes generic failure; no old lead activation.
5. Rollback WordPress plugin/template together if needed; Staff additive version may remain. Legacy v1 continues to accept prior behavior; retire old campaign path only after separately checking all consumers.
   
The new record preserves explicit consent, server receipt time, branch slug, campaign and UTM; branch is preference, not a booking. Does not implement sales dashboard nor assert historical completeness beyond existing Staff records. Old contacts absent from Staff cannot be detected. No production credentials, real phone numbers or personal data are included. Existing users of the shared popup on home/library/hypnosis will be affected by the coordinated change.
