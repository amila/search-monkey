#!/bin/sh
# Search Monkey from nothing to running, and what you need from then on. docs/get-started/install.md explains it.
set -eu
root=$(cd "$(dirname "$0")" && pwd)
deploy=$root/deploy target_file=$root/deploy/.target
umask 077

help() {
  cat <<'END'
Search Monkey: the simple way to build knowledge agents

./monkey setup              asks a few questions, then sets it up. Start here
./monkey up                 on this machine, with Docker: http://localhost:8400
./monkey up kubernetes      on your cluster, with kubectl
./monkey sign-in            a link that signs you in once, as an administrator
./monkey status             what runs, and whether the models can be reached
./monkey logs [PART]        the output of the control plane, or of its launcher, vault or keycloak
./monkey backup FOLDER      copies everything into a new folder in it
./monkey restore BACKUP     puts such a copy back, in place of what is there
./monkey keycloak           opens Keycloak's own administration, for rare settings of accounts
./monkey down               stops everything. Nothing is deleted
./monkey uninstall          deletes everything, documents too, after asking

Run "up" again after "git pull" for a new version, or with other options to change them.
All commands go to where "up" went last. --docker or --context NAME chooses another place.

Options of "up", in both places:
  --url URL                 the address people open, such as https://monkeys.example.com
  --with-ollama             also runs Ollama there, and fetches a model
  --model NAME              which one (qwen3.5:9b)
  --ollama-url URL          an Ollama that you have already. Counts at the very first start
  --with-converter          adds the step "Convert to Markdown", for scans. A few GB. --no-converter removes it
  --no-accounts             without Keycloak: only links and API tokens. --accounts adds it again
  --no-build                starts the version that was built last
  --yes                     answers yes to questions, except those about deleting

Options of "up kubernetes":
  --context NAME            the cluster, as kubectl calls it (the current one)
  --image NAME:TAG          an image that is in a registry already
  --push NAME:TAG           builds the image here with Docker, and pushes it to your registry
  --pull-secret NAME        a secret in the namespace search-monkey, for a private registry
  --storage-class NAME      where disks come from (the cluster's default)
  --data-size SIZE          room for documents (20Gi)
  --ingress-class NAME      with --url: which ingress controller to use
  --ingress-namespace NAME  where its pods run (kube-system), or "any"
  --tls-secret NAME         a certificate in the namespace search-monkey
  --cluster-issuer NAME     has cert-manager get the certificate
  --skip-isolation-check    goes on without the test that agents are shut in
END
}

say() { printf '%s\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }
need() { command -v "$1" > /dev/null 2>&1 || fail "$2"; }

sure() { # a question whose answer --yes knows
  [ -z "$yes" ] || return 0
  [ -t 0 ] || fail "$1 Add --yes to agree."
  printf '%s [y/N] ' "$1"
  read -r answer || answer=
  case $answer in [yY]|[yY][eE][sS]) ;; *) return 1 ;; esac
}

typed() { # for what cannot be undone. --yes does not know this one
  [ -t 0 ] || fail "Run this in a terminal, since it asks."
  printf 'Type "%s" to go on: ' "$1"
  read -r answer || answer=
  [ "$answer" = "$1" ] || fail "Nothing was changed."
}

saved() { [ ! -f "$target_file" ] || sed -n "s/^$1=//p" "$target_file"; }

# --- what was asked for

[ $# -gt 0 ] || { help; exit 0; }
command=$1; shift
place='' kube_context='' yes='' build=1 part=control
url='' with_ollama='' model=qwen3.5:9b ollama_url=''
accounts='' converter='' folder=''
image='' push='' pull_secret='' storage_class='' data_size=''
ingress_class='' ingress_namespace=kube-system tls_secret='' cluster_issuer='' check_isolation=1
only_kubernetes=''
while [ $# -gt 0 ]; do
  case $1 in
    kubernetes|k8s) place=kubernetes; shift; continue ;;
    docker|--docker) place=docker; shift; continue ;;
    control|launcher|vault) part=$1; shift; continue ;;
    keycloak) part=$1; shift; continue ;;
    --accounts) accounts=yes; shift; continue ;;
    --no-accounts) accounts=no; shift; continue ;;
    --with-converter) converter=yes; shift; continue ;;
    --no-converter) converter=no; shift; continue ;;
    --yes|-y) yes=1; shift; continue ;;
    --with-ollama) with_ollama=1; shift; continue ;;
    --no-build) build=; shift; continue ;;
    --skip-isolation-check) check_isolation=; only_kubernetes=$1; shift; continue ;;
    --help|-h) help; exit 0 ;;
  esac
  case $command:$1 in backup:--*|restore:--*) ;; backup:*|restore:*) folder=$1; shift; continue ;; esac
  case $1 in --*) ;; *) fail "\"$1\" is not understood. See: ./monkey help" ;; esac
  [ $# -ge 2 ] && [ -n "$2" ] || fail "$1 is not an option, or needs a value. See: ./monkey help"
  case $1 in
    --url) url=${2%/} ;;
    --model) model=$2 ;;
    --ollama-url) ollama_url=${2%/} ;;
    --context) kube_context=$2 place=${place:-kubernetes} ;;
    --image) image=$2 only_kubernetes=$1 ;;
    --push) push=$2 only_kubernetes=$1 ;;
    --pull-secret) pull_secret=$2 only_kubernetes=$1 ;;
    --storage-class) storage_class=$2 only_kubernetes=$1 ;;
    --data-size) data_size=$2 only_kubernetes=$1 ;;
    --ingress-class) ingress_class=$2 only_kubernetes=$1 ;;
    --ingress-namespace) ingress_namespace=$2 only_kubernetes=$1 ;;
    --tls-secret) tls_secret=$2 only_kubernetes=$1 ;;
    --cluster-issuer) cluster_issuer=$2 only_kubernetes=$1 ;;
    *) fail "$1 is not an option. See: ./monkey help" ;;
  esac
  shift 2
done
case $url in *[!A-Za-z0-9:/.-]*) fail "The address has characters that it cannot have: $url" ;; esac
case $url in
  ''|https://*|http://localhost:*) ;;
  *) fail "--url must be like https://monkeys.example.com, or http://localhost:8400" ;;
esac
case $command in backup|restore) [ -n "$folder" ] || fail "Say which folder: ./monkey $command FOLDER" ;; esac

if [ "$command" = setup ]; then
  [ -z "$place$url$with_ollama$ollama_url$kube_context$only_kubernetes$folder" ] || fail "\"./monkey setup\" asks for what it needs: run it without options."
  . "$deploy/guide.sh"
  guide
  command=up
fi
case $command in
  up) place=${place:-$(saved place)}; place=${place:-docker} ;;
  sign-in|status|logs|down|uninstall|backup|restore|keycloak)
    place=${place:-$(saved place)}
    [ -n "$place" ] || [ ! -f "$deploy/.env" ] || place=docker
    [ -n "$place" ] || fail "Nothing was started from here yet. Begin with: ./monkey up" ;;
  help|--help|-h) help; exit 0 ;;
  *) fail "There is no command \"$command\". See: ./monkey help" ;;
esac
[ "$place" = kubernetes ] || [ -z "$only_kubernetes" ] || fail "$only_kubernetes is for Kubernetes: ./monkey up kubernetes"

# An install from before accounts were built in may use a sign-in service of its own.
replace_service() { # its address
  [ -n "$1" ] || return 0
  say "People sign in here with $1. From this version on, accounts are part of Search Monkey."
  say "Whoever gets the same user name as before keeps their access and API tokens. Everyone gets a new password from you, or"
  say "signs in with a service such as Microsoft or Google that you connect on the People page."
  sure "Use the accounts of Search Monkey instead?" || fail "Nothing was changed. The version before this one goes on with your service."
}

remember() { printf 'place=%s\ncontext=%s\nkubeconfig=%s\n' "$place" "${1:-}" "${2:-}" > "$target_file"; }

if [ "$place" = docker ]; then
  . "$deploy/docker.sh"
else
  . "$deploy/kubernetes/cluster.sh"
fi
case $command in
  up) up ;;
  sign-in) sign_in ;;
  status) status ;;
  logs) logs ;;
  down) down ;;
  uninstall) uninstall ;;
  backup) backup ;;
  restore) restore ;;
  keycloak) keycloak_console ;;
esac
