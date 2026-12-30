# shellcheck shell=sh disable=SC2034
# The questions of "./monkey setup", one at a time. ./monkey reads this file, and then does "up" with the answers.
# It only sets what "up" has options for, so all that it can do can be typed too.

reply() { # reads into answer. Without one, nothing is done
  read -r answer || fail "
Nothing was changed."
}

choose() { # question, what it is for, then the choices; sets picked to the number. The first is what Enter takes
  say ""
  say "$1"
  say "$2"
  shift 2
  number=0
  for one in "$@"; do
    number=$((number + 1))
    say "  $number) $one"
  done
  while :; do
    printf 'Type a number [1]: '
    reply
    picked=${answer:-1}
    case $picked in
      *[!0-9]*|0*) ;;
      *) [ "$picked" -gt $number ] || return 0 ;;
    esac
    say "Type a number from 1 to $number."
  done
}

ask_address() {
  say ""
  say "What address will people type to open it?"
  say "A name that leads to it, which whoever looks after your network can give you. Like monkeys.example.com"
  while :; do
    printf 'Address: '
    reply
    url=${answer#https://}
    url=${url%/}
    case $url in
      ''|*[!A-Za-z0-9.-]*|*..*|.*) say "Type only the name, like monkeys.example.com" ;;
      *.*) url=https://$url; return 0 ;;
      *) say "That name has no dot in it. Like monkeys.example.com" ;;
    esac
  done
}

guide() {
  say "This sets up Search Monkey with a few questions. Nothing is changed until you say yes at the end."
  say "Press Enter to take the first choice. Ctrl-C stops."
  [ ! -f "$target_file" ] || say "Search Monkey was set up from here before. An address that it has stays, unless you choose another here."

  choose "Where should Search Monkey run?" "Where the program and your documents are kept." \
    "On this machine, with Docker. The simplest" \
    "On a Kubernetes cluster that you have"
  [ "$picked" = 1 ] && place=docker || place=kubernetes

  if [ "$place" = kubernetes ]; then
    need kubectl "kubectl is needed: kubernetes.io/docs/tasks/tools"
    current=$(kubectl config current-context 2> /dev/null || :)
    others=$(kubectl config get-contexts -o name 2> /dev/null | grep -vx "$current" || :)
    [ -n "$current$others" ] || fail "kubectl knows no cluster. Set KUBECONFIG to the file for yours, and run this again."
    # Names of clusters have no spaces.
    # shellcheck disable=SC2086
    set -- $current $others
    choose "Which cluster?" "These are the ones that kubectl knows." "$@"
    shift $((picked - 1))
    kube_context=$1
  fi

  if [ "$place" = docker ]; then local_only="Only me, on this machine, at http://localhost:8400"
  else local_only="Only me, through a tunnel from this machine. No address is needed"; fi
  choose "Who will use it?" "This decides whether it needs an address of its own." "$local_only" "Other people too, at an address"
  if [ "$picked" = 2 ]; then
    ask_address
    if [ "$place" = docker ]; then
      say "The name must lead to this machine, with ports 80 and 443 open. The certificate comes by itself."
    else
      choose "Where does its certificate come from?" "The certificate is what makes the address safe to open." \
        "cert-manager, which the cluster has already" "A certificate that I put in the cluster as a secret" \
        "Neither: something in front of the cluster takes care of it"
      case $picked in
        1) say ""; printf 'Name of the cert-manager issuer: '; reply; cluster_issuer=$answer ;;
        2) say ""; printf 'Name of the secret, in the namespace search-monkey: '; reply; tls_secret=$answer ;;
      esac
    fi
  elif [ "$place" = docker ] && grep -q '^PUBLIC_URL=https:' "$deploy/.env" 2> /dev/null; then
    url=http://localhost:8400 # it had an address, and is to have it no more
  fi

  choose "Where should the AI model run?" "The model reads your documents and writes the answers. You can change it later, on the web page." \
    "An online service, such as Google Gemini or OpenAI. You add its key on the web page afterwards" \
    "An Ollama that I have already" \
    "Install Ollama with it, with a model. Free and private, but answers take minutes without a graphics card"
  case $picked in
    2) if [ "$place" = docker ]; then suggested=http://host.docker.internal:11434; else suggested=; fi
      say ""
      say "What is the address of that Ollama, as Search Monkey reaches it?"
      printf 'Address%s: ' "${suggested:+ [$suggested]}"
      reply
      ollama_url=${answer:-$suggested}
      ollama_url=${ollama_url%/} ;;
    3) with_ollama=1 ;;
  esac

  set -- up
  [ "$place" = docker ] || set -- "$@" kubernetes --context "$kube_context"
  [ -z "$url" ] || set -- "$@" --url "$url"
  [ -z "$cluster_issuer" ] || set -- "$@" --cluster-issuer "$cluster_issuer"
  [ -z "$tls_secret" ] || set -- "$@" --tls-secret "$tls_secret"
  [ -z "$with_ollama" ] || set -- "$@" --with-ollama
  [ -z "$ollama_url" ] || set -- "$@" --ollama-url "$ollama_url"
  say ""
  say "Ready. This is what will run, which you can also type yourself another time:"
  say ""
  say "  ./monkey $*"
  choose "Start now?" "The first time takes several minutes." "Yes, set it up" "No, stop here"
  [ "$picked" = 1 ] || { say "Nothing was changed."; exit 0; }
}
