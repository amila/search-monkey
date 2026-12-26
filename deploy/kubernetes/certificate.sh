#!/bin/sh
# Makes a certificate for an IP address, and gives it to the cluster. Run it again before it ends, in about two years.
#   KUBECONFIG=~/.kube/basement.yaml deploy/kubernetes/certificate.sh 192.168.1.50
# The key goes to the cluster alone. The certificate, which is not secret, is also kept in deploy/secrets.
set -eu
umask 077
[ $# -eq 1 ] || { echo "Say which address: certificate.sh 192.168.1.50" >&2; exit 2; }
kept=$(cd "$(dirname "$0")/.." && pwd)/secrets/$1.crt
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cat > "$work/conf" <<END
[req]
distinguished_name = name
x509_extensions = ext
prompt = no
[name]
CN = Search Monkey $1
[ext]
subjectAltName = IP:$1
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
END
openssl ecparam -name prime256v1 -genkey -noout -out "$work/key"
openssl req -x509 -new -sha256 -days 820 -key "$work/key" -config "$work/conf" -out "$work/crt"
kubectl -n search-monkey create secret tls certificate --cert="$work/crt" --key="$work/key" --dry-run=client -o yaml |
  kubectl apply -f -
cp "$work/crt" "$kept"
echo "$kept"
openssl x509 -in "$kept" -noout -enddate -fingerprint -sha256
