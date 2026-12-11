#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: authenticator
author: Red Hat (@RedHatOfficial)
short_description: Configure a gateway authenticator.
description:
    - Configure an automation platform gateway authenticators.
options:
    name:
      required: true
      type: str
      description: The name of the authenticator, must be unique
    new_name:
      type: str
      description: Setting this option will change the existing name (looked up via the name field)
    slug:
      type: str
      description:
      - An immutable identifier for the authenticator
      - Must be unique
      - If not provided, it's auto-generated
    enabled:
      type: bool
      description:
      - Enable/Disable the authenticator
      - Defaults to false (by API)
    create_objects:
      type: bool
      description:
      - Allow authenticator to create objects (users, teams, organizations)
      - Defaults to true (by API)
    remove_users:
      type: bool
      default: true
      description: When a user authenticates from this source should they be removed from any other groups they were previously added to
    type:
      type: str
      description:
      - The type of authentication service this is
      - Can be one of the modules - 'ansible_base.authentication.authenticator_plugins.*'
      - https://github.com/ansible/django-ansible-base/tree/devel/ansible_base/authentication/authenticator_plugins
    configuration:
      type: dict
      default: {}
      description:
      - The required configuration for this source
      - dict keys specified by the module in option 'type'
    order:
      type: int
      description:
      - The order in which an authenticator will be tried. This only pertains to username/password authenticators
      - defaults to 1 (by API)
    auto_migrate_users_to:
      type: str
      description:
        - Automatically move users from this authenticator to the target authenticator when a matching user logs in via the target authenticator.
        - For this to work, the field used for the user ID on both authenticators needs to have the same value.
        - This should only be used when migrating users between two authentication mechanisms that share the same user database.
extends_documentation_fragment:
- ansible.platform.state
- ansible.platform.auth
"""

EXAMPLES = """
- name: Create an authenticator
  ansible.platform.authenticator:
    name: "My GitHub Authenticator"
    type: 'ansible_base.authentication.authenticator_plugins.github'
    enabled: true
    configuration:
      CALLBACK_URL: "https://example.com"
      KEY: "github-oauth2-key"
      SECRET: "github-oauth2-secret"

- name: "Create OIDC authentication"
  ansible.platform.authenticator:
    name: OIDCAuth
    type: ansible_base.authentication.authenticator_plugins.oidc
    configuration:
      OIDC_ENDPOINT: "https://<OIDC URL>/realms/aap"
      KEY: "<CLIENT_ID>"
      SECRET: "<SECRET>"
      JWT_ALGORITHMS:
        - 'RS256'
        - 'RS512'
        - 'HS256'
    order: 3
    state: present

- name: "Create LDAP authentication"
  ansible.platform.authenticator:
    name: LDAPAuth
    type: ansible_base.authentication.authenticator_plugins.ldap
    configuration:
      SERVER_URI:
        - "ldap://ipaserver.exampel.com:389"
      BIND_DN: "uid=binduser,cn=users,cn=accounts,dc=example,dc=com"
      BIND_PASSWORD: "<BIND_USER_PWD>"
      START_TLS: false
      GROUP_TYPE: "MemberDNGroupType"
      USER_SEARCH:
        - 'cn=users,cn=accounts,dc=example,dc=com'
        - 'SCOPE_SUBTREE'
        - '(uid=%(user)s)'
      GROUP_SEARCH:
        - 'cn=groups,cn=accounts,dc=example,dc=com'
        - 'SCOPE_SUBTREE'
        - '(objectClass=posixgroup)'
      USER_ATTR_MAP:
        first_name: "givenName"
        last_name: "sn"
        email: "mail"
    order: 4
    state: present
...
"""

RETURN = """
changed:
  description: Whether the authenticator was created, updated, or deleted.
  returned: always
  type: bool

authenticator:
  description: >
    The authenticator resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID of the authenticator.
      type: int
    name:
      description: Name of the authenticator.
      type: str
    slug:
      description: Immutable identifier for the authenticator.
      type: str
    enabled:
      description: Whether the authenticator is enabled.
      type: bool
    create_objects:
      description: Whether the authenticator may create objects (users, teams, organizations).
      type: bool
    remove_users:
      description: Whether users are removed from other groups when authenticating from this source.
      type: bool
    type:
      description: The authenticator plugin type.
      type: str
    configuration:
      description: The configuration required by the authenticator plugin type.
      type: dict
    order:
      description: The order in which this authenticator is tried.
      type: int
    auto_migrate_users_to:
      description: The target authenticator that matching users are automatically migrated to.
      type: str
...
"""

# This module is doc-only; the action plugin runs all logic via the manager.
