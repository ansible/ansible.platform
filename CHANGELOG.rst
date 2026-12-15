==============================
ansible.platform Release Notes
==============================

.. contents:: Topics

v2.6.20261215
=============

Breaking Changes / Porting Guide
--------------------------------

- service_key - Gateway no longer supports creating service keys through its API. The legacy creation parameters are deprecated and ignored, and a missing key returns Gateway's create error (https://issues.redhat.com/browse/AAP-65516).

Bugfixes
--------

- authenticator_map - set the ``aap_request_timeout`` examples to 25 seconds; using 0 will fail with ``URLError <urlopen error [Errno 115] Operation now in progress>``.
- module_utils - import ``CookieJar``, ``HTTPError``, ``quote``, ``urlencode`` and ``urlparse`` from the Python standard library instead of ``ansible.module_utils.six``, and compare against ``str`` rather than ``six.string_types``. ansible-core deprecated ``ansible.module_utils.six`` and removes it in 2.24, and every module built on ``AAPModule`` was returning an extra deprecation entry because of the import.
- role_user_assignment - fail with the list of known content types when a role definition uses an unrecognised one, instead of guessing an endpoint by pluralising the suffix and reporting a confusing 404.
- role_user_assignment - resolve the assignment object against the service that owns it instead of always querying the Gateway. The endpoint was derived from the bare content_type suffix, so every role outside ``shared.organization`` and ``shared.team`` looked the object up at ``api/gateway/v1/<plural>/`` and failed with ``HTTP Error 404: Not Found`` - for example ``api/gateway/v1/inventories/`` for an ``awx.inventory`` role and ``api/gateway/v1/jobtemplates/`` for an ``awx.jobtemplate`` role. Lookups now use the shared resource type map, so Controller, EDA and Hub resources resolve through their own APIs (https://issues.redhat.com/browse/AAP-103670).
- role_user_assignment - skip the name lookup when an entry in ``object_ids`` is already a numeric id. Because ``object_ids`` is declared ``elements: str`` even numeric ids were sent through a name search that relies on the Gateway-only ``or__id`` filter.
- settings - compare setting values as strings so integer and string forms of the same value (for example ``15`` vs ``"15"``) are treated as unchanged and CasC/settings runs stay idempotent (https://issues.redhat.com/browse/AAP-56524).

v2.6.20260930
=============

Minor Changes
-------------

- service_cluster - add ``outlier_detection_split_external_local_origin_errors`` and ``outlier_detection_consecutive_local_origin_failure`` options (https://issues.redhat.com/browse/AAP-76998).

Breaking Changes / Porting Guide
--------------------------------

- role_user_assignment - removed deprecated parameter ``object_id`` (singular). It was deprecated in favour of ``object_ids`` (plural list). Replace any use of ``object_id: <n>`` with ``object_ids: ["<n>"]``.
- user - removed deprecated parameters ``organizations``, ``is_platform_auditor``, ``authenticators``, and ``authenticator_uid`` (and its alias ``auditor``). These were deprecated in 2.6.20251106 with removal date 2026-01-31. Use ``ansible.platform.role_user_assignment`` to assign organization membership or platform auditor roles, and ``associated_authenticators`` to configure authenticator associations.

Bugfixes
--------

- authenticator_user - map the API ``provider`` field to ``authenticator`` so repeated moves are idempotent (https://issues.redhat.com/browse/AAP-38532).
- gateway_api lookup - automatically read exported ``GATEWAY_HOSTNAME``, ``GATEWAY_USERNAME``, ``GATEWAY_PASSWORD``, ``GATEWAY_VERIFY_SSL``, ``GATEWAY_API_TOKEN``, and ``GATEWAY_REQUEST_TIMEOUT`` values, with the supported ``AAP_*`` aliases as fallback. Explicit lookup options take precedence.
- role_team_assignment - allow resource-level ``type`` values (for example ``projects``, ``activations``) in ``assignment_objects`` instead of rejecting all types other than ``organizations`` and ``teams``.
- role_team_assignment - validate ``assignment_objects`` ``type`` against the role definition ``content_type`` before API calls, preventing Gateway 400/500 errors when the wrong resource type is used for name-based lookup (https://issues.redhat.com/browse/AAP-75240).

v2.6.20260504
=============

v2.6.20260306
=============

v2.6.20251106
=============

v2.6.20250924
=============

v1.0.0
======

