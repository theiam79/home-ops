# Talos

Day-2 ops on the cluster's Talos machine config are driven by Jinja2 templates
rendered with [`minijinja-cli`](https://github.com/mitsuhiko/minijinja/tree/main/minijinja-cli)
and pieced together with `talosctl machineconfig patch`. Secrets come from
Bitwarden Secrets Manager via `bws run --`.

## Layout

- `machineconfig.yaml.j2` — base config used by every node. `{% if ENV.CONTROLPLANE == "true" %}` blocks gate CP-only sections.
- `nodes/<hostname>.yaml.j2` — per-node patch (machine type, hostname, network interfaces, disk selector, per-node `LinkAliasConfig`).
- `talenv.yaml` — Talos + Kubernetes versions, Renovate-managed.
- `talsecret.yaml` — `${VAR}`-templated secrets file. `envsubst` fills it in at bootstrap time to feed `talosctl gen config --with-secrets`. Also serves as the canonical list of env vars `bws` must provide.
- `clusterconfig-jinja/` — generated, gitignored output of `task talos:generate-config`.
- `clusterconfig/` — holds `talosconfig` (the talosctl client config). Created at bootstrap by `task talos:talosconfig`.
- `../kubeconfig.oidc.yaml` — committed OIDC kubeconfig; see [Kubernetes OIDC](#kubernetes-oidc).

## Tasks

All `task talos:*` recipes need to be run under `bws run --` so secrets
populate the template env. The recipes look up which node a given IP belongs
to by grepping `nodes/*.yaml.j2`, so callers stay IP-driven (no NODE param
needed).

| Task | Use |
|---|---|
| `task talos:generate-config` | Render every node into `clusterconfig-jinja/<hostname>.yaml` |
| `task talos:render-config NODE=<hostname>` | Render one node to stdout (debugging) |
| `task talos:talosconfig [FORCE=true]` | Materialize `clusterconfig/talosconfig` from bws env vars |
| `task talos:apply-node IP=<ip>` | Render + apply to a running node |
| `task talos:join-node IP=<ip>` | Render + apply with `--insecure`, retry until accepted (maintenance-mode node) |
| `task talos:upgrade-node IP=<ip>` | `talosctl upgrade` using the install image from the rendered config |
| `task talos:upgrade-k8s` | `talosctl upgrade-k8s --to <talenv.yaml's kubernetesVersion>` |
| `task talos:reset` | Reset every node in the talosconfig context to maintenance mode |
| `task talos:shutdown-cluster` | `talosctl shutdown` every node |

## Bootstrap

```
bws run -- task bootstrap:talos
```

Drives, in order:
1. `task talos:generate-config` — render every node's machineconfig.
2. `task talos:talosconfig FORCE=true` — `talosctl gen config --with-secrets <envsubst talsecret.yaml>` → talosconfig, then `talosctl config node …` to add every node IP.
3. Per-node `talosctl apply-config --insecure` in a retry loop.
4. `talosctl bootstrap` (etcd).
5. `talosctl kubeconfig <root> --force`.

Nodes must be in maintenance mode (fresh install) for step 3 to succeed.

## Reserving elli for local inference

The [elli template](nodes/elli.yaml.j2) sets the `workload=local-ai` label and
registers new Node objects with `dedicated=local-ai:NoSchedule`. Inference pods
should select that label and tolerate the taint. Existing pods stay in place
until they exit or are drained.

Merging the template does not apply it to Talos. Apply the rendered machine
config during maintenance. Keep the existing taint in place, since
`registerWithTaints` only takes effect when the kubelet creates a Node.
Check after maintenance or a node rebuild with
`kubectl get node elli -L workload,clusterrole` and
`kubectl get node elli -o jsonpath='{.spec.taints}'`. If the dedicated taint
is missing, restore it as a cluster administrator with
`kubectl taint node elli dedicated=local-ai:NoSchedule`.

## Kubernetes OIDC

Day-to-day `kubectl` authenticates through Authelia; the bws-minted admin
kubeconfig (`system:masters`, from step 5 above) stays as the break-glass path
and is still what bootstrap produces. Nothing in bootstrap depends on OIDC.

Pieces:
- `machineconfig.yaml.j2` → kube-apiserver `oidc-*` extraArgs trust
  `https://auth.tylerhundley.dev` for audience `kubernetes`. Users map to
  `oidc:<lldap uid>`, groups to `oidc:<lldap group>`.
- Authelia client `kubernetes` (public, PKCE, `id_token_claims` so groups are
  in the ID token) behind authorization policy `kubernetes`: only lldap group
  `admins`, two-factor.
- `kubernetes/apps/auth/kube-oidc` → `oidc:admins` bound to `cluster-admin`.
- `kubeconfig.oidc.yaml` (repo root) → secret-free kubeconfig that runs
  `kubelogin get-token` (mise tool).

Use from any device with the mise tools installed:

```
KUBECONFIG=kubeconfig.oidc.yaml kubectl auth whoami   # browser opens → Authelia login
```

Expect `oidc:<you>` in groups `oidc:admins`. Tokens cache in
`~/.kube/cache/oidc-login`; refresh tokens keep the session alive while in use
(Authelia's 90m refresh lifespan), so an idle session re-prompts. `kubelogin
clean` clears the cache. Headless boxes: SSH-forward port 8000 to a machine
with a browser.

Notes:
- The issuer is the public Cloudflare-fronted hostname, so kube-apiserver needs
  outbound HTTPS to it to fetch JWKS. If Authelia or the internet path is down,
  use the admin kubeconfig.
- Talos 1.14+ deprecates `.cluster.apiServer` in favour of multi-doc configs.
  The legacy extraArgs keep working there (Talos passes them through on the
  legacy path), but when migrating to `KubeAPIServerConfig` the `oidc-*` flags
  are rejected and must move to a `KubeAuthenticationConfig` document
  (`jwt[].issuer.url`, `audiences`, `claimMappings`).

## Agent access

AI agents (any provider) working on this repo read the cluster as the
`agent-reader` ServiceAccount, never as you.

- `kubernetes/apps/auth/kube-agent` → ServiceAccount `auth/agent-reader`,
  bound to the built-in `view` role (namespaced reads and pod logs; no
  Secrets, exec or port-forward) and to `agent-reader` (cluster-scoped
  resources, RBAC, and the CRD groups this repo uses). No token Secret.
- `task agent-kubeconfig` writes `kubeconfig.agent` (git-ignored) with an
  expiring token from the TokenRequest API (`DURATION`, default `168h`),
  using your own login. Rerun it when the token lapses. To revoke early, delete
  the ServiceAccount (Flux recreates it; `flux reconcile ks kube-agent -n auth`
  to do it now): every token minted for the old one stops working.
- `scripts/agent-kube.sh kubectl|flux …` runs a tool with
  `kubeconfig.agent`. It clears `NO_PROXY`, because agent sandboxes that
  only let traffic out through a proxy (Claude Code's does) typically exempt
  private IPs from that proxy. No `helm`: it stores releases in Secrets, which
  the reader cannot see; use `flux get hr -A`.
- Agent sandbox config in the repo only opens the network path to the API
  server (`.claude/settings.json` for Claude Code; other agents need the
  equivalent allowance). Denying `kubectl`, `talosctl`, `bws` etc. belongs in
  each machine's agent settings, not here: repo config applies on every
  machine, including unsandboxed ones that still use those tools.

What keeps the agent from acting as you is the machine, not this repo:
- Your own OIDC tokens in `~/.kube/cache` are hidden from the sandbox by the
  machine's agent settings (managed settings, for Claude Code); `kubectl`
  with the OIDC kubeconfig then has nothing to reuse.
- Keep admin credentials out of the checkout on agent machines: the bws admin
  `kubeconfig`, `age.key`, `talos/clusterconfig/`. The sandbox can read the
  working tree. On an OIDC-only machine point mise at the OIDC kubeconfig with
  a git-ignored `.mise.local.toml` instead of copying it:

  ```toml
  [env]
  KUBECONFIG = "{{config_root}}/kubeconfig.oidc.yaml"
  ```
- An Authelia prompt you did not start means something tried to log in as you:
  deny it.

New CRD group in the cluster? Add it to `agent-reader` in
`kube-agent/app/rbac.yaml`. Never add the core group (`""`) with `*`: it holds
Secrets.

## Hardware watchdog

`machineconfig.yaml.j2` carries a `WatchdogTimerConfig` document for every
node: machined opens `/dev/watchdog0` and pets it on a schedule; if nothing
pets it for `timeout` (2m) the chipset asserts a hardware reset, exactly as
if someone pressed the reset button. On this fleet `/dev/watchdog0` is the
Intel PCH TCO timer (`iTCO_wdt`), a countdown that lives in the chipset and
keeps running when the CPU and kernel are wedged. That is the only mechanism
that recovers from a true hard hang: the Talos kernel ships no lockup
detector sysctls and no pstore backend, so a frozen node can neither notice
nor record the freeze itself.

**Why:** four unexplained hard freezes on three different machines in two
months (dvergar-00 2026-08-04 and 08-06, elli 2026-09-13, dvergar-06
2026-09-18), all the same shape: every process stops in the same second,
display dead, no ARP, nothing in pstore, nothing in the next boot's dmesg.
The 09-18 one went unnoticed for 12 days because Prometheus lived on the
dead node. With the watchdog a hung node resets itself ~2 minutes after the
hang and is `Ready` about a minute later.

**Verified 2026-10-01 on all 8 nodes:** `identity=iTCO_wdt`, `nowayout=0`,
and dmesg shows `iTCO_wdt: Found a Intel PCH TCO device` with no
`failed to reset NO_REBOOT flag, device disabled by hardware/BIOS` line.
That NO_REBOOT line is the one firmware setting that silently turns the TCO
timer into a no-op; check for it on any new node before trusting the
watchdog there.

**Rollout:** it is a runtime document, so `task talos:apply-node IP=<ip>`
applies it live, no reboot. Do dvergar-06 first, verify, then the rest.

```
talosctl -n <ip> get watchdogtimerstatus                   # DEVICE /dev/watchdog0  TIMEOUT 2m0s
talosctl -n <ip> read /sys/class/watchdog/watchdog0/state  # active
```

**Caveats:**

- A reset destroys whatever evidence was in RAM. The watchdog recovers the
  node; it does not explain the hang. Shipping kernel logs off-node
  (`KmsgLogConfig` → VictoriaLogs) is the complement and is tracked
  separately.
- A watchdog reset is a hard reset, with the same consequences as the manual
  power cycles we do today (in-flight RBD writes lost, mon/etcd member
  restarts). Nothing new to tolerate.
- 2m instead of the Talos default 1m is deliberate: machined is the only
  feeder, and a one-minute stall of machined on a node that is otherwise
  serving should not reset it. Minimum allowed is 10s.
- Talos closes the device cleanly (`nowayout=0`) on reboot, shutdown and
  kexec upgrades, so normal maintenance is unaffected.
- `/sys/class/watchdog/watchdog0/bootstatus` non-zero after a boot means the
  driver recorded a watchdog-triggered reset; 0 is inconclusive on iTCO, so
  also look at uptime and the absence of a graceful shutdown in VictoriaLogs.
- The `# Watchdog` comments on the `fs.inotify.*` sysctls in the same file
  are an unrelated application, not this.

## Schematic ID

Hardcoded in `machineconfig.yaml.j2`:

```
factory.talos.dev/installer/dc8730aa…
```

Switching to dynamic schematic ID (POSTing `schematic.yaml.j2` to
`factory.talos.dev/schematics` at render time) is a follow-up.
