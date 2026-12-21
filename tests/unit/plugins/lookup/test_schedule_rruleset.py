import pytest
from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.lookup.schedule_rruleset import LookupModule
from dateutil import rrule, tz

START = "2022-04-30 10:30:45"
DAILY = {"frequency": "day", "interval": 1}


def run_lookup(rules, start=START, **kwargs):
    return LookupModule().run([start], {}, rules=rules, **kwargs)[0]


@pytest.mark.parametrize(
    ("rules", "start", "expected"),
    [
        pytest.param(
            [{"frequency": "day", "interval": 1, "byweekday": "monday"}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=DAILY;BYDAY=MO;INTERVAL=1",
            id="every-monday",
        ),
        pytest.param(
            [DAILY, {"frequency": "day", "interval": 1, "byweekday": "sunday", "include": False}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=DAILY;INTERVAL=1 EXRULE:FREQ=DAILY;BYDAY=SU;INTERVAL=1",
            id="every-day-except-sunday",
        ),
        pytest.param(
            [DAILY, {"frequency": "day", "interval": 1, "bymonth": "4", "bymonthday": 30, "include": False}],
            "2023-04-28 17:00:00",
            "DTSTART;TZID=UTC:20230428T170000 RRULE:FREQ=DAILY;INTERVAL=1 EXRULE:FREQ=DAILY;BYMONTH=4;BYMONTHDAY=30;INTERVAL=1",
            id="every-day-except-april-30",
        ),
        pytest.param(
            [
                {"frequency": "minute", "interval": 5},
                {"frequency": "minute", "interval": 5, "byweekday": "monday", "byhour": [17, 18], "include": False},
            ],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=MINUTELY;INTERVAL=5 EXRULE:FREQ=MINUTELY;INTERVAL=5;BYDAY=MO;BYHOUR=17,18",
            id="every-5-minutes-except-monday-evening",
        ),
        pytest.param(
            [
                {
                    "frequency": "minute",
                    "byweekday": ["monday", "tuesday", "wednesday", "thursday", "friday"],
                    "interval": 15,
                    "byhour": list(range(10, 19)),
                },
                {
                    "frequency": "minute",
                    "interval": 1,
                    "byweekday": "monday,tuesday,wednesday, thursday,friday",
                    "byhour": 18,
                    "byminute": list(range(3, 60)),
                    "include": False,
                },
            ],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=MINUTELY;INTERVAL=15;BYDAY=MO,TU,WE,TH,FR;BYHOUR=10,11,12,13,14,15,16,17,18 "
            "EXRULE:FREQ=MINUTELY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=18;BYMINUTE={0};INTERVAL=1".format(",".join(str(m) for m in range(3, 60))),
            id="weekday-business-hours",
        ),
        pytest.param(
            [{"frequency": "month", "interval": 1, "byweekday": "saturday", "bymonthday": list(range(12, 19))}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=MONTHLY;BYMONTHDAY=12,13,14,15,16,17,18;BYDAY=SA;INTERVAL=1",
            id="saturday-between-12-and-18",
        ),
        pytest.param(
            [{"frequency": "day", "interval": 1, "byweekday": "monday, Tuesday, WEDNESDAY"}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=DAILY;BYDAY=MO,TU,WE;INTERVAL=1",
            id="case-insensitive-weekdays",
        ),
        pytest.param(
            [{"frequency": "none"}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=DAILY;COUNT=1;INTERVAL=1",
            id="run-once",
        ),
        pytest.param(
            [{"frequency": "week", "interval": 2, "end_on": 3}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=3",
            id="integer-end-on",
        ),
        pytest.param(
            [{"frequency": "month", "interval": 1, "bysetpos": "last", "byweekday": "friday"}],
            START,
            "DTSTART;TZID=UTC:20220430T103045 RRULE:FREQ=MONTHLY;BYSETPOS=-1;BYDAY=FR;INTERVAL=1",
            id="last-friday-of-month",
        ),
    ],
)
def test_rruleset(rules, start, expected):
    result = run_lookup(rules, start=start, timezone="UTC")
    assert result == expected
    rrule.rrulestr(result)


def test_default_timezone_is_new_york():
    assert run_lookup([DAILY]).startswith("DTSTART;TZID=America/New_York:20220430T103045 ")


def test_until_is_converted_to_utc():
    result = run_lookup(
        [DAILY, {"frequency": "day", "interval": 1, "end_on": "2022-05-10 08:00:00", "byweekday": "sunday", "include": False}],
        timezone="America/Los_Angeles",
    )
    assert result == (
        "DTSTART;TZID=America/Los_Angeles:20220430T103045 RRULE:FREQ=DAILY;INTERVAL=1 EXRULE:FREQ=DAILY;UNTIL=20220510T150000Z;BYDAY=SU;INTERVAL=1"
    )
    rrule.rrulestr(result)


@pytest.mark.parametrize("include", ["false", "no", "off", 0, False])
def test_include_accepts_ansible_booleans(include):
    result = run_lookup([DAILY, {"frequency": "day", "interval": 1, "byweekday": "sunday", "include": include}], timezone="UTC")
    assert result.endswith("EXRULE:FREQ=DAILY;BYDAY=SU;INTERVAL=1")


@pytest.mark.parametrize(("interval", "expected"), [("1", "INTERVAL=1"), ("3", "INTERVAL=3")])
def test_interval_accepts_numeric_strings(interval, expected):
    result = run_lookup([{"frequency": "day", "interval": interval}], timezone="UTC")
    assert result.count("INTERVAL=") == 1
    assert expected in result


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
    result = run_lookup([{"frequency": "day", "interval": 1, "end_on": end_on}], start="2024-11-01 01:45:00", timezone="America/New_York")
    assert "UNTIL={0};".format(expected_until) in result


def test_until_rejects_timezone_missing_from_dateutil(monkeypatch):
    monkeypatch.setattr(tz, "gettz", lambda name: None)
    with pytest.raises(AnsibleError, match="Timezone America/New_York is not available in python-dateutil"):
        run_lookup([{"frequency": "day", "end_on": "2027-03-14"}], timezone="America/New_York")


def test_rules_are_not_mutated():
    rules = [{"frequency": "day", "interval": 1, "byweekday": "monday,tuesday", "byhour": "1, 2"}]
    run_lookup(rules, timezone="UTC")
    assert rules == [{"frequency": "day", "interval": 1, "byweekday": "monday,tuesday", "byhour": "1, 2"}]


@pytest.mark.parametrize(
    ("rules", "kwargs", "message"),
    [
        pytest.param([], {}, "You must include rules to be in the ruleset via the rules parameter", id="no-rules"),
        pytest.param([DAILY, {"interval": 1}], {}, "Rule 2 is missing a frequency", id="missing-frequency"),
        pytest.param([DAILY, {"frequency": "asdf"}], {}, "Frequency of rule 2 is invalid asdf", id="invalid-frequency"),
        pytest.param([DAILY, {"frequency": "day", "bogus": 1}], {}, "Rule 2 has invalid options: bogus", id="invalid-option"),
        pytest.param(
            [DAILY, {"frequency": "day", "end_on": "junk"}],
            {},
            r"In rule 2 end_on must either be an integer or in the format YYYY-MM-DD \[HH:MM:SS\]",
            id="invalid-end-on",
        ),
        pytest.param([DAILY, {"frequency": "day", "byweekday": "junk"}], {}, "In rule 2 byweekday must only contain values", id="invalid-byweekday"),
        pytest.param([DAILY, {"frequency": "month", "bymonthday": "a"}], {}, "In rule 2 bymonthday must be between 1 and 31", id="bymonthday-alpha"),
        pytest.param([DAILY, {"frequency": "month", "bymonthday": "-1"}], {}, "In rule 2 bymonthday must be between 1 and 31", id="bymonthday-negative"),
        pytest.param([DAILY, {"frequency": "month", "bymonthday": "32"}], {}, "In rule 2 bymonthday must be between 1 and 31", id="bymonthday-too-big"),
        pytest.param(
            [DAILY, {"frequency": "month", "bysetpos": "junk"}],
            {},
            "In rule 2 bysetpos must only contain values in first, second, third, fourth, last",
            id="invalid-bysetpos",
        ),
        pytest.param([DAILY], {"timezone": "junk"}, "Timezone parameter is not valid", id="invalid-timezone"),
        pytest.param([DAILY, {"frequency": "day", "interval": 0}], {}, "In rule 2 interval must be a positive integer", id="interval-zero"),
        pytest.param([DAILY, {"frequency": "day", "interval": -1}], {}, "In rule 2 interval must be a positive integer", id="interval-negative"),
        pytest.param([DAILY, {"frequency": "day", "interval": "junk"}], {}, "In rule 2 interval must be a positive integer", id="interval-junk"),
        pytest.param([DAILY, {"frequency": "day", "interval": 2.9}], {}, "In rule 2 interval must be a positive integer", id="interval-float"),
        pytest.param([DAILY, {"frequency": "day", "interval": "2.9"}], {}, "In rule 2 interval must be a positive integer", id="interval-float-string"),
        pytest.param([DAILY, {"frequency": "day", "interval": True}], {}, "In rule 2 interval must be a positive integer", id="interval-true"),
        pytest.param([DAILY, {"frequency": "day", "interval": None}], {}, "In rule 2 interval must be a positive integer", id="interval-none"),
        pytest.param([DAILY, {"frequency": "day", "include": "maybe"}], {}, "In rule 2 include must be a boolean", id="include-junk"),
        pytest.param([DAILY, {"frequency": "day", "end_on": "0"}], {}, "In rule 2 end_on must be a positive integer or a date", id="end-on-zero"),
        pytest.param([DAILY, {"frequency": "day", "byweekday": 1}], {}, "In rule 2 byweekday must be a string or a list of strings", id="byweekday-scalar"),
        pytest.param([DAILY, {"frequency": "day", "byhour": 1.5}], {}, "In rule 2 byhour must be an integer or a list of integers", id="byhour-float"),
        pytest.param([DAILY, {"frequency": ["day"]}], {}, "Frequency of rule 2 is invalid", id="frequency-list"),
        pytest.param([DAILY], {"timezone": ["UTC"]}, "Timezone parameter is not valid", id="timezone-list"),
        pytest.param(
            [DAILY, {"frequency": "month", "bysetpos": [1]}],
            {},
            "In rule 2 bysetpos must only contain values in first, second, third, fourth, last",
            id="bysetpos-int",
        ),
        pytest.param([DAILY, {"frequency": "day", "byweekday": [1]}], {}, "In rule 2 byweekday must only contain values", id="byweekday-int"),
        pytest.param({"frequency": "day"}, {}, "The rules parameter must be a list of dictionaries", id="rules-dict"),
        pytest.param([DAILY, "day"], {}, "Rule 2 must be a dictionary", id="rule-string"),
        pytest.param(
            [{"frequency": "day", "include": False}, {"frequency": "day", "byweekday": "sunday", "include": False}],
            {},
            "A ruleset must contain at least one RRULE",
            id="only-exclude-rules",
        ),
    ],
)
def test_rruleset_errors(rules, kwargs, message):
    with pytest.raises(AnsibleError, match=message):
        run_lookup(rules, **kwargs)


def test_invalid_start_date():
    with pytest.raises(AnsibleError, match=r"The start date must be in the format YYYY-MM-DD \[HH:MM:SS\]"):
        run_lookup([DAILY], start="junk")


def test_requires_one_term():
    with pytest.raises(AnsibleError, match="You may only pass one schedule type in at a time"):
        LookupModule().run([], {}, rules=[DAILY])
