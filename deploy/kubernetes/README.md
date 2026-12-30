# The factory on Kubernetes

One worker pod schedules the board, and every task runs in its own Job. [Tasks as Kubernetes Jobs](../../docs/architecture.md#tasks-as-kubernetes-jobs)
explains how a task gets its state and returns its result.

| Path | What it is |
|---|---|
| `Dockerfile`, `entrypoint.sh` | The one image all pods use |
| `base/` | Worker, web page, access rights, network policy, quota, and `job.yaml`, the template of every task's Job |
| `observability/` | Optional: a Grafana dashboard for all task pods |
| `overlays/kind/` | A local cluster with gVisor, and the settings to copy for your own overlay |

## Try it on kind

You need Docker, [kind](https://kind.sigs.k8s.io) and `kubectl`. Run everything from the repository's root.

1. Download gVisor for your machine and create the cluster:

   ```sh
   mkdir -p /tmp/factory-gvisor && cd /tmp/factory-gvisor
   url=https://storage.googleapis.com/gvisor/releases/release/latest/$(uname -m | sed s/arm64/aarch64/)
   curl -fsSLO $url/gvisor.tar.bz2 && curl -fsSLO $url/gvisor.tar.bz2.sha512
   shasum -a 512 -c gvisor.tar.bz2.sha512 && tar xjf gvisor.tar.bz2 && cd -
   kind create cluster --config deploy/kubernetes/overlays/kind/cluster.yaml
   ```

2. Build the image and load it:

   ```sh
   docker build -f deploy/kubernetes/Dockerfile -t factory:dev .
   kind load docker-image factory:dev --name factory
   ```

3. Set `REPO_URL` in `overlays/kind/settings.env`. That repository needs a `.factory/config.yaml` and a plan (`factory init`).

4. Create the Secret from a file **outside the repository** with one `NAME=value` per line and no quotes: `GH_TOKEN`, and the
   key of each model provider you use, such as `OLLAMA_API_KEY`.

   ```sh
   kubectl create namespace factory
   kubectl -n factory create secret generic factory-keys --from-env-file=$HOME/factory-keys.env
   ```

5. Start it:

   ```sh
   kubectl apply -k deploy/kubernetes/overlays/kind
   kubectl -n factory logs -f deploy/factory-worker -c worker
   ```

## Look at it

```sh
kubectl -n factory port-forward deploy/factory-worker 8765:8765    # then open http://localhost:8765
kubectl -n factory get pods -L factory.dev/task                    # which pod runs which task
kubectl -n factory logs -f job/factory-TASK                        # one task, live
```

Lines that start with `[thoughts]` are the agents' reasoning. Some models don't share any.

For all tasks on one page, with their logs, CPU and memory, install the [Grafana dashboard](observability/README.md).

## Settings

- **Start flags, repository, image:** `settings.env`. After a change, apply again and run
  `kubectl -n factory rollout restart deploy/factory-worker`. Running tasks carry on.
- **More tasks at once:** raise `--parallel` in `START_ARGS`, and the pod quota in `base/namespace.yaml` above it.
  Each task reserves half a CPU, 1 GiB of memory and 2 GiB of disk (`job.yaml`), so 50 at once need 25 CPUs and 50 GiB. Your model
  plan's concurrent requests and GitHub's 5,000 requests an hour are usually reached before the cluster is full.
- **Your project's tools:** the image has Python and uv. Add the rest in a layer, and use it for `RUNNER_IMAGE` and `images:`:

  ```dockerfile
  FROM factory:dev
  USER root
  RUN apt-get update -q && apt-get install -yq nodejs npm && rm -rf /var/lib/apt/lists/*
  USER 1000:1000
  ```

- **Dependencies:** agents work offline, so `PREPARE` must fetch what the project needs, for example `uv sync --frozen`. It
  runs in a container of its own, without any secrets.

## Security

- **Isolation:** task pods run under gVisor, as a normal user, without capabilities or a Kubernetes token. Inside the pod,
  agent commands also run in the factory's own sandbox, without network.
- **`seccompProfile: Unconfined`** in `job.yaml` is there because the inner sandbox creates namespaces. Keep it only with
  gVisor. Never use `--no-sandbox` in a pod instead.
- **GitHub token:** use a fine-grained token of a bot account, for the one repository, with read and write access to
  contents, pull requests, issues and commit statuses, and read access to actions.
- **Production secrets:** let the [External Secrets Operator](https://external-secrets.io) create `factory-keys` from your
  cloud's secret manager. Nothing else changes.
- **Network policy:** it only works if the cluster's network plugin enforces it. On kind, task pods can still open a
  connection to the Kubernetes API, though they have no credentials for it. Check this on your own cluster.

## Other clusters

Copy `overlays/kind`, leave out `cluster.yaml`, push the image to your registry, and set its name in `settings.env` and
`kustomization.yaml`. The nodes need gVisor: GKE Sandbox includes it (leave out `runtimeclass.yaml` there), and other
clusters need `runsc` installed on their nodes.

## Remove it

```sh
kubectl delete -k deploy/kubernetes/overlays/kind    # also deletes the board's volume
kind delete cluster --name factory
```
