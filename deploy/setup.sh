#!/bin/sh
# Prepares deploy/ for the first start; ./monkey up runs it. Safe to run again: it never replaces a key,
# and changes the address only if you give one.
#   deploy/setup.sh                              for this machine, at http://localhost:8400
#   deploy/setup.sh https://monkeys.example.com  for a server; Caddy gets the certificate
set -eu
cd "$(dirname "$0")"
umask 077
url=${1:-http://localhost:8400}

mkdir -p secrets
if [ ! -s secrets/master_key ]; then
  # 32 random bytes, as Fernet wants them. Without this file the stored keys cannot be read.
  openssl rand -base64 32 | tr '+/' '-_' > secrets/master_key
  echo "Made secrets/master_key. Keep a copy somewhere safe."
fi
[ -e secrets/oidc_client_secret ] || : > secrets/oidc_client_secret
# The control plane is user 10001 in its container, and must be able to read these. The folder
# itself stays closed to other users of this machine.
chmod 644 secrets/master_key secrets/oidc_client_secret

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

# From your sign-in service; see docs/deploy/sign-in.md. The client secret goes in secrets/oidc_client_secret.
OIDC_ISSUER=
OIDC_CLIENT_ID=search-monkey
# search-monkey-tools, once that client is there, so that Claude Code and other tools can sign people in.
OIDC_TOOLS_CLIENT_ID=

# Where Ollama is, seen from a container. This is the machine that runs the containers.
OLLAMA_URL=http://host.docker.internal:11434

# A folder of this machine whose folders administrators may make available to agents, to read.
# Not your home folder: whoever may create agents could then read all that is made available.
SERVER_FOLDERS=
END
  echo "Made deploy/.env for $url"
fi
echo "Next: docker compose -f deploy/compose.yaml up -d --build"
