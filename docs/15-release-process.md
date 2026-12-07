# Collection Release Process

This document describes the release process for the `ansible.platform`
collection. Collection versions use the format:

```text
YYYY.M.TIMESTAMP
```

`<YYYY.M>` is the lifecycle epoch identifier. `<TIMESTAMP>` is the Unix
timestamp in seconds for the release. For example, `2027.3.1796638137` is
release `2027.3` with Unix timestamp `1796638137`.

## Prerequisites

Before starting a release:

1. Ensure the working tree is clean.
2. Fetch the latest remote branches and check out `devel`.
3. Confirm the release changes are present and the target AAP baseline is known.
4. Use one timestamp for the release and keep the `galaxy.yml` version and Git
tag aligned.

```bash
git fetch origin
git switch devel
git pull --ff-only
```

The collection version in `galaxy.yml` must exactly match the version that will
be tagged.

## New epoch release

A new epoch is created when the collection's compatibility commitments or
user-facing interface require a breaking version boundary. For example, moving
from `2026.12` to `2027.3` follows these steps:

1. Create an epoch branch from the current `devel` branch:

   ```bash
   git switch devel
   git switch -c 2027.3
   ```

2. Update the integration-test Tekton configuration in
   `.tekton/run-collection-integration-tests-pull-request.yaml`.

   Set the `aap-version` parameter to the base AAP version for the new epoch.
   Use the exact value expected by the integration-test pipeline, including a
   suffix such as `-next` when that is the appropriate test target.

3. Determine the release version once and set `galaxy.yml` to that exact
   value. Keep `RELEASE_VERSION` unchanged for the rest of the release.

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION.
   ```

4. Commit the release candidate, including the Tekton changes:

   ```bash
   git add galaxy.yml .tekton/run-collection-integration-tests-pull-request.yaml
   git commit -m "Release $RELEASE_VERSION"
   ```

5. Push the epoch branch before running remote validation:

   ```bash
   git push -u origin 2027.3
   ```

6. Run the validation checks against the pushed release candidate. This
   includes the collection integration tests and the EDA, AWX/Controller, and
   Gateway/Jewel completeness pipelines. Do not create the tag until those
   checks pass.

7. Create and publish the release tag using the same `RELEASE_VERSION`:

   ```bash
   git tag -a "$RELEASE_VERSION" -m "Release $RELEASE_VERSION"
   git push origin "$RELEASE_VERSION"
   ```

The epoch branch is the maintenance branch for that epoch. Future releases
within the epoch are tagged from this branch.

## Component testing

The EDA, AWX/Controller, and Gateway/Jewel component repositories run the
collection completeness check against `ansible.platform`. Their Tekton
configuration manually specifies the `ansible.platform` branch to test; it is
not selected automatically from the collection tag.

When a new collection epoch is released, update the relevant `.tekton` files
in all three component repositories to use the new epoch branch. For example,
when the collection moves from `2026.12` to `2027.3`, change the manually
specified `ansible.platform` branch from `2026.12` to `2027.3` in the EDA,
AWX/Controller, and Gateway/Jewel test pipelines.

The component-testing steps for a new epoch are:

1. Create and publish the new `ansible.platform` epoch branch.
2. Update each component repository's `.tekton` configuration to reference
   that branch.
3. Run the component completeness checks and confirm they pass against the
   new branch.
4. Include those results in the release validation before publishing the
   collection tag.

A release within an existing epoch does not require changing the component
repositories' branch references. Their completeness checks should still pass
against the existing epoch branch before the release tag is published.

## New release within an existing epoch

For a compatible release within an existing epoch:

1. Fast-forward the local epoch branch before editing it:

   ```bash
   git fetch origin
   git switch 2027.3
   git pull --ff-only origin 2027.3
   ```

2. Determine the release version once and set `galaxy.yml` to that exact
   value. Keep `RELEASE_VERSION` unchanged for the rest of the release.

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION.
   ```

3. Commit the release candidate:

   ```bash
   git add galaxy.yml
   git commit -m "Release $RELEASE_VERSION"
   ```

4. Push the epoch branch before running remote validation:

   ```bash
   git push origin 2027.3
   ```

5. Run the collection and component completeness checks against the pushed
   release candidate. Do not create the tag until those checks pass.

6. Create and push the release tag using the same `RELEASE_VERSION`:

   ```bash
   git tag -a "$RELEASE_VERSION" -m "Release $RELEASE_VERSION"
   git push origin "$RELEASE_VERSION"
   ```

Do not create a new epoch branch or change the Tekton AAP baseline for a
release within an existing epoch.

## Release validation

The release must be validated before the tag is published. Use the same
`RELEASE_VERSION` generated before editing `galaxy.yml`:

```bash
git diff --check
grep -Fx "version: $RELEASE_VERSION" galaxy.yml
python -m pytest tests/unit/ -v
make collection-docs
make collection-lint
make collection-sanity
ansible-galaxy collection build --force
test -f "ansible-platform-${RELEASE_VERSION}.tar.gz"
```

Also verify that:

- `galaxy.yml` contains the exact version intended for the release.
- The generated collection archive has the same version in its filename.
- The release candidate was pushed before remote validation ran.
- For a new epoch, `.tekton/run-collection-integration-tests-pull-request.yaml`
  targets the correct base AAP version and its integration tests pass.
- The EDA, AWX/Controller, and Gateway/Jewel completeness checks pass against
  the correct `ansible.platform` epoch branch.
- The tag points to the commit containing that `galaxy.yml` version.

After the tag is pushed, publish `ansible-platform-${RELEASE_VERSION}.tar.gz`
to the configured collection distribution service. Then install the
collection by name from that service and verify that the served version is the
release version:

```bash
ansible-galaxy collection install ansible.platform --force
INSTALLED_VERSION="$(ansible-galaxy collection list ansible.platform | awk '$1 == "ansible.platform" { print $2; exit }')"
test "$INSTALLED_VERSION" = "$RELEASE_VERSION"
```
