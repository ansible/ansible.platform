#!/usr/bin/python
# coding: utf-8 -*-
# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: service
author: Martin Slemr (@slemrmartin)
short_description: Configure a gateway service.
description:
    - Configure an automation platform gateway service.
    - Their gateway API paths have prefixes of either / in case of gateway or /api/ otherwise
options:
    name:
      required: true
      type: str
      description: The name of the Service, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    description:
      description: The description of the Service
      type: str
    api_slug:
      description:
      - URL slug for the gateway API path for the Controller, Hub and EDA services
      - Gateway API route requires value "gateway", but the slug is not used
      type: str
    http_port:
      description:
      - Name or ID referencing the Http Port
      - Required when creating a new route
      type: str
    service_cluster:
      description:
      - Name or ID referencing the Service Cluster
      - Required when creating a new Service
      type: str
    is_service_https:
      description: Flag whether or not the service cluster uses https
      default: false
      type: bool
    is_internal_route:
      description:
        - Flag whether or not the service is an internal route.
        - Internal routes are only accessible to other services.
      type: bool
    reject_failed_basic_auth:
      description:
        - If true, requests with invalid Basic credentials will receive a 401 instead of being passed to the back end.
        - Requests without credentials continue to be passed through anonymously.
      type: bool
    enable_gateway_auth:
      description: If false, the AAP gateway will not insert a gateway token into the proxied request
      type: bool
      default: true
    enable_mtls:
      description: If true, this route will require mutual TLS authentication, and the client needs to provide a certificate. Default is false.
      type: bool
      default: false
    service_path:
      description:
      - URL path on the AAP Service cluster to route traffic to
      - Required when creating a new Service
      type: str
    service_port:
      description:
      - Port on the service cluster to route traffic to
      - Required when creating a new Service
      type: int
    node_tags:
      description:
      - Comma separated string
      - Selects which (tagged) nodes receive traffic from this route
      type: str
    order:
      description:
      - The order to apply the routes in lower numbers are first. Items with the same value have no guaranteed order
      - Defaults to 50 when created
      type: int
    request_timeout_seconds:
      description:
      - The request timeout in seconds for this route
      - Values below the global proxy request_timeout setting are rejected
      - Leave unset to use the global proxy timeout setting
      type: int
    idle_timeout_seconds:
      description:
      - The idle timeout in seconds for this route
      - Connections with no data transmitted within this period are closed
      - Values below the global proxy idle_timeout setting are rejected
      - Leave unset to use the global proxy idle timeout setting
      type: int

extends_documentation_fragment:
- ansible.platform.state
- ansible.platform.auth
"""

EXAMPLES = """
- name: Create service
  ansible.platform.service:
    name: Hub API
    description: Proxy to the Automation Hub
    api_slug: "hub"
    http_port: "Port 8080"
    service_cluster: "Automation Hub"
    is_service_https: true
    service_path: '/api/galaxy/'
    service_port: 8000
    order: 100

- name: Update service
  ansible.platform.service:
    name: Hub API
    service_path: '/api/galaxy/'

- name: Check service
  ansible.platform.service:
    name: Gateway API
    state: exists

- name: Delete service
  ansible.platform.service:
    name: Gateway API
    state: absent
...
"""

RETURN = """
changed:
  description: Whether the service was created, updated, or deleted.
  returned: always
  type: bool

service:
  description: >
    The service resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the service.
      type: int
    name:
      description: Name of the service.
      type: str
    description:
      description: Description of the service.
      type: str
    api_slug:
      description: URL slug for the gateway API path for this service.
      type: str
    http_port:
      description: Name or ID of the http port this service is served on.
      type: str
    service_cluster:
      description: Name or ID of the service cluster backing this service.
      type: str
    is_service_https:
      description: Whether the service cluster uses HTTPS.
      type: bool
    is_internal_route:
      description: Whether the service is an internal route.
      type: bool
    reject_failed_basic_auth:
      description: Whether requests with invalid Basic credentials are rejected with a 401.
      type: bool
    enable_gateway_auth:
      description: Whether the gateway inserts a gateway token into the proxied request.
      type: bool
    enable_mtls:
      description: Whether mutual TLS authentication is required.
      type: bool
    service_path:
      description: URL path on the service cluster traffic is routed to.
      type: str
    service_port:
      description: Port on the service cluster traffic is routed to.
      type: int
    node_tags:
      description: Comma-separated tags selecting which nodes receive traffic from this route.
      type: str
    order:
      description: The order in which routes are applied.
      type: int
    request_timeout_seconds:
      description: The request timeout in seconds for this service.
      type: int
    idle_timeout_seconds:
      description: The idle timeout in seconds for this service.
      type: int
...
"""
