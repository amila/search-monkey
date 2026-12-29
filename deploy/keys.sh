# shellcheck shell=sh
# The two secrets of OpenBao, vault_key and vault_password. deploy/setup.sh and deploy/kubernetes/cluster.sh read this file.
# They follow from the master key, so that a copy of that one is all that people have to keep.

vault_secret() { # its name, with the master key as input
  { printf 'search-monkey %s ' "$1"; tr -d '\r\n'; } | openssl dgst -sha256 | sed 's/^.*= *//' | tr -d '\n'
}
