"""Tests for the pure projection logic (dependency-free)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sm_under_test import logic
from sm_under_test.logic import HeaterRef
from sm_under_test.models import Reservation

LEAD = timedelta(hours=2)
FLIGHT = datetime(2026, 1, 15, 14, 0, tzinfo=UTC)  # cold January flight
MAP = {"N123AB": HeaterRef("input_boolean.heater_1", "C172")}


def _res(key="k1", n="N123AB", start=FLIGHT, maint=False):
    return Reservation(
        key=key,
        n_number=n,
        start=start,
        end=start + timedelta(hours=2),
        pilot_first="Amy",
        pilot_last="Aviator",
        pilot_email="amy@example.com",
        destination="KJYO",
        pilot_user_id="42",
        maint=maint,
    )


def test_build_nnumber_map_normalizes_and_ignores_blanks():
    entities = [
        ("input_boolean.heater_1", {"n_number": " n123ab ", "aircraft_type": "C172"}),
        ("switch.heater_2", {"n_number": "N9525D"}),
        ("switch.other", {}),
        ("sensor.heater_1_power", {"n_number": None}),
    ]
    m = logic.build_nnumber_map(entities)
    assert m == {
        "N123AB": HeaterRef("input_boolean.heater_1", "C172"),
        "N9525D": HeaterRef("switch.heater_2", None),
    }


def test_project_maps_and_applies_lead():
    events = logic.project_events(
        [_res()], MAP, set(), None, preheat_lead=LEAD, warm_threshold_f=45.0
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.entity_id == "input_boolean.heater_1"
    assert ev.start == FLIGHT - LEAD
    assert ev.end == FLIGHT
    assert ev.flight_start == FLIGHT
    assert ev.flight_end == FLIGHT + timedelta(hours=2)
    assert ev.uid == "sm-k1"
    assert ev.username == "Amy Aviator"
    assert ev.user_sub == "42"
    assert ev.user_email == "amy@example.com"
    assert ev.n_number == "N123AB"
    assert ev.aircraft_type == "C172"
    assert ev.comment == "KJYO"


def test_project_skips_maintenance_reservations():
    events = logic.project_events(
        [_res(maint=True)], MAP, set(), None,
        preheat_lead=LEAD, warm_threshold_f=45.0,
    )
    assert events == []


def test_project_skips_unmapped_tail():
    events = logic.project_events(
        [_res(n="N000ZZ")], MAP, set(), None,
        preheat_lead=LEAD, warm_threshold_f=45.0,
    )
    assert events == []


def test_project_skips_suppressed():
    events = logic.project_events(
        [_res(key="k1")], MAP, {"k1"}, None, preheat_lead=LEAD, warm_threshold_f=45.0
    )
    assert events == []


def test_project_omits_warm_flight():
    warm = lambda when: 60.0  # noqa: E731 — above threshold
    events = logic.project_events(
        [_res()], MAP, set(), warm, preheat_lead=LEAD, warm_threshold_f=45.0
    )
    assert events == []


def test_project_keeps_cold_flight():
    cold = lambda when: 20.0  # noqa: E731
    events = logic.project_events(
        [_res()], MAP, set(), cold, preheat_lead=LEAD, warm_threshold_f=45.0
    )
    assert len(events) == 1


def test_project_holds_existing_event_inside_hysteresis_band():
    """50°F is above the 45°F threshold but below the 55°F release."""
    mild = lambda when: 50.0  # noqa: E731
    events = logic.project_events(
        [_res(key="k1")], MAP, set(), mild,
        preheat_lead=LEAD, warm_threshold_f=45.0, warm_hysteresis_f=10.0,
        projected={"k1"},
    )
    assert len(events) == 1


def test_project_does_not_create_inside_hysteresis_band():
    """Same 50°F, but nothing to hold on to — the bare threshold applies."""
    mild = lambda when: 50.0  # noqa: E731
    events = logic.project_events(
        [_res(key="k1")], MAP, set(), mild,
        preheat_lead=LEAD, warm_threshold_f=45.0, warm_hysteresis_f=10.0,
        projected=set(),
    )
    assert events == []


def test_project_drops_existing_event_past_hysteresis():
    hot = lambda when: 56.0  # noqa: E731 — clears 45 + 10
    events = logic.project_events(
        [_res(key="k1")], MAP, set(), hot,
        preheat_lead=LEAD, warm_threshold_f=45.0, warm_hysteresis_f=10.0,
        projected={"k1"},
    )
    assert events == []


def test_project_keeps_when_forecast_unknown():
    unknown = lambda when: None  # noqa: E731 — fail toward preheating
    events = logic.project_events(
        [_res()], MAP, set(), unknown, preheat_lead=LEAD, warm_threshold_f=45.0
    )
    assert len(events) == 1


def test_make_forecast_lookup_nearest_within_gap():
    pts = [
        (datetime(2026, 1, 15, 13, 0, tzinfo=UTC), 18.0),
        (datetime(2026, 1, 15, 14, 0, tzinfo=UTC), 22.0),
        (datetime(2026, 1, 15, 15, 0, tzinfo=UTC), 25.0),
    ]
    lookup = logic.make_forecast_lookup(pts, timedelta(minutes=90))
    assert lookup(datetime(2026, 1, 15, 14, 10, tzinfo=UTC)) == 22.0


def test_make_forecast_lookup_returns_none_beyond_gap():
    pts = [(datetime(2026, 1, 15, 14, 0, tzinfo=UTC), 22.0)]
    lookup = logic.make_forecast_lookup(pts, timedelta(minutes=90))
    # Query 5 hours away — outside the max gap.
    assert lookup(datetime(2026, 1, 15, 19, 0, tzinfo=UTC)) is None


# --- notification planning --------------------------------------------------

BEFORE_PREHEAT = FLIGHT - LEAD - timedelta(hours=1)


def _events(*keys):
    return logic.project_events(
        [_res(key=k) for k in keys], MAP, set(), None,
        preheat_lead=LEAD, warm_threshold_f=45.0,
    )


def test_first_run_records_everything_and_mails_nobody():
    """Shipping this feature must not blast every pilot already on the schedule."""
    to_notify, notified = logic.plan_notifications(
        _events("k1", "k2"), set(), primed=False, now=BEFORE_PREHEAT
    )
    assert to_notify == []
    assert notified == {"k1", "k2"}


def test_a_new_booking_is_notified_once():
    events = _events("k1")
    to_notify, notified = logic.plan_notifications(
        events, set(), primed=True, now=BEFORE_PREHEAT
    )
    assert [e.key for e in to_notify] == ["k1"]
    assert notified == {"k1"}

    # Same booking on the next poll: already told them.
    again, notified = logic.plan_notifications(
        events, notified, primed=True, now=BEFORE_PREHEAT
    )
    assert again == []
    assert notified == {"k1"}


def test_only_the_booking_we_have_not_seen_is_notified():
    to_notify, notified = logic.plan_notifications(
        _events("k1", "k2"), {"k1"}, primed=True, now=BEFORE_PREHEAT
    )
    assert [e.key for e in to_notify] == ["k2"]
    assert notified == {"k1", "k2"}


def test_a_preheat_already_under_way_is_recorded_but_not_announced():
    """Telling someone their 4:30 preheat is scheduled at 5:00 is just noise."""
    to_notify, notified = logic.plan_notifications(
        _events("k1"), set(), primed=True, now=FLIGHT - timedelta(minutes=30)
    )
    assert to_notify == []
    assert notified == {"k1"}


def test_a_booking_we_never_projected_stays_unnotified():
    """Warm-filtered and cancelled bookings produce no event, so no mail — and
    no seen-key either, so one that later turns cold is a real first appearance."""
    to_notify, notified = logic.plan_notifications(
        [], {"k1"}, primed=True, now=BEFORE_PREHEAT
    )
    assert to_notify == []
    assert notified == {"k1"}


# --- surviving a flaky API --------------------------------------------------


def test_an_isolated_empty_poll_is_treated_as_a_glitch():
    """The club's account returns an empty schlist about every fifth poll."""
    assert logic.is_empty_glitch(0, previous_was_empty=False)


def test_a_second_empty_poll_in_a_row_is_believed():
    """A genuinely empty schedule must still be able to empty the calendar."""
    assert not logic.is_empty_glitch(0, previous_was_empty=True)


def test_a_poll_with_results_is_never_a_glitch():
    assert not logic.is_empty_glitch(11, previous_was_empty=True)
    assert not logic.is_empty_glitch(11, previous_was_empty=False)


def test_pruning_drops_keys_whose_reservation_is_gone():
    assert logic.prune_stale(
        {"k1", "k2", "gone"}, {"k1", "k2"}, reservations_seen=True
    ) == {"k1", "k2"}


def test_an_empty_poll_prunes_nothing():
    """Forgetting is the dangerous direction: it re-emails pilots, and it
    resurrects preheats a pilot cancelled."""
    assert logic.prune_stale(
        {"k1", "k2"}, set(), reservations_seen=False
    ) == {"k1", "k2"}


def test_a_genuinely_empty_schedule_does_prune():
    assert logic.prune_stale({"k1"}, set(), reservations_seen=True) == set()


def test_the_duplicate_email_sequence_from_prod():
    """Poll, empty poll, poll — the pilot is emailed once, not twice.

    This is the bug observed on the box: an empty result wiped the seen-set,
    so the next good poll saw five brand-new bookings and re-sent all five.
    """
    events = _events("k1")
    notified, primed = set(), True

    to_notify, notified = logic.plan_notifications(
        events, notified, primed=primed, now=BEFORE_PREHEAT
    )
    assert [e.key for e in to_notify] == ["k1"]

    # The empty poll: nothing is pruned, so nothing is forgotten.
    notified = logic.prune_stale(notified, set(), reservations_seen=False)
    assert notified == {"k1"}

    to_notify, notified = logic.plan_notifications(
        events, notified, primed=primed, now=BEFORE_PREHEAT
    )
    assert to_notify == []


def test_a_booking_repeated_in_the_feed_yields_one_event():
    """schlist returns some bookings twice, byte-identical (seen on N737GE).

    Two events share one uid, so the calendar trigger fires twice and the pilot
    gets two "your preheat failed" emails for a single booking.
    """
    events = logic.project_events(
        [_res(key="k1"), _res(key="k1")], MAP, set(), None,
        preheat_lead=LEAD, warm_threshold_f=45.0,
    )
    assert [e.key for e in events] == ["k1"]


def test_distinct_bookings_are_all_kept():
    events = logic.project_events(
        [_res(key="k1"), _res(key="k2")], MAP, set(), None,
        preheat_lead=LEAD, warm_threshold_f=45.0,
    )
    assert [e.key for e in events] == ["k1", "k2"]
