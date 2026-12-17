# Flat Result Contract Audit

This inventory records which resource fields remain at the result's top level
during the 2026.12 deprecation period, based on shipped Gateway action plugins
and the source implementations used for the Controller and EDA migrations.
Use the nested resource key or the module's documented Ansible fact in playbooks.

The source snapshots reviewed were:

- Gateway writes and no-op results: `ansible.platform` `v2.7.20260930` on `stable-2.7`,
  `plugins/action/base_action.py` and the custom token and team assignment actions.
  The original helper aliases were audited against `stable-2.6`, commit
  `532cd8d6d4298ccdb0632e2bb7dfc508bcd24cb0`.
- Controller: AWX collection commit
  `72a1922a9cdc7c877c91d2e97d0c53ed34b437f4`.
- EDA: `ansible.eda` snapshot
  `7512a84083337d22e713f1c94492fa10a17cf729`.

## Gateway resources

For the standard Gateway resources, the retained aliases depend on the operation:

- `state: exists`: top-level `id` only.
- Successful create or update:
  top-level `id` and the shipped writable resource fields returned by the
  formatter, such as `description`, `first_name`, or `configuration`. This
  includes the legacy create `name` alias when the response has an identity field.
  Gateway modules that support `state: enforced` use the same aliases on writes.
- Present with no update needed: the resource is nested, including its `id`.
- Successful real delete: top-level `id`.
- Check-mode update: top-level `id`; check-mode create and delete did not add
  one.

This applies to `application`, `authenticator`, `authenticator_map`,
`ca_certificate`, `http_port`, `organization`, `role_definition`, `route`,
`service`, `service_cluster`, `service_key`, `service_node`, `service_type`,
`team`, `ui_plugin_route`, and `user`.

There are several additional Gateway return details:

- `application` copied `client_id` and `client_secret` into the flat result
  when those fields were present in a successful write response.
- `service_key` requested `secret` as an extra flat output field; it is only
  returned if the API response contains it. These fields have no equivalent
  nested input-safe key, so they are recorded as flat-only outputs, not aliases
  to remove under this deprecation.
- `authenticator_user` and `role_user_assignment` retain `id` and
  `summary_fields` on create when returned.
  `authenticator_user` also uses the generic write result in `stable-2.7`.
  The role-user path did not add those fields when the
  assignment already existed. `role_user_assignment` does not expose an ID for
  `state: exists`.
- When `role_team_assignment` receives `assignment_objects`, `stable-2.7`
  returned the first matching or created assignment's fields at the result
  root. Those aliases remain available during deprecation, including on
  unchanged, successful exists, and delete results. The `assignments` list
  contains all returned assignments. On the single/global path, a successful
  create can return `id` and `summary_fields`, plus `name` if the response
  has an identity field. The unchanged and `state: exists` paths omit those
  aliases.
- `settings` has a custom settings result.
- `token` preserves the shipped flat create result, including the scalar
  `token`, `id`, `description`, and `scope`. These fields are deprecated in
  2026.12. Use `result.ansible_facts.aap_token` for the token and its metadata.
- `feature_flag` uses the `stable-2.7` write path for updates. It retains
  `id`, `name`, and `value` at the top level of successful update results.

## Controller resources

The common AWX helper returned top-level `id` for successful create, update,
unchanged, and delete paths. Create results retain `name` when the response
has an identity field. For `state: exists`, the helper returned only `id`
for these modules:

- `controller_credential`
- `controller_credential_type`
- `controller_project`
- `controller_credential_input_source`
- `execution_environment`
- `group`
- `host`
- `instance_group`
- `inventory`
- `inventory_source`
- `job_template`
- `label`
- `notification_template`
- `schedule`
- `workflow_job_template`
- `workflow_job_template_node`

`instance` also retains the common create/update aliases, but its earlier module
did not return a flat ID for `state: exists`. Other
Controller action modules and newly introduced resources are excluded from the
flat resource alias set. On supported copy paths, the earlier result also
included `copied` and `copy_checks`; those operation details are not resource
aliases.

## EDA resources

For the shared EDA resources `decision_environment`, `eda_credential`,
`eda_credential_input_source`, `eda_credential_type`, and `event_stream`, the
earlier helper returned top-level `id` for successful create, update, unchanged,
and delete paths; it did not add `name`. `state: exists` returned a flat ID
only for `eda_credential_input_source`.

Custom EDA paths have additional rules:

- `eda_controller_token` returns top-level `id` after create and successful
  real delete. Its check-mode paths keep the ID nested or omit it.
- `eda_project` returns top-level `id` for successful present operations and
  successful real deletion; its check-mode paths vary by whether an existing
  project needs an update.
- `rulebook_activation` returns top-level `id` on its ordinary successful
  create, update, delete, and restart paths. Its custom enable/disable
  compatibility path adds an ID when the previously supported `enabled`
  argument is used.
- Copying an `eda_credential` returns change status without flat resource
  fields. `rulebook_activation_copy` is a separate copy operation and is not a
  resource alias in the earlier module implementation.

## Implementation and documentation

`plugins/action/base_action.py` holds the common module and operation allowlists.
Custom action plugins retain their own documented result paths. The module
RETURN docs and changelog mark retained flat resource aliases as deprecated in
2026.12 for modules that document them. Remove those aliases in the next major
collection series, not on a calendar date. Operation metadata such as
`changed`, `copied`, and launch status is outside this deprecation.

Product documentation is maintained outside this repository and still needs
the corresponding migration note. Foundation review of the contract and
removal policy is also pending.
