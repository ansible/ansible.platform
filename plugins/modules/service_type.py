#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, Bryan Havenstein <@bhavenst>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: service_type
author: Bryan Havenstein (@bhavenst)
short_description: Configure a gateway service type.
description:
    - Configure an automation platform gateway service type.
options:
    name:
      required: true
      type: str
      description: The name of the AAP Service Type, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    ping_url:
      type: str
      description: Ping/status API path for service type
    login_path:
      type: str
      description: API path to login for the service type
    logout_path:
      type: str
      description: API path to logout for the service type
    service_index_path:
      type: str
      description: API path to resource service index endpoint for the service type

extends_documentation_fragment:
- ansible.platform.state
- ansible.platform.auth
"""

EXAMPLES = """
- name: Add service type
  ansible.platform.service_type:
    name: eda
    ping_url: /api/eda/v1/status/
    login_path: /v1/auth/session/login/
    logout_path: /v1/auth/session/logout/
    service_index_path: /service-index/
    state: present

- name: Delete service cluster
  ansible.platform.service_type:
    name: eda
    state: absent

- name: Check if service type exists
  ansible.platform.service_type:
    name: eda
    state: exists
...
"""

RETURN = """
changed:
  description: Whether the service type was created, updated, or deleted.
  returned: always
  type: bool

service_type:
  description: >
    The service type resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the service type.
      type: int
    name:
      description: Name of the service type.
      type: str
    ping_url:
      description: Ping/status API path for the service type.
      type: str
    login_path:
      description: API path to log in for the service type.
      type: str
    logout_path:
      description: API path to log out for the service type.
      type: str
    service_index_path:
      description: API path to the resource service index endpoint for the service type.
      type: str
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
