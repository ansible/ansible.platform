#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, John Westcott <john-westcott-iv>
# Copyright: (c) 2020,Geoffrey Bachelot <bachelotg@gmail.com>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: application
author: "John Westcott IV (@john-westcott-iv)"
short_description: create, update, or destroy Automation Platform gateway applications
description:
    - Create, update, or destroy Automation Platform gateway applications.
options:
    name:
      description:
        - Name of the application.
      required: True
      type: str
    new_name:
      description:
        - Setting this option will change the existing name (looked up via the name field.
      type: str
    description:
      description:
        - Description of the application.
      type: str
    algorithm:
      description:
        - "The OIDC token signing algorithm for this application"
      choices: ["", "RS256", "HS256"]
      type: str
      required: False
    authorization_grant_type:
      description:
        - The grant type the user must use for acquire tokens for this application.
      choices: ["password", "authorization-code"]
      type: str
      required: False
    client_type:
      description:
        - Set to public or confidential depending on how secure the client device is.
      choices: ["public", "confidential"]
      type: str
      required: False
    organization:
      description: The name or ID referencing the Organization
      type: str
      required: True
    new_organization:
      type: str
      description: Setting this option will change the existing organization (looked up via the organization field)
    post_logout_redirect_uris:
      description:
        - Allowed Post Logout URIs list, space separated
      type: list
      elements: str
    redirect_uris:
      description:
        - Allowed urls list, space separated. Required when authorization-grant-type=authorization-code
      type: list
      elements: str
    app_url:
      description:
        - The URL of the application.
      type: str
      required: False
    state:
      description:
        - Desired state of the resource.
      default: "present"
      choices: ["present", "absent", "exists", "enforced"]
      type: str
    pkce_required:
      description:
        - When True, clients must use PKCE (send code_challenge) when requesting authorization codes for this application.
      type: bool
      default: true
    skip_authorization:
      description:
        - Set True to skip authorization step for completely trusted applications.
      type: bool
    user:
      description:
        - "The name or ID of the user who owns this application"
      type: str
      required: False

extends_documentation_fragment: ansible.platform.auth
"""

EXAMPLES = """
- name: Add Foo application
  ansible.platform.application:
    name: "Foo"
    description: "Foo bar application"
    organization: "test"
    state: present
    authorization_grant_type: password
    client_type: public
    app_url: http://example.com

- name: Add Foo application
  ansible.platform.application:
    name: "Foo"
    description: "Foo bar application"
    organization: "test"
    state: present
    authorization_grant_type: authorization-code
    client_type: confidential
    redirect_uris:
      - http://example.com/api/gateway/v1/
    app_url: http://example.com
...
"""

RETURN = """
changed:
  description: Whether the application was created, updated, or deleted.
  returned: always
  type: bool

application:
  description: >
    The application resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the application.
      type: int
    name:
      description: Name of the application.
      type: str
    description:
      description: Description of the application.
      type: str
    algorithm:
      description: The OIDC token signing algorithm for this application.
      type: str
    authorization_grant_type:
      description: The grant type used to acquire tokens for this application.
      type: str
    client_type:
      description: Whether the client is public or confidential.
      type: str
    organization:
      description: Name of the organization this application belongs to.
      type: str
    post_logout_redirect_uris:
      description: Allowed post-logout redirect URIs.
      type: list
      elements: str
    redirect_uris:
      description: Allowed redirect URIs.
      type: list
      elements: str
    app_url:
      description: The URL of the application.
      type: str
    pkce_required:
      description: Whether clients must use PKCE when requesting authorization codes.
      type: bool
    skip_authorization:
      description: Whether the authorization step is skipped for this application.
      type: bool
    user:
      description: The name or ID of the user who owns this application.
      type: str

client_id:
  description: >-
    The OAuth2 client ID generated for this application. Returned flat only,
    with no round-trip-safe nested equivalent. This flat field is deprecated
    in collection version 2026.12 and will be removed in the next major
    collection series.
  returned: when state is present, exists, or enforced, and the API response includes it
  type: str

client_secret:
  description: >-
    The OAuth2 client secret. Only present in the API response immediately
    after creation; not returned on subsequent reads. Returned flat only,
    with no round-trip-safe nested equivalent. This flat field is deprecated
    in collection version 2026.12 and will be removed in the next major
    collection series.
  returned: on successful create, when present in the API response
  type: str
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
