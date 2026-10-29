"""Constants for the heater notification integration."""

import logging

DOMAIN = "heater_notify"
LOGGER = logging.getLogger(__package__)

# --- config keys ------------------------------------------------------------
# All optional. With no api_key the component runs in LOG-ONLY mode: it renders
# every message and logs it, but calls no provider — which is what dev and the
# Fly demo want, and makes an accidental mail to a real pilot impossible there.
CONF_API_KEY = "api_key"
CONF_API_URL = "api_url"
CONF_FROM = "from"
CONF_REPLY_TO = "reply_to"
# When set, EVERY message goes here instead of the pilot. The intended
# recipient stays visible in the subject and body (see logic.build_message).
CONF_REDIRECT_TO = "redirect_to"
# When set, every message goes to the pilot AND a copy goes here, marked the
# same way a redirected one is. Ignored while redirect_to is set.
CONF_COPY_TO = "copy_to"
# Link to the SPA, included in message bodies when set.
CONF_APP_URL = "app_url"

DEFAULT_API_URL = "https://api.resend.com/emails"
# Resend's sandbox sender: needs no domain, but only delivers to the address
# that owns the API key — fine while redirecting, useless once rolled out.
DEFAULT_FROM = "Heater Control <onboarding@resend.dev>"

# --- the service other components call --------------------------------------
SERVICE_SEND = "send"
ATTR_KIND = "kind"
ATTR_TO = "to"
ATTR_CONTEXT = "context"
