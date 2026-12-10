# (c) 2026, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Redact dynamic settings values before returning them from action plugins."""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

ENCRYPTED_VALUE = "$encrypted$"
REDACTED_VALUE = "$redacted$"
SENSITIVE_SETTING_MARKERS = (
    "PASSWORD",
    "SECRET",
    "TOKEN",
    "PRIVATE_KEY",
    "CLIENT_KEY",
    "CLIENT_CERT",
    "CA_CERT",
    "KEY_PEM",
    "CERT_PEM",
)
GATEWAY_NON_SENSITIVE_SETTINGS = frozenset(
    {
        "GATEWAY_TOKEN_NAME",
        "GATEWAY_ACCESS_TOKEN_EXPIRATION",
        "PASSWORD_MIN_LENGTH",
        "PASSWORD_MIN_DIGITS",
        "PASSWORD_MIN_UPPER",
        "PASSWORD_MIN_SPECIAL",
    }
)


def is_sensitive_setting(name):
    """Return whether a dynamic setting name may contain a secret."""
    upper_name = str(name).upper()
    return any(marker in upper_name for marker in SENSITIVE_SETTING_MARKERS)


def redact_setting_value(name, value, *, non_sensitive_names=frozenset()):
    """Redact a setting value while preserving null and encrypted placeholders."""
    if is_sensitive_setting(name) and str(name).upper() not in non_sensitive_names:
        if value is None or value == ENCRYPTED_VALUE:
            return value
        return REDACTED_VALUE
    if isinstance(value, dict):
        return redact_settings(value, non_sensitive_names=non_sensitive_names)
    if isinstance(value, list):
        return [redact_setting_value(name, item, non_sensitive_names=non_sensitive_names) for item in value]
    return value


def redact_settings(settings, *, non_sensitive_names=frozenset()):
    """Redact sensitive values in a settings mapping, including nested maps."""
    if not isinstance(settings, dict):
        return settings
    return {key: redact_setting_value(key, value, non_sensitive_names=non_sensitive_names) for key, value in settings.items()}


def redact_gateway_settings(settings):
    """Redact Gateway secrets while retaining documented non-secret setting values."""
    return redact_settings(settings, non_sensitive_names=GATEWAY_NON_SENSITIVE_SETTINGS)
