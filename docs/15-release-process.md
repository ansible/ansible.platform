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

3. Set the `version` in `galaxy.yml` to the new epoch and release timestamp.

4. Validate the branch and wait for the integration tests targeting the new
   AAP baseline to pass.

5. Create and publish the release tag:

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION before committing.
   git add galaxy.yml .tekton/run-collection-integration-tests-pull-request.yaml
   git commit -m "Release $RELEASE_VERSION"
   git tag -a "$RELEASE_VERSION" -m "Release $RELEASE_VERSION"
   git push -u origin 2027.3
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

1. Check out the existing epoch branch, such as `2027.3`.
2. Update `galaxy.yml` to the new `2027.3.<timestamp>` version.
3. Run the validation checks and ensure the relevant CI tests pass.
4. Create and push a tag using the Unix timestamp in seconds:

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION before committing.
   git add galaxy.yml
   git commit -m "Release $RELEASE_VERSION"
   git tag -a "$RELEASE_VERSION" -m "Release $RELEASE_VERSION"
   git push origin "$RELEASE_VERSION"
   ```

Do not create a new epoch branch or change the Tekton AAP baseline for a
release within an existing epoch.

## Release validation

The release must be validated before the tag is published. At minimum:

```bash
git diff --check
python -m pytest tests/unit/ -v
make collection-docs
make collection-lint
make collection-sanity
ansible-galaxy collection build --force
```

Also verify that:

- `galaxy.yml` contains the exact version intended for the release.
- The generated collection archive has the same version in its filename.
- The tag points to the commit containing that `galaxy.yml` version.
- For a new epoch, `.tekton/run-collection-integration-tests-pull-request.yaml`
  targets the correct base AAP version and its integration tests pass.
- The EDA, AWX/Controller, and Gateway/Jewel completeness checks pass against
  the correct `ansible.platform` epoch branch.
- The released collection can be installed from the generated archive.

After publishing, confirm the tag and package metadata agree:

```bash
git show "$RELEASE_VERSION:galaxy.yml" | grep '^version:'
ansible-galaxy collection install ansible-platform-"$RELEASE_VERSION".tar.gz --force
```
