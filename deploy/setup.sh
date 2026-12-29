#!/bin/sh
# Prepares deploy/ for the first start; ./monkey up runs it. Safe to run again: it never replaces a key,
# and changes the address only if you give one.
#   deploy/setup.sh                              for this machine, at http://localhost:8400
#   deploy/setup.sh https://monkeys.example.com  for a server; Caddy gets the certificate
set -eu
cd "$(dirname "$0")"
umask 077
url=${1:-http://localhost:8400}

# Makes a secret, if there is none. None of the containers is you or root, and they must be able to read it. The folder
# itself stays closed to other users of this machine. It gets its name last, so that no container finds it half done.
secret() { # name, how to make it
  name=$1; shift
  if [ ! -s "secrets/$name" ]; then
    "$@" > "secrets/.$name"
    chmod 644 "secrets/.$name"
    mv "secrets/.$name" "secrets/$name"
    [ "$name" != master_key ] || echo "Made secrets/master_key. Keep a copy somewhere safe."
  fi
  chmod 644 "secrets/$name"
}
fernet_key() { openssl rand -base64 32 | tr '+/' '-_'; } # 32 random bytes, written as Fernet wants them

mkdir -p secrets
secret master_key fernet_key # without it, the stored keys cannot be read
. ./keys.sh
for name in vault_key vault_password; do # these follow from the master key, so they change if someone puts back another one
  vault_secret "$name" < secrets/master_key > "secrets/.$name"
  chmod 644 "secrets/.$name"
  if cmp -s "secrets/.$name" "secrets/$name"; then rm "secrets/.$name"; else mv "secrets/.$name" "secrets/$name"; fi
done
chmod -R a+rX vault # nothing secret; the vault runs as another user, who may not read what a strict umask made
# For Keycloak: what the control plane says to it, its own administrator, and its database.
for each in keycloak_client_secret keycloak_admin keycloak_db; do secret "$each" openssl rand -hex 32; done

case $url in
  https://*) listen=0.0.0.0 http=80 https=443 ;;
  http://localhost:*) listen=127.0.0.1 http=${url##*:} https=8443 ;;
  *) echo "Give an https:// address, or http://localhost:PORT" >&2; exit 2 ;;
esac
if [ -e .env ] && [ $# -gt 0 ]; then
  new=$(mktemp .env.XXXXXX)
  grep -Ev '^(PUBLIC_URL|LISTEN_ON|HTTP_PORT|HTTPS_PORT)=' .env > "$new" || :
  printf 'PUBLIC_URL=%s\nLISTEN_ON=%s\nHTTP_PORT=%s\nHTTPS_PORT=%s\n' "$url" "$listen" "$http" "$https" >> "$new"
  mv "$new" .env
  echo "Changed the address in deploy/.env to $url"
elif [ -e .env ]; then
  echo "deploy/.env is there already, and stays as it is."
else
  cat > .env <<END
PUBLIC_URL=$url
LISTEN_ON=$listen
HTTP_PORT=$http
HTTPS_PORT=$https

# Keycloak, for accounts. Without accounts, both are empty; ./monkey up --no-accounts does that.
KEYCLOAK_URL=http://keycloak:8080/keycloak
COMPOSE_PROFILES=accounts

# Where Ollama is, seen from a container. This is the machine that runs the containers.
OLLAMA_URL=http://host.docker.internal:11434

# A folder of this machine whose folders administrators may make available to agents, to read.
# Not your home folder: whoever may create agents could then read all that is made available.
SERVER_FOLDERS=
END
  echo "Made deploy/.env for $url"
fi
echo "Next: docker compose -f deploy/compose.yaml up -d --build"
