#!/bin/sh
# Starts OpenBao in its container. The first time, it sets itself up where nobody reaches it yet.
# If it is stopped halfway through that, it cannot go on, so it begins again. Nobody can have saved anything then.
set -eu
umask 077
config=/etc/vault/openbao.hcl

server() { # its address
  printf 'listener "tcp" {\n  address = "%s"\n  tls_disable = true\n}\n' "$1" > /tmp/listener.hcl
}

if [ ! -e /vault/ready ]; then
  rm -rf /vault/data
  mkdir /vault/data
  server 127.0.0.1:8299
  bao server -config="$config" -config=/tmp/listener.hcl &
  setup=$!
  trap 'kill "$setup"; exit 1' TERM INT
  printf '{"role_id": "control", "secret_id": "%s"}' "$(cat /run/secrets/vault_password)" > /tmp/sign-in
  until wget -q -O /dev/null --post-file /tmp/sign-in http://127.0.0.1:8299/v1/auth/approle/login 2> /dev/null; do
    kill -0 "$setup" 2> /dev/null || { echo "OpenBao could not set itself up. The reason is above." >&2; exit 1; }
    sleep 1
  done
  rm /tmp/sign-in
  kill "$setup"
  wait "$setup" || :
  trap - TERM INT
  touch /vault/ready
  sync
fi
server "${LISTEN_ON:-0.0.0.0}:8200"
exec bao server -config="$config" -config=/tmp/listener.hcl
