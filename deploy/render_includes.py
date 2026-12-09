#!/usr/bin/env python3
"""Render the prod HAOS box's YAML includes from deploy/.env.

Called by push.sh --oidc / --notify into a staging dir (HA_CONFIG_DIR); it
writes every include and push.sh ships only the ones its flags asked for. Emits
YAML text directly (stdlib only, no PyYAML) so the ``!secret`` tag survives
verbatim — the OIDC client secret and the mail API key are both ``!secret``
references whose values push.sh writes to the box's secrets.yaml. HTTP/CORS
settings live in the HA UI, not here.
"""
import os

OUT = os.environ["HA_CONFIG_DIR"]
SECRET_KEY = "sm_oidc_client_secret"
NOTIFY_SECRET_KEY = "heater_notify_api_key"


def _bool(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _q(s):
    """Double-quote + escape a scalar (always valid YAML; HA parses it fine)."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_auth_oidc():
    return (
        "\n".join(
            [
                f"client_id: {_q(os.environ.get('OIDC_CLIENT_ID', 'home-assistant'))}",
                # Value lives in secrets.yaml (push.sh manages it), not inline.
                f"client_secret: !secret {SECRET_KEY}",
                f"discovery_url: {_q(os.environ.get('OIDC_DISCOVERY_URL', ''))}",
                f"display_name: {_q(os.environ.get('OIDC_DISPLAY_NAME', 'OpenID Connect (SSO)'))}",
                # Shown on the login pages; unset keeps the component's own icon.
                *(
                    [f"icon_url: {_q(os.environ['OIDC_ICON_URL'])}"]
                    if os.environ.get("OIDC_ICON_URL")
                    else []
                ),
                # The proxy only hands out `email` under the email scope.
                "additional_scopes:",
                "  - email",
                "features:",
                "  automatic_user_linking: true",
                "  automatic_person_creation: true",
                "  include_groups_scope: false",
                f"  force_https: {'true' if _bool('OIDC_FORCE_HTTPS') else 'false'}",
                "claims:",
                "  display_name: name",
                "  username: preferred_username",
                # Stored on the user's OIDC credential for user matching later
                # (`sub` is the raw ScheduleMaster userid, unhashed).
                "  extra:",
                "    - email",
                "    - sub",
            ]
        )
        + "\n"
    )


def render_heater_notify():
    """heater_notify block. The api_key is always a !secret reference (push.sh
    upserts the value), so the include itself carries nothing sensitive and can
    be read on the box. Optional settings are emitted only when set in .env; the
    component's own defaults cover the rest.

    HN_REDIRECT_TO is the safety valve — while it's set, every message goes
    there instead of to a pilot."""
    lines = [f"api_key: !secret {NOTIFY_SECRET_KEY}"]
    for env, key in (
        ("HN_API_URL", "api_url"),
        ("HN_FROM", "from"),
        ("HN_REPLY_TO", "reply_to"),
        ("HN_REDIRECT_TO", "redirect_to"),
        ("HN_COPY_TO", "copy_to"),
        ("HN_APP_URL", "app_url"),
    ):
        val = os.environ.get(env, "").strip()
        if val:
            lines.append(f"{key}: {_q(val)}")
    return "\n".join(lines) + "\n"


def main():
    for name, render in (
        ("auth_oidc.yaml", render_auth_oidc),
        ("heater_notify.yaml", render_heater_notify),
    ):
        with open(os.path.join(OUT, name), "w") as f:
            f.write(render())
        print(f"[render] wrote {name}")


if __name__ == "__main__":
    main()
