# Watch the factory's pods

One Grafana dashboard with every task's state, duration, CPU, memory, tokens and live logs. It works on any cluster that runs
[the factory](../README.md) and needs [Helm](https://helm.sh).

```sh
deploy/kubernetes/observability/install.sh     # installs into the cluster kubectl points at; run it again to update
kubectl -n factory-observability get secret grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo
kubectl -n factory-observability port-forward svc/grafana 3000:80
```

Then open http://localhost:3000 and sign in as `admin` with that password. Click a task to see only its figures and logs.

| Part | What it does |
|---|---|
| Alloy | Sends the factory pods' logs to Loki, from every node |
| Loki | Keeps the logs for a week |
| kube-state-metrics, Prometheus | Keep the pods' state, CPU and memory for two weeks |
| Grafana | Shows `dashboard.json` |

- **The dashboard shows pods, `factory web` shows the board.** Reviews, merges and tasks that wait for others are only there.
- **Tokens** are added up from the logs, for the selected time range, each time an agent's run ends.
- **Logs can contain your code.** Loki and Prometheus have no login. A network policy closes them to other namespaces, if your
  cluster's network plugin enforces it. Anyone who may use `port-forward` in this namespace can read them.
- **Storage** is one volume each for Loki (20 GiB) and Prometheus (10 GiB). Change the sizes in `loki.yaml` and `prometheus.yaml`.

To remove it, with everything it stored:

```sh
helm -n factory-observability uninstall grafana alloy prometheus loki
kubectl delete namespace factory-observability
```
