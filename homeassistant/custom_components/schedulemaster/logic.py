"""Pure projection logic — no Home Assistant imports, so it unit-tests directly.

Turns a list of ScheduleMaster reservations into the preheat calendar events we
want to show and act on, applying the tail-number → heater mapping, the
warm-forecast skip, and the cancel suppression set.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from .const import ATTR_AIRCRAFT_TYPE, ATTR_N_NUMBER, UID_PREFIX
from .models import Reservation


def normalize_tail(value: object) -> str:
    """Canonicalize a tail number for matching (trim + upper-case)."""
    return str(value or "").strip().upper()


@dataclass(frozen=True)
class HeaterRef:
    """A heater a booking maps to, plus metadata for the event payload."""

    entity_id: str
    aircraft_type: str | None


def build_nnumber_map(
    entities: Iterable[tuple[str, Mapping[str, object]]],
) -> dict[str, HeaterRef]:
    """Map normalized tail number -> HeaterRef from entity attributes.

    ``entities`` is an iterable of ``(entity_id, attributes)``. Any entity that
    carries a non-empty ``n_number`` attribute is eligible (the heater_control
    integration publishes it). First one wins on a collision.
    """
    out: dict[str, HeaterRef] = {}
    for entity_id, attrs in entities:
        attrs = attrs or {}
        tail = normalize_tail(attrs.get(ATTR_N_NUMBER))
        if tail:
            aircraft_type = attrs.get(ATTR_AIRCRAFT_TYPE)
            out.setdefault(
                tail,
                HeaterRef(entity_id, str(aircraft_type).strip() or None if aircraft_type else None),
            )
    return out


@dataclass(frozen=True)
class PreheatEvent:
    """A projected heater-on event derived from a reservation."""

    uid: str
    key: str
    entity_id: str  # heater to turn on
    username: str | None  # pilot name
    user_sub: str | None  # pilot's ScheduleMaster user id (the OIDC `sub`)
    user_email: str | None
    n_number: str | None
    aircraft_type: str | None
    comment: str | None  # flight comment / destination
    start: datetime  # when the heater turns on (flight start - lead)
    end: datetime  # flight start
    flight_start: datetime  # actual scheduled flight start
    flight_end: datetime | None  # actual scheduled flight end


def project_events(
    reservations: Iterable[Reservation],
    nnumber_map: Mapping[str, HeaterRef],
    suppressed: set[str],
    forecast_lookup: Callable[[datetime], float | None] | None,
    *,
    preheat_lead: timedelta,
    warm_threshold_f: float,
    warm_hysteresis_f: float = 0.0,
    projected: set[str] | frozenset[str] = frozenset(),
) -> list[PreheatEvent]:
    """Project reservations into preheat events.

    A reservation is omitted when: it's cancelled (key in ``suppressed``), its
    tail number maps to no heater, or the forecast at flight time is above the
    warm threshold. If the forecast is unknown we keep the event (fail toward
    preheating).

    The warm cutoff has hysteresis. An hourly forecast that drifts either side
    of the threshold between polls would otherwise add and remove the same
    preheat event over and over — the calendar flaps, and with it the trigger
    the turn-on automation hangs off. So a booking already in ``projected``
    (the keys the previous projection emitted) survives until the forecast
    climbs ``warm_hysteresis_f`` *past* the threshold; a booking that has no
    event yet still needs the forecast at or below the bare threshold to get
    one. Between the two temperatures the projection just holds what it has.
    """
    events: list[PreheatEvent] = []
    seen: set[str] = set()
    for res in reservations:
        # The feed repeats a booking verbatim sometimes — the same sch_id and
        # orig_key twice in one schlist response (observed for N737GE). Two
        # events with one uid means the calendar trigger fires twice, which
        # turns into two "your preheat failed" emails for one booking.
        if res.key in seen:
            continue
        seen.add(res.key)
        if res.key in suppressed:
            continue
        if res.maint:
            continue
        ref = nnumber_map.get(normalize_tail(res.n_number))
        if ref is None:
            continue
        if forecast_lookup is not None:
            temp = forecast_lookup(res.start)
            # Deleting takes a warmer forecast than creating did (hysteresis).
            ceiling = warm_threshold_f + (
                warm_hysteresis_f if res.key in projected else 0.0
            )
            if temp is not None and temp > ceiling:
                continue
        events.append(
            PreheatEvent(
                uid=f"{UID_PREFIX}{res.key}",
                key=res.key,
                entity_id=ref.entity_id,
                username=res.pilot_name or None,
                user_sub=res.pilot_user_id,
                user_email=res.pilot_email or None,
                n_number=res.n_number or None,
                aircraft_type=ref.aircraft_type,
                comment=res.destination or None,
                start=res.start - preheat_lead,
                end=res.start,
                flight_start=res.start,
                flight_end=res.end,
            )
        )
    return events


def plan_notifications(
    events: Iterable[PreheatEvent],
    notified: set[str],
    *,
    primed: bool,
    now: datetime,
) -> tuple[list[PreheatEvent], set[str]]:
    """Pick the events worth emailing about, and the seen-set to persist.

    One email per reservation, ever: a booking is "new" the first time it shows
    up as a preheat event, and never again. Because identity is the durable
    ``orig_key``, that survives a restart, a re-poll, and a date change.

    ``primed`` is False only on the very first run against a fresh store, where
    every booking in the lookahead window would otherwise look new — that would
    mail every pilot at once the moment this ships. So the first run records
    what it sees and sends nothing.

    An event whose preheat has already started is recorded but not emailed: a
    "your preheat is scheduled" for a time in the past is noise, and the failure
    notifications already cover a preheat in progress.
    """
    keys = {event.key for event in events}
    if not primed:
        return [], notified | keys
    to_notify = [
        event
        for event in events
        if event.key not in notified and event.start > now
    ]
    return to_notify, notified | keys


def make_forecast_lookup(
    points: list[tuple[datetime, float]],
    max_gap: timedelta,
) -> Callable[[datetime], float | None]:
    """Build a nearest-hour temperature lookup from (datetime, temp) points.

    Returns None when there is no point within ``max_gap`` of the queried time
    (e.g. a flight beyond the forecast horizon).
    """
    pts = sorted((dt, temp) for dt, temp in points if dt is not None)

    def lookup(when: datetime) -> float | None:
        best: float | None = None
        best_gap: float | None = None
        for dt, temp in pts:
            gap = abs((dt - when).total_seconds())
            if best_gap is None or gap < best_gap:
                best_gap, best = gap, temp
        if best is None or best_gap is None:
            return None
        if best_gap > max_gap.total_seconds():
            return None
        return best

    return lookup


def is_empty_glitch(reservation_count: int, previous_was_empty: bool) -> bool:
    """Whether an empty poll should be treated as a failure rather than as data.

    The club's ScheduleMaster account returns an empty ``schlist`` on roughly
    every fifth poll — observed on the prod box at an exact 75-minute cadence,
    with a valid token and no error of any kind. Believing it is expensive:
    ``calendar.schedulemaster`` empties, and the calendar trigger re-fetches its
    upcoming window every 15 minutes, so a preheat that should have started in
    that window can be dropped and the heater never comes on.

    So an *isolated* empty result is a glitch, and the caller keeps the last
    known schedule. Two in a row is taken at face value — a genuinely empty
    schedule (an overnight window, a quiet summer week) must still be able to
    empty the calendar, or cancelled bookings would linger forever.
    """
    return reservation_count == 0 and not previous_was_empty


def prune_stale(
    keys: set[str], current_keys: set[str], *, reservations_seen: bool
) -> set[str]:
    """Drop remembered keys whose reservation is gone, keeping the store bounded.

    Only ever prunes against a poll that actually returned something. Forgetting
    is the dangerous direction for both sets this guards: forgetting a
    notification re-emails a pilot, and forgetting a suppression resurrects a
    preheat the pilot cancelled and turns a heater on. Carrying a few stale keys
    costs nothing by comparison.
    """
    if not reservations_seen:
        return keys
    return keys & current_keys
