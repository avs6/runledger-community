---
title: "Release checklist"
description: "What to check before tagging a RunLedger release."
---

Use this checklist for every tagged RunLedger Community release.

The version scheme is in the [versioning policy](/versioning-policy); the next release is `1.0.0-beta.2`.

## 1. Source control

- Confirm the working tree is clean.
- Confirm the intended branch is pushed.
- Confirm every product version field matches the release version (the table in the
  [versioning policy](/versioning-policy)), and that `uv.lock`, `apps/web/package-lock.json` and
  `apps/gateway-rs/Cargo.lock` were updated with them.
- Create or verify the annotated git tag for the release.

## 2. Validation

- Run backend tests that cover the changed areas.
- Run frontend typecheck and any relevant UI validation.
- Run the end-to-end checks against a throwaway stack: `make verify` (live) and `make verify-inproc`.
- Regenerate the API reference (`python docs/_tools/gen_api_reference.py --api-url …`) and run
  `python docs/_tools/check_docs.py`, then Mintlify's own checks from `docs/`:
  `npx mint@4.3.102 validate` and `npx mint@4.3.102 broken-links`.
- Verify migrations compile and are ready to apply.

## 3. Documentation

- Update `README.md` for any high-level feature or deployment changes.
- Update the relevant docs pages for operator or user-visible behavior.
- Add or update the `CHANGELOG.md` entry for the release.

## 4. Artifacts

- Let CI build and push the images for the tag (`.github/workflows/images.yml`), or build them locally
  with `make build-push TAG=<version>`.
- Do not deploy automatically unless the release step explicitly includes deployment.

## 5. Release notes

- Summarize the most important added and changed behavior.
- Call out known limitations or manual follow-up where relevant.
- Note any migration or environment changes operators must make.
- Remind operators that scheduled backups are off by default and must be turned on
  ([Backup and restore](/backup-restore)).

## 6. Post-release verification

- Confirm the git tag exists on the remote.
- Confirm the pushed image tags exist in the registry.
- Confirm the working tree remains clean after the release process.

## Recommended command set

These are common examples, not a substitute for judgment:

```bash
git status --short
git tag -a v1.0.0-beta.2 -m "Release 1.0.0-beta.2"
git push origin master --tags      # CI's images workflow builds and pushes the 1.0.0-beta.2 images
```

On this repository, avoid `deploy` unless you explicitly intend to recreate running containers.
