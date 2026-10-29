"""Message logic: who a message goes to, and what it says."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from hn_under_test import logic

FLIGHT = datetime(2026, 1, 6, 6, 0, tzinfo=UTC)
HEATER_ON = datetime(2026, 1, 6, 4, 30, tzinfo=UTC)

SCHEDULED = {
    "n_number": "628FN",
    "aircraft_type": "C182",
    "pilot_name": "Amy Archer",
    "flight_at": FLIGHT,
    "heater_on_at": HEATER_ON,
}


def build(**kwargs):
    """build_message with the scheduled-preheat defaults."""
    kwargs.setdefault("kind", logic.KIND_PREHEAT_SCHEDULED)
    kwargs.setdefault("intended_to", "amy@example.com")
    kwargs.setdefault("context", SCHEDULED)
    return logic.build_message(**kwargs)


# --- recipient resolution ---------------------------------------------------


def test_no_redirect_goes_to_the_pilot():
    assert logic.resolve_recipient("amy@example.com", None) == "amy@example.com"


def test_redirect_wins_over_the_pilot():
    assert logic.resolve_recipient("amy@example.com", "jon@example.com") == (
        "jon@example.com"
    )


@pytest.mark.parametrize("intended", [None, "", "   "])
def test_no_address_sends_nowhere_even_when_redirecting(intended):
    """A message we can't attribute isn't worth sending to anyone."""
    assert logic.resolve_recipient(intended, "jon@example.com") is None
    assert build(intended_to=intended, redirect_to="jon@example.com") is None


def test_unknown_kind_renders_nothing():
    assert build(kind="nope") is None


# --- redirection is visible -------------------------------------------------


def test_redirected_message_names_its_intended_recipient():
    msg = build(redirect_to="jon@example.com")
    assert msg.to == "jon@example.com"
    assert msg.intended_to == "amy@example.com"
    assert msg.redirected
    assert msg.subject.startswith("[→ amy@example.com] ")
    assert "amy@example.com" in msg.text


def test_message_to_the_pilot_is_not_marked_redirected():
    msg = build()
    assert not msg.redirected
    assert not msg.subject.startswith("[")
    assert "Redirected" not in msg.text


def test_redirect_to_the_same_address_is_not_a_redirect():
    msg = build(redirect_to="AMY@example.com")
    assert not msg.redirected
    assert not msg.subject.startswith("[")


# --- copying ----------------------------------------------------------------


def build_all(**kwargs):
    """build_messages with the scheduled-preheat defaults."""
    kwargs.setdefault("kind", logic.KIND_PREHEAT_SCHEDULED)
    kwargs.setdefault("intended_to", "amy@example.com")
    kwargs.setdefault("context", SCHEDULED)
    return logic.build_messages(**kwargs)


def test_no_flags_sends_just_the_pilots_message():
    (msg,) = build_all()
    assert msg.to == "amy@example.com"
    assert not msg.redirected


def test_copy_goes_to_the_pilot_and_the_copy_address():
    pilot, copy = build_all(copy_to="jon@example.com")
    assert pilot.to == "amy@example.com"
    assert not pilot.redirected
    assert copy.to == "jon@example.com"
    assert copy.intended_to == "amy@example.com"
    assert copy.subject.startswith("[→ amy@example.com] ")
    assert "also sent to amy@example.com" in copy.text
    assert "Redirected" not in copy.text


def test_redirect_wins_over_copy():
    """A copy must never be what lets mail through to a pilot."""
    (msg,) = build_all(redirect_to="jon@example.com", copy_to="ops@example.com")
    assert msg.to == "jon@example.com"
    assert "Redirected" in msg.text


def test_copy_to_the_pilots_own_address_is_not_a_duplicate():
    (msg,) = build_all(copy_to="AMY@example.com")
    assert msg.to == "amy@example.com"


@pytest.mark.parametrize("intended", [None, "", "   "])
def test_no_address_sends_nowhere_even_when_copying(intended):
    assert build_all(intended_to=intended, copy_to="jon@example.com") == []


# --- times ------------------------------------------------------------------


def test_format_when_reads_like_a_person_wrote_it():
    assert logic.format_when(datetime(2026, 1, 6, 6, 5)) == "Tue Jan 6 at 6:05 AM"


def test_format_when_uses_a_twelve_hour_clock():
    assert logic.format_when(datetime(2026, 1, 6, 0, 30)).endswith("12:30 AM")
    assert logic.format_when(datetime(2026, 1, 6, 13, 0)).endswith("1:00 PM")


def test_format_when_accepts_an_iso_string():
    """A service call fired by hand from Developer Tools passes strings."""
    assert logic.format_when("2026-01-06T06:05:00") == "Tue Jan 6 at 6:05 AM"


@pytest.mark.parametrize("value", [None, "", "sometime tuesday", 17])
def test_format_when_drops_what_it_cannot_parse(value):
    assert logic.format_when(value) is None


def test_a_time_we_cannot_parse_is_left_out_rather_than_faked():
    msg = build(context={**SCHEDULED, "flight_at": "whenever"})
    assert "Flight starts" not in msg.text
    assert "Heater turns on" in msg.text


# --- the scheduled-preheat message -----------------------------------------


def test_scheduled_message_leads_with_the_aircraft_and_time():
    msg = build()
    assert msg.subject == (
        "Preheat scheduled for N628FN (C182) — Tue Jan 6 at 6:00 AM UTC"
    )
    assert msg.text.startswith("Hi Amy,")
    assert "Heater turns on: Tue Jan 6 at 4:30 AM UTC" in msg.text
    assert "Flight starts: Tue Jan 6 at 6:00 AM UTC" in msg.text


def test_an_aware_time_names_its_zone():
    """Pilots read these on a phone that may not be in the club's timezone."""
    assert logic.format_when(FLIGHT).endswith(" UTC")
    assert logic.format_when(datetime(2026, 1, 6, 6, 0)) == "Tue Jan 6 at 6:00 AM"


def test_a_named_zone_is_spelled_out():
    club = ZoneInfo("America/New_York")
    assert logic.format_when(datetime(2026, 1, 6, 6, 0, tzinfo=club)) == (
        "Tue Jan 6 at 6:00 AM EST"
    )


def test_a_bare_offset_is_not_printed_as_a_zone_name():
    """An ISO string with an offset yields "UTC-05:00" from %Z — noise."""
    assert logic.format_when("2026-01-06T06:00:00-05:00") == "Tue Jan 6 at 6:00 AM"


def test_tail_number_gets_its_n_back():
    """Heaters store the tail without the leading N; pilots read it with one."""
    assert "N628FN" in build().subject


def test_tail_number_that_already_has_an_n_is_left_alone():
    msg = build(context={**SCHEDULED, "n_number": "N9525D"})
    assert "N9525D" in msg.subject
    assert "NN9525D" not in msg.subject


def test_missing_aircraft_type_just_drops_the_parenthetical():
    msg = build(context={**SCHEDULED, "aircraft_type": None})
    assert "Preheat scheduled for N628FN — " in msg.subject


def test_missing_pilot_name_still_greets():
    msg = build(context={**SCHEDULED, "pilot_name": ""})
    assert msg.text.startswith("Hi,")


def test_app_url_is_included_only_when_configured():
    assert "https://heaters.example" in build(app_url="https://heaters.example").text
    assert "http" not in build().text


# --- the failure message ----------------------------------------------------


def failure(reason):
    return logic.build_message(
        logic.KIND_PREHEAT_FAILED,
        "amy@example.com",
        {**SCHEDULED, "reason": reason},
    )


@pytest.mark.parametrize("reason", logic.REASONS)
def test_every_failure_reason_says_what_went_wrong(reason):
    msg = failure(reason)
    assert logic.FAILURE_HEADLINE[reason] in msg.subject
    assert logic.FAILURE_DETAIL[reason] in msg.text
    assert "N628FN" in msg.subject


def test_unplugged_failure_tells_the_pilot_to_check_the_cord():
    assert "plugged into the airplane" in failure(logic.REASON_NO_POWER).text


def test_unrecognized_failure_reason_still_sends_something_useful():
    msg = failure("gremlins")
    assert "N628FN" in msg.subject
    assert "not sure why" in msg.text


# --- rendering --------------------------------------------------------------


def test_html_body_escapes_the_text():
    msg = build(context={**SCHEDULED, "aircraft_type": "<script>"})
    assert "<script>" not in msg.html
    assert "&lt;script&gt;" in msg.html


def test_both_bodies_are_signed():
    msg = build()
    assert msg.text.endswith(logic.SIGNATURE)
    assert logic.SIGNATURE in msg.html
