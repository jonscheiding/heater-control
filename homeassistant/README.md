# Home Assistant configuration (reference)

Declarative HA config, tracked alongside the SPA — the reference `/config` plus
the custom integrations that back it. Source of
truth for both the containerized dev/demo image and the HAOS box. The tooling
that builds and runs a container of this config lives in
[`../ha-dev/`](../ha-dev/); see its README to run the dev stack or deploy the Fly
demo.

## Layout

- `configuration.yaml` — top-level config. Enables only what the app needs
  (deliberately no `default_config`, for a faster boot), the packages dir, and the
  **environment-rendered includes** `auth_oidc: !include auth_oidc.yaml`,
  `schedulemaster: !include schedulemaster.yaml`,
  `heater_notify: !include heater_notify.yaml`, and — in the container only —
  `heater_control: !include heater_control.yaml`. Those files are **not tracked** —
  they're generated at container start from env vars by
  `../ha-dev/render_config.py` (so the OIDC issuer, the ScheduleMaster account and
  the mail credentials differ per environment without editing this file). On a
  prod HAOS box `deploy/push.sh --oidc` renders `auth_oidc.yaml`,
  `deploy/push.sh --notify` renders `heater_notify.yaml`, and
  `schedulemaster.yaml` is written by hand.
- **HTTP settings** (CORS origins + reverse-proxy trust) are deliberately **not**
  in this file. HA 2026.8 moved the `http` integration out of YAML into the UI
  (Settings → System → Network), backed by `.storage/http`; YAML stops working in
  2027.2. The container seeds that store from `HA_CORS_ORIGINS` /
  `HA_USE_X_FORWARDED_FOR` / `HA_TRUSTED_PROXIES` before HA starts
  (`../ha-dev/render_config.py`), so it needs a base image on 2026.8+; on a HAOS
  box it's a one-time setting in the UI (see [`../deploy/`](../deploy/)).
- **Calendar event schema** — both calendars (`calendar.heater_schedules` and
  `calendar.schedulemaster`) use the same shape: the event **summary** is a human
  label (`"Name - Tail"`) for the HA calendar UI, and the **description** is a JSON
  payload — `{entity_id, source, username, user_sub, user_email, n_number,
aircraft_type, comment}`. Every writer emits one, so both readers require it: the
  turn-on automation takes `entity_id`, `user_email` and `source` from it (an
  event without a usable payload turns nothing on and logs a warning), and the
  SPA reads the rest. Each field is extracted in its own single template — see
  the comment in `packages/scheduling.yaml` for why that repetition is
  load-bearing.
- **Who the event is for** — `user_sub` is the pilot's ScheduleMaster user id and
  `user_email` their email, one pair of fields regardless of source. The SPA
  fills both from the signed-in user's OIDC claims (see "OIDC login"); the
  ScheduleMaster integration fills them from the reservation's pilot. Both are
  the same id namespace, so `user_sub` is what matches a booking to a signed-in
  pilot, and `user_email` is what the notifications address (see "Pilot email").
  An event the SPA creates for a user who signed in through Home Assistant's own
  auth provider has neither, since claims only exist on an OIDC credential —
  such a schedule silently notifies nobody.
  Note the reservation field: the pilot is `user_id`, **not** `made_by_user`
  (whoever entered the booking — often an admin or maintenance account acting for
  someone else; the two differ on roughly one reservation in five).
- `packages/` — `scheduling.yaml` (calendar-triggered turn-on), plus the Fly-only
  keepalive rendered at container start. Enabled via
  `homeassistant: packages: !include_dir_named packages` in `configuration.yaml`.
  Heaters are **not** here — they're config entries (see "Adding a heater").
- `custom_components/heater_control/` — the heater integration: one config entry
  per heater, a switch entity per heater that wraps the real device and publishes
  the app's contract, the auto-off machinery, and the watch that notices a
  scheduled preheat didn't start. See "Adding a heater" below.
- `custom_components/heater_notify/` — the one thing that sends mail; the other
  two components hand it messages over a service call. See "Pilot email" below.
- `heaters.demo.json` — the demo/dev heater roster. Only used by the container:
  `ha-dev/render_config.py` turns it into the `heater_control.yaml` include that
  the integration imports as config entries, because dev wipes `.storage` on
  reset and can't be configured by clicking. The prod box has no roster.
- The `auth_oidc` integration is **not** vendored here — both the container (at
  build time) and `deploy/push.sh --oidc` download a pinned release of our
  [fork](https://github.com/jonscheiding/hass-oidc-auth), so no HACS install is
  needed and both environments run identical code. See "OIDC login" below.
- `custom_components/schedulemaster/` — the ScheduleMaster integration (see
  "ScheduleMaster integration" below). Shipped to HAOS by `deploy/push.sh` (part
  of the repo `custom_components/` sync) and baked into the dev image.

## Adding a heater

Heaters are **config entries**, not YAML. On the box: Settings → Devices &
Services → **Add integration** → **Heater Control**, then choose

- **Real heater** — pick the switch entity that controls it. Optionally pick its
  power sensor and, on Z-Wave devices, its diagnostic **Node status** sensor
  (Zigbee has no equivalent — see "Reachability" below, and leave it blank).
  Set the tail number, aircraft type, and how long it may stay on.
- **Virtual heater** — a simulated heater with no hardware behind it, for dev and
  the demo. It brings its own power sensor, node-status sensor, simulate-offline
  toggle, and adjustable wattage.

Nothing needs deploying, and nothing needs renaming: the integration owns a
switch entity per heater and publishes everything about it as attributes, so no
entity id anywhere carries meaning. Rename entities freely.

Edit a heater later via its **Configure** button; delete the config entry to
remove it.

## The attribute contract

The heater entity is the whole interface between Home Assistant and the app.
Everything the app knows comes from these attributes:

| attribute       | meaning                                                       |
| --------------- | ------------------------------------------------------------- |
| `heater: true`  | the discovery marker — the app's only selector                |
| `n_number`      | tail number, stored without the leading `N`                   |
| `aircraft_type` | e.g. `C182`                                                   |
| `power_w`       | current draw, or `null` when no power sensor is configured    |
| `reachable`     | `false` when the device can't be commanded                    |
| `auto_off_at`   | when the heater switches itself off, or `null` when not armed |

`n_number` / `aircraft_type` are also what the ScheduleMaster integration maps a
booking against — it scans every entity for an `n_number` attribute, so heaters
bind to bookings without either component knowing about the other.

## Reachability

Z-Wave JS does **not** mark a switch entity `unavailable` when its node stops
answering — entity availability there tracks the driver connection and the node
interview, not the node's current status, so the switch keeps serving its last
known `on`/`off` and the app would happily offer to toggle a device that can't
hear it. The reachability signal lives in the node's diagnostic **Node status**
sensor (`alive` / `awake` / `asleep` / `dead` / `unknown`), which is why the
config flow asks for it.

The component reads that sensor and publishes the verdict as `reachable`;
anything other than alive/awake/asleep renders the heater as "Unreachable" with
its power button disabled. `asleep` counts as reachable — a sleeping node wakes
for queued commands. The sensor is optional: heaters without one fall back to the
switch entity's own `unavailable`/`unknown` state, which is what non-Z-Wave
integrations report honestly.

Note the heater entity stays **available** even when unreachable. Home Assistant
drops custom attributes from an unavailable entity, so going unavailable would
take `n_number` and `aircraft_type` with it and break the app's scheduling
dialog.

### Zigbee (ZHA)

ZHA has **no equivalent of the Node status sensor** — leave that field blank for
Zigbee heaters. ZHA is one of the integrations that reports availability
honestly: its device-level `available` flag propagates straight to the switch
entity, so the fallback path above is the correct one.

The catch is latency. ZHA only pings a device once it has been silent for longer
than `consider_unavailable_mains`; below that threshold it unconditionally
asserts the device is available, without probing. The default is **7200s (2
hours)**, so out of the box a heater whose plug lost power keeps reporting
`reachable: true` and an actionable power button for two hours. The prod box is
set to **300s**, which suits these plugs — they report voltage and power every
few minutes, so ordinary traffic keeps them fresh, and a real gap triggers a ping
that either succeeds and resets the counter or fails and flips the device.
Detection lands at roughly the threshold plus two minutes: after it elapses, ZHA
needs up to three more checker cycles (30–45s each) of failed pings.

Two things to know about that setting:

- It is **global to ZHA**, not per-device, so it applies to every mains Zigbee
  device on the box.
- It lives in the ZHA config entry, **not in this repo** — `deploy/push.sh` does
  not ship it. Re-adding or migrating the ZHA integration resets it to 2 hours.

Set it in the ZHA configuration panel, or over the WebSocket API with
`zha/configuration/update`. To see what ZHA actually believes about a device —
`available`, `last_seen`, `lqi`, `quirk_class` — use the `zha/devices` WebSocket
command; none of it is on the REST API, and `last_seen` is absent from the
config-entry diagnostics dump. Ignore the `sensor.<device>_lqi` / `_rssi`
diagnostic entities for this purpose: they are disabled by default and freeze at
their last value when a device dies, so they cannot indicate reachability.

## Auto-off

When a heater turns on, the component computes `turned_on_at + duration` and
schedules a one-shot callback at exactly that instant — it isn't polled. It keys
off the _underlying_ switch rather than off our own service calls, so a heater
turned on by the calendar automation or by hand at the plug is treated exactly
like one turned on from the app.

The deadline is the source of truth and the callback is only an optimization over
consulting it. It's persisted to `.storage/heater_control.auto_off` (keyed by
config entry, so it survives an entry reload as well as a restart) and published
as the `auto_off_at` attribute. Two things re-derive from it:

- **Startup** — deadline in the past ⇒ switch off (the case the old blueprint
  caught with its startup sweep), in the future ⇒ re-arm, absent ⇒ arm fresh.
- **A one-minute tick** — a backstop, because scheduled callbacks run on the
  event loop's clock, which a suspended Fly machine freezes; on resume the
  one-shot would fire late by the whole suspend. Also covers clock jumps and DST.

The duration is editable from the heater's device page as **Auto-off after**
(`number.<name>_auto_off_after`), in minutes; 0 disables auto-off. Changing it
re-measures from when the heater actually turned on, so shortening it can retire a
running heater immediately — which is also the quickest way to watch auto-off
fire: set it to 1 minute. It writes straight back to the config entry, so it and
the options flow are two views of one value, and the entry is adopted in place
rather than reloaded.

## Failure notifications

A scheduled preheat is the one case where nobody is standing at the airplane, so
it's the one case worth emailing about. The calendar automation therefore calls
**`heater_control.activate_scheduled`** rather than `homeassistant.turn_on`: same
command, but it carries the pilot's address out of the event payload, so the
heater knows who to tell. A turn-on from the app or at the plug still goes
through the plain service and is watched by nobody.

The activation starts a **watch**, re-checked on the same one-minute tick as
auto-off (no new timers — the deadlines are minutes apart), and each of these
ends it:

| Check     | Condition                                | What the pilot is told               |
| --------- | ---------------------------------------- | ------------------------------------ |
| Reachable | `reachable` false at the scheduled start | "we couldn't reach the heater"       |
| Answered  | the switch isn't `on` after 2 minutes    | "the heater didn't respond"          |
| Drawing   | `power_w` under 50 W after 10 minutes    | "the heater isn't drawing any power" |

An unreachable heater is reported **before** being commanded — the command would
go nowhere, and the pilot's useful window for finding another airplane is now.
Everything else is silent: switched off early, retired by auto-off, or simply
working says nothing. At most one email per activation, and the watch is cleared
when it fires so a flapping heater can't repeat itself.

Two limits worth knowing:

- **A heater with no power sensor can never fail the third check.** `power_w` is
  `None`, which proves nothing, so the watch ends quietly — an unplugged heater
  there looks fine. The activation logs this at info. (N737GE is the one.)
- **`acked` is sticky.** A heater that reported `on` and later dropped off the
  mesh is never accused of ignoring the command.

Watches are persisted alongside the auto-off deadlines (`.storage/heater_control.auto_off`)
because `deploy/push.sh` restarts HA core on any component change and an
in-memory watch would vanish mid-preheat. One older than two hours is abandoned
without a word, so a restart can't mail anyone about a preheat that has long
since finished.

The thresholds are constants in `const.py` (the prod box has no `heater_control`
YAML at all). The container can override them with `HC_ACK_AFTER`,
`HC_POWER_CHECK_AFTER` and `HC_POWER_FLOOR_W` — shorten them to watch a failure
email happen without waiting ten minutes.

## ScheduleMaster integration

`custom_components/schedulemaster/` auto-preheats aircraft from ScheduleMaster
flight bookings. It polls the ScheduleMaster JSON API
(`smapi.schedulemaster.com`: `findToken` → `schlist`, re-authenticating each
cycle since tokens are short-lived) and exposes a **`calendar.schedulemaster`**
entity that is a live projection of the upcoming airplane reservations:

- For each booking it maps `N_NO` → the heater with the matching `n_number`
  attribute and emits a preheat event starting **2h before** the flight
  (`preheat_lead`, configurable). The `scheduling.yaml` turn-on automation (which
  also triggers on this calendar) reads the target heater out of the event and
  turns it on; the per-heater auto-off timer turns it off.
- Bookings that **disappear** drop out of the projection automatically. A booking
  whose forecast temperature at flight time is **above `warm_threshold_f`** is
  omitted (no preheat needed) — so the threshold is the temperature above which
  preheating is unnecessary (~45°F for real use; set it high, e.g. 100, to see
  everything while testing in warm weather). The cutoff has **hysteresis**: an
  event that already exists isn't dropped until the forecast climbs
  `warm_hysteresis_f` (default 10°F) _past_ the threshold, so an hourly forecast
  wobbling around 45°F stops adding and removing the same event every poll.
  Flights beyond the forecast horizon have no temperature yet, so they're kept
  (fail toward preheating). Cancelling an event from the SPA records a
  suppression (persisted) so it stays cancelled — and, because identity is the
  durable `orig_key`, survives a booking date change.
- Reservation times (`sch_start`) are **wall-clock in the club's timezone**. The
  component interprets them in HA's own timezone by default; if the HA box isn't
  set to the club's local time, set `timezone` (`SM_TIMEZONE`, e.g.
  `America/New_York`) to the club's zone. (The API's `sec_start` epoch is not used
  — it's the same wall-time reinterpreted as UTC, so it's off by the local offset.)
- The calendar entity is **always created** (so the SPA has something to read);
  ScheduleMaster is only polled when `username` + `password` are configured.

Config lives in the env-rendered `schedulemaster.yaml` include (like
`auth_oidc.yaml`), pulled in by `configuration.yaml`. In the container it's
rendered by `ha-dev/render_config.py` from `SM_USERNAME` / `SM_PASSWORD` (and
optional `SM_BASE_URL`, `SM_TIMEZONE`, `SM_WARM_THRESHOLD_F`,
`SM_WARM_HYSTERESIS_F`, `SM_PREHEAT_LEAD`, `SM_WEATHER_ENTITY`,
`SM_SCAN_INTERVAL`, `SM_LOOKAHEAD_DAYS`). On a **prod HAOS
box**, add `schedulemaster: !include schedulemaster.yaml` to the hand-maintained
`configuration.yaml` and create `schedulemaster.yaml` with the account
credentials:

```yaml
username: "your-schedulemaster-username"
password: "your-schedulemaster-password"
```

Offline unit tests (parsing + projection) live in
`homeassistant/tests/schedulemaster/` and run in CI; a live API smoke test runs
weekly (`schedulemaster-regression` workflow).

## Pilot email

`custom_components/heater_notify/` is the one place that sends mail. Both other
components hand it a message over the **`heater_notify.send`** service — a plain
service call, so `schedulemaster` and `heater_control` stay independent of each
other and of the provider. It sends over an email provider's HTTP API (Resend's
`POST /emails` shape) using HA's own aiohttp session: no SMTP, no pip
dependency, and one secret. HA's built-in `smtp` integration can't do this job —
since it became config-entry based each notify entity is bound to a fixed
recipient subentry, so it cannot address a per-pilot email.

Two things get sent:

- **"Preheat scheduled"** — the first time a ScheduleMaster booking appears as a
  preheat event. One email per reservation, **ever**: the seen keys are
  persisted next to the cancellations (`.storage/schedulemaster.suppressed`), so
  a re-poll, a restart, or a booking that flips warm and back sends nothing more.
  A pilot who moves their flight gets no correction — see `plan_notifications`
  in the component's `logic.py` for the upgrade path.
- **"Preheat problem"** — a scheduled heater that couldn't be reached, never
  reported back on, or ran for ten minutes drawing no power. See "Failure
  notifications" under the heater integration below.

Two guards make this safe to run before it's ready for pilots:

- **`redirect_to`** sends every message to one fixed address instead of the
  pilot, keeping the intended recipient in the subject (`[→ amy@…]`) and body.
- **`copy_to`** is the step after: the pilot gets their message, and a copy
  marked the same way goes to this address. A redirect wins over it, so a copy
  can never be what lets mail through to a pilot.
- **No `api_key` means log-only**: messages are rendered and written to the HA
  log in full, and no provider is called. That's the default in dev and on the
  Fly demo, so neither can mail a real pilot. Either way every message is
  logged, so the console is a complete record of what went out.

The first poll on a fresh box **primes** instead of sending: it records every
booking already on the schedule and logs `primed N existing booking(s)`. Without
that, shipping this would email every pilot with a booking in the lookahead
window at once.

Config lives in the env-rendered `heater_notify.yaml` include (like
`auth_oidc.yaml`). In the container it comes from `HN_API_KEY` / `HN_FROM` /
`HN_REPLY_TO` / `HN_REDIRECT_TO` / `HN_COPY_TO` / `HN_APP_URL`; on a prod HAOS box add
`heater_notify: !include heater_notify.yaml` to `configuration.yaml` and run
`deploy/push.sh --notify`, which renders the include and writes the key to
`secrets.yaml` as `heater_notify_api_key`.

Before real mail goes anywhere, the sending domain needs **SPF, DKIM, and
DMARC** — unauthenticated club mail is spam-filed or rejected outright by Gmail
and Yahoo. Resend's `onboarding@resend.dev` sender needs no domain but only
delivers to the address that owns the API key, which is enough for the whole
redirected phase.

Message wording and recipient resolution are pure functions in the component's
`logic.py`, tested offline in `homeassistant/tests/heater_notify/`.

## OIDC login

Pilots sign in through `auth_oidc`, which talks to the ScheduleMaster OIDC proxy
(`packages/oidc-proxy/`). We track a **fork**,
[`jonscheiding/hass-oidc-auth`](https://github.com/jonscheiding/hass-oidc-auth),
pinned by `AUTH_OIDC_VERSION` (`ha-dev/Dockerfile` and `deploy/push.sh`, kept in
sync) — it carries two options this project needs, both set by the config
renderers:

- `features.disable_device_code_login: true` — skips the "Continue on this
  device / use a code from another device" screen, making browser login one
  step. This replaced a local source patch of `endpoints/finish.py`. The
  cross-device code flow (used by the mobile companion app) is what it gives up.
- `claims.extra: [email, sub]` — captures those two claims from the proxy onto
  the user's OIDC credential in `.storage/auth`, refreshed on every login. Also
  needs `additional_scopes: [email]`, since the proxy only hands out `email`
  under the email scope. `sub` is the raw ScheduleMaster userid (`userid` in
  their API); the `sub` HA stores as the identity is that value hashed with the
  issuer, so it can't be used against ScheduleMaster.

Nothing consumes the captured claims yet — they're there so HA users can be
matched to ScheduleMaster pilots (e.g. attributing a booking's `user_email` to
the logged-in user). A component reads them off the user's credentials, and the
SPA can read its own user's over the websocket API:

```json
{ "id": 1, "type": "auth_oidc/user_claims" }
```

which answers `{"claims": {"email": "...", "sub": "..."}}` — empty for users who
signed in with HA's own auth provider.

Both consumers fetch the release **asset** (`hass-oidc-auth.zip`), not the tag
source: the asset is built by the fork's release workflow and contains the
compiled `static/style.css`, which isn't committed — from raw source every
auth_oidc page 404s on its stylesheet. So a version bump means tagging the fork
(letting its workflow build and attach the zip, then publishing the release) and
updating `AUTH_OIDC_VERSION` in both `ha-dev/Dockerfile` and `deploy/push.sh`.

## What does NOT live here

- HA runtime state: `home-assistant_v2.db`, logs, `.storage/`, registry files.
- The generated `auth_oidc.yaml` / `schedulemaster.yaml` / `heater_notify.yaml` /
  `heater_control.yaml` (rendered from env at container start; on a prod HAOS box
  the first and third are created by `deploy/push.sh`, the second by hand, and the
  fourth not at all — heaters there are config entries).
- Heaters themselves. They're config entries in `.storage`, added in the UI.
- The HTTP/CORS settings — HA owns them in `.storage/http` (seeded from env in
  the container, set in the UI on HAOS).
- UI-created helpers/automations (persist in `.storage/`; recreate them here).
- Secrets — the OIDC client secret flows via the `OIDC_CLIENT_SECRET` env var.

## Running / deploying

- **Local dev + Fly demo:** see [`../ha-dev/README.md`](../ha-dev/README.md).
- **HAOS (real deployment):** the box is **provisioned by hand** (onboarding,
  add-ons, HTTP/CORS settings in the UI, and `configuration.yaml` — where you keep
  the `auth_oidc: !include auth_oidc.yaml` line). [`../deploy/`](../deploy/) then
  ships the iterating config via `deploy/push.sh` — `packages/` and repo-tracked
  `custom_components/` (reload for YAML, restart for components). Heaters
  themselves are config entries and need no deploy at all. `deploy/push.sh --oidc` handles the set-once OIDC
  bundle: the pinned `auth_oidc` component, the rendered `auth_oidc.yaml`
  include, and the `sm_oidc_client_secret` in `secrets.yaml`.
