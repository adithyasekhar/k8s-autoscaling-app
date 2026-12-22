#!/usr/bin/env bash
# Production scenarios on a real Kubernetes cluster (kind). Each one runs under live traffic and must pass:
#   1 spike       a traffic jump makes the autoscaler add pods, and the bigger fleet then serves it cleanly
#   2 rollout     a new version goes out: not one failed request, and both versions answered during the switch
#   3 bad config  a broken release never takes traffic and is rolled back automatically: not one failed request
#   4 node drain  a node is emptied for maintenance: not one failed request
#   5 metrics     Prometheus is really collecting the app's metrics
#   6 quiet       when traffic stops, the autoscaler removes the extra pods
# Needs docker, kind, kubectl, helm and k6.   kind create cluster --config scripts/kind.yaml && bash scripts/e2e.sh
set -euo pipefail
cd "$(dirname "$0")/.."
APP=imgopt NS=demo URL=http://127.0.0.1:30080
export BASE_URL=$URL
mkdir -p results
PIDS=()
cleanup() { for p in "${PIDS[@]:-}"; do [ -z "$p" ] || kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

say() { printf '\n=== %s\n' "$*"; }
fail() {
  echo "FAILED: $*"
  kubectl -n $NS get pods,hpa -o wide || true
  kubectl -n $NS describe hpa || true
  kubectl -n $NS get events --sort-by=.lastTimestamp | tail -30 || true
  exit 1
}
deploy() { # deploy TAG [extra helm arguments]
  local tag=$1; shift
  helm upgrade --install $APP chart -n $NS --create-namespace -f chart/values-kind.yaml --set image.tag="$tag" "$@"
}
load() { # load NAME VAR=value...   (runs k6, keeps its summary in results/NAME.json)
  local name=$1; shift
  env OUT="results/$name.json" "$@" k6 run --quiet load/load.js
}
ready() { kubectl -n $NS get deploy $APP -o jsonpath='{.status.readyReplicas}'; }
until_ready() { # until_ready TEST NUMBER SECONDS   e.g. until_ready -ge 4 120
  for _ in $(seq "$3"); do [ "$(ready || echo 0)" "$1" "$2" ] 2>/dev/null && return 0; sleep 1; done
  return 1
}

say "Setup: metrics-server, Prometheus + Grafana, the app"
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.2/components.yaml
kubectl -n kube-system patch deploy metrics-server --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
helm upgrade --install monitoring kube-prometheus-stack --version 96.9.3 \
  --repo https://prometheus-community.github.io/helm-charts -n monitoring --create-namespace \
  -f scripts/monitoring.yaml --wait --timeout 6m
docker build -q -t $APP:1.0.0 . && docker tag $APP:1.0.0 $APP:1.1.0
kind load docker-image $APP:1.0.0 $APP:1.1.0 --name "${KIND_CLUSTER:-kind}"
kubectl -n kube-system rollout status deploy/metrics-server --timeout=120s
deploy 1.0.0 --wait --timeout 3m
curl -fsS --retry 10 --retry-all-errors --retry-delay 1 $URL/healthz; echo
for _ in $(seq 60); do kubectl -n $NS top pods >/dev/null 2>&1 && break; sleep 2; done
until_ready -ge 2 60 || fail "the autoscaler did not bring up the minimum of 2 pods"
START=$(ready); echo "pods at the start: $START"

say "1 spike: 2 -> 25 images a second"
# While pods are being added some requests may be refused; what matters is that the autoscaler catches up.
load spike-climb START_RATE=2 RATE=25 RAMP=20s DURATION=70s MAX_FAILED=0.25 P95_MS=15000 &
CLIMB=$!; PIDS+=($CLIMB)
T0=$SECONDS
until_ready -ge 4 90 || fail "the autoscaler did not reach 4 pods in 90 s"
echo "4 pods ready $((SECONDS - T0)) s after the load began" | tee results/scale-up.txt
wait $CLIMB || fail "the traffic jump missed a limit: k6 names it above"
load spike-scaled RATE=25 DURATION=30s MAX_FAILED=0.01 || fail "the scaled fleet could not serve the load"
PEAK=$(ready); echo "pods at the peak: $PEAK"

say "2 rollout: 1.0.0 -> 1.1.0 under load"
load rollout RATE=8 DURATION=100s VERSIONS=1.0.0,1.1.0 &
L=$!; PIDS+=($L)
sleep 5
deploy 1.1.0 --wait --timeout 3m
wait $L || fail "requests failed during the rollout"

say "3 bad config: a release that can never become ready"
load bad-release RATE=8 DURATION=80s VERSIONS=1.1.0 &
L=$!; PIDS+=($L)
sleep 5
if deploy 1.1.0 --set app.maxInflight=0 --rollback-on-failure --timeout 45s; then fail "the broken release was accepted"; fi
wait $L || fail "requests failed during the broken release"
INFLIGHT=$(kubectl -n $NS get deploy $APP -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="MAX_INFLIGHT")].value}')
[ "$INFLIGHT" = 32 ] || fail "not rolled back: MAX_INFLIGHT=$INFLIGHT"
echo "rolled back by itself"

say "4 node drain"
NODE=$(kubectl -n $NS get pods -l app.kubernetes.io/name=imgopt -o jsonpath='{.items[0].spec.nodeName}')
load node-drain RATE=8 DURATION=80s &
L=$!; PIDS+=($L)
sleep 5
kubectl drain "$NODE" --ignore-daemonsets --delete-emptydir-data --timeout=70s \
  --pod-selector=app.kubernetes.io/name=imgopt
wait $L || fail "requests failed during the drain"
kubectl uncordon "$NODE"

say "5 metrics"
Q='sum(imgopt_requests_total%7Bnamespace%3D%22demo%22%2Croute%3D%22%2Fv1%2Fimages%22%2Cstatus%3D%22200%22%7D)'
kubectl get --raw "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?query=$Q" \
  | tee results/prometheus.json | python3 -c '
import json, sys
r = json.load(sys.stdin)["data"]["result"]
assert r and float(r[0]["value"][1]) > 100, f"Prometheus has no traffic data: {r}"
print("image requests seen by Prometheus:", r[0]["value"][1])' || fail "metrics are missing"

say "6 quiet: back down to 2 pods"
until_ready -le 2 300 || fail "still $(ready) pods after 5 quiet minutes"
echo "pods now: $(ready)"

say "All scenarios passed"
python3 scripts/summary.py "$START" "$PEAK" "$(ready)" | tee results/summary.md
