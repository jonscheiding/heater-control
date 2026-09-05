# Self-provisioning Home Assistant image for the heater-control dev + demo stack.
#
# Build from the REPO ROOT so it can COPY both the reference config
# (homeassistant/) and this dir's tooling (ha-dev/):
#   docker build -f ha-dev/Dockerfile -t heater-control-ha:dev .
#
# The same image serves local dev (docker compose, bind-mounted packages) and
# the Fly demo (volume-less, HC_STAGE_CONFIG=1). Everything env-specific is
# rendered at start by docker-entrypoint.sh. A bind-mounted or volume /config
# hides anything baked at /config, so config is staged under /opt/provision and
# copied into /config at container start.

FROM ghcr.io/home-assistant/home-assistant:stable

# auth_oidc is fetched from a tagged RELEASE of our hass-oidc-auth fork at build
# time — no HACS, no runtime download. The fork adds the two options this project
# needs (features.disable_device_code_login, claims.extra); see
# ../homeassistant/README.md. Use the release asset, not the tag source: it
# carries the compiled static/style.css, while the source only ships the Tailwind
# input.css, so the login pages would 404 on their stylesheet.
ARG AUTH_OIDC_REPO="jonscheiding/hass-oidc-auth"
ARG AUTH_OIDC_VERSION="v1.2.1-alpha1" # keep in sync with deploy/push.sh

# The release zip has the component files at its root, so it extracts straight
# into the custom_component dir. Downloads use Python stdlib.
RUN set -eux; \
    mkdir -p /opt/provision/custom_components/auth_oidc /tmp/dl; \
    get() { python -c "import sys,urllib.request as u; req=u.Request(sys.argv[1],headers={'User-Agent':'heater-control-build'}); open(sys.argv[2],'wb').write(u.urlopen(req).read())" "$1" "$2"; }; \
    get "https://github.com/${AUTH_OIDC_REPO}/releases/download/${AUTH_OIDC_VERSION}/hass-oidc-auth.zip" /tmp/dl/auth_oidc.zip; \
    python -m zipfile -e /tmp/dl/auth_oidc.zip /opt/provision/custom_components/auth_oidc; \
    rm -rf /tmp/dl

# Reference config (baked; staged into /config at start).
COPY homeassistant/configuration.yaml /opt/provision/configuration.yaml
COPY homeassistant/packages /opt/provision/packages
# Repo-tracked custom components (schedulemaster, heater_control, ...) merge
# alongside the auth_oidc dir materialized above; the entrypoint stages them
# into /config.
COPY homeassistant/custom_components /opt/provision/custom_components
# Demo heater roster; render_config.py turns it into the heater_control include
# that the integration imports as config entries.
COPY homeassistant/heaters.demo.json /opt/provision/heaters.demo.json

# Tooling.
COPY ha-dev/render_config.py /opt/provision/render_config.py
COPY ha-dev/setup.py /opt/provision/setup.py
COPY ha-dev/docker-entrypoint.sh /opt/provision/docker-entrypoint.sh
RUN chmod +x /opt/provision/docker-entrypoint.sh

ENTRYPOINT ["/opt/provision/docker-entrypoint.sh"]
