#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2017, Wayne Witzel III <wayne@riotousliving.com>
# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

# This module is implemented as an action plugin.
# See plugins/action/organization.py for the implementation.

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: organization
author: Red Hat (@RedHatOfficial)
short_description: Configure a gateway organization
description:
  - Configure an automation platform gateway organizations.
  - This module uses the persistent connection manager for improved performance.
version_added: "1.0.0"

options:
  name:
    description:
      - The name of the organization, must be unique
    required: true
    type: str

  new_name:
    description:
      - Setting this option will change the existing name (looked up via the name field)
    type: str

  description:
    description:
      - The description of the Organization
    type: str

  default_environment:
    description:
      - Default execution environment for Controller jobs run by this organization.
      - This is updated on the Controller organization associated with the Gateway organization.
    type: str

  max_hosts:
    description:
      - Maximum number of hosts allowed in Controller inventories for this organization.
      - This is updated on the Controller organization associated with the Gateway organization.
    type: int

  opa_query_path:
    description:
      - OPA policy query path evaluated before job execution in this organization.
      - This is updated on the Controller organization associated with the Gateway organization.
    type: str

  instance_groups:
    description:
      - Controller instance groups associated with this organization.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  notification_templates_started:
    description:
      - Controller notification templates to send when organization jobs start.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  notification_templates_success:
    description:
      - Controller notification templates to send when organization jobs succeed.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  notification_templates_error:
    description:
      - Controller notification templates to send when organization jobs fail.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  notification_templates_approvals:
    description:
      - Controller notification templates to send for organization approvals.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  galaxy_credentials:
    description:
      - Controller Galaxy credentials associated with this organization.
      - Accepts names, IDs, or named URLs.
    type: list
    elements: str

  state:
    description:
      - Desired state of the organization.
      - C(present) ensures the organization exists (create or update); idempotent.
      - C(absent) removes the organization; idempotent if already absent.
      - C(exists) reads and returns the current organization (no change).
      - C(enforced) ensures the organization exists and merges task keys into existing.
    type: str
    choices: ['present', 'absent', 'exists', 'enforced']
    default: 'present'

extends_documentation_fragment:
  - ansible.platform.state
  - ansible.platform.auth
"""

EXAMPLES = """
- name: Create an organization
  ansible.platform.organization:
    name: Ansible Product Development
    description: Organization for ansible developers
  register: created_org

- name: Configure Controller organization settings and associations
  ansible.platform.organization:
    name: Ansible Product Development
    default_environment: Production Execution Environment
    max_hosts: 100
    instance_groups:
      - Default
    galaxy_credentials:
      - Ansible Galaxy

- name: Idempotent re-run — no change expected
  ansible.platform.organization:
    name: Ansible Product Development
    description: Organization for ansible developers

- name: Round-trip update using registered result
  ansible.platform.organization: "{{ created_org.organization | combine({'description': 'Updated description'}) }}"

- name: Rename an organization
  ansible.platform.organization:
    name: Ansible Product Development
    new_name: Ansible Platform Development

- name: Check whether an organization exists (no change)
  ansible.platform.organization:
    name: Ansible Platform Development
    state: exists
  register: org_check

- name: Delete an organization
  ansible.platform.organization:
    name: Ansible Platform Development
    state: absent
...
"""

RETURN = """
changed:
  description: Whether the organization was created, updated, or deleted.
  returned: always
  type: bool

organization:
  description: >
    The organization resource as it exists after the operation.
    Contains only the fields accepted as module input (argspec fields) plus C(id).
    API-managed fields (C(created), C(modified), C(url)) and Ansible directives
    (C(state), C(new_name)) are excluded so that C(result.organization) can be
    fed back as module parameters unchanged (idempotent round-trip).

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the organization.
      type: int
    name:
      description: Name of the organization.
      type: str
    description:
      description: Description of the organization.
      type: str
    default_environment:
      description: Default Controller execution environment, by name or ID.
      type: str
    max_hosts:
      description: Maximum number of Controller inventory hosts.
      type: int
    opa_query_path:
      description: OPA policy query path for the Controller organization.
      type: str
    instance_groups:
      description: Controller instance groups associated with the organization.
      type: list
      elements: str
    notification_templates_started:
      description: Controller notifications sent when organization jobs start.
      type: list
      elements: str
    notification_templates_success:
      description: Controller notifications sent when organization jobs succeed.
      type: list
      elements: str
    notification_templates_error:
      description: Controller notifications sent when organization jobs fail.
      type: list
      elements: str
    notification_templates_approvals:
      description: Controller notifications sent for organization approvals.
      type: list
      elements: str
    galaxy_credentials:
      description: Controller Galaxy credentials associated with the organization.
      type: list
      elements: str
...
"""
