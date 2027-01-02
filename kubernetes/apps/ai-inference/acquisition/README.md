# One-shot Qwen import

Including `./acquisition/ks.yaml` in the parent authorizes the download on
reconciliation. The Jobs tolerate the cordon on elli. They use the local
`gguf` PVC, including for the Radiance file. Keep inference stopped throughout.

1. The fetch Job gets a dedicated staging subdirectory. Only its label selects
   the Cilium exception. Keep pod creation and label changes limited to trusted
   operators in this namespace. FQDN rules allow resolved IPs, which can be
   shared. The client checks TLS, the redirect, pointer and byte ranges.
2. Flux waits for fetch completion before starting the offline publisher.
   The publisher copies to a private inode, checks SHA-256 against the Git pin
   and links the verified file into place without overwriting existing files.
   It removes the staged payload on success. Allow 35 GiB free for both copies
   and reserve. A digest confirms the pinned bytes. Model safety and runtime
   behavior need separate tests.

## Check completion

```sh
kubectl -n ai-inference get kustomizations.kustomize.toolkit.fluxcd.io,jobs,pods
kubectl -n ai-inference logs job/fetch-qwen38-65e224ec-v1
kubectl -n ai-inference logs job/publish-qwen38-65e224ec-v1
kubectl get node elli
```

Require both Jobs Complete, both Flux resources Ready, and the publisher's
`Verified` line matching `pin/model.json` followed by `Staging payload cleared`.
Keep elli cordoned. Remove the parent acquisition reference in a follow-up
change. Check that Flux pruned the Jobs, generated ConfigMaps and Cilium rule
and that the foundation, default deny and bound PVC remain. Verify the model
from a read-only mount before inference.

On failure, inspect Job status and logs before retrying. Revert the parent
reference to stop reconciliation and prune the import resources. This leaves
the model volume intact, including any partial or failed staging file. A
retry can resume a partial transfer. Inspect a digest mismatch before reusing
staging. Never remove the whole claim to retry an import.

Keep the Job templates immutable for an active run. Use fresh Job and Flux
resource names for changed imports. Do not configure a completion TTL while
Flux still declares the Jobs, since deleting them can trigger another download.
