# OpenBao keeps the passwords and keys with which Search Monkey reaches other services. Only the control plane asks it.
# start.sh starts it. At its first start it sets itself up with what is below; at every start it opens itself with vault_key.
# deploy/keys.sh makes both files in /run/secrets from the master key. docs/how/security.md explains it.

storage "raft" {
  path = "/vault/data"
  node_id = "one"
}
api_addr = "http://127.0.0.1:8200"
cluster_addr = "http://127.0.0.1:8201"

seal "static" {
  current_key_id = "1"
  current_key = "file:///run/secrets/vault_key"
}

audit "file" "output" { # who asked for what, with the passwords themselves only as hashes
  options = { file_path = "stdout" }
}

initialize "passwords" {
  request "place" {
    operation = "update"
    path = "sys/mounts/passwords"
    data = { type = "kv", options = { version = "1" } }
  }
  request "rights" {
    operation = "update"
    path = "sys/policies/acl/control"
    data = { policy = "path \"passwords/*\" { capabilities = [\"create\", \"read\", \"update\", \"delete\"] }" }
  }
  request "sign-in" {
    operation = "update"
    path = "sys/auth/approle"
    data = { type = "approle" }
  }
  request "control" {
    operation = "update"
    path = "auth/approle/role/control"
    data = { token_policies = ["control"], token_no_default_policy = true, token_type = "batch", token_ttl = "1h" }
  }
  request "control-name" {
    operation = "update"
    path = "auth/approle/role/control/role-id"
    data = { role_id = "control" }
  }
  request "control-password" {
    operation = "update"
    path = "auth/approle/role/control/custom-secret-id"
    data = { secret_id = { eval_source = "file", eval_type = "string", path = "/run/secrets/vault_password" } }
  }
}
