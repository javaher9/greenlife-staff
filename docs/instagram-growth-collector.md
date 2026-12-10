# Staff Instagram analytics collector

Run `python scripts/collect_instagram_growth.py` daily on the Staff server after the previous Tehran calendar day closes. This is an alternative to transferring a report from a chat session. The collector calls Composio using the existing eight authorized Instagram connections and writes the existing private Staff report format.

Configure via the server's secret management:

- `COMPOSIO_API_KEY`: key for the Composio project that owns the eight connected accounts. Verify that the key can access those exact connections before scheduling.
- `GREENLIFE_IG_COMPOSIO_ACCOUNTS_FILE`: restricted JSON file mapping the eight lowercase Staff handles (including the leading `@`) to their canonical Composio connected-account IDs from that project.
- `GREENLIFE_IG_GROWTH_FILE`: absolute path outside Git, media and static directories. The collector and Staff reader must see the same private filesystem location. Run the collector as the same service UID that reads the report, so the atomic replacement remains readable with mode 0600. Mount the directory, not the individual file, if the processes run in different containers.

Run it once with the production service identity. A status 0 and an eight-account count indicate the write completed. Confirm the report's current timestamp and all eight account cards as a Staff admin before enabling a daily schedule (Tehran timezone). A failure leaves the last complete report intact, and the dashboard's existing freshness rules will mark it stale. The inbox connection badge uses a separate signed check and is independent of this collector.

The job reads only profile follower counts and seven complete calendar days of aggregate insights. It does not access inbox contents or publish anything. Do not include report files, keys or account maps in Git or CI logs.
