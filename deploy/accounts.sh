# shellcheck shell=sh
# Puts back the accounts of a backup. deploy/restore.sh and deploy/kubernetes/cluster.sh read this file, and say how
# to reach the database (in_db), and how to stop and start Keycloak (stop_keycloak, start_keycloak).

sql() { in_db psql -qAtX -v ON_ERROR_STOP=1 -U keycloak "$@"; }

admin_password="from credential c join user_entity u on u.id = c.user_id join realm r on r.id = u.realm_id
  where r.name = 'master' and u.username = 'admin' and c.type = 'password'"

restore_accounts() { # the dump
  # Keycloak's own administrator keeps the password of this install, which is the one in its secrets. It is hashed.
  sql -d keycloak -c "select format('update credential c set secret_data = %L, credential_data = %L from user_entity u, realm r
    where u.id = c.user_id and r.id = u.realm_id and r.name = ''master'' and u.username = ''admin'' and c.type = ''password''',
    c.secret_data, c.credential_data) $admin_password" < /dev/null > "$1.admin"
  [ -s "$1.admin" ] || { rm -f "$1.admin"; echo "Keycloak was not set up here yet. Run ./monkey up first." >&2; return 1; }
  stop_keycloak
  sql -d postgres -c 'set client_min_messages to warning' -c 'drop database if exists before_restore' -c 'alter database keycloak rename to before_restore' \
    -c 'create database keycloak' < /dev/null
  if in_db pg_restore -U keycloak -d keycloak --no-owner --exit-on-error < "$1" && sql -d keycloak < "$1.admin"; then
    sql -d postgres -c 'drop database before_restore' < /dev/null
    rm -f "$1.admin"
    start_keycloak
  else
    sql -d postgres -c 'drop database keycloak' -c 'alter database before_restore rename to keycloak' < /dev/null
    rm -f "$1.admin"
    start_keycloak
    echo "The accounts in this backup could not be put back, so those from before are still here." >&2
    return 1
  fi
}
