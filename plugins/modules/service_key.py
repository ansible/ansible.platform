#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: service_key
author: Martin Slemr (@slemrmartin)
short_description: Edit an existing gateway service key.
description:
    - Edit an existing automation platform gateway service key.
    - Gateway no longer supports creating service keys through its API.
    - If C(present) is used with a missing key, the module attempts to create it and Gateway returns an error.
    - Deprecated creation parameters are ignored when editing an existing key.
options:
    name:
      required: true
      type: str
      description: The name of the AAP Service Key, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    is_active:
      type: bool
      description:
      - flag for setting the active state of the Service Key
      - defaults to true by API
    service_cluster:
      description:
      - The name or ID of the Service Cluster.
      - Deprecated. This parameter is ignored and will be removed in ansible.platform 4.0.0.
      type: str
    algorithm:
      type: str
      description:
      - Algorithm to use for this Service Key.
      - Deprecated. This parameter is ignored and will be removed in ansible.platform 4.0.0.
      choices: ["HS256", "HS384", "HS512"]
    secret:
      type: str
      description:
      - Secret to use for this Service Key.
      - Deprecated. This parameter is ignored and will be removed in ansible.platform 4.0.0.
    secret_length:
      type: int
      description:
      - Number of random bytes in the secret.
      - Deprecated. This parameter is ignored and will be removed in ansible.platform 4.0.0.
    mark_previous_inactive:
      type: bool
      description:
      - If true, any other secret keys for this service become inactive.
      - Deprecated. This parameter is ignored and will be removed in ansible.platform 4.0.0.
extends_documentation_fragment:
- ansible.platform.state_crud
- ansible.platform.auth
"""

EXAMPLES = """
- name: Update an existing service key
  ansible.platform.service_key:
    name: Automation Controller Service Key
    is_active: true

- name: Rename an existing service key
  ansible.platform.service_key:
    name: Automation Controller Service Key
    new_name: New Automation Controller Service Key

- name: Remove an existing service key
  ansible.platform.service_key:
    name: Some Old Automation Controller Service Key
    state: absent
...
"""

RETURN = """
changed:
  description: Whether the service key was updated or deleted.
  returned: always
  type: bool

service_key:
  description: >
    The service key resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present or exists
  type: dict
  contains:
    id:
      description: Numeric database ID of the service key.
      type: int
    name:
      description: Name of the service key.
      type: str
    is_active:
      description: Whether the service key is active.
      type: bool

secret:
  description: >-
    The service key secret value, when present in the API response. Returned
    flat only, with no round-trip-safe nested equivalent. This flat field is
    deprecated in collection version 2026.12 and will be removed in the next
    major collection series.
  returned: when a successful write response includes it
  type: str
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
