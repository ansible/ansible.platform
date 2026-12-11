# Behavior changes in ansible.platform

This document covers behavior changes that may affect existing playbooks when upgrading to current versions of the `ansible.platform` collection. Each section describes the change, the affected modules or plugins, and how to update playbooks.

## Omitted options no longer reset existing values on update

**Affected modules:** `application`, `authenticator`, `authenticator_map`, `decision_environment`, `execution_environment`, `http_port`, `route`, `service`, `ui_plugin_route`

When `state: present` updates an existing resource, options that the task does not set are now preserved from the current resource state. Previously, omitting an option that had a module default would reset the remote value to that default on every update.

**Affected options by module:**

| Module | Options preserved when omitted |
|---|---|
| `application` | `pkce_required` |
| `authenticator` | `remove_users`, `configuration` |
| `authenticator_map` | `revoke` |
| `decision_environment` | `pull_policy` |
| `execution_environment` | `pull` |
| `http_port` | `use_https`, `is_api_port` |
| `route` | `is_service_https`, `enable_gateway_auth`, `enable_mtls` |
| `service` | `is_service_https`, `enable_gateway_auth`, `enable_mtls` |
| `ui_plugin_route` | `is_service_https` |

### Before

```yaml
# Omitting pkce_required would reset it to its module default on every run
- ansible.platform.application:
    name: MyApp
    organization: Default
    authorization_grant_type: authorization-code
    # pkce_required not set → reset to module default
```

### After

```yaml
# Omitting pkce_required now preserves the existing value
- ansible.platform.application:
    name: MyApp
    organization: Default
    authorization_grant_type: authorization-code
    # pkce_required not set → existing value kept

# To explicitly reset to the default, set the option:
- ansible.platform.application:
    name: MyApp
    organization: Default
    authorization_grant_type: authorization-code
    pkce_required: true
```

### Remediation

If your playbooks relied on omitted options resetting to defaults, explicitly set those options to the desired value. Use `state: enforced` when the full desired state should be applied including defaults.

---

## Ambiguous resource names are now rejected

**Affected modules:** All modules that look up resources by name

When a name lookup matches more than one resource, the collection now raises an error instead of silently returning the first match. This prevents accidental operations on the wrong resource when duplicate names exist across organizations or scopes.

### Before

```yaml
# If two credentials named "AWS Prod" existed in different organizations,
# the lookup would silently pick the first match
- ansible.platform.job_template:
    name: Deploy
    credential: "AWS Prod"
```

### After

```yaml
# The lookup now fails with:
#   "Resource 'credentials' with name=AWS Prod matched multiple resources;
#    provide additional filters"

# Fix by scoping with organization or using an ID:
- ansible.platform.job_template:
    name: Deploy
    credential: "AWS Prod++Production"  # Controller named key: name++organization

# Or use the numeric ID directly:
- ansible.platform.job_template:
    name: Deploy
    credential: 42
```

### Remediation

Playbooks using unscoped names that happen to be unique today are unaffected. If a playbook fails with "matched multiple resources", disambiguate by:

1. Using the Controller named key format: `name++organization`
2. Using the numeric resource ID
3. Adding an `organization` scope to the parent module task

---

## Lookup plugin renamed and routing added

**Affected plugin:** `ansible.platform.gateway_api` (now `ansible.platform.platform_api`)

The `gateway_api` lookup plugin has been renamed to `platform_api`. The old name is deprecated and scheduled for removal in collection version 3.0.0.

The new `platform_api` plugin automatically routes relative endpoints to the correct service based on a resource map:

| Endpoint | Routed to |
|---|---|
| `instances` | Controller |
| `instance_groups` | Controller |
| `job_templates` | Controller |
| `workflow_job_templates` | Controller |
| `activations` | EDA |
| `decision-environments` | EDA |

Shared resources such as `users` and `organizations` default to Gateway. Full API paths (e.g. `/api/eda/v1/organizations/`) bypass routing entirely.

### Before

```yaml
# Old name, all endpoints routed through Gateway
- set_fact:
    instances: "{{ lookup('ansible.platform.gateway_api', 'instances') }}"
```

### After

```yaml
# New name, 'instances' automatically routes to Controller
- set_fact:
    instances: "{{ lookup('ansible.platform.platform_api', 'instances') }}"

# To force a specific service, use the service parameter:
- set_fact:
    gw_orgs: "{{ lookup('ansible.platform.platform_api', 'organizations', service='gateway') }}"

# Full API paths always take precedence over routing:
- set_fact:
    eda_orgs: "{{ lookup('ansible.platform.platform_api', '/api/eda/v1/organizations/') }}"
```

### Remediation

1. Replace `gateway_api` with `platform_api` in all lookups
2. If a relative endpoint that is registered to Controller or EDA was intended to query Gateway, add `service='gateway'` explicitly
3. Full API paths continue to work unchanged
