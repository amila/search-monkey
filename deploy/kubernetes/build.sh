#!/bin/sh
# Builds search-monkey on the cluster itself, from the files that are here now. No Docker is needed.
#   KUBECONFIG=~/.kube/basement.yaml deploy/kubernetes/build.sh
# The builder needs special rights, so it has a namespace of its own, which is deleted afterwards.
set -eu
cd "$(dirname "$0")/../.."
space=search-monkey-build
kubectl create namespace $space > /dev/null
trap 'kubectl delete namespace $space --wait=false > /dev/null' EXIT
trap 'exit 1' INT TERM HUP
kubectl -n $space apply -f - > /dev/null <<'END'
apiVersion: v1
kind: Pod
metadata: {name: builder}
spec:
  automountServiceAccountToken: false
  containers:
    - name: builder
      image: moby/buildkit:latest
      securityContext: {privileged: true}
END
kubectl -n $space wait --for=condition=Ready pod/builder --timeout=120s > /dev/null
# Only what the image needs, so that no key, document or index leaves this machine.
COPYFILE_DISABLE=1 tar --exclude __pycache__ --exclude '*.egg-info' --exclude .DS_Store -cf - \
  requirements.txt pyproject.toml README.md LICENSE src deploy/Dockerfile |
  kubectl -n $space exec -i builder -- sh -c 'mkdir /tmp/src && tar -xf - -C /tmp/src'
kubectl -n $space exec builder -- buildctl build --progress=plain --frontend dockerfile.v0 \
  --local context=/tmp/src --local dockerfile=/tmp/src/deploy \
  --output type=image,name=registry.registry.svc.cluster.local:5000/search-monkey:local,push=true,registry.insecure=true
