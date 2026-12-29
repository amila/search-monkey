#!/bin/sh
# Copies all agents, the control plane's database and the accounts into a new folder. ./monkey backup runs it.
#   deploy/backup.sh /path/to/backups
# Everything stops for a moment while states are copied, so that they fit together. Documents are
# copied after that. The copy holds documents, questions, answers and (hashed) passwords: keep it as safe as those.
# deploy/secrets and deploy/.env are not in it. Keep a copy of them, but somewhere else.
set -eu
umask 077
[ $# -eq 1 ] || { echo "Say where: deploy/backup.sh /path/to/backups" >&2; exit 2; }
image=$(docker inspect -f '{{.Image}}' monkey-control)
target=$1/monkeys-$(date +%Y-%m-%d-%H%M%S)
mkdir -p "$1"
mkdir "$target"

inside() {
  docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    -v monkey-data:/data:ro -v monkey-control:/control:ro "$image" "$@"
}

paused=
resume() {
  for name in $paused; do docker unpause "$name" > /dev/null || echo "Run: docker unpause $name" >&2; done
  paused=
}
unfinished() {
  resume
  echo "The backup is not complete. Delete $target" >&2
}
trap unfinished EXIT
trap 'exit 1' INT TERM HUP

for name in monkey-control monkey-vault $(docker ps --filter label=search-monkey.agent --format '{{.Names}}'); do
  if docker pause "$name" > /dev/null 2>&1; then
    paused="$paused $name"
  elif [ "$(docker inspect -f '{{.State.Running}}' "$name" 2> /dev/null)" = true ]; then
    echo "$name could not be paused" >&2
    exit 1
  fi
done
# Not compressed, to be done sooner.
inside tar -C / --exclude='data/agents/*/documents' --exclude='data/agents/*/incoming' \
  --exclude='data/connectors/*/kept' --exclude='data/connectors/*/out' --exclude='data/connectors/*/made' --exclude='data/connectors/*/job' -cf - data control > "$target/state.tar"
resume
if [ "$(docker inspect -f '{{.State.Running}}' monkey-keycloak-db 2> /dev/null)" = true ]; then
  docker exec monkey-keycloak-db pg_dump -U keycloak -Fc keycloak > "$target/accounts.dump"
  docker exec -i monkey-keycloak-db pg_restore -l < "$target/accounts.dump" > /dev/null
fi
inside sh -c 'cd / && find data -mindepth 3 -maxdepth 3 \( -path "data/agents/*/documents" -o -path "data/connectors/*/kept" \) -print0 | tar --null -T - -cf -' > "$target/documents.tar"
for name in state documents; do tar -tf "$target/$name.tar" > /dev/null; done
trap - EXIT
echo "$target"
du -sh "$target" | cut -f1
