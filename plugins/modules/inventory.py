#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2017, Wayne Witzel III <wayne@riotousliving.com>
# Copyright: (c) 2024, Red Hat
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

# This module is implemented as an action plugin.
# See plugins/action/inventory.py for the implementation.

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: inventory
author: Red Hat (@RedHatOfficial)
short_description: Manage Controller inventories
description:
  - Create, update, or delete inventories on Ansible Automation Platform Controller.
  - Supports regular, smart, and constructed inventory types.
version_added: "2.8.0"

options:
  name:
    description:
      - The name of the inventory.
    required: true
    type: str

  new_name:
    description:
      - Setting this option will change the existing name (looked up via the name field).
    type: str

  copy_from:
    description:
      - Name or ID to copy the inventory from.
      - This will copy an existing inventory and change any parameters supplied.
      - The new inventory name will be the one provided in the C(name) parameter.
    type: str

  description:
    description:
      - The description of the inventory.
    type: str

  organization:
    description:
      - Organization name or ID the inventory belongs to.
    required: true
    type: str

  kind:
    description:
      - The kind of inventory.
      - Cannot be modified after creation.
      - An empty string means a regular inventory.
    choices: ['', 'smart', 'constructed']
    type: str

  host_filter:
    description:
      - The host filter for smart inventories.
      - Only useful when C(kind=smart).
    type: str

  variables:
    description:
      - Inventory variables.
      - Accepts a YAML/JSON dictionary which will be serialized as a JSON string.
    type: dict

  prevent_instance_group_fallback:
    description:
      - Prevent falling back to instance groups set on the organization.
    type: bool

  instance_groups:
    description:
      - List of instance group names, IDs, or named URLs for this inventory to run on.
    type: list
    elements: str

  input_inventories:
    description:
      - List of inventory names or IDs to use as input for a constructed inventory.
      - Only applicable when C(kind=constructed).
    type: list
    elements: str

  source_vars:
    description:
      - Variables for the constructed inventory's automatically created source.
      - Requires O(kind=constructed). An empty dictionary replaces the existing source variables.
    type: dict

  limit:
    description:
      - Host or group pattern that restricts the hosts returned by the constructed inventory.
      - Requires O(kind=constructed). Set to an empty string to clear the limit.
    type: str

seealso:
  - module: ansible.controller.inventory
  - module: awx.awx.inventory

extends_documentation_fragment:
  - ansible.platform.state
  - ansible.platform.auth
...
"""

EXAMPLES = """
- name: Add a regular inventory
  ansible.platform.inventory:
    name: "Production Inventory"
    description: "Our production servers"
    organization: "Default"
    state: present

- name: Add a smart inventory
  ansible.platform.inventory:
    name: "Linux Hosts"
    organization: "Default"
    kind: smart
    host_filter: "ansible_os_family__icontains=RedHat"

- name: Add a constructed inventory
  ansible.platform.inventory:
    name: "My Constructed Inventory"
    organization: "Default"
    kind: constructed
    input_inventories:
      - "Production Inventory"
    source_vars:
      plugin: constructed
      groups:
        web: "application_role == 'web'"
    limit: web

- name: Rename an inventory
  ansible.platform.inventory:
    name: "Production Inventory"
    new_name: "Prod Inventory"
    organization: "Default"

- name: Copy an inventory
  ansible.platform.inventory:
    name: "Production Copy"
    copy_from: "Production Inventory"
    organization: "Default"
    state: present

- name: Assign instance groups to an inventory
  ansible.platform.inventory:
    name: "Production Inventory"
    organization: "Default"
    instance_groups:
      - "Tower"

- name: Delete an inventory
  ansible.platform.inventory:
    name: "Prod Inventory"
    organization: "Default"
    state: absent

- name: Check whether an inventory exists
  ansible.platform.inventory:
    name: "Production Inventory"
    organization: "Default"
    state: exists
  register: inv_check
...
"""

RETURN = """
copied:
  description: Whether this invocation copied a source inventory into a new destination.
  returned: when copy_from is supplied
  type: bool

changed:
  description: Whether the inventory was created, updated, or deleted.
  returned: always
  type: bool

inventory:
  description: >
    The inventory resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the inventory.
      type: int
    name:
      description: Name of the inventory.
      type: str
    description:
      description: Description of the inventory.
      type: str
    organization:
      description: Organization the inventory belongs to (ID).
      type: int
    kind:
      description: The kind of inventory (empty string, smart, or constructed).
      type: str
    host_filter:
      description: Host filter for smart inventories.
      type: str
    variables:
      description: Inventory variables as a JSON string.
      type: str
    source_vars:
      description: Source variables for the constructed inventory, returned when the module reads or writes its source settings.
      type: str
    limit:
      description: Host pattern for the constructed inventory, returned when the module reads or writes its source settings.
      type: str
    prevent_instance_group_fallback:
      description: Whether instance group fallback is prevented.
      type: bool
...
"""
