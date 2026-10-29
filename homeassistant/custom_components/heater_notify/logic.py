"""Pure message logic — no Home Assistant imports, so it unit-tests directly.

Decides *where* a message actually goes (the redirect and copy flags) and *what
it says*.
Everything here is a plain function over plain data: the HA layer supplies the
context and hands the rendered message to the transport.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape

# --- message kinds ----------------------------------------------------------
KIND_PREHEAT_SCHEDULED = "preheat_scheduled"
KIND_PREHEAT_FAILED = "preheat_failed"
KINDS = (KIND_PREHEAT_SCHEDULED, KIND_PREHEAT_FAILED)

# --- why a preheat failed ---------------------------------------------------
# The heater never got the command (we couldn't reach it, or it never reported
# back on), or it took the command and then drew no power — which on these
# plugs means the cord isn't in the airplane.
REASON_UNREACHABLE = "unreachable"
REASON_NO_ACK = "no_ack"
REASON_NO_POWER = "no_power"
REASONS = (REASON_UNREACHABLE, REASON_NO_ACK, REASON_NO_POWER)

FAILURE_HEADLINE = {
    REASON_UNREACHABLE: "we couldn't reach the heater",
    REASON_NO_ACK: "the heater didn't respond",
    REASON_NO_POWER: "the heater isn't drawing any power",
}

FAILURE_DETAIL = {
    REASON_UNREACHABLE: (
        "Home Assistant couldn't reach the switch, so the heater was never told "
        "to turn on. Its plug may have lost power or dropped off the network."
    ),
    REASON_NO_ACK: (
        "The heater was told to turn on but never reported back that it did, so "
        "we can't confirm it's heating."
    ),
    REASON_NO_POWER: (
        "The heater switched on but is drawing essentially no power, which "
        "usually means the heater cord isn't plugged into the airplane."
    ),
}

SIGNATURE = "Heater Control"


@dataclass(frozen=True)
class Message:
    """A rendered message and the two addresses that describe it."""

    kind: str
    to: str  # where it is actually being sent
    intended_to: str  # who it is about — differs from `to` when redirecting
    subject: str
    text: str
    html: str

    @property
    def redirected(self) -> bool:
        return self.to.lower() != self.intended_to.lower()


def as_datetime(value: object) -> datetime | None:
    """Accept a datetime or an ISO-8601 string; anything else is None.

    Callers inside HA pass real datetimes; a hand-fired service call from the
    Developer Tools passes strings, and both should render the same.
    """
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def format_when(value: object) -> str | None:
    """Format a datetime as ``Tue Sep 9 at 6:00 AM``, or None if unusable.

    Built from parts rather than one strftime: the no-pad directives (``%-d``,
    ``%-I``) that would do this in one pass aren't portable across the C
    libraries HA ships on.
    """
    when = as_datetime(value)
    if when is None:
        return None
    hour = when.hour % 12 or 12
    stamp = f"{when:%a %b} {when.day} at {hour}:{when:%M %p}"
    # Name the zone when there is a name for it ("EST"), but not when %Z falls
    # back to the raw offset ("UTC-05:00") — that's noise in a subject line, and
    # it's what a datetime parsed from an ISO string with an offset produces.
    zone = when.strftime("%Z")
    offset_only = zone.startswith(("+", "-")) or (
        zone.startswith("UTC") and zone != "UTC"
    )
    if not zone or offset_only:
        return stamp
    return f"{stamp} {zone}"


def resolve_recipient(intended: str | None, redirect_to: str | None) -> str | None:
    """Where the message actually goes; None when there's nobody to tell.

    A blank intended address is dropped even when redirecting — a message we
    can't attribute to a pilot isn't worth sending to anyone.
    """
    intended = (intended or "").strip()
    if not intended:
        return None
    return (redirect_to or "").strip() or intended


def _aircraft(context: dict) -> str:
    """``N628FN (C182)``, degrading to whichever half we have."""
    tail = str(context.get("n_number") or "").strip()
    if tail and not tail.upper().startswith("N"):
        tail = f"N{tail}"
    kind = str(context.get("aircraft_type") or "").strip()
    if tail and kind:
        return f"{tail} ({kind})"
    return tail or kind or "your airplane"


def _greeting(context: dict) -> str:
    name = str(context.get("pilot_name") or "").strip()
    # ScheduleMaster gives us "First Last"; first name alone reads better.
    first = name.split(" ")[0] if name else ""
    return f"Hi {first}," if first else "Hi,"


def _lines(*parts: str | None) -> list[str]:
    return [p for p in parts if p]


def _render_scheduled(context: dict, app_url: str | None) -> tuple[str, list[str]]:
    aircraft = _aircraft(context)
    flight_at = format_when(context.get("flight_at"))
    heater_on_at = format_when(context.get("heater_on_at"))

    subject = f"Preheat scheduled for {aircraft}"
    if flight_at:
        subject = f"{subject} — {flight_at}"

    body = _lines(
        _greeting(context),
        f"Your engine preheat for {aircraft} is scheduled.",
        f"Heater turns on: {heater_on_at}" if heater_on_at else None,
        f"Flight starts: {flight_at}" if flight_at else None,
        "The heater turns itself off on its own — you don't need to do anything. "
        "You can check on it, start it early, or cancel the preheat in the app."
        if app_url
        else "The heater turns itself off on its own — you don't need to do anything.",
        app_url,
    )
    return subject, body


def _render_failed(context: dict, app_url: str | None) -> tuple[str, list[str]]:
    aircraft = _aircraft(context)
    reason = str(context.get("reason") or "")
    headline = FAILURE_HEADLINE.get(reason, "the preheat didn't start")
    detail = FAILURE_DETAIL.get(
        reason, "The preheat didn't start and we're not sure why."
    )
    flight_at = format_when(context.get("flight_at"))

    subject = f"Preheat problem: {aircraft} — {headline}"
    body = _lines(
        _greeting(context),
        f"Your preheat for {aircraft} may not be working: {headline}.",
        detail,
        f"Your flight is at {flight_at}." if flight_at else None,
        "It's worth checking the airplane before you count on a warm engine."
        + (" You can see its current state in the app." if app_url else ""),
        app_url,
    )
    return subject, body


RENDERERS = {
    KIND_PREHEAT_SCHEDULED: _render_scheduled,
    KIND_PREHEAT_FAILED: _render_failed,
}


def build_message(
    kind: str,
    intended_to: str | None,
    context: dict | None = None,
    *,
    redirect_to: str | None = None,
    app_url: str | None = None,
    copy: bool = False,
) -> Message | None:
    """Render a message, or None when there's no usable recipient or kind.

    ``copy`` only changes the wording of the note on a message that isn't going
    to its intended recipient: a copy says the pilot got it too.
    """
    renderer = RENDERERS.get(kind)
    if renderer is None:
        return None
    to = resolve_recipient(intended_to, redirect_to)
    if to is None:
        return None

    intended = (intended_to or "").strip()
    subject, body = renderer(context or {}, (app_url or "").strip() or None)

    if to.lower() != intended.lower():
        # Keep a redirected message attributable, in the subject line so it's
        # visible in the inbox list and in the body so a forward carries it.
        subject = f"[→ {intended}] {subject}"
        note = (
            f"(Copy — this message was also sent to {intended}.)"
            if copy
            else f"(Redirected — this message was for {intended}.)"
        )
        body = [note, *body]

    body = [*body, "—", SIGNATURE]
    return Message(
        kind=kind,
        to=to,
        intended_to=intended,
        subject=subject,
        text="\n\n".join(body),
        html="\n".join(f"<p>{escape(line)}</p>" for line in body),
    )


def build_messages(
    kind: str,
    intended_to: str | None,
    context: dict | None = None,
    *,
    redirect_to: str | None = None,
    copy_to: str | None = None,
    app_url: str | None = None,
) -> list[Message]:
    """Every message one send produces: the pilot's, plus a copy when asked.

    ``copy_to`` is ``redirect_to`` that also lets the pilot's message through.
    A redirect wins over it — the redirect is the safety valve, and a copy must
    never be the thing that lets mail reach a pilot.
    """
    if (redirect_to or "").strip():
        message = build_message(
            kind, intended_to, context, redirect_to=redirect_to, app_url=app_url
        )
        return [message] if message else []

    message = build_message(kind, intended_to, context, app_url=app_url)
    if message is None:
        return []
    copy = build_message(
        kind, intended_to, context, redirect_to=copy_to, app_url=app_url, copy=True
    )
    # A copy to the pilot's own address would just be a duplicate.
    return [message, copy] if copy and copy.redirected else [message]
