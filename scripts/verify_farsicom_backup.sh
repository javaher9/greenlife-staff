#!/usr/bin/env bash
# Run manually on the Staff runner after a backed-up deployment. Patient data
# stays on the host in an isolated, disposable Postgres container.
set -Eeuo pipefail
runtime="${DEPLOY_PATH:-/home/ubuntu/greenlife-staff-runtime}"
cd "$runtime"
database=$(docker compose ps -q db)
web=$(docker compose ps -q web)
test -n "$database" && test -n "$web"
db_image=$(docker inspect --format '{{.Image}}' "$database")
app_image=$(docker inspect --format '{{.Image}}' "$web")
dump=$(find "${BACKUP_DIR:-$runtime/backups}" -maxdepth 1 -type f -name 'db_*.dump' -size +0c \
       -printf '%T@ %p\n' | sort -nr | sed -n '1s/^[^ ]* //p')
test -s "$dump"
db_bytes=$(docker exec "$database" sh -c 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "select max(pg_database_size(datname)) from pg_database where not datistemplate"')
free_kb=$(df -Pk "$(docker info --format '{{.DockerRootDir}}')" | awk 'NR==2 {print $4}')
if (( free_kb * 1024 < db_bytes * 2 + 5 * 1024 * 1024 * 1024 )); then
  echo 'Insufficient free disk for an isolated restore.' >&2
  exit 1
fi
restore=$(docker run --pull=never --detach --network none --cpus=1 --log-driver=none \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=postgres -e POSTGRES_DB=pilot_restore "$db_image")
trap 'docker rm -fv "$restore" >/dev/null' EXIT
for _ in {1..60}; do
  if docker exec "$restore" pg_isready -h 127.0.0.1 -U postgres -d pilot_restore >/dev/null; then break; fi
  sleep 1
done
docker exec -i "$restore" pg_restore -h 127.0.0.1 -U postgres -d pilot_restore \
  --exit-on-error --no-owner --no-privileges <"$dump" >/dev/null 2>&1 || {
    echo 'The isolated database restore failed.' >&2
    exit 1
  }
sql() { docker exec "$restore" psql -h 127.0.0.1 -U postgres -d pilot_restore -XAt -v ON_ERROR_STOP=1 -c "$1"; }
counts='select (select count(*) from core_patientprofile), (select count(*) from core_referrallead), (select count(*) from core_financialtransaction), (select count(*) from core_visitappointment), (select count(*) from core_smsmessagelog)'
before=$(sql "$counts")
docker run --rm --pull=never --network "container:$restore" --cpus=1 --entrypoint python \
  -e SECRET_KEY=isolated-restore-only -e POSTGRES_HOST=127.0.0.1 -e POSTGRES_USER=postgres \
  -e POSTGRES_DB=pilot_restore -e POSTGRES_PASSWORD=isolated -e POSTGRES_PORT=5432 \
  "$app_image" manage.py migrate --noinput >/dev/null 2>&1 || {
    echo 'The patient schema could not be applied to the isolated database.' >&2
    exit 1
  }
test "$(sql "$counts")" = "$before"
test "$(sql "select count(*) from information_schema.columns where table_name='core_patientprofile' and column_name in ('case_number','landline','email','farsicom_status')")" = 4
test "$(sql "select count(*) from pg_indexes where tablename='core_patientprofile' and indexname='uniq_farsicom_purchased_crm'")" = 1
echo 'Backup restored. Patient schema, protected row counts and unique purchase identity verified on the isolated copy.'
