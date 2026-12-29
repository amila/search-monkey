#!/bin/sh
# Puts a backup back, on this machine or a new one.
#   deploy/restore.sh /path/to/backups/monkeys-2026-01-31-120000
#   deploy/restore.sh --replace BACKUP    also deletes the agents that are here now
# On a new machine, first put deploy/.env and deploy/secrets back and build:
#   docker compose -f deploy/compose.yaml build
# secrets/master_key must be the one of that time, or the stored passwords and keys cannot be read.
set -eu
replace=
if [ "${1:-}" = --replace ]; then replace=1; shift; fi
[ $# -eq 1 ] && [ -f "$1/state.tar" ] && [ -f "$1/documents.tar" ] || {
  echo "Say which backup: deploy/restore.sh /path/to/backups/monkeys-..." >&2
  exit 2
}
backup=$(cd "$1" && pwd)
cd "$(dirname "$0")"
for name in state documents; do tar -tf "$backup/$name.tar" > /dev/null; done

docker compose -f compose.yaml create --no-build control > /dev/null  # makes the volumes
image=$(docker inspect -f '{{.Image}}' monkey-control)
inside() {
  docker run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    -v monkey-data:/data -v monkey-control:/control "$image" "$@"
}
if [ -n "$(inside sh -c 'ls -A /data/agents; ls -A /control')" ] && [ -z "$replace" ]; then
  echo "There is something here already. To delete it and use the backup instead, add --replace" >&2
  exit 1
fi

docker compose -f compose.yaml stop control launcher vault
for name in $(docker ps -aq --filter label=search-monkey.agent; docker ps -aq --filter label=search-monkey.connector); do docker rm -f "$name" > /dev/null; done
inside sh -c 'find /data /control -mindepth 1 -delete'
inside tar -C / -xpf - < "$backup/state.tar"
inside tar -C / -xpf - < "$backup/documents.tar"
docker compose -f compose.yaml run --rm --no-deps -T control python -m search_monkey.control.restored
docker compose -f compose.yaml up -d --no-build

if [ -s "$backup/accounts.dump" ] && grep -q '^KEYCLOAK_URL=.' .env; then
  prepare() { docker exec -i monkey-control python -m search_monkey.control.set_up_accounts < secrets/keycloak_admin; }
  in_db() { docker exec -i monkey-keycloak-db "$@"; }
  stop_keycloak() { docker stop monkey-keycloak > /dev/null; }
  start_keycloak() { docker start monkey-keycloak > /dev/null; }
  . ./accounts.sh
  echo "Putting back the accounts."
  prepare
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  cp "$backup/accounts.dump" "$work/accounts"
  restore_accounts "$work/accounts"
  prepare
elif [ -s "$backup/accounts.dump" ]; then
  echo "The backup has accounts, which are not put back: this install is without them. ./monkey up --accounts adds them."
fi
