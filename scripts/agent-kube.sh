#!/usr/bin/env bash
# Run kubectl or flux as the read-only agent-reader ServiceAccount.
# For AI agents in a network-restricted sandbox (e.g. Claude Code's): clearing
# NO_PROXY sends the API server's private IP through the sandbox proxy, the
# only way out of it.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
config="$root/kubeconfig.agent"
if [ ! -f "$config" ]; then
  echo "missing $config: run 'task agent-kubeconfig' (needs your own login)" >&2
  exit 1
fi

tool=${1:?usage: scripts/agent-kube.sh kubectl|flux <args>}
shift
case $tool in
  kubectl | flux) ;;
  helm)
    # helm keeps release state in Secrets, which the view role excludes
    echo "helm needs Secrets, which agent-reader cannot read; use 'flux get hr -A'" >&2
    exit 1
    ;;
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
# kubectl and flux cache API discovery under ~/.kube, which is hidden from the
# sandbox along with your OIDC tokens
export KUBECACHEDIR="${TMPDIR:-/tmp}/kube-cache"
exec "$tool" --kubeconfig "$config" "$@"
