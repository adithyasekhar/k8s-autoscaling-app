# Kubernetes app with autoscaling

[![ci](https://github.com/adithyasekhar/k8s-autoscaling-app/actions/workflows/ci.yml/badge.svg)](https://github.com/adithyasekhar/k8s-autoscaling-app/actions/workflows/ci.yml)

An image-resizing API that adds pods when traffic rises, removes them when it falls, and is updated without dropping
requests. Python (FastAPI), Docker, Kubernetes, Helm, GitHub Actions, Prometheus, Grafana, k6 and Terraform (EKS).

## What has been tested, and what hasn't

| | Status |
|---|---|
| App: 20 tests, including refusals over a real socket | Pass |
| Load test of one local process, 10 requests/s | 99 of 99 succeeded, p95 49 ms |
| Load test of one local process, 150 requests/s (far too many) | About 950 served; the rest got a clear 503, none dropped |
| Helm chart and Terraform | Pass validation |
| The six cluster scenarios below, on a 3-node kind cluster in GitHub Actions | Pass: 4,845 requests, none failed |
| **AWS (EKS)** | **Never deployed** |

The overload test found a real bug. The server refused uploads without reading them, which reset the connection, so
247 of 841 refusals never reached the client. It now reads and discards a refused upload first.

The first cluster runs found another. Full pods reported themselves "not ready", to send traffic elsewhere. But for a
pod's first five minutes, Kubernetes ignores the CPU use of pods that aren't ready, so under heavy load the autoscaler
saw nothing and stayed at 2 pods while 42% of requests were refused. A full pod now refuses extra requests but stays
ready.

## The scenarios

[`scripts/e2e.sh`](scripts/e2e.sh) runs on a real multi-node Kubernetes cluster (kind) in CI, with k6 sending traffic
the whole time:

| Scenario | Passes only if |
|---|---|
| Traffic jumps from 2 to 25 requests/s | The autoscaler adds pods, and the bigger fleet serves the same traffic cleanly |
| A new version is rolled out | No request fails, and both versions answered during the switch |
| A broken version is released | It never gets traffic and is rolled back by itself; no request fails |
| A node is emptied for maintenance | No request fails |
| Metrics | Prometheus is really collecting them |
| Traffic stops | The extra pods are removed |

Results of [the run on 22 December 2026](https://github.com/adithyasekhar/k8s-autoscaling-app/actions/runs/51154537409):

| Scenario | Requests | Failed | Median | 95% within |
|---|---|---|---|---|
| Traffic jump, while pods are added | 2,019 | 0 | 27 ms | 1,584 ms |
| Same traffic, after scaling | 749 | 0 | 20 ms | 89 ms |
| New version rolled out (147 answers from the old one, 652 from the new) | 799 | 0 | 24 ms | 27 ms |
| Broken release, rolled back by itself | 639 | 0 | 24 ms | 27 ms |
| Node emptied for maintenance | 639 | 0 | 25 ms | 27 ms |

It went from 2 pods to 6 and back to 2, with 4 ready 44 seconds after the load began. This is one run on a shared
CI machine with small pods, so the times will vary, and they say nothing about speed on AWS. Every run shows its own table on its page.

## How it works

- **Scaling:** a HorizontalPodAutoscaler keeps 2-10 pods at about 60% of their requested CPU. Resizing is CPU work
  (about 25 ms per image), so CPU is a fair measure of load.
- **Overload:** a pod with 32 requests in progress answers 503 with `Retry-After` at once, instead of letting requests
  pile up until all of them time out. It stays ready, because the autoscaler needs to see how busy it is.
- **Updates:** a new pod must be ready before an old one stops. The old one keeps serving while load balancers catch
  up, then finishes what it has. If new pods don't become ready, Helm rolls back.
- **Maintenance:** a PodDisruptionBudget lets only one pod be moved at a time.
- **Security:** non-root, read-only containers; network traffic limited to the app's port; uploads limited in size and
  pixels; photo metadata such as GPS location removed. GitHub deploys with short-lived AWS credentials that are limited to one
  namespace.

## Run it locally

```bash
python -m venv .venv && .venv/Scripts/activate      # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
uvicorn --factory app.main:create_app --port 8000
curl -X POST "http://localhost:8000/v1/images?width=200" -H "content-type: image/jpeg" --data-binary @load/sample.jpg -o small.webp
```

With Docker, kind, kubectl, Helm and k6 installed, run all the cluster scenarios:

```bash
kind create cluster --config scripts/kind.yaml && bash scripts/e2e.sh
```

## Deploy to AWS

**This costs money from the moment it's created.** The EKS control plane is $0.10 an hour and the NAT gateway $0.045
an hour (Ohio), about $106 a month together, before the servers, load balancer and data. Check current
[EKS](https://aws.amazon.com/eks/pricing/) and [VPC](https://aws.amazon.com/vpc/pricing/) prices first. The budget in the
Terraform only sends an alert, and only if `alert_email` is set; it doesn't stop spending.

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars        # set your repository name and alert email
terraform init && terraform apply
terraform output                                    # the connect command, and the variables GitHub needs
```

Run the `connect` command, add the variables under GitHub > Settings > Secrets and variables > Actions > Variables,
then start Actions > deploy > Run workflow.

To stop paying, delete the app first so that its load balancer goes too, then the rest:

```bash
helm uninstall imgopt -n imgopt
terraform destroy
```

## Layout

```
app/                the API and image processing          tests/     20 tests
chart/              Helm chart, with EKS and kind values  load/      k6 load test
scripts/            cluster scenarios, dashboard          deploy/    Terraform for EKS
.github/workflows/  ci (every push) and deploy (started by hand)
```
