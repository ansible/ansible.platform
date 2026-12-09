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

Use the same version for `galaxy.yml` and the archive. Prefix the Git tag
with `v`, as in `v2027.3.1796638137`.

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

   Add the epoch branch to the `pipelinesascode.tekton.dev/on-target-branch`
   annotation. Set `branch-aap-version-mapping` in `spec.params` to map the
   epoch branch to its AAP baseline. This overrides the catalog pipeline's
   default mapping, so retain entries for other branches this PipelineRun covers.

3. Determine the release version once and set `galaxy.yml` to that exact
   value. Keep `RELEASE_VERSION` unchanged for the rest of the release.

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION.
   ```

4. [Prepare the changelog](#prepare-the-changelog) and commit the release
   candidate, including the Tekton changes:

   ```bash
   git add galaxy.yml CHANGELOG.rst changelogs \
     .tekton/run-collection-integration-tests-pull-request.yaml &&
     git commit -m "Release $RELEASE_VERSION" &&
     CANDIDATE_COMMIT=$(git rev-parse HEAD)
   ```

5. Push the epoch branch before running remote validation:

   ```bash
   git push -u origin 2027.3
   ```

6. Complete [release validation](#release-validation) for the pushed candidate.

7. Create and publish the release tag using the same `RELEASE_VERSION`:

   ```bash
   git tag -a "v$RELEASE_VERSION" -m "Release $RELEASE_VERSION" "$CANDIDATE_COMMIT" &&
     git push origin "refs/tags/v$RELEASE_VERSION"
   ```

The epoch branch is the maintenance branch for that epoch. Future releases
within the epoch are tagged from this branch.

## Component testing

The EDA, AWX/Controller, and Gateway/Jewel component repositories run the
collection completeness check against `ansible.platform`. Their Tekton
configuration manually specifies the collection branch through the
`ansible-platform-branch` parameter; it is not selected automatically from the
collection tag.

The `ansible.platform` owners decide which collection epoch should be used for
each AAP release line. For example, the component repository branch
`stable-2.7` must use the `ansible-platform-branch` value selected by the
`ansible.platform` owners for AAP 2.7. The component teams should not infer
that mapping from the branch name or choose the newest epoch themselves.

Use this ownership model when updating the component repositories' `.tekton`
files:

| Component repository branch | AAP release line | `ansible-platform-branch` |
| --------------------------- | ---------------- | ------------------------- |
| `devel`                     | Development      | Always `devel`            |
| `stable-2.7`                | AAP 2.7          | Epoch branch chosen by `ansible.platform` owners |
| `stable-2.8`                | AAP 2.8          | Epoch branch chosen by `ansible.platform` owners |

An epoch can support more than one AAP release, but a component PR tests only
one `ansible.platform` collection branch/version. Set one
`ansible-platform-branch` value for the PR; do not make one component PR test
multiple collection versions. Separate comparisons require separate PRs or
pipeline runs.

The component-testing steps for a new epoch are:

1. The `ansible.platform` owners declare the epoch's target AAP release line
   and the collection branch that each affected component branch must test.
2. Create and push the new `ansible.platform` epoch branch.
3. In the EDA, AWX/Controller, and Gateway/Jewel repositories, update the
   `ansible-platform-branch` parameter in the `.tekton` pipeline for each
   affected `stable-X.Y` branch. Leave the `devel` pipeline set to `devel` and
   leave unaffected stable branches unchanged.
4. Run the component completeness checks. Each component PR or pipeline run
   must test only its one selected `ansible.platform` branch/version.
5. Record the owner-approved branch mapping and test results as part of release
   validation before publishing the collection tag.

A release within an existing epoch does not require changing the component
repositories' branch references unless the `ansible.platform` owners explicitly
change the approved mapping. The completeness checks should still pass against
the selected epoch branch before the release tag is published.

## New release within an existing epoch

For a compatible release within an existing epoch:

1. Fast-forward the local epoch branch before editing it:

   ```bash
   git fetch origin
   git switch 2027.3
   git pull --ff-only origin 2027.3
   ```

   Merge maintenance PRs or backport the intended compatible fixes from `devel`
   before preparing the candidate.

2. Determine the release version once and set `galaxy.yml` to that exact
   value. Keep `RELEASE_VERSION` unchanged for the rest of the release.

   ```bash
   RELEASE_VERSION="2027.3.$(date +%s)"
   # Edit galaxy.yml and set version: $RELEASE_VERSION.
   ```

3. [Prepare the changelog](#prepare-the-changelog) and commit the candidate:

   ```bash
   git add galaxy.yml CHANGELOG.rst changelogs &&
     git commit -m "Release $RELEASE_VERSION" &&
     CANDIDATE_COMMIT=$(git rev-parse HEAD)
   ```

4. Push the epoch branch before running remote validation:

   ```bash
   git push origin 2027.3
   ```

5. Complete [release validation](#release-validation) for the pushed candidate.

6. Create and push the release tag using the same `RELEASE_VERSION`:

   ```bash
   git tag -a "v$RELEASE_VERSION" -m "Release $RELEASE_VERSION" "$CANDIDATE_COMMIT" &&
     git push origin "refs/tags/v$RELEASE_VERSION"
   ```

Do not create a new epoch branch or change the Tekton AAP baseline for a
release within an existing epoch.

## Prepare the changelog

Before the first generated release on a branch, copy the hand-maintained
`CHANGELOG.rst` to `changelogs/legacy.rst` if the archive doesn't already
exist. The generator rewrites `CHANGELOG.rst` from YAML and fragments, which
do not contain entries such as `v2.7.20260313`. Keep the archive in the
release candidate and retain it for future releases.

Run `antsibull-changelog lint`, then run
`antsibull-changelog release --version "$RELEASE_VERSION"`.
Review the generated release entry and check that fragments for included changes
were removed.

## Release validation

Check out `CANDIDATE_COMMIT` into a clean `ansible_collections/ansible/platform`
directory, matching the unit-test CI layout. Run the following commands from
that directory using the same `RELEASE_VERSION` you set in `galaxy.yml`:

```bash
git diff --check &&
grep -Fx "version: $RELEASE_VERSION" galaxy.yml &&
python -m pytest tests/unit/ -v &&
make collection-docs &&
make collection-lint &&
make collection-sanity &&
ansible-galaxy collection build --force &&
test -f "ansible-platform-${RELEASE_VERSION}.tar.gz"
```

Proceed only if the command sequence succeeds. Also verify that:

- `galaxy.yml` contains the exact version intended for the release.
- The generated collection archive has the same version in its filename.
- The release candidate was pushed before remote validation ran.
- For a new epoch, `.tekton/run-collection-integration-tests-pull-request.yaml`
  targets the correct base AAP version and its integration tests pass.
- The collection integration and component completeness checks pass for
  `CANDIDATE_COMMIT`. Confirm that SHA in each run. The collection PipelineRun
  triggers on qualifying PRs, so arrange a run for the candidate if needed.

Immediately before tagging, check that the remote epoch branch still points
to the tested commit:

```bash
remote_ref=$(git ls-remote --exit-code origin "refs/heads/${RELEASE_VERSION%.*}") &&
  test "$(printf '%s\n' "$remote_ref" | cut -f1)" = "$CANDIDATE_COMMIT"
```

If the branch has moved, reconcile the changes, then rebuild and revalidate
the candidate before tagging.

After the tag is pushed, publish `ansible-platform-${RELEASE_VERSION}.tar.gz`
to the configured collection distribution service. Set `GALAXY_SERVER` to
that server's configured ID or API URL. Install the exact version into a
fresh directory and verify its manifest:

```bash
(
  set -eu
  verify_dir=$(mktemp -d)
  trap 'rm -rf -- "$verify_dir"' EXIT
  ansible-galaxy collection install "ansible.platform:$RELEASE_VERSION" \
    --server "$GALAXY_SERVER" --collections-path "$verify_dir" --no-deps
  INSTALLED_VERSION=$(python -c 'import json, sys; print(json.load(sys.stdin)["collection_info"]["version"])' \
    < "$verify_dir/ansible_collections/ansible/platform/MANIFEST.json")
  test "$INSTALLED_VERSION" = "$RELEASE_VERSION"
)
```
