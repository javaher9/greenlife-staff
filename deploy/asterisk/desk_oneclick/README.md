# Private desk one-click broker — candidate pending end-to-end installation

Shares no AMI server and exposes no TCP listener. The host service owns a
private directory containing only a Unix socket. Keep config, token and
idempotency DB OUTSIDE the directory mounted into Staff. The Docker compose
binding defaults to an empty disabled directory. To enable it, privately
configure GREENLIFE_ONECLICK_SOCKET_DIR to the persistent dedicated socket
folder and mount read-only. The socket inode can be renewed inside the existing
directory after service reboot without replacing that directory.

The host private.json requires exact keys token (random 32-byte hex),
mode (test/live), desk_ip (verified private LAN address), test_phone_numbers (one/two approved mobiles in test, empty
in live). Only user root/service-owner Unix peers, HMAC commands with 15s
expiry, canonical 11-digit Iran mobile, one UUID, persisted duplicate/cooldown
gate. No generic Asterisk commands, no shell, no AMI, no call recording.
Only PJSIP/62149 then destination@banafshe-test-only on the separate desk
instance. A queued result is not evidence of answered call. No auto retry;
do not proceed if another call active, any of the three trunks not registered,
configured desk phone not registered or a PID changes.

Staff GREENLIFE_ONECLICK_BANAFSHE_SOCKET config private JSON: enabled=true,
line=40332149, mode, exact operator_id + operator_username, token and
test_phone_numbers. Only authorized active Banafshe account and assigned
non-blocked mobile lead. Test requires exact test numbers. Live mode only
after controlled first-click proof, explicit owner approval and current manager
verification. No phone number, staff ID, token or secret belongs in GitHub.
Existing Shatel/Issabel routes remain untouched. A direct manual reply confirms
the user must choose the desk route, not implicit background dialing.

Stage the broker on the host first with test mode and verified approved test
recipient. Verify private socket permissions and systemd service readiness.
Obtain exact live staff profile for the config privately. Deploy code via
approved normal Staff deployment, verify both web containers/backup, then
enable test-only; no production action yet. A synthetic assigned lead is
required to prove click -> handset rings -> staff accepts -> authorized test
recipient rings -> two-way audio. Delete or keep synthetic record separate
according to clinic policy; never fabricate a patient or booking in reports.
Then explicitly switch both host and Staff to live mode and test no other user
gets the route.

Rollback: remove socket config (disables button), disable broker only.
No AMI or provider config change by this candidate. All test calls simulated.
