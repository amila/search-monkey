# shellcheck shell=sh disable=SC2154
# The commands of ./monkey for a Kubernetes cluster. It reads this file; do not run it by itself.

here=$deploy/kubernetes
ours=localhost:5000/search-monkey:local # the image in our own registry, as the machines see it
work=$(mktemp -d)
tester='' forward=''
clean() {
  [ -z "$forward" ] || kill "$forward" 2> /dev/null || :
  [ -z "$tester" ] || kubectl delete pod "$tester" -n search-monkey --ignore-not-found --wait=false > /dev/null 2>&1 || :
  rm -rf "$work"
}
trap clean EXIT
trap 'exit 1' INT TERM HUP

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
  kubectl -n search-monkey create secret generic control --from-file=master_key=FILE --from-literal=oidc_client_secret="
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
    : > "$work/empty"
    monkey create secret generic control --from-file=master_key="$kept" \
      --from-file=oidc_client_secret="${secret_file:-$work/empty}" > /dev/null
    say "Made the key that protects stored passwords. Keep a copy of this file somewhere safe:
  $kept"
  elif [ -n "$secret_file" ]; then
    monkey create secret generic control --from-file=oidc_client_secret="$secret_file" --dry-run=client -o json > "$work/patch"
    monkey patch secret control --type merge --patch-file "$work/patch" > /dev/null
  fi

  exists configmap control -n search-monkey ||
    monkey create configmap control --from-literal=PUBLIC_URL=http://localhost:8400 --from-literal=OIDC_CLIENT_ID=search-monkey > /dev/null
  set --
  [ -z "$url" ] || set -- "$@" "--from-literal=PUBLIC_URL=$url"
  [ -z "$issuer" ] || set -- "$@" "--from-literal=OIDC_ISSUER=$issuer"
  [ -z "$client_id" ] || set -- "$@" "--from-literal=OIDC_CLIENT_ID=$client_id"
  [ -z "$tools_client_id" ] || set -- "$@" "--from-literal=OIDC_TOOLS_CLIENT_ID=$tools_client_id"
  [ -z "$ollama_url" ] || set -- "$@" "--from-literal=OLLAMA_URL=$ollama_url"
  if [ $# -gt 0 ]; then
    monkey create configmap control "$@" --dry-run=client -o json > "$work/patch"
    monkey patch configmap control --type merge --patch-file "$work/patch" > /dev/null
  fi
  if [ -n "$(setting OIDC_ISSUER)" ] && [ -z "$(monkey get secret control -o 'jsonpath={.data.oidc_client_secret}')" ]; then
    fail "A sign-in service needs its client secret too: --oidc-secret-file FILE"
  fi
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
    "$here/build.sh" > "$work/build" 2>&1 || {
      tail -n 25 "$work/build" >&2
      fail "It could not be built. The reason is above. If the cluster does not allow this, use --push."
    }
  elif [ -n "$push" ] && [ -n "$build" ]; then
    need docker "--push builds with Docker, and it is not here."
    platforms=$(kubectl get nodes -o 'jsonpath={range .items[*]}linux/{.status.nodeInfo.architecture}{"\n"}{end}' | sort -u | paste -s -d , -)
    say "Building Search Monkey for $platforms, and pushing it to $push."
    docker buildx build --quiet --platform "$platforms" -f "$deploy/Dockerfile" -t "$push" --push "$root" > /dev/null ||
      fail "It could not be built or pushed. The reason is above. Sign in to the registry with: docker login"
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
    cat "$here/control.yaml"
  else
    sed -e '/# only with our own registry/d' -e "s|$ours|$image|" "$here/control.yaml"
  fi > "$work/control.yaml"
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
  first=1
  ! exists deployment control -n search-monkey || first=
  [ -z "$with_ollama" ] || start_ollama
  fill_namespace
  remember "$kube_context" "$kube_files"
  make_image
  start_control
  open_to_people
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
    *) say "It is at $(setting PUBLIC_URL). To sign in without a sign-in service: ./monkey sign-in" ;;
  esac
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
  say ""
  say "Address: $(setting PUBLIC_URL)"
  in_control search_monkey.control.reachable
}

logs() { choose_cluster; monkey logs deployment/control -c "$part" --tail=200 -f; }

down() {
  choose_cluster
  # First, so that the control plane does not start the agents again.
  monkey scale deployment/control --replicas=0 > /dev/null
  monkey wait --for=delete pod -l app=control --timeout=90s > /dev/null 2>&1 || :
  monkey delete pod -l search-monkey.agent > /dev/null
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
  say "This deletes all monkeys in the cluster $kube_context, with their documents, questions, settings and API tokens."
  say "These namespaces go, with everything in them: $spaces"
  say "It cannot be undone."
  [ -t 0 ] || fail "Run this in a terminal, since it asks."
  printf 'Type "delete everything" to go on: '
  read -r answer || answer=
  [ "$answer" = "delete everything" ] || fail "Nothing was deleted."
  for space in $spaces; do kubectl delete namespace "$space"; done
  rm -f "$target_file"
  say "Deleted. The keys in deploy/secrets are still here, for backups that need them."
}
