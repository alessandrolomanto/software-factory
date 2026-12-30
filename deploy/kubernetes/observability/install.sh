#!/usr/bin/env bash
# Installs or updates the monitoring of the factory's pods in the cluster kubectl points at.
set -euo pipefail
cd "$(dirname "$0")"

install() {                # install RELEASE CHART VERSION [HELM FLAGS]
    helm upgrade --install "$1" "oci://ghcr.io/$2" --version "$3" --values "$1.yaml" \
        --namespace factory-observability "${@:4}" > /dev/null
}

kubectl get namespace factory > /dev/null || kubectl create namespace factory    # some access rights live there
kubectl apply -f namespace.yaml
install loki grafana-community/helm-charts/loki 22.8.1
install prometheus prometheus-community/charts/prometheus 31.3.4
install alloy grafana/helm-charts/alloy 1.17.0
install grafana grafana-community/helm-charts/grafana 15.7.1 --set-file dashboards.default.factory.json=dashboard.json
for workload in statefulset/loki deployment/prometheus-server deployment/kube-state-metrics daemonset/alloy deployment/grafana; do
    kubectl -n factory-observability rollout status "$workload" --timeout=5m
done
