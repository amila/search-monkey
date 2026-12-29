# shellcheck shell=sh disable=SC2154
# The commands of ./monkey for Docker on this machine. It reads this file; do not run it by itself.

compose() { docker compose --progress quiet -f "$deploy/compose.yaml" "$@"; }
env_of() { sed -n "s/^$1=//p" "$deploy/.env" | tail -n 1; }
set_env() { # in deploy/.env, whether it is there or not
  new=$(mktemp "$deploy/.env.XXXXXX")
  grep -v "^$1=" "$deploy/.env" > "$new" || :
  printf '%s=%s\n' "$1" "$2" >> "$new"
  mv "$new" "$deploy/.env"
}
running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2> /dev/null)" = true ]; }
agent_containers() { docker ps "$@" --filter label=search-monkey.agent --format '{{.Names}}'; }
connector_containers() { docker ps "$@" --filter label=search-monkey.connector --format '{{.Names}}'; }

find_docker() {
  if ! command -v docker > /dev/null 2>&1; then
    [ "$(uname -s)" = Linux ] && [ "$command" = up ] ||
      fail "Docker is not here. Install Docker Desktop (docker.com), OrbStack or Colima, start it, and run this again."
    sure "Docker is not here. Install it with Docker's own script, from get.docker.com? This needs sudo." ||
      fail "Install Docker 28 or later (docs.docker.com/engine/install), and run this again."
    need curl "curl is needed to fetch Docker."
    script=$(mktemp)
    curl -fsSL https://get.docker.com -o "$script" || { rm -f "$script"; fail "Docker's script could not be fetched."; }
    if [ "$(id -u)" = 0 ]; then sh "$script"; else sudo sh "$script"; fi || { rm -f "$script"; fail "Docker was not installed."; }
    rm -f "$script"
  fi
  if ! problem=$(docker info 2>&1 > /dev/null); then
    case $problem in
      *"permission denied"*) fail "You may not use Docker yet. Run this, sign out of this machine and in again, and repeat:
  sudo usermod -aG docker $(id -un)
Whoever may use Docker controls the whole machine." ;;
    esac
    if command -v colima > /dev/null 2>&1; then
      fail "Docker is not running. Start it, and run this again:  colima start --cpu 4 --memory 4"
    fi
    fail "Docker is not running. Start it, and run this again."
  fi
  compose version > /dev/null 2>&1 || fail "Docker Compose is missing. See docs.docker.com/compose/install"
}

check_docker() {
  version=$(docker version -f '{{.Server.Version}}')
  major=${version%%.*}
  case $major in ''|*[!0-9]*) major=0 ;; esac
  [ "$major" -ge 28 ] || fail "Docker $version is too old. Search Monkey needs 28 or later."
  case $(docker info -f '{{.SecurityOptions}}') in
    *rootless*) fail "Docker runs without root here, and Search Monkey does not work with that yet." ;;
  esac
  if [ ! -s "$deploy/secrets/master_key" ] && docker volume inspect monkey-control > /dev/null 2>&1; then
    fail "Search Monkey is on this machine already, but this folder does not have its key.
Run this in the folder that you used before, or copy deploy/.env and deploy/secrets from there.
Without them, stored provider keys and passwords cannot be read."
  fi
}

up() {
  find_docker
  check_docker
  first=1
  ! docker volume inspect monkey-control > /dev/null 2>&1 || first=
  if [ -n "$url" ]; then "$deploy/setup.sh" "$url"; else "$deploy/setup.sh"; fi > /dev/null
  address=$(env_of PUBLIC_URL)

  if [ -n "$with_ollama" ]; then
    use_profile ollama
    ollama_url=${ollama_url:-http://ollama:11434}
    memory=$(docker info -f '{{.MemTotal}}')
    [ "$memory" -ge 9000000000 ] || [ "$model" != qwen3.5:9b ] ||
      say "Docker has $((memory / 1000000000)) GB of memory here, and $model needs about 8 for itself. Try a smaller one with --model."
  fi
  if [ -n "$ollama_url" ]; then
    set_env OLLAMA_URL "$ollama_url"
    [ -n "$first" ] || say "Search Monkey was started before, so set the address of Ollama under Model providers: $ollama_url"
  fi
  choose_accounts

  if [ -n "$build" ]; then
    say "Building Search Monkey. The first time takes a few minutes."
    compose build --quiet control connectors || fail "It could not be built. The reason is above."
  fi
  choose_converter
  say "Starting it."
  compose up -d --no-build --quiet-pull ||
    fail "It could not be started. If a port is taken, choose another: ./monkey up --url http://localhost:8500"
  remember
  wait_for_it
  [ "$(env_of KEYCLOAK_URL)" = "" ] || set_up_accounts
  if [ -n "$with_ollama" ]; then
    say "Fetching the model $model. This can take a while."
    if [ -t 2 ]; then
      docker exec monkey-ollama ollama pull "$model" > /dev/null || fail "The model could not be fetched. The reason is above."
    else # its progress is for people
      problem=$(docker exec monkey-ollama ollama pull "$model" 2>&1) || fail "The model could not be fetched: $(printf %s "$problem" | tail -n 1)"
    fi
  fi

  say ""
  say "Search Monkey runs at $address"
  docker exec monkey-control python -m search_monkey.control.reachable || :
  if [ -n "$first" ]; then
    say ""
    say "Keep a copy of deploy/secrets/master_key somewhere safe. Without it, stored keys and passwords are lost."
  fi
  if [ -z "$first$new_accounts" ] && [ -n "$(env_of KEYCLOAK_URL)" ]; then
    say "If nobody can sign in, this makes a link for an administrator: ./monkey sign-in"
  else
    say ""
    say "Open this to sign in. It works once, for ten minutes; ./monkey sign-in makes another:"
    link
    [ -z "$(env_of KEYCLOAK_URL)" ] || say "Then add yourself and others under People."
  fi
}

use_profile() { # adds a part of compose.yaml, or takes it out with "" as the second word
  others=$(env_of COMPOSE_PROFILES | tr , '\n' | grep -vx "$1" | paste -s -d , - || :)
  if [ $# -gt 1 ]; then set_env COMPOSE_PROFILES "$others"; else set_env COMPOSE_PROFILES "${others:+$others,}$1"; fi
}

choose_converter() { # what converts documents to Markdown. Once it was asked for, each "up" keeps it in step
  [ -z "$converter" ] || set_env CONVERTER "$converter"
  if [ "$(env_of CONVERTER)" != yes ]; then
    [ -z "$converter" ] || docker image rm "$(compose --profile build config --images converter)" > /dev/null 2>&1 || :
  elif [ -n "$build" ]; then
    say "Building what converts documents to Markdown. The first time fetches a few GB, and can take a while."
    compose build --quiet converter || fail "It could not be built. The reason is above. To go on without it: ./monkey up --no-converter"
  fi
}

choose_accounts() {
  new_accounts=
  old=$(env_of OIDC_ISSUER)
  if [ "$accounts" = no ]; then
    set_env KEYCLOAK_URL ""
    use_profile accounts ""
    compose --profile accounts rm --stop --force keycloak keycloak-db > /dev/null 2>&1 || :
  elif [ "$accounts" = yes ] || ! grep -q '^KEYCLOAK_URL=' "$deploy/.env"; then
    replace_service "$old"
    set_env KEYCLOAK_URL http://keycloak:8080/keycloak
    use_profile accounts
    new_accounts=1
  fi
  if grep -q '^OIDC_' "$deploy/.env"; then
    new=$(mktemp "$deploy/.env.XXXXXX")
    grep -v '^OIDC_' "$deploy/.env" > "$new"
    mv "$new" "$deploy/.env"
  fi
}

set_up_accounts() {
  say "Preparing accounts. The first time takes a minute or two."
  docker exec -i monkey-control python -m search_monkey.control.set_up_accounts < "$deploy/secrets/keycloak_admin" ||
    fail "Search Monkey runs, but accounts do not work yet. The reason is above. ./monkey sign-in still lets you in."
}

keycloak_console() {
  find_docker
  running monkey-keycloak || fail "Keycloak is not running. ./monkey up starts it, unless it was told --no-accounts."
  say "Open http://localhost:8480/keycloak/admin/ and sign in as admin. The password is in deploy/secrets/keycloak_admin"
  say "People and groups are easier to manage in Search Monkey. It is open for as long as this runs. Ctrl-C ends it."
  image=$(docker inspect -f '{{.Config.Image}}' "$(compose ps -q caddy)")
  docker run --rm -i --init --network search-monkey_accounts -p 127.0.0.1:8480:8480 --read-only --tmpfs /config --tmpfs /data \
    --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges "$image" \
    caddy reverse-proxy --from http://localhost:8480 --to keycloak:8080 > /dev/null 2>&1
}

backup() { find_docker; must_run; "$deploy/backup.sh" "$folder"; }

restore() {
  find_docker
  [ -f "$folder/state.tar" ] || fail "There is no backup in $folder"
  say "This puts back $folder, and deletes the monkeys, documents and accounts that are here now."
  typed "replace everything"
  "$deploy/restore.sh" --replace "$folder"
}

wait_for_it() {
  tries=0
  until docker exec monkey-control python -c \
    'import urllib.request as u; u.urlopen("http://127.0.0.1:8000/health", timeout=3)' > /dev/null 2>&1; do
    tries=$((tries + 1))
    if [ $tries -ge 40 ]; then
      docker logs --tail 15 monkey-control >&2 || :
      fail "The control plane does not answer. Its last words are above."
    fi
    sleep 1
  done
}

link() { docker exec monkey-control python -m search_monkey.control.sign_in_link; }

must_run() { running monkey-control || fail "Search Monkey is not running. Start it with: ./monkey up"; }

sign_in() { find_docker; must_run; link; }

status() {
  find_docker
  say "On this machine, with Docker"
  { docker ps -a --format '{{.Names}}\t{{.Status}}' --filter label=com.docker.compose.project=search-monkey
    docker ps -a --format '{{.Names}}\t{{.Status}}' --filter label=search-monkey.agent; } | grep -v vault-folder | sort -u
  must_run
  say ""
  say "Address: $(docker exec monkey-control printenv PUBLIC_URL)"
  docker exec monkey-control python -m search_monkey.control.reachable
}

logs() { find_docker; docker logs --tail 200 -f "monkey-$part"; }

down() {
  find_docker
  # First, so that the control plane does not start the agents again.
  compose stop
  for name in $(agent_containers; connector_containers); do docker stop "$name" > /dev/null; done
  say "Stopped. Everything is kept, and ./monkey up starts it again."
}

uninstall() {
  find_docker
  say "This deletes all monkeys on this machine, with their documents, questions, settings, accounts and API tokens:"
  agent_containers -a | sed 's/^/  /'
  say "It cannot be undone. ./monkey backup makes a copy first."
  typed "delete everything"
  [ -f "$deploy/.env" ] || "$deploy/setup.sh" > /dev/null
  compose stop
  for name in $(agent_containers -a; connector_containers -a); do docker rm -f "$name" > /dev/null; done
  COMPOSE_PROFILES=ollama,accounts compose down --volumes
  for kind in volume=search-monkey.share network=search-monkey.agent network=search-monkey.connector; do
    for name in $(docker "${kind%%=*}" ls -q --filter "label=${kind#*=}"); do docker "${kind%%=*}" rm "$name" > /dev/null; done
  done
  rm -f "$target_file"
  say "Deleted. deploy/.env and deploy/secrets are still here, for backups that need them."
}
