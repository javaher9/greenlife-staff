# Instagram insights in the existing animated agents room

No Windsor subscription is required. Existing CRM counts are scoped to the logged-in manager; Meta metrics are account aggregates. An unknown value is shown as a dash, not zero. The seven complete days end two calendar days before the current day; total followers and active-story views are snapshots. Active-story views are not a historical story-view total.

Deployment prerequisites:
- Set GREENLIFE_IG_INSIGHTS_FILE to a private, writable file path on a persistent server volume shared by the collector and web worker.
- Existing Staff Instagram Login token is reused if authorized. Additional account tokens can be configured in an owner-only server secret file (0600), via GREENLIFE_IG_INSIGHTS_ACCOUNTS_FILE, a JSON object of approved username to Instagram Login access token. Do not commit or disclose that file.
- The Meta app and each account must grant instagram_business_basic and instagram_business_manage_insights. Existing DM scopes and OAuth settings have intentionally not been changed. Obtain additional consent through the authorized Meta app, then provision the tokens securely.
- Run python manage.py collect_instagram_insights from the deployment environment, and schedule it hourly using the existing server scheduler. No external API calls occur during the dashboard HTTP request. Do not run overlapping collectors. Missing permission/unsupported metrics remain unavailable.
- Test on staging with real authorized accounts and verify values against Instagram Insights. Test the browser layout and existing lead/flower animation before production.
- No live deployment or token authorization is performed by this branch.
