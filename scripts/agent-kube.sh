#!/usr/bin/env bash
# Run kubectl, flux or helm as the read-only claude-reader ServiceAccount.
# For AI agents in the Claude Code sandbox: clearing NO_PROXY sends the API
# server's private IP through the sandbox proxy, the only way out of it.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
config="$root/kubeconfig.agent"
if [ ! -f "$config" ]; then
  echo "missing $config: run 'task agent-kubeconfig' (needs your own login)" >&2
  exit 1
fi

tool=${1:?usage: scripts/agent-kube.sh kubectl|flux|helm <args>}
shift
case $tool in
  kubectl | flux | helm) ;;
  *)
    echo "unsupported tool: $tool" >&2
    exit 1
    ;;
esac

export NO_PROXY="" no_proxy=""
# mise shims write a cache, which is read-only inside the sandbox
cache=${XDG_CACHE_HOME:-$HOME/.cache}/mise
if ! [ -w "$cache" ]; then
  export MISE_CACHE_DIR="${TMPDIR:-/tmp}/mise-cache"
fi
exec "$tool" --kubeconfig "$config" "$@"
