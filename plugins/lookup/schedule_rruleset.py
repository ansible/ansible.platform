# (c) 2020 Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
name: schedule_rruleset
author: John Westcott IV (@john-westcott-iv)
short_description: Generate an rruleset string
requirements:
  - pytz
  - python-dateutil >= 2.7.0
description:
  - Returns a string representing a set of rrules and exrules, suitable for the O(ansible.platform.schedule#module:rrule) option.
seealso:
  - plugin: ansible.platform.schedule_rrule
    plugin_type: lookup
  - module: ansible.platform.schedule
options:
  _terms:
    description:
      - The start date of the ruleset.
      - Used for all frequencies.
      - Format should be YYYY-MM-DD [HH:MM:SS].
    required: true
    type: str
  timezone:
    description:
      - The timezone to use for this ruleset.
      - Used for all frequencies.
      - Format should be as US/Eastern.
      - Defaults to America/New_York.
    type: str
  rules:
    description:
      - Array of rules in the rruleset.
    type: list
    elements: dict
    required: true
    suboptions:
      frequency:
        description:
          - The frequency of the schedule.
          - none - Run this schedule once.
          - minute - Run this schedule every x minutes.
          - hour - Run this schedule every x hours.
          - day - Run this schedule every x days.
          - week - Run this schedule weekly.
          - month - Run this schedule monthly.
        type: str
        required: true
        choices: ['none', 'minute', 'hour', 'day', 'week', 'month']
      interval:
        description:
          - The repetition in months, weeks, days, hours or minutes.
          - Used for all types except none.
        type: int
      end_on:
        description:
          - How to end this schedule.
          - If this is not defined, this schedule will never end.
          - If this is a positive integer, this schedule will end after this number of occurrences.
          - If this is a date in the format YYYY-MM-DD [HH:MM:SS], this schedule ends after this date.
          - Used for all types except none.
        type: str
      bysetpos:
        description:
          - Specify an occurrence number, corresponding to the nth occurrence of the rule inside the frequency period.
          - A comma-separated list of positions (first, second, third, fourth or last).
        type: str
      bymonth:
        description:
          - The months this schedule will run on.
          - A comma-separated list which can contain values 1-12.
        type: str
      bymonthday:
        description:
          - The day of the month this schedule will run on.
          - A comma-separated list which can contain values 1-31.
        type: str
      byyearday:
        description:
          - The year day numbers to run this schedule on.
          - A comma-separated list which can contain values 1-366.
        type: str
      byweekno:
        description:
          - The week numbers to run this schedule on.
          - A comma-separated list which can contain values as described in ISO8601.
        type: str
      byweekday:
        description:
          - The days to run this schedule on.
          - A comma-separated list which can contain values monday, tuesday, wednesday, thursday, friday, saturday, sunday.
        type: str
      byhour:
        description:
          - The hours to run this schedule on.
          - A comma-separated list which can contain values 0-23.
        type: str
      byminute:
        description:
          - The minutes to run this schedule on.
          - A comma-separated list which can contain values 0-59.
        type: str
      include:
        description:
          - If this rule should be included (RRULE) or excluded (EXRULE).
        type: bool
        default: true
...
"""

EXAMPLES = """
- name: Create a ruleset for everyday except Sundays
  ansible.builtin.set_fact:
    complex_rule: "{{ lookup('ansible.platform.schedule_rruleset', '2022-04-30 10:30:45', rules=rrules, timezone='UTC') }}"
  vars:
    rrules:
      - frequency: 'day'
        interval: 1
      - frequency: 'day'
        interval: 1
        byweekday: 'sunday'
        include: false
...
"""

RETURN = """
_raw:
  description:
    - String in the rruleset format.
  type: str
...
"""

import re  # noqa: E402
from datetime import datetime  # noqa: E402

from ansible.errors import AnsibleError  # noqa: E402
from ansible.module_utils.parsing.convert_bool import boolean  # noqa: E402
from ansible.plugins.lookup import LookupBase  # noqa: E402

try:
    import pytz
    from dateutil import rrule
    from dateutil import tz as dateutil_tz
except ImportError as imp_exc:
    LIBRARY_IMPORT_ERROR = imp_exc
else:
    LIBRARY_IMPORT_ERROR = None

VALID_RULE_OPTIONS = frozenset(
    (
        "frequency",
        "interval",
        "end_on",
        "bysetpos",
        "bymonth",
        "bymonthday",
        "byyearday",
        "byweekno",
        "byweekday",
        "byhour",
        "byminute",
        "include",
    )
)


class LookupModule(LookupBase):
    def __init__(self, *args, **kwargs):
        if LIBRARY_IMPORT_ERROR:
            raise AnsibleError("{0}".format(LIBRARY_IMPORT_ERROR)) from LIBRARY_IMPORT_ERROR
        super().__init__(*args, **kwargs)

        self.frequencies = {
            "none": rrule.DAILY,
            "minute": rrule.MINUTELY,
            "hour": rrule.HOURLY,
            "day": rrule.DAILY,
            "week": rrule.WEEKLY,
            "month": rrule.MONTHLY,
        }

        self.weekdays = {
            "monday": rrule.MO,
            "tuesday": rrule.TU,
            "wednesday": rrule.WE,
            "thursday": rrule.TH,
            "friday": rrule.FR,
            "saturday": rrule.SA,
            "sunday": rrule.SU,
        }

        self.set_positions = {
            "first": 1,
            "second": 2,
            "third": 3,
            "fourth": 4,
            "last": -1,
        }

    @staticmethod
    def parse_date_time(date_string, timezone=None):
        try:
            parsed = datetime.strptime(date_string, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            parsed = datetime.strptime(date_string, "%Y-%m-%d")

        if timezone:
            zone = dateutil_tz.gettz(timezone)
            if zone is None:
                raise AnsibleError("Timezone {0} is not available in python-dateutil".format(timezone))
            # Controller 2.7 uses the first occurrence of a repeated time and the post-transition
            # offset for a gap. Use the resolved offset, but keep the requested wall time.
            local = parsed.replace(tzinfo=zone, fold=0)
            return parsed - dateutil_tz.resolve_imaginary(local).utcoffset()
        return parsed

    @staticmethod
    def process_integer(field_name, rule, min_value, max_value, rule_number):
        # Accept a single int, a string of comma-separated ints (with or
        # without spaces), or a list of ints/strings.
        values = rule[field_name]
        if isinstance(values, int):
            values = [values]
        elif isinstance(values, str):
            values = values.split(",")
        elif not isinstance(values, (list, tuple)):
            raise AnsibleError("In rule {0} {1} must be an integer or a list of integers".format(rule_number, field_name))

        return_values = []
        for value in values:
            value = str(value).strip()
            if not re.match(r"^\d+$", value) or int(value) < min_value or int(value) > max_value:
                raise AnsibleError("In rule {0} {1} must be between {2} and {3}".format(rule_number, field_name, min_value, max_value))
            return_values.append(int(value))
        return return_values

    @staticmethod
    def process_list(field_name, rule, valid_list, rule_number):
        values = rule[field_name]
        if isinstance(values, str):
            values = values.split(",")
        elif not isinstance(values, (list, tuple)):
            raise AnsibleError("In rule {0} {1} must be a string or a list of strings".format(rule_number, field_name))

        return_values = []
        for value in values:
            value = str(value).strip().lower()
            if value not in valid_list:
                raise AnsibleError("In rule {0} {1} must only contain values in {2}".format(rule_number, field_name, ", ".join(valid_list.keys())))
            return_values.append(valid_list[value])
        return return_values

    def run(self, terms, variables=None, **kwargs):
        if len(terms) != 1:
            raise AnsibleError("You may only pass one schedule type in at a time")

        try:
            start_date = LookupModule.parse_date_time(terms[0])
        except Exception as e:
            raise AnsibleError("The start date must be in the format YYYY-MM-DD [HH:MM:SS]") from e

        if not kwargs.get("rules", None):
            raise AnsibleError("You must include rules to be in the ruleset via the rules parameter")

        timezone = kwargs.get("timezone", "America/New_York")
        if not isinstance(timezone, str) or timezone not in pytz.all_timezones:
            raise AnsibleError("Timezone parameter is not valid")

        if not isinstance(kwargs["rules"], list):
            raise AnsibleError("The rules parameter must be a list of dictionaries")

        rules = []
        got_at_least_one_rule = False
        for rule_index, rule in enumerate(kwargs["rules"]):
            rule_number = rule_index + 1
            if not isinstance(rule, dict):
                raise AnsibleError("Rule {0} must be a dictionary".format(rule_number))
            invalid_options = sorted(set(rule.keys()) - VALID_RULE_OPTIONS)
            if invalid_options:
                raise AnsibleError("Rule {0} has invalid options: {1}".format(rule_number, ", ".join(invalid_options)))
            frequency = rule.get("frequency", None)
            if not frequency:
                raise AnsibleError("Rule {0} is missing a frequency".format(rule_number))
            if not isinstance(frequency, str) or frequency not in self.frequencies:
                raise AnsibleError("Frequency of rule {0} is invalid {1}".format(rule_number, frequency))

            interval = rule.get("interval", 1)
            if isinstance(interval, str) and re.match(r"^\s*\d+\s*$", interval):
                interval = int(interval)
            if isinstance(interval, bool) or not isinstance(interval, int) or interval < 1:
                raise AnsibleError("In rule {0} interval must be a positive integer".format(rule_number))

            try:
                include = boolean(rule.get("include", True), strict=True)
            except TypeError as e:
                raise AnsibleError("In rule {0} include must be a boolean".format(rule_number)) from e

            rrule_kwargs = {
                "freq": self.frequencies[frequency],
                "interval": interval,
                "dtstart": start_date,
            }
            until_is_utc = False

            if frequency == "none":
                rrule_kwargs["count"] = 1
            elif "end_on" in rule:
                end_on = str(rule["end_on"])
                if re.match(r"^\d+$", end_on):
                    count = int(end_on)
                    if count < 1:
                        raise AnsibleError("In rule {0} end_on must be a positive integer or a date".format(rule_number))
                    rrule_kwargs["count"] = count
                else:
                    try:
                        # DTSTART carries a TZID, so RFC 5545 requires UNTIL in UTC.
                        rrule_kwargs["until"] = LookupModule.parse_date_time(end_on, timezone)
                        until_is_utc = True
                    except (TypeError, ValueError, OverflowError) as e:
                        raise AnsibleError("In rule {0} end_on must either be an integer or in the format YYYY-MM-DD [HH:MM:SS]".format(rule_number)) from e

            if "bysetpos" in rule:
                rrule_kwargs["bysetpos"] = self.process_list("bysetpos", rule, self.set_positions, rule_number)

            if "bymonth" in rule:
                rrule_kwargs["bymonth"] = self.process_integer("bymonth", rule, 1, 12, rule_number)

            if "bymonthday" in rule:
                rrule_kwargs["bymonthday"] = self.process_integer("bymonthday", rule, 1, 31, rule_number)

            if "byyearday" in rule:
                rrule_kwargs["byyearday"] = self.process_integer("byyearday", rule, 1, 366, rule_number)

            if "byweekno" in rule:
                rrule_kwargs["byweekno"] = self.process_integer("byweekno", rule, 1, 52, rule_number)

            if "byweekday" in rule:
                rrule_kwargs["byweekday"] = self.process_list("byweekday", rule, self.weekdays, rule_number)

            if "byhour" in rule:
                rrule_kwargs["byhour"] = self.process_integer("byhour", rule, 0, 23, rule_number)

            if "byminute" in rule:
                rrule_kwargs["byminute"] = self.process_integer("byminute", rule, 0, 59, rule_number)

            try:
                generated_rule = str(rrule.rrule(**rrule_kwargs))
            except Exception as e:
                raise AnsibleError("Failed to parse rrule for rule {0} {1}: {2}".format(rule_number, str(rrule_kwargs), e)) from e

            if until_is_utc:
                generated_rule = re.sub(r"(UNTIL=\d{8}T\d{6})(?=;|$)", r"\1Z", generated_rule, flags=re.MULTILINE)

            # AWX requires an interval. rrule omits INTERVAL when it is 1.
            if interval == 1:
                generated_rule = "{0};INTERVAL=1".format(generated_rule)

            if rule_index == 0:
                # rrule separates DTSTART and RRULE with a newline and cannot emit a TZID.
                generated_rule = generated_rule.replace("\n", " ").replace("DTSTART:", "DTSTART;TZID={0}:".format(timezone))
            else:
                # Only the first rule carries DTSTART in a ruleset.
                generated_rule = generated_rule.split("\n")[1]

            if not include:
                generated_rule = generated_rule.replace("RRULE", "EXRULE")
            else:
                got_at_least_one_rule = True

            rules.append(generated_rule)

        if not got_at_least_one_rule:
            raise AnsibleError("A ruleset must contain at least one RRULE")

        rruleset_str = " ".join(rules)

        try:
            rrule.rrulestr(rruleset_str)
        except Exception as e:
            raise AnsibleError("Failed to parse generated rule set via rruleset {0}".format(e)) from e

        return [rruleset_str]
