# The factory's image for Kubernetes: the worker, the web page and every task's pod run it.
# Build it from the repository's root:  docker build -f deploy/kubernetes/Dockerfile -t factory .
# A project that needs more than Python and uv adds a layer; see README.md.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM ubuntu:24.04
ARG KUBECTL_VERSION=v1.36.0
RUN apt-get update -q \
 && apt-get install -yq --no-install-recommends bash bubblewrap ca-certificates curl gh git procps python3 python3-venv ripgrep \
 && rm -rf /var/lib/apt/lists/* \
 && arch="$(dpkg --print-architecture)" \
 && curl -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/$arch/kubectl" \
 && echo "$(curl -fsSL "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/$arch/kubectl.sha256")  /usr/local/bin/kubectl" | sha256sum -c - \
 && chmod 0755 /usr/local/bin/kubectl \
 && (userdel -r ubuntu 2>/dev/null || true) \
 && useradd --create-home --uid 1000 --shell /bin/bash factory

# In ~/.local/bin, where the sandbox's default settings look for it.
COPY --from=uv --chown=1000:1000 /uv /home/factory/.local/bin/uv

WORKDIR /opt/factory
COPY pyproject.toml uv.lock README.md ./
COPY factory ./factory
RUN UV_PROJECT_ENVIRONMENT=/opt/factory/.venv /home/factory/.local/bin/uv sync \
      --frozen --no-dev --no-editable --no-cache --python /usr/bin/python3 \
 && ln -s /opt/factory/.venv/bin/factory /usr/local/bin/factory
COPY --chmod=0755 deploy/kubernetes/entrypoint.sh /usr/local/bin/factory-entrypoint

USER 1000:1000
ENV PATH=/home/factory/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    FACTORY_HOME=/home/factory/work/board
WORKDIR /home/factory/work
ENTRYPOINT ["factory-entrypoint"]
