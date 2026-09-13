"""Thin async client for the ScheduleMaster JSON API.

Two endpoints, both GET on ``<base_url>/SMapi.aspx``:

  findToken   ?c=findToken&username=&pwd=            -> {response:{accounts:[{token}]}}
  schlist     ?t=<token>&c=schlist&res_list=&st_date=&en_date=&uid=0&purge=F

Tokens are short-lived, so ``async_list_reservations`` fetches a fresh token on
every call. ``parse_reservation`` is a pure helper so it can be unit-tested
against captured payloads without a live account.
"""

from __future__ import annotations

from datetime import UTC, datetime, tzinfo

import aiohttp

from .const import LOGGER, RES_LIST
from .models import (
    TOKEN_EXPIRED,
    Reservation,
    error_code,
    parse_reservation,
    yymmdd,
)

__all__ = [
    "Reservation",
    "TOKEN_EXPIRED",
    "ScheduleMasterApi",
    "ScheduleMasterAuthError",
    "ScheduleMasterError",
    "parse_reservation",
    "yymmdd",
]


class ScheduleMasterError(Exception):
    """Base error for ScheduleMaster API problems."""


class ScheduleMasterAuthError(ScheduleMasterError):
    """Credentials were rejected / no token returned."""


class ScheduleMasterApi:
    """Fetches reservations from ScheduleMaster."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        base_url: str,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")

    async def _get_json(self, params: dict[str, str]) -> dict:
        url = f"{self._base_url}/SMapi.aspx"
        try:
            async with self._session.get(url, params=params) as resp:
                resp.raise_for_status()
                # The API serves JSON but sometimes with a non-JSON content-type,
                # so don't let aiohttp's content-type guard reject it.
                return await resp.json(content_type=None)
        except aiohttp.ClientError as err:
            raise ScheduleMasterError(f"ScheduleMaster request failed: {err}") from err

    async def async_get_token(self) -> str:
        data = await self._get_json(
            {"c": "findToken", "username": self._username, "pwd": self._password}
        )
        accounts = (data.get("response") or {}).get("accounts") or []
        token = accounts[0].get("token") if accounts else None
        if not token:
            raise ScheduleMasterAuthError(
                "ScheduleMaster returned no token (check username/password)"
            )
        return str(token)

    async def async_list_reservations(
        self, start: datetime, end: datetime, tz: tzinfo = UTC
    ) -> list[Reservation]:
        params = {
            "c": "schlist",
            "res_list": RES_LIST,
            "st_date": yymmdd(start),
            "en_date": yymmdd(end),
            "uid": "0",
            "purge": "F",
        }
        data = await self._get_json({**params, "t": await self.async_get_token()})

        # findToken hands back the same token until it expires, so a poll can
        # pick up one that dies in flight: the API answers
        # {"error": 102, "desc": "Token expired or not found"} — an error with no
        # `response` key, which read as "no bookings" until this was noticed.
        # Re-authenticating gets a fresh one, so retry the call once.
        if error_code(data) == TOKEN_EXPIRED:
            LOGGER.info("schlist: token expired mid-poll; re-authenticating")
            data = await self._get_json({**params, "t": await self.async_get_token()})
        if (err := error_code(data)) is not None:
            raise ScheduleMasterError(
                f"schlist returned error {err}: {data.get('desc') or data}"
            )

        rows = data.get("response")
        if rows is None or rows == []:
            # A zero-row schedule is indistinguishable from an API hiccup in the
            # caller, and the club's account produces these intermittently — so
            # record what actually came back rather than just how many rows it
            # had. Truncated: this carries pilot names and emails.
            LOGGER.warning(
                "schlist returned no reservations; raw payload was %s",
                str(data)[:300],
            )
            return []
        if not isinstance(rows, list):
            raise ScheduleMasterError("schlist response was not a list")

        kept: list[Reservation] = []
        unusable: list[object] = []
        for row in rows:
            parsed = parse_reservation(row, tz) if isinstance(row, dict) else None
            if parsed is None:
                unusable.append(row)
            else:
                kept.append(parsed)
        if unusable:
            # A silently dropped row is a booking that never becomes a preheat,
            # so the heater never comes on for it. Worth a warning on its own,
            # and it's the other way a poll can report zero reservations.
            LOGGER.warning(
                "schlist: dropped %d of %d row(s) as unusable (need N_NO, a "
                "parseable sch_start, and orig_key or sch_id); first was %s",
                len(unusable),
                len(rows),
                str(unusable[0])[:300],
            )
        return kept
