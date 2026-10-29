"""The heater notification integration.

One place that turns "tell this pilot about this" into an email, so neither
``schedulemaster`` nor ``heater_control`` grows a mail client — they call the
``heater_notify.send`` service and stay unaware of each other and of the
provider. It owns three things the callers shouldn't each reimplement: the
redirect and copy flags, the log line, and the message wording.

YAML-configured (``heater_notify:`` in configuration.yaml, rendered from env
like the other includes). With no ``api_key`` it runs in log-only mode.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .const import (
    ATTR_CONTEXT,
    ATTR_KIND,
    ATTR_TO,
    CONF_API_KEY,
    CONF_API_URL,
    CONF_APP_URL,
    CONF_COPY_TO,
    CONF_FROM,
    CONF_REDIRECT_TO,
    CONF_REPLY_TO,
    DEFAULT_API_URL,
    DEFAULT_FROM,
    DOMAIN,
    LOGGER,
    SERVICE_SEND,
)
from .logic import KINDS, Message, build_messages
from .transport import EmailTransport, NotifyTransportError

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.All(
            # An empty `!include` file parses as None.
            lambda value: value or {},
            vol.Schema(
                {
                    vol.Optional(CONF_API_KEY): cv.string,
                    vol.Optional(CONF_API_URL, default=DEFAULT_API_URL): cv.string,
                    vol.Optional(CONF_FROM, default=DEFAULT_FROM): cv.string,
                    vol.Optional(CONF_REPLY_TO): cv.string,
                    vol.Optional(CONF_REDIRECT_TO): cv.string,
                    vol.Optional(CONF_COPY_TO): cv.string,
                    vol.Optional(CONF_APP_URL): cv.string,
                }
            ),
        )
    },
    extra=vol.ALLOW_EXTRA,
)

SEND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_KIND): vol.In(KINDS),
        # The pilot's address. Absent/blank is a real case (an SPA schedule made
        # by someone who signed in with HA's own auth carries no claims), and
        # it's dropped with a warning rather than being an error.
        vol.Optional(ATTR_TO): vol.Any(None, cv.string),
        vol.Optional(ATTR_CONTEXT, default=dict): vol.Any(None, dict),
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    conf = config.get(DOMAIN)
    if conf is None:
        return True  # domain present but not configured — nothing to do

    api_key = (conf.get(CONF_API_KEY) or "").strip()
    redirect_to = (conf.get(CONF_REDIRECT_TO) or "").strip() or None
    copy_to = (conf.get(CONF_COPY_TO) or "").strip() or None
    if redirect_to and copy_to:
        LOGGER.warning(
            "both redirect_to and copy_to are set — redirecting, so copy_to is "
            "ignored and no message reaches a pilot"
        )
        copy_to = None
    app_url = (conf.get(CONF_APP_URL) or "").strip() or None

    transport: EmailTransport | None = None
    if api_key:
        transport = EmailTransport(
            async_get_clientsession(hass),
            conf[CONF_API_URL],
            api_key,
            conf[CONF_FROM],
            (conf.get(CONF_REPLY_TO) or "").strip() or None,
        )
        LOGGER.info(
            "sending as %s%s%s",
            conf[CONF_FROM],
            f", redirecting every message to {redirect_to}" if redirect_to else "",
            f", copying every message to {copy_to}" if copy_to else "",
        )
    else:
        LOGGER.warning(
            "no api_key configured — running in log-only mode: messages will be "
            "logged in full but not sent"
        )

    async def _handle_send(call: ServiceCall) -> None:
        kind = call.data[ATTR_KIND]
        intended = call.data.get(ATTR_TO)
        messages = build_messages(
            kind,
            intended,
            call.data.get(ATTR_CONTEXT) or {},
            redirect_to=redirect_to,
            copy_to=copy_to,
            app_url=app_url,
        )
        if not messages:
            LOGGER.warning(
                "not sending a %s message: no email address for the recipient", kind
            )
            return
        for message in messages:
            await _async_deliver(transport, message)

    hass.services.async_register(DOMAIN, SERVICE_SEND, _handle_send, schema=SEND_SCHEMA)
    return True


async def _async_deliver(transport: EmailTransport | None, message: Message) -> None:
    """Send (or, in log-only mode, just log) one message.

    Never raises: a mail problem must not fail whatever the caller was doing —
    turning on a heater matters more than telling someone about it.
    """
    about = f" (for {message.intended_to})" if message.redirected else ""
    if transport is None:
        LOGGER.info(
            'log-only: would send "%s" to %s%s\n%s',
            message.subject,
            message.to,
            about,
            message.text,
        )
        return

    try:
        await transport.async_send(message)
    except NotifyTransportError as err:
        LOGGER.error(
            'failed to send "%s" to %s%s: %s', message.subject, message.to, about, err
        )
        return
    LOGGER.info('sent "%s" to %s%s', message.subject, message.to, about)
    LOGGER.debug("message body:\n%s", message.text)
