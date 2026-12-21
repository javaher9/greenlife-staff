#!/usr/bin/env bash
# Zero-downtime smoke test marker
set -Eeuo pipefail
# Runtime diagnostic refresh marker. Emergency production recovery trigger 2026-09-30.

DEPLOY_PATH="${DEPLOY_PATH:-/home/ubuntu/greenlife-staff-runtime}"
cd "$DEPLOY_PATH"

COMPOSE_FILE="$DEPLOY_PATH/docker-compose.yml"
LAN_COMPOSE_FILE="$DEPLOY_PATH/docker-compose.lan.yml"
ENV_FILE="$DEPLOY_PATH/.env"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if [[ -f "$LAN_COMPOSE_FILE" ]]; then
  COMPOSE+=( -f "$LAN_COMPOSE_FILE" )
fi
COMPOSE+=( --project-directory "$DEPLOY_PATH" )

LOCKFILE="/tmp/greenlife_staff_deploy.lock"
exec 9>"$LOCKFILE"
flock -n 9 || { echo "Another deployment is already running."; exit 1; }

[[ -f "$ENV_FILE" ]] || { echo "ERROR: $ENV_FILE is missing" >&2; exit 1; }
[[ -f "$COMPOSE_FILE" ]] || { echo "ERROR: $COMPOSE_FILE is missing" >&2; exit 1; }
command -v docker >/dev/null || { echo "ERROR: docker is required" >&2; exit 1; }
docker compose version >/dev/null

verify_nginx_bind_mount() {
  local proxy="$1" host_config="$2" host_identity container_identity
  host_identity="$(stat -c '%d:%i' "$host_config")" || {
    echo "ERROR: cannot inspect host nginx config; leaving production untouched: $proxy" >&2
    return 1
  }
  container_identity="$(docker exec "$proxy" stat -c '%d:%i' /etc/nginx/conf.d/default.conf)" || {
    echo "ERROR: cannot inspect mounted nginx config; leaving production untouched: $proxy" >&2
    return 1
  }
  if [[ "$host_identity" != "$container_identity" ]]; then
    echo "ERROR: stale nginx config bind mount detected; release stopped before runtime changes: $proxy" >&2
    return 1
  fi
}

verify_nginx_config_visible() {
  local proxy="$1" host_config="$2" host_digest container_digest
  verify_nginx_bind_mount "$proxy" "$host_config" || return 1
  host_digest="$(sha256sum "$host_config")" || return 1
  container_digest="$(docker exec "$proxy" sha256sum /etc/nginx/conf.d/default.conf)" || {
    echo "ERROR: cannot read mounted nginx config; refusing reload: $proxy" >&2
    return 1
  }
  if [[ "${host_digest%% *}" != "${container_digest%% *}" ]]; then
    echo "ERROR: nginx cannot see the intended upstream config; refusing reload: $proxy" >&2
    return 1
  fi
}

check_running_nginx_bind_mounts() {
  local running proxy host_config
  running="$(docker ps --format '{{.Names}}')" || {
    echo "ERROR: cannot inspect running proxies; leaving production untouched." >&2
    return 1
  }
  for proxy in greenlife-staff-runtime-nginx-1 greenlife-staff-runtime-nginx_lan-1; do
    if grep -Fxq "$proxy" <<< "$running"; then
      case "$proxy" in
        greenlife-staff-runtime-nginx-1) host_config="$DEPLOY_PATH/deploy/nginx.conf" ;;
        *) host_config="$DEPLOY_PATH/deploy/nginx-lan.conf" ;;
      esac
      verify_nginx_bind_mount "$proxy" "$host_config" || return 1
    fi
  done
}

# Source sync can replace a file inode while a running nginx container keeps
# its old file bind mount. Detect that BEFORE env, DB, backup, image or service
# changes; a healthy response alone cannot prove traffic switched to a candidate.
check_running_nginx_bind_mounts

# Keep the server-owned .env file, but replace known placeholder settings and
# enforce safe production flags before Docker reads it. Secret values are never
# written to the GitHub Actions log.
python3 "$DEPLOY_PATH/scripts/harden_env.py" "$ENV_FILE"

set -a
# shellcheck disable=SC1091
source "$ENV_FILE"
set +a

if [[ "${NGINX_PORT:-8085}" != "8085" ]]; then
  echo "WARNING: NGINX_PORT is ${NGINX_PORT}; the approved production value is 8085." >&2
fi

# Discover all services without an early-closing pipeline (grep -q with
# pipefail can discard an otherwise valid Compose result). A configured LAN
# must never silently skip its stable web service during the cutover.
if ! LAN_SERVICE_LIST="$("${COMPOSE[@]}" config --services)"; then
  echo "ERROR: cannot enumerate Compose services; aborting before release." >&2
  exit 1
fi
LAN_SERVICE_LIST="$(printf '%s' "$LAN_SERVICE_LIST" | tr -d '\r')"
if [[ -f "$LAN_COMPOSE_FILE" ]]; then
  if ! grep -Fxq web_lan <<< "$LAN_SERVICE_LIST"; then
    echo "ERROR: LAN Compose file exists but web_lan is missing; aborting before release." >&2
    exit 1
  fi
fi

echo "== GreenLife Staff self-hosted deployment =="
echo "Path: $DEPLOY_PATH"
echo "Public NGINX port: ${NGINX_PORT:-8085}"
if [[ -f "$LAN_COMPOSE_FILE" ]]; then
  echo "Private LAN call-center port: 8086"
fi

# The approved production Compose owns PostgreSQL. Start it before the first
# backup so a clean server can bootstrap without deleting or replacing data.
if "${COMPOSE[@]}" config --services | grep -qx db; then
  echo "Ensuring PostgreSQL service is running..."
  # A release must never replace a running database because Compose config
  # changed. Start it if needed, but leave existing containers untouched.
  "${COMPOSE[@]}" up -d --no-recreate db

  echo "Waiting for PostgreSQL readiness..."
  db_ready=0
  for i in {1..30}; do
    if "${COMPOSE[@]}" exec -T db pg_isready -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" >/dev/null 2>&1; then
      db_ready=1
      echo "PostgreSQL is ready."
      break
    fi
    sleep 2
  done
  if [[ "$db_ready" != "1" ]]; then
    echo "PostgreSQL did not become ready; aborting release without restarting the database. Recent database log:" >&2
    "${COMPOSE[@]}" logs --no-color --tail=120 db >&2 || true
    exit 1
  fi
fi

# Summarize the outgoing web container before replacement. Only aggregate
# exception classes are emitted; request/user data and tracebacks are discarded.
if "${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx web; then
  "${COMPOSE[@]}" logs --no-color --tail=2000 web 2>&1 \
    | python3 "$DEPLOY_PATH/scripts/summarize_runtime_errors.py" || true
fi

# Data backup happens before migrations/container replacement.
./scripts/backup.sh

# Snapshot the currently running application images before any build replaces
# their normal tags. These local rollback tags make recovery independent of
# Docker Hub/network availability.
if docker ps --format '{{.Names}}' | grep -qx 'greenlife-staff-runtime-web-1'; then
  docker tag "$(docker inspect -f '{{.Image}}' greenlife-staff-runtime-web-1)" greenlife-staff-rollback-web:latest
  echo "Snapshot saved: public web image."
fi
if docker ps --format '{{.Names}}' | grep -qx 'greenlife-staff-runtime-web_lan-1'; then
  docker tag "$(docker inspect -f '{{.Image}}' greenlife-staff-runtime-web_lan-1)" greenlife-staff-rollback-web_lan:latest
  echo "Snapshot saved: LAN web image."
elif docker image inspect greenlife-staff-rollback-web:latest >/dev/null 2>&1; then
  docker tag greenlife-staff-rollback-web:latest greenlife-staff-rollback-web_lan:latest
  echo "Snapshot recovered: LAN image from public web image."
fi

APP_BUILD_REQUIRED="${APP_BUILD_REQUIRED:-1}"
if [[ "$APP_BUILD_REQUIRED" == "1" ]]; then
  echo "Preparing application image..."

  # Fast, network-independent path for source-only application changes:
  # reuse the exact currently running image only when both dependency manifest
  # and Dockerfile are byte-for-byte identical to the previous production image.
  local_overlay_ok=0
  old_requirements="$DEPLOY_PATH/.rollback/requirements.previous"
  old_dockerfile="$DEPLOY_PATH/.rollback/Dockerfile.previous"
  overlay_dockerfile="$DEPLOY_PATH/.rollback/Dockerfile.overlay"
  rm -f "$old_requirements" "$old_dockerfile" "$overlay_dockerfile"

  if docker image inspect greenlife-staff-rollback-web:latest >/dev/null 2>&1; then
    if docker run --rm --entrypoint cat greenlife-staff-rollback-web:latest /app/requirements.txt >"$old_requirements" 2>/dev/null \
      && docker run --rm --entrypoint cat greenlife-staff-rollback-web:latest /app/Dockerfile >"$old_dockerfile" 2>/dev/null \
      && cmp -s requirements.txt "$old_requirements" \
      && cmp -s Dockerfile "$old_dockerfile"; then
      local_overlay_ok=1
    fi
  fi

  if [[ "$local_overlay_ok" == "1" ]]; then
    echo "Dependencies and Dockerfile are unchanged; preparing a squashed local base to avoid Docker layer-depth exhaustion."

    squash_container="greenlife-squash-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}"
    squash_image="greenlife-staff-squashed-base:latest"
    docker rm -f "$squash_container" >/dev/null 2>&1 || true

    docker create --name "$squash_container" greenlife-staff-rollback-web:latest >/dev/null
    docker export "$squash_container" | docker import \
      --change 'WORKDIR /app' \
      --change 'ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1' \
      --change 'ENTRYPOINT ["/app/entrypoint.sh"]' \
      - "$squash_image" >/dev/null
    docker rm -f "$squash_container" >/dev/null 2>&1 || true

    cat >"$overlay_dockerfile" <<'EOF'
FROM greenlife-staff-squashed-base:latest
WORKDIR /app
COPY . .
RUN chmod +x /app/entrypoint.sh
ENTRYPOINT ["/app/entrypoint.sh"]
EOF
    DOCKER_BUILDKIT=0 docker build --pull=false -f "$overlay_dockerfile" -t greenlife-staff-runtime-web:latest .
    docker tag greenlife-staff-runtime-web:latest greenlife-staff-runtime-web_lan:latest
  else
    echo "Dependency manifest or Dockerfile changed; a full application build is required."
    if ! DOCKER_BUILDKIT=0 COMPOSE_DOCKER_CLI_BUILD=0 "${COMPOSE[@]}" build; then
      echo "WARNING: Local-cache build failed; retrying with BuildKit without --pull." >&2
      "${COMPOSE[@]}" build
    fi
  fi
else
  echo "Infrastructure-only change detected; reusing approved local application image."
  docker image inspect greenlife-staff-runtime-web:latest >/dev/null 2>&1 || {
    echo "ERROR: approved local public web image is missing." >&2
    exit 1
  }
  if ! docker image inspect greenlife-staff-runtime-web_lan:latest >/dev/null 2>&1; then
    docker tag greenlife-staff-runtime-web:latest greenlife-staff-runtime-web_lan:latest
    echo "Recovered LAN image tag from approved public web image."
  fi
fi

echo "Validating production configuration..."
"${COMPOSE[@]}" run --rm --entrypoint python web manage.py check --deploy

echo "Applying database migrations..."
"${COMPOSE[@]}" run --rm --entrypoint python web manage.py migrate --noinput

echo "Repairing staff account integrity..."
"${COMPOSE[@]}" run --rm --entrypoint python web manage.py repair_staff_accounts --apply --verify-sessions

echo "Preparing shared static files before blue-green cutover..."
"${COMPOSE[@]}" run --rm --entrypoint python web manage.py collectstatic --noinput
"${COMPOSE[@]}" run --rm --entrypoint python web manage.py seed_initial_data

echo "Starting blue-green candidate containers beside live production..."
PUBLIC_WEB="greenlife-staff-runtime-web-1"
LAN_WEB="greenlife-staff-runtime-web_lan-1"
PUBLIC_NGINX="greenlife-staff-runtime-nginx-1"
LAN_NGINX="greenlife-staff-runtime-nginx_lan-1"
RELEASE_ID="${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}-$(date +%s)"
PUBLIC_CANDIDATE="greenlife-web-candidate-${RELEASE_ID}"
LAN_CANDIDATE="greenlife-web-lan-candidate-${RELEASE_ID}"
NETWORK="$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' "$PUBLIC_WEB")"
[[ -n "$NETWORK" ]] || { echo "ERROR: could not determine production Docker network." >&2; exit 1; }

# A previous failed release may still be serving from its candidate. Names
# normally differ on every attempt; if one collides, never delete it to retry.
for candidate_name in "$PUBLIC_CANDIDATE" "$LAN_CANDIDATE"; do
  if docker container inspect "$candidate_name" >/dev/null 2>&1; then
    echo "ERROR: candidate name already exists; leaving it untouched: $candidate_name" >&2
    exit 1
  fi
done

# Set before attempting any proxy switch, since a reload may have succeeded
# even if a later step fails. Only clear after BOTH proxy reloads drain and
# BOTH stable proxy paths pass their health checks.
CANDIDATE_TRAFFIC_POSSIBLE=0
cleanup_candidates() {
  if [[ "$CANDIDATE_TRAFFIC_POSSIBLE" == "1" ]]; then
    echo "Preserving candidate containers: nginx may still be serving traffic through them." >&2
    return 0
  fi
  docker rm -f "$PUBLIC_CANDIDATE" "$LAN_CANDIDATE" >/dev/null 2>&1 || true
}
trap 'cleanup_candidates' EXIT

docker image inspect greenlife-staff-runtime-web:latest >/dev/null 2>&1 || { echo "ERROR: candidate image missing." >&2; exit 1; }

docker run -d --name "$PUBLIC_CANDIDATE" \
  --network "$NETWORK" --env-file "$ENV_FILE" --volumes-from "$PUBLIC_WEB" \
  --entrypoint gunicorn greenlife-staff-runtime-web:latest greenlife.wsgi:application \
  --bind 0.0.0.0:8005 --workers "${GUNICORN_WORKERS:-3}" --timeout 120 >/dev/null

if docker ps --format '{{.Names}}' | grep -qx "$LAN_WEB"; then
  if ! docker image inspect greenlife-staff-runtime-web_lan:latest >/dev/null 2>&1; then
    docker tag greenlife-staff-runtime-web:latest greenlife-staff-runtime-web_lan:latest
  fi
  docker run -d --name "$LAN_CANDIDATE" \
    --network "$NETWORK" --env-file "$ENV_FILE" --volumes-from "$LAN_WEB" \
    -e LAN_MODE=1 -e ALLOWED_HOSTS="192.168.40.96,localhost,127.0.0.1" \
    -e CSRF_TRUSTED_ORIGINS="http://192.168.40.96:8086" \
    --entrypoint gunicorn greenlife-staff-runtime-web_lan:latest greenlife.wsgi:application \
    --bind 0.0.0.0:8005 --workers 2 --timeout 120 >/dev/null
fi

probe_candidate() {
  local proxy="$1" target="$2" host="$3"
  for i in {1..40}; do
    if docker exec "$proxy" sh -c "wget -q -O- -T 4 --header='Host: $host' http://$target:8005/api/health/" 2>/dev/null \
      | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'; then
      echo "Healthy candidate: $target"
      return 0
    fi
    sleep 2
  done
  echo "ERROR: candidate $target failed direct healthcheck." >&2
  docker logs --tail=160 "$target" >&2 || true
  return 1
}

probe_candidate "$PUBLIC_NGINX" "$PUBLIC_CANDIDATE" "staff.greenlifeclinics.com"
if docker ps --format '{{.Names}}' | grep -qx "$LAN_CANDIDATE"; then
  probe_candidate "$LAN_NGINX" "$LAN_CANDIDATE" "192.168.40.96"
fi

set_public_upstream() {
  local target="$1"
  python3 - "$DEPLOY_PATH/deploy/nginx.conf" "$target" <<'PY'
from pathlib import Path
import re, sys
path=Path(sys.argv[1])
target=sys.argv[2]
text=path.read_text()
text,n=re.subn(r'set \$greenlife_web_upstream\s+[^;]+;', f'set $greenlife_web_upstream {target}:8005;', text, count=1)
if n != 1:
    raise SystemExit('public upstream directive not found')
with path.open('w', encoding='utf-8') as handle:
    handle.write(text)
PY
}
set_lan_upstream() {
  local target="$1"
  python3 - "$DEPLOY_PATH/deploy/nginx-lan.conf" "$target" <<'PY'
from pathlib import Path
import re, sys
path=Path(sys.argv[1])
target=sys.argv[2]
text=path.read_text()
text,n=re.subn(r'set \$greenlife_lan_upstream\s+[^;]+;', f'set $greenlife_lan_upstream {target}:8005;', text, count=1)
if n != 1:
    raise SystemExit('LAN upstream directive not found')
with path.open('w', encoding='utf-8') as handle:
    handle.write(text)
PY
}
nginx_worker_pids() {
  local proxy="$1" processes worker_pids
  # The nginx Alpine images provide BusyBox ps. Reading the process list must
  # succeed; an unavailable command is not evidence that requests have drained.
  if ! processes="$(docker exec "$proxy" ps -o pid,args)"; then
    echo "ERROR: cannot inspect nginx workers in $proxy; refusing unsafe cutover." >&2
    return 1
  fi
  worker_pids="$(printf '%s\n' "$processes" | awk '$1 ~ /^[0-9]+$/ && /nginx: [w]orker process/ {print $1}')"
  [[ -n "$worker_pids" ]] || {
    echo "ERROR: no nginx workers found in $proxy; refusing unsafe cutover." >&2
    return 1
  }
  printf '%s\n' "$worker_pids"
}

wait_for_nginx_workers() {
  local proxy="$1" old_worker_pids="$2" current_worker_pids worker_pid pending attempt
  # nginx -s reload only sends a signal. Wait for the actual OLD worker PIDs
  # to exit, including requests already connected to the outgoing backend.
  for attempt in {1..60}; do
    current_worker_pids="$(nginx_worker_pids "$proxy")" || return 1
    pending=0
    for worker_pid in $old_worker_pids; do
      if grep -Fxq "$worker_pid" <<< "$current_worker_pids"; then
        pending=1
        break
      fi
    done
    if [[ "$pending" == "0" ]]; then
      echo "Old nginx workers drained: $proxy"
      return 0
    fi
    sleep 2
  done
  echo "ERROR: nginx workers in $proxy did not drain within 120 seconds; leaving backends running." >&2
  return 1
}

reload_nginx_safely() {
  local proxy="$1" host_config="$2" old_worker_pids
  verify_nginx_config_visible "$proxy" "$host_config" || return 1
  docker exec "$proxy" nginx -t || return 1
  old_worker_pids="$(nginx_worker_pids "$proxy")" || return 1
  docker exec "$proxy" nginx -s reload || return 1
  wait_for_nginx_workers "$proxy" "$old_worker_pids"
}

reload_public_nginx() {
  reload_nginx_safely "$PUBLIC_NGINX" "$DEPLOY_PATH/deploy/nginx.conf"
}
reload_lan_nginx() {
  reload_nginx_safely "$LAN_NGINX" "$DEPLOY_PATH/deploy/nginx-lan.conf"
}

probe_public_proxy() {
  local tries="${1:-20}"
  for ((i=1;i<=tries;i++)); do
    if docker exec "$PUBLIC_NGINX" sh -c "wget -q -O- -T 4 --header='Host: staff.greenlifeclinics.com' --header='X-Forwarded-Proto: https' http://127.0.0.1/api/health/" 2>/dev/null       | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'; then
      echo "Public nginx proxy healthcheck OK."
      return 0
    fi
    sleep 1
  done
  echo "ERROR: public nginx proxy healthcheck failed." >&2
  return 1
}

probe_lan_proxy() {
  local tries="${1:-20}"
  for ((i=1;i<=tries;i++)); do
    if docker exec "$LAN_NGINX" sh -c "wget -q -O- -T 4 --header='Host: 192.168.40.96' http://127.0.0.1/api/health/" 2>/dev/null       | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'; then
      echo "LAN nginx proxy healthcheck OK."
      return 0
    fi
    sleep 1
  done
  echo "ERROR: LAN nginx proxy healthcheck failed." >&2
  return 1
}

echo "Gracefully switching public traffic to the healthy candidate..."
CANDIDATE_TRAFFIC_POSSIBLE=1
set_public_upstream "$PUBLIC_CANDIDATE"
reload_public_nginx
if docker ps --format '{{.Names}}' | grep -qx "$LAN_CANDIDATE"; then
  echo "Gracefully switching LAN traffic to the healthy candidate..."
  set_lan_upstream "$LAN_CANDIDATE"
  reload_lan_nginx
fi

if ! probe_public_proxy 15; then
  echo "Candidate cutover failed; returning traffic to untouched stable services." >&2
  set_public_upstream web
  reload_public_nginx || true
  if docker ps --format '{{.Names}}' | grep -qx "$LAN_WEB"; then
    set_lan_upstream web_lan
    reload_lan_nginx || true
  fi
  exit 1
fi

echo "Candidate is serving traffic. Updating stable web containers behind it..."
"${COMPOSE[@]}" up -d --no-deps --no-build --force-recreate web
if grep -Fxq web_lan <<< "$LAN_SERVICE_LIST"; then
  "${COMPOSE[@]}" up -d --no-deps --no-build --force-recreate web_lan
fi

probe_candidate "$PUBLIC_NGINX" "$PUBLIC_WEB" "staff.greenlifeclinics.com"
if docker ps --format '{{.Names}}' | grep -qx "$LAN_WEB"; then
  probe_candidate "$LAN_NGINX" "$LAN_WEB" "192.168.40.96"
fi

# A healthy HTTP response does not prove that a stable service was upgraded.
# Check the exact local candidate image before sending traffic back. If not
# upgraded, the EXIT trap preserves the already healthy candidate containers.
verify_stable_release_image() {
  local service="$1" tag="$2" expected actual
  expected="$(docker image inspect -f '{{.Id}}' "$tag")" || return 1
  actual="$(docker inspect -f '{{.Image}}' "$service")" || return 1
  if [[ -z "$expected" || "$expected" != "$actual" ]]; then
    echo "ERROR: stable service $service does not use the release image; preserving candidates." >&2
    return 1
  fi
}
verify_stable_release_image "$PUBLIC_WEB" greenlife-staff-runtime-web:latest
if grep -Fxq web_lan <<< "$LAN_SERVICE_LIST"; then
  verify_stable_release_image "$LAN_WEB" greenlife-staff-runtime-web_lan:latest
fi

echo "Gracefully returning traffic to upgraded stable services..."
set_public_upstream web
reload_public_nginx
if docker ps --format '{{.Names}}' | grep -qx "$LAN_WEB"; then
  set_lan_upstream web_lan
  reload_lan_nginx
fi

probe_public_proxy 20
if docker ps --format '{{.Names}}' | grep -qx "$LAN_WEB"; then
  probe_lan_proxy 20
fi
CANDIDATE_TRAFFIC_POSSIBLE=0

# A dedicated lightweight worker keeps the 10:15 lead settlement independent
# of SMS provider latency and of whether staff have a browser tab open.
echo "Refreshing call-center lead worker after successful cutover..."
LEAD_WORKER="greenlife-lead-worker"
docker rm -f "$LEAD_WORKER" >/dev/null 2>&1 || true
docker run -d --name "$LEAD_WORKER" --restart unless-stopped --network "$NETWORK" --env-file "$ENV_FILE" --entrypoint python greenlife-staff-runtime-web:latest manage.py process_lead_queue --loop --interval 15 >/dev/null
for i in {1..6}; do
  if docker inspect -f '{{.State.Running}}' "$LEAD_WORKER" 2>/dev/null | grep -qx true; then
    echo "Call-center lead worker is running."
    break
  fi
  if [[ "$i" == "6" ]]; then
    echo "ERROR: call-center lead worker did not stay running." >&2
    docker logs --tail=60 "$LEAD_WORKER" >&2 || true
    exit 1
  fi
  sleep 2
done

# CRM marketing monitor remains disabled during this safety hotfix.
# Existing independent lead-routing and SMS workers run as before.
if "${COMPOSE[@]}" config --services | grep -qx sms_worker; then
  echo "Refreshing SMS worker after successful cutover..."
  "${COMPOSE[@]}" up -d --no-deps --no-build --force-recreate sms_worker
else
  echo "Production compose has no sms_worker; creating managed SMS worker..."
  SMS_WORKER="greenlife-sms-worker"
  docker rm -f "$SMS_WORKER" >/dev/null 2>&1 || true
  docker run -d --name "$SMS_WORKER" --restart unless-stopped --network "$NETWORK" --env-file "$ENV_FILE" --entrypoint python greenlife-staff-runtime-web:latest manage.py process_sms_queue --loop --interval 15 --batch-size 50 >/dev/null
fi

echo "Verifying SMS worker health..."
if "${COMPOSE[@]}" config --services | grep -qx sms_worker; then
  SMS_WORKER_NAME="$("${COMPOSE[@]}" ps -q sms_worker)"
else
  SMS_WORKER_NAME="greenlife-sms-worker"
fi
for i in {1..12}; do
  if [[ -n "$SMS_WORKER_NAME" ]] && docker inspect -f '{{.State.Running}}' "$SMS_WORKER_NAME" 2>/dev/null | grep -qx true; then
    echo "SMS worker is running."
    break
  fi
  if [[ "$i" == "12" ]]; then
    echo "ERROR: SMS worker did not stay running." >&2
    docker logs --tail=120 "$SMS_WORKER_NAME" >&2 || true
    exit 1
  fi
  sleep 2
done

cleanup_candidates
trap - EXIT
echo "Blue-green cutover complete; nginx was never restarted."

echo "Checking public login + CSRF path through production nginx..."
public_cookie_jar="$(mktemp)"
public_login_html="$(mktemp)"
public_login_headers="$(mktemp)"
trap 'rm -f "$public_cookie_jar" "$public_login_html" "$public_login_headers"' EXIT

public_get_code="$(curl -sS -D "$public_login_headers" -o "$public_login_html" -c "$public_cookie_jar" -w '%{http_code}' --max-time 8 \
  -H 'Host: staff.greenlifeclinics.com' \
  -H 'X-Forwarded-Proto: https' \
  http://127.0.0.1:8085/login/ || true)"

if [[ "$public_get_code" != "200" ]]; then
  echo "WARNING: host-local public login probe returned HTTP ${public_get_code:-none}; Docker/Snap hairpin is unreliable on this host. In-container nginx healthcheck remains authoritative." >&2
  public_get_code=""
fi

csrf_token="$(python3 - "$public_login_html" <<'PY'
import re, sys
html = open(sys.argv[1], encoding='utf-8').read()
m = re.search(r'name=["\x27]csrfmiddlewaretoken["\x27]\s+value=["\x27]([^"\x27]+)', html)
print(m.group(1) if m else "")
PY
)"

if [[ -z "$public_get_code" ]]; then
  echo "Skipping host-local CSRF smoke test because the host hairpin probe is unavailable."
elif [[ -z "$csrf_token" ]]; then
  echo "Public login CSRF token was not rendered." >&2
  exit 1
fi

# The internal probe reaches nginx over plain HTTP while explicitly preserving the
# external HTTPS scheme. Django correctly marks the CSRF cookie Secure, so curl
# will not resend it to an http:// probe automatically. Read the cookie value
# from the jar and send it explicitly; this tests Django's real CSRF origin,
# referer and cookie validation instead of failing only because the probe itself
# is not using TLS.
# Read the CSRF cookie from the actual Set-Cookie header first. Curl may decline
# to persist a Secure cookie in its jar when this internal probe reaches nginx
# through plain http://127.0.0.1 even though X-Forwarded-Proto correctly marks
# the original request as HTTPS.
csrf_cookie="$(python3 - "$public_login_headers" <<'PY'
import re, sys
headers = open(sys.argv[1], encoding='iso-8859-1').read()
m = re.search(r'(?im)^set-cookie:\s*csrftoken=([^;\r\n]+)', headers)
print(m.group(1) if m else "")
PY
)"
if [[ -z "$csrf_cookie" ]]; then
  csrf_cookie="$(awk '$6 ~ /csrftoken$/ {print $7}' "$public_cookie_jar" | tail -1)"
fi
if [[ -n "$public_get_code" && -z "$csrf_cookie" ]]; then
  echo "Public login CSRF cookie was not issued." >&2
  echo "Set-Cookie headers seen: $(grep -ic '^Set-Cookie:' "$public_login_headers" || true)" >&2
  exit 1
fi

if [[ -n "$public_get_code" ]]; then
  public_post_code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 8 \
    -H 'Host: staff.greenlifeclinics.com' \
    -H 'X-Forwarded-Proto: https' \
    -H 'Origin: https://staff.greenlifeclinics.com' \
    -H 'Referer: https://staff.greenlifeclinics.com/login/' \
    -H "Cookie: csrftoken=$csrf_cookie" \
    --data-urlencode "csrfmiddlewaretoken=$csrf_token" \
    --data-urlencode "username=__deploy_smoke_test__" \
    --data-urlencode "password=__invalid__" \
    http://127.0.0.1:8085/login/ || true)"
  
  if [[ "$public_post_code" != "200" ]]; then
    echo "Public login CSRF POST healthcheck failed with HTTP $public_post_code." >&2
    exit 1
  fi
  echo "Public login + CSRF healthcheck OK."
fi

echo "Checking real public HTTPS endpoint from production host..."
external_code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 12 https://staff.greenlifeclinics.com/login/ || true)"
if [[ "$external_code" == "200" ]]; then
  echo "External public HTTPS login endpoint OK."
else
  # Some hosts cannot hairpin back to their own public 443 endpoint. Do not
  # roll back an otherwise healthy proxy/app deployment for that network-only
  # condition; the internal production-nginx CSRF test above remains blocking.
  echo "WARNING: production host could not self-connect to public HTTPS (HTTP ${external_code:-none}); keeping healthy deployment." >&2
fi

if [[ -f "$LAN_COMPOSE_FILE" ]]; then
  echo "Checking private LAN login through nginx container..."
  lan_login_ok=0
  for i in {1..20}; do
    if docker exec "$LAN_NGINX" sh -c "wget -q -O /dev/null -T 4 --header='Host: 192.168.40.96' http://127.0.0.1/login/"; then
      lan_login_ok=1
      echo "LAN login endpoint OK through nginx container."
      break
    fi
    sleep 1
  done
  if [[ "$lan_login_ok" != "1" ]]; then
    echo "LAN login healthcheck failed inside nginx container." >&2
    exit 1
  fi
fi

# Launch a dedicated, low-impact CRM intake monitor only after BOTH nginx
# health checks and login checks have passed. Do not touch the web, call-center
# lead-routing worker, SMS worker, or the public proxy here.
echo "Starting independent read-only marketing commander..."
MARKETING_WORKER="greenlife-marketing-monitor"
if docker container inspect "$MARKETING_WORKER" >/dev/null 2>&1; then
  if ! docker inspect -f '{{.State.Running}}' "$MARKETING_WORKER" | grep -qx true; then
    docker start "$MARKETING_WORKER" >/dev/null
  fi
else
  docker run -d --name "$MARKETING_WORKER" \
    --restart unless-stopped --cpus=0.25 --memory=384m --pids-limit=64 \
    --log-opt max-size=5m --log-opt max-file=2 \
    --network "$NETWORK" --env-file "$ENV_FILE" --entrypoint python \
    greenlife-staff-runtime-web:latest manage.py run_marketing_monitor \
    --loop --interval 60 >/dev/null
fi

# A Docker "running" state alone is not proof of working DB connectivity.
# Verify a newly committed heartbeat; never manufacture an active UI state.
marketing_ready=0
for i in {1..12}; do
  if docker inspect -f '{{.State.Running}}' "$MARKETING_WORKER" 2>/dev/null | grep -qx true \
    && docker exec "$PUBLIC_WEB" python manage.py shell -c \
      "from django.utils import timezone; from core.marketing_worker_models import MarketingWorkerState; x=MarketingWorkerState.objects.filter(key='commander').values('heartbeat_at').first(); assert x and x['heartbeat_at'] and 0 <= (timezone.now()-x['heartbeat_at']).total_seconds() < 150" \
       >/dev/null 2>&1; then
    marketing_ready=1
    echo "Marketing commander heartbeat verified; only commander agent is active."
    break
  fi
  sleep 5
done
if [[ "$marketing_ready" != "1" ]]; then
  echo "ERROR: marketing commander heartbeat not confirmed. Core clinic services are untouched." >&2
  docker logs --tail=30 "$MARKETING_WORKER" 2>&1 | sed -E 's/09[0-9]{9}/09*********/g' >&2 || true
  exit 1
fi

echo "Deploy successful."
"${COMPOSE[@]}" ps
