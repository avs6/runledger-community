---
title: "Versioning policy"
description: "How the product and the SDKs are versioned, and what counts as a breaking change."
---

RunLedger has **one product version** and **independent SDK versions**.

## Product version

One SemVer version covers everything that ships as the product: the API, workers and beat, the web app,
gateway-rs, the optimization services, the Helm chart (`version` and `appVersion`) and what
**Admin › System Status** reports (`RUNLEDGER_VERSION`). The current version is **`1.0.0-beta.2`**
(unreleased; it covers Waves 0–3 of the review, see the CHANGELOG).

| Where | Field | Form |
|---|---|---|
| `apps/web/package.json`, `apps/gateway-rs/Cargo.toml`, `infra/helm/runledger/Chart.yaml` | `version`, `appVersion` | `1.0.0-beta.2` |
| `pyproject.toml`, `apps/api/pyproject.toml` | `version` | `1.0.0b2` (the same version in PEP 440 spelling) |
| `apps/api/runledger_api/core/config.py` | `runledger_version` default (also the OpenAPI `info.version`) | `1.0.0-beta.2` |
| `apps/api/Dockerfile`, `docker-compose.yml` | `RUNLEDGER_VERSION` build default | `1.0.0-beta.2` |
| optimization services (`apps/*/app.py`) | FastAPI `version` | `1.0.0-beta.2` |

Release tags are `v` plus the version (`v1.0.0-beta.2`). CI builds images for a `v*` tag with the version as
the image tag (`1.0.0-beta.2`) and bakes it into `RUNLEDGER_VERSION`; every other build is tagged
`sha-<git sha>`. Nothing is tagged `latest`.

### Image tags already published

The images on Docker Hub today are tagged **`v1beta1`** (the channel name used before this scheme;
it corresponds to `1.0.0-beta.1`), and those tags are not renamed. Compose now defaults to
`RUNLEDGER_TAG=v1beta100`: the RunLedger services build locally under that tag, and the mirrored
infrastructure images (Postgres, Redis, Qdrant, MinIO, Caddy, Letta, pgvector, OTel Collector, Redpanda)
must be pushed with that tag before a host that does not build them can pull them. To stay on the published
beta images, set `RUNLEDGER_TAG=v1beta1` in `.env`. The Helm chart's default image tag is its `appVersion`, which
has no published image until `v1.0.0-beta.2` is tagged: set `image.tag` (and `webImage.tag`) explicitly,
for example `v1beta1` or a `sha-…` tag.

## SDK versions

The SDKs follow SemVer on their own release cycle and are published independently
([Publishing the SDKs](/sdk-publishing)):

| SDK | Package | Version |
|---|---|---|
| Python | `runledger-sdk` (`packages/sdk`) | `0.8.0` (unreleased; 0.7.0 was the last version before the review) |
| TypeScript | `@runledger/sdk` (`packages/ts-sdk`) | `0.7.0` (unreleased; 0.6.0 before the review) |

An SDK release bumps the minor version for new features (for example a new CLI command) and the patch
version for fixes. SDKs talk to the API over HTTP, so any SDK works with any product version that serves
the endpoints it calls.

## Pre-release channels

Before `1.0.0`, product versions carry a pre-release label:


- `alpha`: feature velocity is high, APIs and operational defaults may still change, and release notes should call out rough edges clearly.
- `beta`: major product surfaces are expected to exist, but compatibility and operational polish may still evolve.
- `rc`: release candidate. Only targeted bug fixes, docs updates, and release blockers should land here.
- `stable` (`1.0.0` and later): semantic versioning applies in the usual `MAJOR.MINOR.PATCH` form.

## Compatibility expectations

- Before `1.0.0`, backward compatibility is a goal but not a guarantee.
- Starting at `1.0.0`, breaking API or deployment changes require a major version bump.
- New backwards-compatible features require a minor version bump.
- Backwards-compatible fixes, documentation updates, and low-risk operational improvements require a patch version bump.

## What requires a breaking-version decision

Treat these as potentially breaking and call them out in release notes:

- API request or response schema changes
- migration changes that require operator action
- renamed environment variables or Compose/Helm values
- dashboard routes or integration workflows that invalidate existing runbooks
- changed event formats for Kafka/webhook/MCP/OTLP consumers

## Release hygiene

Every tagged release should have:

- a `CHANGELOG.md` entry
- a completed [release checklist](/release-checklist)
- updated docs for any user-visible behavior change
- a pushed git tag that matches the release version
- Docker images tagged with the release version
