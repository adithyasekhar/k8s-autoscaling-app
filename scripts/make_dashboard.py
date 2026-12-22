"""Writes chart/dashboards/imgopt.json. Run after changing a panel: python scripts/make_dashboard.py"""
import json
from pathlib import Path

NS = 'namespace="$namespace"'
IMG = f'{NS},route="/v1/images"'
Q = "histogram_quantile({q}, sum by (le) (rate(imgopt_request_seconds_bucket{{{img}}}[1m])))"
PANELS = [
    ("Requests per second, by status", "reqps", [
        (f"sum by (status) (rate(imgopt_requests_total{{{IMG}}}[1m]))", "{{status}}")]),
    ("Latency", "s", [(Q.format(q=q, img=IMG), f"p{int(q * 100)}") for q in (0.5, 0.95, 0.99)]),
    ("Pods: running and wanted by the autoscaler", "short", [
        (f"sum(kube_deployment_status_replicas_available{{{NS}}})", "available"),
        (f"sum(kube_horizontalpodautoscaler_status_desired_replicas{{{NS}}})", "wanted")]),
    ("CPU used, as a share of requests", "percentunit", [
        (f'sum(rate(container_cpu_usage_seconds_total{{{NS},container="app"}}[1m]))'
         f' / sum(kube_pod_container_resource_requests{{{NS},container="app",resource="cpu"}})', "cpu")]),
    ("Requests per second, by version", "reqps", [
        (f"sum by (version) (rate(imgopt_requests_total{{{IMG}}}[1m])"
         f" * on (pod) group_left (version) imgopt_build_info{{{NS}}})", "{{version}}")]),
    ("Requests in flight per pod", "short", [(f"imgopt_inflight{{{NS}}}", "{{pod}}")]),
]


def panel(i, title, unit, targets):
    return {"id": i + 1, "title": title, "type": "timeseries",
            "datasource": {"type": "prometheus", "uid": "$datasource"},
            "gridPos": {"h": 8, "w": 12, "x": 12 * (i % 2), "y": 8 * (i // 2)},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0}, "overrides": []},
            "targets": [{"refId": chr(65 + n), "expr": e, "legendFormat": leg} for n, (e, leg) in enumerate(targets)]}


dash = {"title": "Image optimizer", "uid": "imgopt", "schemaVersion": 39, "refresh": "10s",
        "time": {"from": "now-30m", "to": "now"}, "panels": [panel(i, *p) for i, p in enumerate(PANELS)],
        "templating": {"list": [
            {"name": "datasource", "type": "datasource", "query": "prometheus"},
            {"name": "namespace", "type": "query", "datasource": {"type": "prometheus", "uid": "$datasource"},
             "query": "label_values(imgopt_build_info, namespace)", "refresh": 2}]}}
out = Path(__file__).resolve().parent.parent / "chart" / "dashboards" / "imgopt.json"
out.write_text(json.dumps(dash, indent=1) + "\n", encoding="utf-8", newline="\n")
