#!/usr/bin/env bash
# What each container of the factory's pods does, by its first argument.
set -euo pipefail

work="$HOME/work"          # a volume. It is under $HOME, which the agents' sandbox hides
repo="$work/repo"

clone() {                  # needs REPO_URL, and GH_TOKEN for a private repository
    if [ -d "$repo/.git" ]; then echo "$repo is already cloned"; return; fi
    rm -rf "$repo.partial"
    # gh hands git the token from the environment, so it is never on a command line or on disk.
    GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c credential.helper='!gh auth git-credential' \
        clone -q ${REPO_BRANCH:+--branch "$REPO_BRANCH"} "$REPO_URL" "$repo.partial"
    mv "$repo.partial" "$repo"
}

board() {                  # create or upgrade the board before anything shares it: two processes doing so at once collide
    factory thoughts none > /dev/null 2>&1 || true
}

prepare() {                # fetch dependencies for the offline sandbox. It runs the project's code: give it no secrets
    [ -n "${PREPARE:-}" ] || { echo "PREPARE is not set: nothing to fetch"; return; }
    cd "$repo"
    UV_CACHE_DIR="$FACTORY_HOME/cache/uv" bash -c "$PREPARE"
}

worker() {
    sed "s|RUNNER_IMAGE|$RUNNER_IMAGE|" /etc/factory/job.yaml > /tmp/job.yaml
    cd "$repo"
    # shellcheck disable=SC2086  # the settings hold several flags
    exec factory start $START_ARGS --kubernetes /tmp/job.yaml
}

pod() {                    # pod TASK [FLAGS]: the launcher sets the arguments
    cd "$repo"
    factory pod "$@" & run=$!
    trap 'kill -TERM "$run" 2>/dev/null || true' TERM INT
    # The agents' thoughts beside the run's log. Until the task is on the pod's board there is nothing to follow.
    (while sleep 2; do factory thoughts "$1" --follow 2>/dev/null | sed -u 's/^/[thoughts] /' || true; done) & thoughts=$!
    code=0; wait "$run" || code=$?
    while kill -0 "$run" 2>/dev/null; do code=0; wait "$run" || code=$?; done      # a signal only ends the first wait
    kill "$thoughts" 2>/dev/null || true
    exit "$code"           # the launcher reads it
}

mode="${1:?usage: factory-entrypoint clone|prepare|worker|web|pod}"; shift
case "$mode" in
    clone) clone; board ;;
    prepare|worker|pod) "$mode" "$@" ;;
    web) cd "$repo"; exec factory web --no-open --port 8765 ;;
    *) echo "unknown mode $mode" >&2; exit 2 ;;
esac
