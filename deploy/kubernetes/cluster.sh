# shellcheck shell=sh disable=SC2154
# The commands of ./monkey for a Kubernetes cluster. It reads this file; do not run it by itself.

here=$deploy/kubernetes
ours=localhost:5000/search-monkey:local # the image in our own registry, as the machines see it
our_connectors=localhost:5000/search-monkey-connectors:local
our_converter=localhost:5000/search-monkey-converter:local
work=$(mktemp -d)
tester='' forward=''
clean() {
  [ -z "$forward" ] || kill "$forward" 2> /dev/null || :
  [ -z "${helper:-}" ] || kubectl delete pod "$helper" -n search-monkey --ignore-not-found --wait=false > /dev/null 2>&1 || :
  [ -z "${stopped:-}" ] || kubectl -n search-monkey scale deployment/control --replicas=1 > /dev/null 2>&1 || :
  [ -z "${restoring:-}" ] || echo "Not everything is back, for the reason above. Once it is solved, run the same command again." >&2
  [ -z "${unfinished:-}" ] || echo "The backup is not complete. Delete $unfinished" >&2
  [ -z "$tester" ] || kubectl delete pod "$tester" -n search-monkey --ignore-not-found --wait=false > /dev/null 2>&1 || :
  rm -rf "$work"
}
trap clean EXIT
trap 'exit 1' INT TERM HUP

accounts_space=search-monkey-accounts
keycloak_url=http://keycloak.$accounts_space.svc.cluster.local:8080/keycloak
accounts_in() { kubectl -n "$accounts_space" "$@"; }
monkey() { kubectl -n search-monkey "$@"; }
exists() { kubectl get "$@" > /dev/null 2>&1; }
setting() { monkey get configmap control -o "jsonpath={.data.$1}" 2> /dev/null || :; }

choose_cluster() {
  need kubectl "kubectl is needed: kubernetes.io/docs/tasks/tools"
  known=$(saved context)
  if [ -z "$kube_context" ] && [ "$(saved place)" = kubernetes ]; then
    kube_context=$known
    kept=$(saved kubeconfig)
    [ -z "$kept" ] || export KUBECONFIG="$kept"
  fi
  kube_context=${kube_context:-$(kubectl config current-context 2> /dev/null || :)}
  [ -n "$kube_context" ] || fail "kubectl knows no cluster. Set KUBECONFIG to the file for yours, or choose with --context."
  kube_files=${KUBECONFIG:-}
  # From here on, a copy with this cluster alone, so that nothing goes to another one if you switch meanwhile.
  kubectl config view --raw --minify --flatten --context "$kube_context" > "$work/config" 2> /dev/null ||
    fail "kubectl knows no cluster called $kube_context. It knows:
$(kubectl config get-contexts -o name)"
  export KUBECONFIG="$work/config"
  server=$(kubectl config view -o 'jsonpath={.clusters[0].cluster.server}')
  kubectl get --raw /version > /dev/null 2> "$work/problem" ||
    fail "The cluster $kube_context at $server does not answer: $(tail -n 1 "$work/problem")"
}

# --- up

check_cluster() {
  for what in "create namespaces" "create roles.rbac.authorization.k8s.io -n search-monkey" \
              "create networkpolicies.networking.k8s.io -n search-monkey"; do
    # shellcheck disable=SC2086
    kubectl auth can-i $what > /dev/null 2>&1 || fail "You may not $what in this cluster. Ask whoever runs it."
  done
  if [ -z "$storage_class" ] && ! exists pvc data -n search-monkey; then
    kubectl get storageclass -o 'jsonpath={range .items[*]}{.metadata.annotations}{"\n"}{end}' | grep -q 'is-default-class":"true"' ||
      fail "The cluster has no default for storage. Choose one with --storage-class:
$(kubectl get storageclass -o name)"
  fi
  if exists pvc control -n search-monkey && ! exists secret control -n search-monkey; then
    fail "Search Monkey's data is in this cluster, but not its key. Put the key back first:
  kubectl -n search-monkey create secret generic control --from-file=master_key=FILE"
  fi
  # Someone else's things may have the same names.
  if exists namespace registry && ! exists networkpolicy registry -n registry && [ "$image" = "$ours" ]; then
    fail "This cluster has a namespace \"registry\" that is not Search Monkey's. Use a registry of your own, with --push or --image."
  fi
}

choose_image() {
  [ -z "$image" ] || [ -z "$push" ] || fail "Use --image or --push, not both."
  if [ -z "$image$push" ]; then
    image=$(monkey get deployment control -o 'jsonpath={.spec.template.spec.containers[0].image}' 2> /dev/null || :)
    [ -n "$image" ] || image=$ours
    [ "$image" = "$ours" ] || say "Using $image again. For a newer one, give --image or --push."
  fi
  whole=$image$push
  case ${whole##*/} in *[:@]*) ;; *) whole=$whole:latest ;; esac
  case $whole in *[!A-Za-z0-9:/@._-]*) fail "This is not the name of an image: $whole" ;; esac
  if [ -n "$push" ]; then
    case $whole in *@*) fail "--push needs a name with a tag, not a digest." ;; esac
    push=$whole
  fi
  image=$whole
  # The images of connectors and of the converter are beside it: registry/name-connectors:tag. A digest is of one image, so it does not count here.
  plain=${whole%%@*}
  case ${plain##*/} in *:*) ;; *) plain=$plain:latest ;; esac
  connectors_image=${plain%:*}-connectors:${plain##*:}
  converter_image=${plain%:*}-converter:${plain##*:}
  converter=${converter:-$(setting CONVERTER)} # as it was the last time
}

# A setting of a volume that is there already cannot change, so it wins over what was asked for.
of_volume() { kubectl -n "$1" get pvc "$2" -o "jsonpath={.spec.$3}" 2> /dev/null || :; }

with_storage() { # namespace, volumes' manifest; gives it with class and size filled in
  class=$(of_volume "$1" "$2" storageClassName)
  class=${class:-$storage_class}
  if [ -n "$class" ]; then sed "s|^  accessModes: \[ReadWriteOnce\]|&\n  storageClassName: $class|" "$3"; else cat "$3"; fi
}

fill_namespace() {
  with_storage search-monkey data "$here/storage.yaml" > "$work/storage.yaml"
  size=$(of_volume search-monkey data resources.requests.storage)
  if [ -n "$size" ] && [ -n "$data_size" ] && [ "$size" != "$data_size" ]; then
    say "The volume for documents is there already, with $size. --data-size does not change it."
  fi
  sed "s|storage: 20Gi|storage: ${size:-${data_size:-20Gi}}|" "$work/storage.yaml" | kubectl apply -f - > /dev/null

  if ! exists secret control -n search-monkey; then
    name=$(printf %s "$kube_context" | tr -c 'A-Za-z0-9.-' '_')
    kept=$deploy/secrets/kubernetes-$name-master_key
    mkdir -p "$deploy/secrets"
    if [ ! -s "$kept" ]; then
      need openssl "openssl is needed to make a key."
      openssl rand -base64 32 | tr '+/' '-_' > "$kept"
    fi
    monkey create secret generic control --from-file=master_key="$kept" > /dev/null
    say "Made the key that protects stored passwords. Keep a copy of this file somewhere safe:
  $kept"
  fi
  # Added, and never replaced: Keycloak and the control plane both have to know it.
  if [ -z "$(monkey get secret control -o 'jsonpath={.data.keycloak_client_secret}' 2> /dev/null || :)" ]; then
    new_password "$work/client"
    monkey create secret generic control --from-file=keycloak_client_secret="$work/client" --dry-run=client -o json > "$work/patch"
    monkey patch secret control --type merge --patch-file "$work/patch" > /dev/null
  fi
  fill_vault

  exists configmap control -n search-monkey ||
    monkey create configmap control --from-literal=PUBLIC_URL=http://localhost:8400 > /dev/null
  set --
  [ -z "$url" ] || set -- "$@" "--from-literal=PUBLIC_URL=$url"
  if [ -n "$with_accounts" ]; then
    set -- "$@" "--from-literal=KEYCLOAK_URL=$keycloak_url"
  else
    set -- "$@" --from-literal=KEYCLOAK_URL=
  fi
  [ -z "$converter" ] || set -- "$@" "--from-literal=CONVERTER=$converter"
  [ -z "$ollama_url" ] || set -- "$@" "--from-literal=OLLAMA_URL=$ollama_url"
  if [ $# -gt 0 ]; then
    monkey create configmap control "$@" --dry-run=client -o json > "$work/patch"
    monkey patch configmap control --type merge --patch-file "$work/patch" > /dev/null
  fi
  if monkey get configmap control -o 'jsonpath={.data}' 2> /dev/null | grep -q '"OIDC_'; then # from before accounts were built in
    monkey patch configmap control --type merge -p '{"data":{"OIDC_ISSUER":null,"OIDC_CLIENT_ID":null,"OIDC_TOOLS_CLIENT_ID":null,"OIDC_USER_CLAIM":null,"OIDC_ROLES_CLAIM":null,"OIDC_GROUPS_CLAIM":null,"OIDC_TOKEN_AUDIENCE":null}}' > /dev/null
  fi
}

fill_vault() { # its two secrets, which follow from the master key, and its settings
  . "$deploy/keys.sh"
  need openssl "openssl is needed to make passwords."
  monkey get secret control -o 'jsonpath={.data.master_key}' | openssl base64 -d -A > "$work/master"
  [ -s "$work/master" ] || fail "The master key could not be read from the secret \"control\" in search-monkey. You need the right to read it."
  for name in vault_key vault_password; do
    vault_secret "$name" < "$work/master" > "$work/$name"
    [ "$(monkey get secret control -o "jsonpath={.data.$name}" 2> /dev/null || :)" != "$(openssl base64 -A < "$work/$name")" ] || continue
    monkey create secret generic control --from-file="$name=$work/$name" --dry-run=client -o json > "$work/patch"
    monkey patch secret control --type merge --patch-file "$work/patch" > /dev/null
  done
  monkey create configmap vault --from-file="$deploy/vault/openbao.hcl" --from-file="$deploy/vault/start.sh" --dry-run=client -o yaml |
    kubectl apply -f - > /dev/null
}

new_password() { # into a file, so that it is in no list of processes
  need openssl "openssl is needed to make passwords."
  openssl rand -hex 32 | tr -d '\n' > "$1"
}

choose_accounts() {
  with_accounts=1 new_accounts=
  if [ "$accounts" = no ]; then
    with_accounts=
  elif exists configmap control -n search-monkey; then
    if monkey get configmap control -o 'jsonpath={.data}' | grep -q '"KEYCLOAK_URL"'; then
      [ -n "$accounts$(setting KEYCLOAK_URL)" ] || with_accounts=
    else
      replace_service "$(setting OIDC_ISSUER)"
    fi
    [ -z "$with_accounts" ] || [ -n "$(setting KEYCLOAK_URL)" ] || new_accounts=1
  fi
  if exists pvc accounts -n "$accounts_space" && ! exists secret keycloak -n "$accounts_space"; then
    fail "The accounts are in this cluster, but not their passwords: the secret \"keycloak\" in $accounts_space. Put it back first."
  fi
}

start_keycloak() { # and its database
  if [ -z "$with_accounts" ]; then
    ! exists deployment keycloak -n "$accounts_space" || accounts_in scale deployment/keycloak deployment/database --replicas=0 > /dev/null
    return 0
  fi
  exists namespace "$accounts_space" || kubectl create namespace "$accounts_space" > /dev/null
  if ! exists secret keycloak -n "$accounts_space"; then
    new_password "$work/db"
    new_password "$work/admin"
    accounts_in create secret generic keycloak --from-file=db="$work/db" --from-file=admin="$work/admin" > /dev/null
  fi
  theme=$deploy/keycloak/theme/login
  accounts_in create configmap theme --from-file="$theme/theme.properties" --from-file="$theme/resources/css/monkey.css" \
    --from-file="$theme/resources/img/monkey.png" --from-file="$theme/resources/fonts/atkinson.woff2" \
    --from-file="$theme/resources/fonts/bricolage.woff2" --dry-run=client -o yaml | kubectl apply -f - > /dev/null
  address=${url:-$(setting PUBLIC_URL)}
  with_storage "$accounts_space" accounts "$here/keycloak.yaml" | sed "s|PUBLIC_URL/keycloak|${address:-http://localhost:8400}/keycloak|" |
    kubectl apply -f - > /dev/null 2> "$work/problem" || fail "$(cat "$work/problem")"
}

set_up_accounts() {
  [ -n "$with_accounts" ] || return 0
  say "Preparing accounts. The first time takes a few minutes."
  accounts_in rollout status deployment/keycloak --timeout=600s > /dev/null || {
    accounts_in get pods >&2 || :
    accounts_in logs deployment/keycloak --tail=15 >&2 || :
    fail "Search Monkey runs, but Keycloak does not start. The reason should be above. ./monkey sign-in still lets you in."
  }
  accounts_in get secret keycloak -o 'jsonpath={.data.admin}' | openssl base64 -d -A |
    monkey exec -i deployment/control -c control -- python -m search_monkey.control.set_up_accounts ||
    fail "Search Monkey runs, but accounts do not work yet. The reason is above. ./monkey sign-in still lets you in."
}

make_image() {
  if [ "$image" = "$ours" ]; then
    with_storage registry registry "$here/registry.yaml" | kubectl apply -f - > /dev/null
    kubectl -n registry rollout status deployment/registry --timeout=180s > /dev/null || {
      kubectl -n registry get pods,events >&2 || :
      fail "The image registry does not start. If port 5000 is taken on the machines, use your own registry with --push."
    }
    [ -n "$build" ] || return 0
    say "Building Search Monkey in the cluster. This takes a few minutes."
    [ "$converter" != yes ] || say "With what converts documents to Markdown, the first time can take half an hour."
    WITH_CONVERTER=$converter "$here/build.sh" > "$work/build" 2>&1 || {
      tail -n 25 "$work/build" >&2
      fail "It could not be built. The reason is above. If the cluster does not allow this, use --push."
    }
  elif [ -n "$push" ] && [ -n "$build" ]; then
    need docker "--push builds with Docker, and it is not here."
    platforms=$(kubectl get nodes -o 'jsonpath={range .items[*]}linux/{.status.nodeInfo.architecture}{"\n"}{end}' | sort -u | paste -s -d , -)
    say "Building Search Monkey for $platforms, and pushing it to $push and $connectors_image."
    docker buildx build --quiet --platform "$platforms" -f "$deploy/Dockerfile" -t "$push" --push "$root" > /dev/null ||
      fail "It could not be built or pushed. The reason is above. Sign in to the registry with: docker login"
    docker buildx build --quiet --platform "$platforms" -f "$deploy/connectors/Dockerfile" -t "$connectors_image" --push "$root" > /dev/null ||
      fail "The image for connectors could not be built or pushed to $connectors_image. The reason is above."
    [ "$converter" != yes ] ||
      docker buildx build --quiet --platform "$platforms" -f "$deploy/converter/Dockerfile" -t "$converter_image" --push "$root" > /dev/null ||
      fail "The image that converts to Markdown could not be built or pushed to $converter_image. The reason is above."
  fi
}

use_pull_secret() {
  exists secret "$pull_secret" -n search-monkey || fail "There is no secret \"$pull_secret\" in the namespace search-monkey. Make it with:
  kubectl -n search-monkey create secret docker-registry $pull_secret --docker-server=... --docker-username=... --docker-password=..."
  # default is the account of the agents.
  for account in default launcher; do
    monkey patch serviceaccount "$account" -p "{\"imagePullSecrets\":[{\"name\":\"$pull_secret\"}]}" > /dev/null
  done
}

start_control() {
  restart=
  ! exists deployment control -n search-monkey || restart=1
  if [ "$image" = "$ours" ]; then
    converter_image=$our_converter
    cat "$here/control.yaml"
  else
    sed -e '/# only with our own registry/d' -e "s|$ours|$image|" -e "s|$our_connectors|$connectors_image|" "$here/control.yaml"
  fi > "$work/all.yaml"
  [ "$converter" = yes ] || converter_image=
  sed "s|name: CONVERTER_IMAGE, value: \"\"|name: CONVERTER_IMAGE, value: \"$converter_image\"|" "$work/all.yaml" > "$work/control.yaml"
  # The account first, since it may need the secret to pull with.
  monkey create serviceaccount launcher > /dev/null 2>&1 || :
  [ -z "$pull_secret" ] || use_pull_secret
  kubectl apply -f "$work/control.yaml" > /dev/null 2> "$work/problem" || fail "$(cat "$work/problem")"
  # Neither a new image of the same name nor new settings would restart it.
  [ -z "$restart" ] || monkey rollout restart deployment/control > /dev/null
  say "Starting it."
  monkey rollout status deployment/control --timeout=300s > /dev/null || {
    monkey get pods -l app=control >&2 || :
    monkey get events --field-selector type=Warning -o 'custom-columns=WHY:.message' --sort-by=.lastTimestamp 2> /dev/null | tail -n 5 >&2 || :
    monkey logs deployment/control -c control --tail=15 >&2 || :
    monkey logs deployment/control -c vault --tail=5 >&2 || :
    fail "The control plane does not start. The reason should be above."
  }
}

# Agents must reach nothing but the control plane. A cluster whose network ignores policies would not
# say so, and the agents would be on the open network. So this looks from a pod like theirs.
test_isolation() {
  [ -n "$check_isolation" ] || return 0
  tester=isolation-test-$$
  monkey apply -f - > /dev/null <<END
apiVersion: v1
kind: Pod
metadata: {name: $tester}
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  # Where agents run too: other machines may not have the image.
  affinity:
    podAffinity:
      requiredDuringSchedulingIgnoredDuringExecution:
        - {labelSelector: {matchLabels: {app: control}}, topologyKey: kubernetes.io/hostname}
  securityContext: {runAsNonRoot: true, runAsUser: 10001, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: test
      image: $image
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
      command:
        - python
        - -c
        - |
          import os, socket, sys, time
          for attempt in range(10):  # a policy may take a moment to apply to a new pod
              try:
                  socket.create_connection((os.environ["KUBERNETES_SERVICE_HOST"], 443), timeout=3).close()
              except OSError:
                  print("shut in")
                  sys.exit()
              time.sleep(2)
          print("open")
END
  tries=0
  while :; do
    case $(monkey get pod "$tester" -o 'jsonpath={.status.phase}') in Succeeded|Failed) break ;; esac
    tries=$((tries + 1))
    [ $tries -lt 90 ] || break
    sleep 1
  done
  result=$(monkey logs "$tester" 2> /dev/null || :)
  monkey delete pod "$tester" --wait=false > /dev/null
  tester=
  case $result in
    "shut in") say "Agents are shut in: the cluster enforces network policies." ;;
    open) fail "Search Monkey runs, but this cluster does not enforce network policies. Agents could reach the
internet and everything in the cluster, so do not start any yet. Install a network that enforces policies, such as
Calico or Cilium, and run this again. If you accept the risk, add --skip-isolation-check." ;;
    *) fail "Search Monkey runs, but it could not be tested whether agents are shut in. Run this again,
or go on without the test with --skip-isolation-check." ;;
  esac
}

open_to_people() { # at --url
  [ -n "$url" ] || return 0
  host=${url#*://}
  case $url in
    http://localhost:*)
      monkey delete ingress control control-http --ignore-not-found > /dev/null
      return 0 ;;
  esac
  case $host in *:*) fail "With an ingress, --url cannot have a port: $url" ;; esac
  case $host in
    *[!0-9.]*) ;;
    *) # an IP address, for which there is no certificate that others would check
      exists crd tlsstores.traefik.io || fail "An IP address as --url works only with Traefik, as k3s has it. Use a name."
      mkdir -p "$deploy/secrets"
      exists secret certificate -n search-monkey && [ -s "$deploy/secrets/$host.crt" ] || "$here/certificate.sh" "$host" > /dev/null
      kubectl apply -f "$here/address.yaml" > /dev/null
      say "Browsers warn until they trust the certificate in deploy/secrets/$host.crt"
      return 0 ;;
  esac
  [ -z "$cluster_issuer" ] || tls_secret=${tls_secret:-search-monkey-tls}
  {
    cat <<END
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: control
  namespace: search-monkey
  annotations:
    # Uploads are large and answers slow. Each controller reads its own lines.
    nginx.ingress.kubernetes.io/proxy-body-size: "0"
    nginx.ingress.kubernetes.io/proxy-read-timeout: "900"
    nginx.ingress.kubernetes.io/proxy-buffering: "off"
    nginx.ingress.kubernetes.io/proxy-request-buffering: "off"
    nginx.ingress.kubernetes.io/force-ssl-redirect: "true"
    traefik.ingress.kubernetes.io/router.entrypoints: websecure
    traefik.ingress.kubernetes.io/router.tls: "true"
END
    [ -z "$cluster_issuer" ] || say "    cert-manager.io/cluster-issuer: $cluster_issuer"
    say "spec:"
    [ -z "$ingress_class" ] || say "  ingressClassName: $ingress_class"
    [ -z "$tls_secret" ] || say "  tls: [{hosts: [$host], secretName: $tls_secret}]"
    say "  rules:"
    say "    - host: $host"
    say "      http: {paths: [{path: /, pathType: Prefix, backend: {service: {name: control, port: {name: public}}}}]}"
    say "---"
    say "apiVersion: networking.k8s.io/v1"
    say "kind: NetworkPolicy"
    say "metadata: {name: ingress, namespace: search-monkey}"
    say "spec:"
    say "  podSelector: {matchLabels: {app: control}}"
    say "  policyTypes: [Ingress]"
    say "  ingress:"
    say "    - ports: [{port: 8000}]"
    [ "$ingress_namespace" = any ] ||
      say "      from: [{namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: $ingress_namespace}}}]"
  } > "$work/ingress.yaml"
  kubectl apply -f "$work/ingress.yaml" > /dev/null 2> "$work/problem" || fail "$(cat "$work/problem")"
  [ -n "$tls_secret" ] || say "Without --tls-secret or --cluster-issuer, the ingress controller uses its own certificate."
}

start_ollama() {
  ollama_url=${ollama_url:-http://ollama.search-monkey-ollama.svc.cluster.local:11434}
  with_storage search-monkey-ollama ollama "$here/ollama.yaml" | kubectl apply -f - > /dev/null
}

up() {
  choose_cluster
  choose_image
  if [ "$(saved context)" != "$kube_context" ] || [ "$(saved place)" != kubernetes ]; then
    say "Cluster: $kube_context, at $server, with $(kubectl get nodes --no-headers | wc -l | tr -d ' ') machine(s)"
    sure "Put Search Monkey there?" || fail "Nothing was changed."
  fi
  check_cluster
  choose_accounts
  first=1
  ! exists deployment control -n search-monkey || first=
  [ -z "$with_ollama" ] || start_ollama
  fill_namespace
  remember "$kube_context" "$kube_files"
  start_keycloak # early, since it takes the longest
  make_image
  start_control
  open_to_people
  set_up_accounts
  if [ -n "$with_ollama" ]; then
    say "Starting Ollama, and fetching the model $model. This can take a while."
    kubectl -n search-monkey-ollama rollout status deployment/ollama --timeout=600s > /dev/null || fail "Ollama does not start."
    kubectl -n search-monkey-ollama exec deployment/ollama -- ollama pull "$model" > /dev/null 2> "$work/problem" ||
      fail "The model could not be fetched: $(tail -n 1 "$work/problem")"
  fi
  [ -n "$first" ] || [ -z "$ollama_url" ] ||
    say "Search Monkey was started before, so set the address of Ollama under Model providers: $ollama_url"
  test_isolation
  say ""
  say "Search Monkey runs in $kube_context."
  in_control search_monkey.control.reachable || :
  say ""
  case $(setting PUBLIC_URL) in
    http://localhost:*) say "Open it, and sign in, with: ./monkey sign-in" ;;
    *) say "It is at $(setting PUBLIC_URL). To sign in there as an administrator, once: ./monkey sign-in" ;;
  esac
  if [ -n "$with_accounts" ] && [ -n "$first$new_accounts" ]; then say "Then add yourself and others under People."; fi
}

# --- from then on

in_control() { monkey exec deployment/control -c control -- python -m "$1"; }

sign_in() {
  choose_cluster
  address=$(setting PUBLIC_URL)
  [ -n "$address" ] || fail "Search Monkey is not in the cluster $kube_context. Begin with: ./monkey up kubernetes"
  case $address in
    http://localhost:*)
      port=${address##*:}
      monkey port-forward service/control "$port:8000" > "$work/forward" 2>&1 &
      forward=$!
      tries=0
      until grep -q '^Forwarding' "$work/forward"; do
        tries=$((tries + 1))
        kill -0 "$forward" 2> /dev/null && [ $tries -lt 30 ] ||
          fail "There is no way to it from here: $(tail -n 1 "$work/forward")"
        sleep 1
      done
      in_control search_monkey.control.sign_in_link
      say "It is open for as long as this runs. Ctrl-C ends it."
      wait "$forward" ;;
    *) in_control search_monkey.control.sign_in_link ;;
  esac
}

status() {
  choose_cluster
  say "In the cluster $kube_context, at $server"
  monkey get pods -o wide
  ! exists namespace "$accounts_space" || accounts_in get pods -o wide
  say ""
  say "Address: $(setting PUBLIC_URL)"
  in_control search_monkey.control.reachable
}

logs() {
  choose_cluster
  if [ "$part" = keycloak ]; then accounts_in logs deployment/keycloak --tail=200 -f; else monkey logs deployment/control -c "$part" --tail=200 -f; fi
}

keycloak_console() {
  choose_cluster
  exists deployment keycloak -n "$accounts_space" || fail "Keycloak is not in the cluster $kube_context. ./monkey up --accounts adds it."
  say "Open http://localhost:8480/keycloak/admin/ and sign in as admin. This prints the password:"
  say "  kubectl --context $kube_context -n $accounts_space get secret keycloak -o jsonpath='{.data.admin}' | openssl base64 -d -A"
  say "People and groups are easier to manage in Search Monkey. It is open for as long as this runs. Ctrl-C ends it."
  accounts_in port-forward service/keycloak 8480:8080 > /dev/null
}

# --- backups

helper=''
stop_all() {
  monkey scale deployment/control --replicas=0 > /dev/null
  monkey wait --for=delete pod -l app=control --timeout=90s > /dev/null 2>&1 || :
  monkey delete pod -l search-monkey.agent > /dev/null
  monkey delete pod -l search-monkey.connector > /dev/null
}

start_helper() { # sees the volumes, and has no network. "true" as the first word: only to read
  helper=copy-$$
  image=$(monkey get deployment control -o 'jsonpath={.spec.template.spec.containers[0].image}')
  monkey apply -f - > /dev/null <<END
apiVersion: v1
kind: Pod
metadata: {name: $helper}
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  terminationGracePeriodSeconds: 1
  securityContext: {runAsNonRoot: true, runAsUser: 10001, runAsGroup: 10001, fsGroup: 10001, fsGroupChangePolicy: OnRootMismatch, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: copy
      image: $image
      command: [sleep, "86400"]
      envFrom: [{configMapRef: {name: control}}]
      env:
        - {name: MASTER_KEY_FILE, value: /run/secrets/monkey/master_key}
        - {name: KEYCLOAK_CLIENT_SECRET_FILE, value: /run/secrets/monkey/keycloak_client_secret}
        - {name: VAULT_URL, value: "http://127.0.0.1:8200"} # not there, and not asked: its files are copied as they are
        - {name: VAULT_PASSWORD_FILE, value: /run/secrets/monkey/vault_password}
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
      volumeMounts:
        - {name: data, mountPath: /data, readOnly: $1}
        - {name: control, mountPath: /control, readOnly: $1}
        - {name: secrets, mountPath: /run/secrets/monkey, readOnly: true}
        - {name: tmp, mountPath: /tmp}
  volumes:
    - {name: data, persistentVolumeClaim: {claimName: data}}
    - {name: control, persistentVolumeClaim: {claimName: control}}
    - {name: secrets, secret: {secretName: control}}
    - {name: tmp, emptyDir: {}}
END
  monkey wait --for=condition=Ready "pod/$helper" --timeout=180s > /dev/null || fail "The pod that copies does not start."
}
inside() { monkey exec -i "$helper" -- "$@"; }
in_db() { accounts_in exec -i deployment/database -- "$@"; }
end_helper() { monkey delete pod "$helper" --wait=false > /dev/null; helper=''; }

backup() {
  choose_cluster
  exists deployment control -n search-monkey || fail "Search Monkey is not in the cluster $kube_context."
  mkdir -p "$folder"
  target=$folder/monkeys-$(date +%Y-%m-%d-%H%M%S)
  mkdir "$target"
  say "Search Monkey stops for a moment, so that the copies fit together."
  stopped=1 unfinished=$target
  stop_all
  start_helper true
  inside tar -C / --exclude='data/agents/*/documents' --exclude='data/agents/*/incoming' \
    --exclude='data/connectors/*/kept' --exclude='data/connectors/*/out' --exclude='data/connectors/*/made' --exclude='data/connectors/*/job' -cf - data control > "$target/state.tar"
  monkey scale deployment/control --replicas=1 > /dev/null
  stopped=''
  if [ -n "$(setting KEYCLOAK_URL)" ]; then
    in_db pg_dump -U keycloak -Fc keycloak > "$target/accounts.dump"
    in_db pg_restore -l < "$target/accounts.dump" > /dev/null
  fi
  inside sh -c 'cd / && find data -mindepth 3 -maxdepth 3 \( -path "data/agents/*/documents" -o -path "data/connectors/*/kept" \) -print0 2> /dev/null | tar --null -T - -cf -' > "$target/documents.tar"
  for name in state documents; do tar -tf "$target/$name.tar" > /dev/null; done
  end_helper
  unfinished=''
  monkey rollout status deployment/control --timeout=300s > /dev/null
  say "$target"
  du -sh "$target" | cut -f1
  say "It holds documents, questions and accounts: keep it safe. The key that protects stored passwords is not in it."
  name=$(printf %s "$kube_context" | tr -c 'A-Za-z0-9.-' '_')
  say "Keep that too, but somewhere else. The install that made it has it in deploy/secrets/kubernetes-$name-master_key"
}

restore() {
  choose_cluster
  [ -f "$folder/state.tar" ] && [ -f "$folder/documents.tar" ] || fail "There is no backup in $folder"
  for name in state documents; do tar -tf "$folder/$name.tar" > /dev/null || fail "$folder/$name.tar is damaged."; done
  exists deployment control -n search-monkey || fail "Search Monkey is not in the cluster $kube_context. Begin with: ./monkey up kubernetes"
  say "This puts back $folder in $kube_context, and deletes the monkeys, documents and accounts that are there now."
  say "The master key in the cluster must be the one of that time, or stored keys and passwords cannot be read."
  typed "replace everything"
  restoring=1
  stop_all
  start_helper false
  inside sh -c 'find /data /control -mindepth 1 -delete' < /dev/null
  # Without the volumes themselves (the first part of each name), which belong to root here.
  for name in data control; do inside tar -C "/$name" --strip-components=1 -xpf - "$name" < "$folder/state.tar"; done
  inside tar -C /data --strip-components=1 -xpf - < "$folder/documents.tar"
  inside python -m search_monkey.control.restored < /dev/null
  end_helper
  monkey scale deployment/control --replicas=1 > /dev/null
  monkey rollout status deployment/control --timeout=300s > /dev/null
  if [ -s "$folder/accounts.dump" ] && [ -n "$(setting KEYCLOAK_URL)" ]; then
    say "Putting back the accounts."
    . "$deploy/accounts.sh"
    with_accounts=1
    stop_keycloak() {
      accounts_in scale deployment/keycloak --replicas=0 > /dev/null
      accounts_in wait --for=delete pod -l app=keycloak --timeout=120s > /dev/null 2>&1 || :
    }
    start_keycloak() { accounts_in scale deployment/keycloak --replicas=1 > /dev/null; }
    cp "$folder/accounts.dump" "$work/accounts"
    restore_accounts "$work/accounts"
    set_up_accounts
  elif [ -s "$folder/accounts.dump" ]; then
    say "The backup has accounts, which are not put back: this install is without them. ./monkey up --accounts adds them."
  fi
  restoring=''
  say "Everything is back."
}

down() {
  choose_cluster
  stop_all # the control plane first, so that it does not start the agents again
  ! exists deployment keycloak -n "$accounts_space" ||
    accounts_in scale deployment/keycloak deployment/database --replicas=0 > /dev/null
  ! exists deployment ollama -n search-monkey-ollama ||
    kubectl -n search-monkey-ollama scale deployment/ollama --replicas=0 > /dev/null
  say "Stopped. Everything is kept, and ./monkey up starts it again."
}

uninstall() {
  choose_cluster
  exists namespace search-monkey || fail "Search Monkey is not in the cluster $kube_context."
  spaces=search-monkey
  ! exists namespace search-monkey-ollama || spaces="$spaces search-monkey-ollama"
  ! exists networkpolicy registry -n registry || spaces="$spaces registry"
  ! exists namespace "$accounts_space" || spaces="$spaces $accounts_space"
  say "This deletes all monkeys in the cluster $kube_context, with their documents, questions, settings, accounts and API tokens."
  say "These namespaces go, with everything in them: $spaces"
  say "It cannot be undone."
  typed "delete everything"
  for space in $spaces; do kubectl delete namespace "$space"; done
  rm -f "$target_file"
  say "Deleted. The keys in deploy/secrets are still here, for backups that need them."
}
