# deploy — HAOS config push

Ships config updates to the **production Home Assistant OS box** and applies
them. Default scope is the config that iterates: `packages/` (the scheduling
automation) and repo-tracked `custom_components/` (the schedulemaster and
heater_control integrations). A separate `--oidc` flag handles the set-once OIDC
bundle (the `auth_oidc` component + rendered includes + secret).

Heaters are **not** deployed — they're config entries added in the HA UI (see
"Add a heater").

The box's other set-once pieces stay by-hand and are never touched: onboarding,
add-ons, and `configuration.yaml` itself (you keep the `!include` lines there).
For a throwaway local/demo HA that self-provisions from the same reference
config, see the container in [`../ha-dev/`](../ha-dev/) instead.

## Contents

| File                 | What it does                                              |
| -------------------- | --------------------------------------------------------- |
| `push.sh`            | rsync packages/ + custom_components/, then reload/restart |
| `render_includes.py` | render auth_oidc.yaml for `push.sh --oidc`                |
| `.env.example`       | copy to `.env` (gitignored) and fill in                   |

## Prerequisites

- On your machine: `bash`, `python3`, `rsync`, `ssh` — all stdlib/standard, no
  packages to install.
- A HAOS box you've set up by hand, with the **SSH add-on** running (Advanced SSH
  & Web Terminal, with `rsync` added under its `packages` option and your key
  authorized) and a **long-lived token** (Profile → Security).
- A way to reach it: local LAN while testing, [Tailscale](https://www.home-assistant.io/integrations/tailscale/)
  once deployed.

```bash
cp deploy/.env.example deploy/.env
$EDITOR deploy/.env   # HA_URL, HA_TOKEN, SSH_TARGET, REMOTE_CONFIG
```

`REMOTE_CONFIG` is the dir on the box that already contains `configuration.yaml`
(varies by add-on: `/root/config`, `/homeassistant`, or `/config` — confirm with
`ssh <SSH_TARGET> ls config/configuration.yaml`).

## Manual box setup (one-time)

Done by hand on a fresh box; `deploy/` handles everything after:

1. Onboard the owner, install the **SSH add-on** (Advanced SSH & Web Terminal —
   add `rsync` under `packages`, your key under `authorized_keys`), mint a
   long-lived token.
2. **HTTP settings in the UI** — Settings → System → Network (HA 2026.8+ moved the
   `http` integration here from YAML). Add your **SPA origin** to
   _Allowed CORS origins_ (else the SPA's cross-origin API calls fail), and set
   reverse-proxy trust (`use_x_forwarded_for` + trusted proxies) if HA sits behind
   one. Saving restarts HA and asks you to confirm within 5 min.
3. Add the auth_oidc include to `configuration.yaml`: `auth_oidc: !include auth_oidc.yaml`.
4. `deploy/push.sh --oidc` (auth_oidc component + config + secret), then
   `deploy/push.sh --calendar` (the scheduling calendar). Both idempotent.

## Add a heater

**No deploy needed.** Heaters are config entries, added on the box in the UI:
pair the device, then Settings → Devices & Services → **Add integration** →
**Heater Control**, and point it at the device's switch (plus its power sensor
and, on Z-Wave, its diagnostic **Node status** sensor). The SPA picks it up over
WebSocket immediately.

Nothing needs renaming — the integration publishes everything the SPA reads as
attributes on the heater entity it owns, so entity ids carry no meaning. Details
and the attribute contract are in
[`../homeassistant/README.md`](../homeassistant/README.md#adding-a-heater).

`deploy/push.sh` is still what ships the _component_ itself (and any change to
it forces a core restart).

## Push updates

```bash
deploy/push.sh              # rsync, then apply the lightest action
deploy/push.sh --dry-run    # show what would transfer + the action
deploy/push.sh --no-apply   # sync only, take no reload/restart action
```

`push.sh` runs a preflight (`GET /api/` — fails fast on a bad token/URL), rsyncs
the tracked dirs (`--delete`, scoped per-dir so removing a heater/component file
prunes it on the box), and picks the lightest action from what changed:

| Changed               | Action                                              |
| --------------------- | --------------------------------------------------- |
| `packages/`           | `homeassistant.reload_all` (hot, no downtime)       |
| `custom_components/*` | `ha core restart` (Python needs it; brief downtime) |
| nothing               | no-op                                               |

A config check runs before any restart and aborts it on errors (a
freshly-pushed component showing as an "integration not found" _warning_ is
expected and non-fatal — the restart loads it).

`push.sh` only syncs `custom_components/` dirs that exist **in the repo**, so a
hand-installed component (or HACS install) on the box is never overwritten or
deleted — `--delete` is scoped inside each dir, never at `custom_components/` root.

### The OIDC bundle (`--oidc`)

```bash
deploy/push.sh --oidc        # deploy/refresh the OIDC integration + config
```

Run this at setup, or to bump the pinned version / rotate the client secret. It:

- materializes the pinned `auth_oidc` component (from the release of our fork
  that `AUTH_OIDC_VERSION` names, the same one the dev image bakes in) and ships
  it,
- renders `auth_oidc.yaml` from `.env` (`OIDC_*`) and ships it,
- upserts `sm_oidc_client_secret` into the box's `secrets.yaml` (auth_oidc.yaml
  references it via `!secret`), preserving your other secrets,
- restarts (all of the above need it).

**One-time by hand:** add the include line to the box's `configuration.yaml`:

```yaml
auth_oidc: !include auth_oidc.yaml
```

(HTTP/CORS is not shipped here — see the manual checklist below.)

### The calendar (`--calendar`)

```bash
deploy/push.sh --calendar    # ensure the "Heater schedules" local_calendar
```

Creates the `local_calendar` config entry named **Heater schedules** (→ entity
`calendar.heater_schedules`) if it's missing, then reloads so the scheduling
automation attaches. Idempotent (no-op once it exists). This is a config entry,
not YAML, so it can't live in a package — run this once when standing up a box
(without it, the scheduling automation and the SPA's calendar view 404, which the
browser reports as a misleading CORS error). The name must be exactly
`Heater schedules` — the package and SPA hard-code the resulting entity id.

## CI

[`.github/workflows/deploy-haos.yml`](../.github/workflows/deploy-haos.yml) runs
`push.sh` on merge to `main` when `homeassistant/packages/**` or
`homeassistant/custom_components/**` change, connecting over Tailscale. Required
secrets: `HAOS_HA_URL`, `HAOS_HA_TOKEN`, `HAOS_SSH_TARGET`, `HAOS_SSH_KEY`,
`TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` (and optional `HAOS_REMOTE_CONFIG` /
`HAOS_SSH_PORT` repo vars).
