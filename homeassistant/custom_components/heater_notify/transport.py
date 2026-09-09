"""Sends a rendered message through an email provider's HTTP API.

The payload shape is Resend's (``POST /emails`` with a bearer key), which
Postmark and SES-via-API are close enough to that swapping providers is a
change to this file alone. HTTP rather than SMTP so there's no pip dependency
and nothing to keep off the event loop — HA's own aiohttp session does the work.
"""

from __future__ import annotations

import aiohttp

from .logic import Message


class NotifyTransportError(Exception):
    """The provider rejected the message or couldn't be reached."""


class EmailTransport:
    """Posts messages to the provider's send endpoint."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_url: str,
        api_key: str,
        sender: str,
        reply_to: str | None = None,
    ) -> None:
        self._session = session
        self._api_url = api_url
        self._api_key = api_key
        self._sender = sender
        self._reply_to = reply_to

    async def async_send(self, message: Message) -> None:
        payload: dict[str, object] = {
            "from": self._sender,
            "to": [message.to],
            "subject": message.subject,
            "text": message.text,
            "html": message.html,
        }
        if self._reply_to:
            payload["reply_to"] = self._reply_to

        try:
            async with self._session.post(
                self._api_url,
                json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"},
            ) as resp:
                if resp.status >= 400:
                    # The body carries the actual reason (unverified domain,
                    # bad key, malformed address); truncate so a provider error
                    # page can't flood the log.
                    detail = (await resp.text())[:300]
                    raise NotifyTransportError(
                        f"provider returned {resp.status}: {detail}"
                    )
        except aiohttp.ClientError as err:
            raise NotifyTransportError(f"request failed: {err}") from err
