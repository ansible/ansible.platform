from datetime import datetime, timezone

import pytest
from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.lookup import schedule_rrule
from ansible_collections.ansible.platform.plugins.lookup.schedule_rrule import LookupModule
from dateutil import tz


@pytest.mark.parametrize(
    ("frequency", "kwargs", "expected"),
    [
        (
            "none",
            {"start_date": "2020-04-16"},
            "DTSTART;TZID=America/New_York:20200416T000000 RRULE:FREQ=DAILY;COUNT=1;INTERVAL=1",
        ),
        (
            "minute",
            {"start_date": "2020-04-16 03:45:07", "end_on": "2"},
            "DTSTART;TZID=America/New_York:20200416T034507 RRULE:FREQ=MINUTELY;COUNT=2;INTERVAL=1",
        ),
        (
            "minute",
            {"start_date": "2020-04-16 03:45:07", "end_on": "2020-04-17 03:45:07", "timezone": "America/Los_Angeles"},
            "DTSTART;TZID=America/Los_Angeles:20200416T034507 RRULE:FREQ=MINUTELY;UNTIL=20200417T104507Z;INTERVAL=1",
        ),
        (
            "week",
            {"start_date": "2020-04-16 03:45:07", "on_days": "saturday,monday , friday"},
            "DTSTART;TZID=America/New_York:20200416T034507 RRULE:FREQ=WEEKLY;BYDAY=MO,FR,SA;INTERVAL=1",
        ),
        (
            "month",
            {"start_date": "2020-04-16 03:45:07", "on_the": "second sunday"},
            "DTSTART;TZID=America/New_York:20200416T034507 RRULE:FREQ=MONTHLY;BYSETPOS=2;BYDAY=SU;INTERVAL=1",
        ),
    ],
)
def test_get_rrule(frequency, kwargs, expected):
    assert LookupModule().get_rrule(frequency, kwargs) == [expected]


@pytest.mark.parametrize(
    ("frequency", "kwargs", "message"),
    [
        ("invalid", {}, "Frequency of invalid is invalid"),
        ("minute", {"end_on": "junk"}, "Parameter end_on must either be an integer"),
        ("week", {"on_days": "junk"}, "Parameter on_days must only contain values"),
        (
            "month",
            {"month_day_number": "1", "on_the": "first monday"},
            "Month based frequencies can have month_day_number or on_the but not both",
        ),
        ("month", {"month_day_number": "0"}, "month_day_number must be between 1 and 31"),
        ("month", {"on_the": "second invalid"}, "Weekday portion of on_the parameter is not valid"),
        ("month", {"timezone": "invalid"}, "Timezone parameter is not valid"),
    ],
)
def test_get_rrule_errors(frequency, kwargs, message):
    with pytest.raises(AnsibleError, match=message):
        LookupModule().get_rrule(frequency, kwargs)


@pytest.mark.parametrize(
    ("end_on", "expected_until"),
    [
        # 01:30 happens twice on 2024-11-03; Controller resolves a local UNTIL to the first (EDT) one.
        pytest.param("2024-11-03 01:30:00", "20241103T053000Z", id="ambiguous-fall-back"),
        # 02:30 does not exist on 2027-03-14; Controller uses the post-transition (EDT) offset.
        pytest.param("2027-03-14 02:30:00", "20270314T063000Z", id="nonexistent-spring-forward"),
    ],
)
def test_until_matches_controller_dst_coercion(end_on, expected_until):
    result = LookupModule().get_rrule("day", {"start_date": "2024-11-01 01:45:00", "end_on": end_on, "timezone": "America/New_York"})[0]
    assert "UNTIL={0};".format(expected_until) in result


def test_until_rejects_timezone_missing_from_dateutil(monkeypatch):
    monkeypatch.setattr(tz, "gettz", lambda name: None)
    with pytest.raises(AnsibleError, match="Timezone America/New_York is not available in python-dateutil"):
        LookupModule().get_rrule("day", {"end_on": "2027-03-14", "timezone": "America/New_York"})


def test_lookup_run_requires_one_term():
    with pytest.raises(AnsibleError, match="You may only pass one schedule type in at a time"):
        LookupModule().run([], {})

    with pytest.raises(AnsibleError, match="You may only pass one schedule type in at a time"):
        LookupModule().run(["day", "week"], {})


def test_default_start_date_uses_selected_timezone(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            now_utc = datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            return now_utc.astimezone(tz) if tz else now_utc.replace(tzinfo=None)

    monkeypatch.setattr(schedule_rrule, "datetime", FrozenDateTime)

    assert LookupModule().get_rrule("none", {"timezone": "Asia/Tokyo"}) == ["DTSTART;TZID=Asia/Tokyo:20250101T090000 RRULE:FREQ=DAILY;COUNT=1;INTERVAL=1"]
