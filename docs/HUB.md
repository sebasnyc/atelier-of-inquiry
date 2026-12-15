# Updates, stable channel and the desktop hub

## Ask before updating

Git checkouts no longer pull on their own. Every 5 minutes the server runs
`updater.check_and_pull_update(apply=False)`. When it reports `update_available`, the orb gets one push event per
new remote commit (per new release version on installed builds):

```
{type: "bubble", text: "Update available: 2 new commits on main ready to pull. Say \"apply update\" or click to install.",
 update: {key, ahead, branch, latest_version}, pending_actions: [{action: "apply_update", label, params: {}}]}
```

Saying "apply update" makes the agent call `apply_update`, which stages a confirm card; confirming runs the pull
(`POST /api/jarvis/confirm-action {action: "apply_update"}`). Restart Atelier afterwards to load the new code.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/update/status` | last check; `?refresh=1` checks now (never installs) |
| POST | `/api/update/apply` | `check_and_pull_update(apply=True)`; returns the updater result plus `summary` |
| POST | `/api/update/settings` | `{auto_update: true}` restores the old silent auto-pull (desktop only) |

Tools: `check_updates` (read-only) and `apply_update` (confirm-gated).

Settings live in `hub_settings.json` in the app data folder (`auto_update`, `hub_enabled`, `hub_host`).
In a git checkout that folder is the repo, so `hub_settings.json` must be in `.gitignore`; an untracked file there
makes the tree dirty and the updater skips the pull (`dirty_skipped`).

## Stable channel

The updater pulls whatever branch is checked out. `.github/workflows/stable-channel.yml` moves a `stable` branch to
each published release (and each pushed `v*` tag), creating it on the first release. It only fast-forwards: an older
release published late leaves it alone, pre-release tags (`v1.3.0-rc1`, or a release marked pre-release) are skipped,
and a release that isn't a descendant of `stable` fails the job instead of rewriting history. It can also be run by
hand from the Actions tab with a tag. If `stable` gets branch protection, allow GitHub Actions to push to it.

Make a machine follow releases only:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\use_stable_channel.ps1        # track origin/stable
powershell -ExecutionPolicy Bypass -File scripts\use_stable_channel.ps1 -Back  # back to main
```

The script refuses to run with uncommitted changes, adds the branch to `remote.origin.fetch` (single-branch clones
only fetch `main`, and the updater relies on `git fetch origin <branch>` updating `origin/<branch>`), then runs
`checkout -B <branch> origin/<branch>` with upstream set. It stops if the local branch has unpushed commits;
`-Force` drops them. Installed builds (ATELIER.exe) already follow GitHub Releases and don't need this.

## Desktop hub (LAN)

Off by default: the server binds `127.0.0.1` exactly as before.

Turn it on from the desktop itself (these two endpoints answer loopback only):

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/hub/enable -ContentType application/json -Body '{"enabled":true}'
Invoke-RestMethod http://127.0.0.1:8765/api/hub/info
```

`/api/hub/info` returns the LAN addresses, the token and ready URLs like
`http://192.168.1.20:8765/orb?token=...`. Body options for `/api/hub/enable`: `enabled`, `rotate: true` (new token;
signs out every device), `host` (default `0.0.0.0`; an IPv4 address limits it to one interface). `{"enabled":false}`
turns it off at once.

Enabling generates a random token, kept in the Windows credential store when `keyring` works, else in
`hub_settings.json`. While running, enabling adds LAN listeners next to the loopback one; after a restart
`server.py` binds `hub_host` directly (and the desktop app adds the LAN listeners when it starts).

Rules for requests from any non-loopback address:

- Must carry the token: `Authorization: Bearer <token>`, `?token=<token>`, or the `atelier_hub` cookie.
  Otherwise `401`. Loopback stays unauthenticated.
- `?token=` sets an HttpOnly, SameSite=Strict cookie so the orb's own requests work afterwards.
- 8 wrong tokens from one IP within 5 minutes lock that IP out for the rest of the window (`429`).
- Cross-origin browser requests are still refused; `/api/hub/*` and `/api/update/settings` stay desktop-only.

### Phone

Open `http://<desktop-ip>:8765/orb?token=<token>` once (from `/api/hub/info`). The cookie keeps it signed in; add it
to the home screen. Microphone access in mobile browsers needs HTTPS, so on a phone use typing, or put the hub
behind an HTTPS reverse proxy.

### Laptop using the desktop's GPU

On the desktop, make Ollama listen on the LAN and restart it:

```powershell
setx OLLAMA_HOST 0.0.0.0
```

On the laptop, point the Local brain URL in Atelier's settings at `http://<desktop-ip>:11434` (atelier_brain accepts
LAN Ollama URLs). Ollama has no authentication: anyone on the network can use it, so only do this on a trusted
network. The laptop can also reach the desktop's library through MCP (`docs/MCP.md`).

### Windows firewall

The first LAN bind may show a firewall prompt; allow Private networks only. Or add rules (admin PowerShell):

```powershell
New-NetFirewallRule -DisplayName "Atelier hub" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private
New-NetFirewallRule -DisplayName "Ollama LAN" -Direction Inbound -Protocol TCP -LocalPort 11434 -Action Allow -Profile Private
```

Make sure the Wi-Fi network is set to Private. Traffic is plain HTTP, so the token can be read by anyone sniffing
the same network: use the hub at home, not on public Wi-Fi, and rotate the token if in doubt.
