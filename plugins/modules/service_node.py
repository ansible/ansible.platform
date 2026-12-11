#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: service_node
author: Martin Slemr (@slemrmartin)
short_description: Configure a gateway service node.
description:
    - Configure an automation platform gateway service node.
options:
    name:
      required: true
      type: str
      description: The name of the Service Node, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    address:
        description:
            - Network address to route traffic for this service to
            - Must be unique
            - Required when creating new Service Node
        type: str
    service_cluster:
        description:
          - Service Cluster containing this node - name or ID
          - Required when creating new Service Node
        type: str
    tags:
      description:
      - Comma separated string
      - All nodes with tags referenced in a route's node_tags will receive traffic from that route
      type: str

extends_documentation_fragment:
- ansible.platform.state
- ansible.platform.auth
"""

EXAMPLES = """
- name: Create service node
  ansible.platform.service_node:
    name: "Controller - Node 1"
    address: 10.0.0.1
    service_cluster: controller

- name: Delete service node
  ansible.platform.service_node:
    name: 3  # ID can be used
    state: absent

- name: Update service node's cluster
  ansible.platform.service_node:
    name: "Controller - Node 1"
    address: 10.0.0.1
    service_cluster: 2 # service cluster's name or ID
...
"""

RETURN = """
changed:
  description: Whether the service node was created, updated, or deleted.
  returned: always
  type: bool

service_node:
  description: >
    The service node resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the service node.
      type: int
    name:
      description: Name of the service node.
      type: str
    address:
      description: Network address traffic is routed to for this service node.
      type: str
    service_cluster:
      description: Name or ID of the service cluster containing this node.
      type: str
    tags:
      description: Comma-separated tags used to match this node against a route's node_tags.
      type: str
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
