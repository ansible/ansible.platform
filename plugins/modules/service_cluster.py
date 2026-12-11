#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: service_cluster
author: Martin Slemr (@slemrmartin)
short_description: Configure a gateway service cluster.
description:
    - Configure an automation platform gateway service cluster.
options:
    name:
      required: true
      type: str
      description: The name of the AAP Service, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    service_type:
      type: str
      description:
        - Service Type for this cluster - name or ID
        - Required when creating new Service Cluster
    auth_type:
      type: str
      description:
        - Authentication type for this service cluster
        - Defaults to JWT
      choices: ["JWT", "BASIC", "TOKEN"]
    upstream_hostname:
      type: str
      description:  If set, Server Name Identification(SNI) and host header are set to this value
    dns_discovery_type:
      type: str
      description:
        - DNS discovery type used for this service
        - STRICT_DNS (default) - Use, maintain and load balance among all returned addresses
        - LOGICAL_DNS - Use the first returned address at a time
        - See envoy documentation for further details
      choices: ["STRICT_DNS", "LOGICAL_DNS"]
    dns_lookup_family:
      type: str
      description:
        - DNS address selection control
        - ALL - Use all addresses
        - AUTO - IPv6 preferred
      choices: ["ALL", "V4_ONLY", "V6_ONLY", "V4_PREFERRED", "AUTO"]
    outlier_detection_enabled:
      type: bool
      description: If true, outlier detection will be used to determine if a node is unhealthy and should be ejected from the cluster.
    outlier_detection_consecutive_5xx:
      type: int
      description: Number of consecutive 5xx responses to consider a node unhealthy.
    outlier_detection_interval_seconds:
      type: int
      description: The time interval between ejection analysis sweeps.
    outlier_detection_base_ejection_time_seconds:
      type: int
      description: The base time a node will be ejected for.
    outlier_detection_max_ejection_percent:
      type: int
      description: The maximum percent of nodes that can be ejected from the cluster.
    outlier_detection_split_external_local_origin_errors:
      type: bool
      description:
        - If true, locally originated errors such as upstream connection resets from WebSocket teardowns
          are tracked separately from externally originated 5xx responses via
          C(outlier_detection_consecutive_local_origin_failure) instead of C(outlier_detection_consecutive_5xx).
        - The gateway default is C(true).
    outlier_detection_consecutive_local_origin_failure:
      type: int
      description:
        - Number of consecutive locally originated failures (connect timeout, TCP reset/UC) before Envoy ejects the host.
        - Set to 0 to disable.
        - Takes effect only when C(outlier_detection_split_external_local_origin_errors) is true.
        - The gateway default is C(0).
    health_checks_enabled:
      type: bool
      description: If true, health checks will be used to determine if a node is healthy.
    health_check_timeout_seconds:
      type: int
      description: The time to wait for a health check to complete.
    health_check_interval_seconds:
      type: int
      description: The time between health check requests.
    health_check_unhealthy_threshold:
      type: int
      description: The number of consecutive failed health checks before a node is considered unhealthy.
    health_check_healthy_threshold:
      type: int
      description: The number of consecutive successful health checks before a node is considered healthy.
    healthy_panic_threshold:
      type: int
      description: The percentage of failed hosts when the proxy will panic and start routing traffic to all nodes. Set to 0 to disable this.

extends_documentation_fragment:
- ansible.platform.state
- ansible.platform.auth
"""

EXAMPLES = """
- name: Add service cluster
  ansible.platform.service_cluster:
    name: Automation Controller
    service_type: controller
    state: present

- name: Delete service cluster
  ansible.platform.service_cluster:
    name: Automation Controller
    state: absent

- name: Check if cluster exists
  ansible.platform.service_cluster:
    name: Automation Controller
    state: exists
...
"""

RETURN = """
changed:
  description: Whether the service cluster was created, updated, or deleted.
  returned: always
  type: bool

service_cluster:
  description: >
    The service cluster resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the service cluster.
      type: int
    name:
      description: Name of the service cluster.
      type: str
    service_type:
      description: Name or ID of the service type for this cluster.
      type: str
    auth_type:
      description: Authentication type for this service cluster.
      type: str
    upstream_hostname:
      description: SNI and host header value used for this cluster, if set.
      type: str
    dns_discovery_type:
      description: DNS discovery type used for this service.
      type: str
    dns_lookup_family:
      description: DNS address selection control.
      type: str
    outlier_detection_enabled:
      description: Whether outlier detection is used to eject unhealthy nodes.
      type: bool
    outlier_detection_consecutive_5xx:
      description: Number of consecutive 5xx responses to consider a node unhealthy.
      type: int
    outlier_detection_interval_seconds:
      description: Time interval between ejection analysis sweeps.
      type: int
    outlier_detection_base_ejection_time_seconds:
      description: Base time a node is ejected for.
      type: int
    outlier_detection_max_ejection_percent:
      description: Maximum percentage of nodes that can be ejected from the cluster.
      type: int
    outlier_detection_split_external_local_origin_errors:
      description: Whether locally originated errors are tracked separately from externally originated 5xx responses.
      type: bool
    outlier_detection_consecutive_local_origin_failure:
      description: Number of consecutive locally originated failures before Envoy ejects the host.
      type: int
    health_checks_enabled:
      description: Whether health checks are used to determine node health.
      type: bool
    health_check_timeout_seconds:
      description: Time to wait for a health check to complete.
      type: int
    health_check_interval_seconds:
      description: Time between health check requests.
      type: int
    health_check_unhealthy_threshold:
      description: Number of consecutive failed health checks before a node is considered unhealthy.
      type: int
    health_check_healthy_threshold:
      description: Number of consecutive successful health checks before a node is considered healthy.
      type: int
    healthy_panic_threshold:
      description: Percentage of failed hosts at which the proxy panics and routes traffic to all nodes.
      type: int
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
