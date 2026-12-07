# Feature Specification: CI Pipeline that Publishes the Agent Image and Requests Deployment

**Feature Branch**: `002-ci-publish-deploy`

**Created**: 2026-12-07

**Status**: Draft

**Input**: User description: "Generate a ci.yml for my actions. I wanna entrePatasETurnosAPI style. Teach me how variables I have to create this image: entrepataseturnos/entrepataseturnos-agent. After the build I wanna to invoke de deploy phase, like API does"

## Context

Today the pipeline of this repository checks the code and builds and scans the image, but it never
publishes: feature 001 made publishing a manual step run from the maintainer's machine. The sibling
`entrePatasETurnosAPI` repository has a pipeline the maintainer wants to reproduce here: one visible
stage per concern (publication gate, checks, tests, image, publication, deployment handoff,
summary), an image built once and published unchanged, credentials held only by the stages that use
them, and a handoff that asks the deployment repository (`deployEntrePatasETurnos`) to roll out the
image that was just published.

This feature changes the publishing model decided in feature 001: publication of
`entrepataseturnos/entrepataseturnos-agent` moves into the pipeline for changes merged to `main`.
The manual path stays available for exceptional cases.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A merge to main publishes the agent image (Priority: P1)

The maintainer merges a change to `main`. Without any further action, the pipeline checks the code,
runs the tests, builds the image, scans it, and publishes it to
`entrepataseturnos/entrepataseturnos-agent` under a tag that names the exact source commit and under
the moving `latest` tag.

**Why this priority**: Publishing is the precondition for any deployment, and removing the manual
step is the main value the maintainer asked for.

**Independent Test**: Merge a trivial change to `main` and confirm the registry holds an image tagged
with that commit, that `latest` points to the same image, and that the run summary shows the digest.

**Acceptance Scenarios**:

1. **Given** a change merged to `main` that passes every check, **When** the pipeline finishes,
   **Then** the registry holds the image under `sha-<full commit id>` and `latest`, both naming the
   same digest, and the run summary lists the repository, both tags, and the digest.
2. **Given** a change merged to `main` whose tests fail, **When** the pipeline finishes, **Then**
   nothing is published and the summary shows the publication as "not reached".
3. **Given** a change merged to `main` whose image scan finds a critical or high-severity
   vulnerability with an available fix, or a secret, **When** the pipeline finishes, **Then** nothing
   is published.
4. **Given** the pipeline is re-run for a commit whose `sha-` tag is already published, **When** the
   publication stage runs, **Then** it does not push that tag again, does not move `latest`, and
   reports the existing digest.

---

### User Story 2 - Pull requests are verified but never published (Priority: P1)

A contributor opens a pull request. The pipeline runs every check and builds the image exactly as
it would for `main`, but never logs in to the registry, never publishes, and never asks for a
deployment.

**Why this priority**: Code from a pull request is untrusted (constitution Principle I). Letting it
reach registry or deployment credentials would turn any pull request into a release.

**Independent Test**: Open a pull request and confirm that every check and the image build run, that
the publication and deployment stages are skipped, and that the summary says why.

**Acceptance Scenarios**:

1. **Given** an open pull request, **When** the pipeline runs, **Then** checks, tests, image build
   and scan run, and publication and deployment are shown as "skipped (pull request)" / "not
   requested (pull request)".
2. **Given** an open pull request, **When** the pipeline runs, **Then** no stage of that run has
   access to the registry credential or the deployment credential.
3. **Given** a newer push to the same pull request, **When** a run is already in progress, **Then**
   the older run is cancelled; runs on `main` are never cancelled by one another.

---

### User Story 3 - A published image is handed to the deployment repository (Priority: P2)

After the image is published from `main`, the pipeline asks the deployment repository to deploy it,
passing the image repository, the revision tag, the digest, the source commit, and a link to the
run, the same five values the API pipeline sends.

**Why this priority**: It completes the "merge → running in the cluster" path the maintainer asked
for, but it depends on Story 1 and on the deployment repository knowing about the agent.

**Independent Test**: Merge to `main`, then confirm a deployment run was requested in the deployment
repository with the five values of the image this run published.

**Acceptance Scenarios**:

1. **Given** a successful publication, **When** the deployment handoff runs, **Then** the
   deployment repository accepts the request and the summary shows "requested" with the image,
   digest, and a link to the deployment workflow's runs.
2. **Given** the deployment credential has expired, **When** the handoff runs, **Then** the stage
   fails with a message naming the expired credential and how to replace it, and the image stays
   published.
3. **Given** the deployment target workflow was renamed or does not accept the five inputs, **When**
   the handoff runs, **Then** the stage fails with a message that distinguishes "target not found"
   from "inputs rejected".
4. **Given** a transient failure reaching GitHub, **When** the handoff runs, **Then** it retries a
   bounded number of times before failing, and never retries an authentication or not-found error.

---

### User Story 4 - The maintainer knows exactly what to configure (Priority: P2)

The maintainer configures the repository once, using documentation that lists every variable and
secret the pipeline needs, what value each takes, where to create it, and the minimum permissions
each credential requires.

**Why this priority**: The maintainer explicitly asked to be taught which variables to create. A
pipeline that fails on missing configuration without saying what is missing wastes a full run.

**Independent Test**: Follow only the documentation on a fresh fork and obtain a green publishing
run on the first attempt.

**Acceptance Scenarios**:

1. **Given** a publishing run with one or more variables or secrets missing, **When** the pipeline
   starts, **Then** the first stage fails within a minute and names every missing item, without
   printing any value.
2. **Given** the documentation, **When** the maintainer reads it, **Then** it lists each item,
   whether it is a variable or a secret, its expected value for this repository, and how to rotate
   each credential.

---

### User Story 5 - One summary tells the whole story of a run (Priority: P3)

Every run ends with a single table showing the outcome of each stage: checks, tests (with counts),
image, publication, and deployment. A stage that never ran says so rather than claiming success.

**Why this priority**: Useful for diagnosis, but the pipeline delivers its value without it.

**Independent Test**: Trigger a failing run and a passing run and confirm each summary reports only
what actually happened.

**Acceptance Scenarios**:

1. **Given** a run where tests fail, **When** it ends, **Then** the summary shows the test counts,
   and the image, publication, and deployment as "not reached".
2. **Given** a successful publishing run, **When** it ends, **Then** the summary shows the published
   tags, the digest, and the requested deployment.

---

### Edge Cases

- A manual run is started from a branch other than `main`: it verifies but does not publish, and
  says "skipped (ref is not main)".
- Two merges land on `main` in quick succession: runs publish one at a time, and `latest` ends on
  the newest commit.
- The registry is unreachable during publication: the stage fails, and the summary shows
  publication "FAILED" and deployment "not reached".
- The image is published but the deployment repository does not yet know the agent component: the
  handoff fails with an explicit "not a deployable component" outcome from the deployment side, and
  the image remains published for a later deployment.
- A branch name or commit message contains shell metacharacters: it is treated as data and cannot
  change what the pipeline does.
- The manual `make push` path is used for a version that the pipeline also publishes: the version
  tag and the `sha-` tag coexist without either overwriting the other.

## Requirements *(mandatory)*

### Functional Requirements

**Triggers and gating**

- **FR-001**: The pipeline MUST run on pull requests targeting `main`, on pushes to `main`, and on
  manual request.
- **FR-002**: A single gating stage MUST decide whether a run publishes, using only the event type
  and the ref: publication is allowed only for pushes to `main` and manual runs on `main`.
- **FR-003**: Pull-request runs MUST supersede earlier runs of the same pull request; runs on
  `main` MUST queue and never cancel one another.

**Verification**

- **FR-004**: The pipeline MUST run every quality and security gate the project already requires
  (lint, formatting, strict types, tests, static security analysis, dependency audit, secret
  scanning of the full history), each failure blocking the run.
- **FR-005**: The image MUST be built once per run, for every platform the project already
  promises, and MUST pass the existing container tests and vulnerability/secret scan before it can
  be published.
- **FR-006**: The image that is published MUST be byte-for-byte the image that was built and
  scanned in that run; any hand-off between stages MUST be integrity-checked by the receiving
  stage.

**Publication**

- **FR-007**: A publishing run MUST publish to `entrepataseturnos/entrepataseturnos-agent` with the
  immutable tag `sha-<full commit id>` and the moving tag `latest`, both naming one digest.
- **FR-008**: An already-published `sha-` tag MUST NOT be pushed again, and in that case `latest`
  MUST NOT move.
- **FR-009**: The digest MUST be read back from the registry after publishing, not predicted.

**Deployment handoff**

- **FR-010**: After a successful publication, the pipeline MUST request a deployment from the
  configured workflow of the configured deployment repository, sending exactly the five values
  `image`, `tag`, `digest`, `revision`, `run_url`.
- **FR-011**: The handoff MUST use a credential limited to triggering workflows in the deployment
  repository only, and MUST NOT be able to change that repository's content.
- **FR-012**: The handoff MUST keep the deployment repository's scheduled workflows enabled, as
  the API pipeline does; a failure to do so MUST only warn.
- **FR-013**: The handoff MUST retry transient failures (network, rate limit, server error) at most
  three times in total, and MUST fail immediately with a distinct, actionable message for an
  invalid/expired credential, insufficient permission, missing target, and rejected inputs.

**Configuration and credentials**

- **FR-014**: The pipeline MUST read its configuration from these repository settings and no
  others: variables `DOCKERHUB_IMAGE`, `DEPLOY_REPOSITORY`, `DEPLOY_WORKFLOW`; secrets
  `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, `DEPLOY_DISPATCH_TOKEN`.
- **FR-015**: On a publishing run, the gating stage MUST fail before any build work if any of those
  six is empty, naming every missing item and never printing a value.
- **FR-016**: Only the publication stage MUST receive the registry credentials, and only the
  deployment stage MUST receive the deployment credential; that stage MUST hold no other
  repository permission.
- **FR-017**: No stage MUST print a credential, enable command tracing where a credential is
  present, or echo an API response body that could contain request context.
- **FR-018**: All third-party actions MUST be pinned to a full commit, as in the existing pipeline.
- **FR-019**: The project MUST document each of the six settings: its kind, the value to use for
  this repository, where to create it, the minimum scope of each credential, and how to rotate it.

**Reporting**

- **FR-020**: Every run MUST end with a summary table of stage outcomes, in which a stage that did
  not run is reported as "not reached", "skipped", or "not requested" with its reason, never as
  passed.

### Key Entities

- **Publication decision**: whether this run publishes, and the reason when it does not.
- **Built image**: the single image produced by the run, with its integrity checksum.
- **Published image**: repository, `sha-` tag, `latest`, and registry digest.
- **Deployment request**: the five values sent to the deployment repository, and whether it was
  accepted.
- **Repository settings**: three variables and three secrets, as listed in FR-014.

### Threat Model *(constitution Principle I)*

- **Assets**: Docker Hub publishing token; deployment dispatch token; integrity of the published
  image; the cluster that runs whatever is deployed.
- **Trust boundaries**: pull-request code ↔ pipeline; pipeline ↔ registry; pipeline ↔ deployment
  repository; deployment repository ↔ cluster.
- **Threats and mitigations**:
  - Pull-request code exfiltrating credentials → credentials exist only in stages that never run
    for pull requests (FR-002, FR-016).
  - A tampered or substituted image reaching the registry → single build, checksummed hand-offs
    (FR-005, FR-006).
  - A stolen dispatch token rewriting the deployment repository → token scoped to triggering
    workflows only (FR-011).
  - Injection through branch names or commit messages → decisions read only event and ref, values
    pass as data (FR-002, edge cases).
  - Re-publishing an older commit overwriting a known-good tag → immutable `sha-` tags (FR-008).
  - Credential disclosure in logs → FR-017.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A change merged to `main` is published and a deployment is requested with no manual
  step, in 100% of runs where every check passes.
- **SC-002**: 0 pull-request runs publish an image or request a deployment.
- **SC-003**: A publishing run with missing configuration fails within 1 minute and names every
  missing item.
- **SC-004**: The maintainer configures all required settings from the documentation alone in
  under 15 minutes and gets a green publishing run on the first attempt.
- **SC-005**: For every published image, the `sha-` tag, `latest` (when moved), and the digest sent
  to the deployment repository are identical.
- **SC-006**: 0 credential values appear in any run log.

## Assumptions

- The deployment repository is `deployEntrePatasETurnos` and its deployment workflow accepts the
  same five inputs it accepts from the API. Today it deploys only the `api`, `web` and `site`
  components and refuses any other image; adding an `agent` component there (manifests, component
  profile, catch-up) is a separate change in that repository and is **out of scope** here. Until it
  lands, the handoff in this repository is expected to fail with "not a deployable component" while
  publication succeeds (see Edge Cases).
- The same Docker Hub account and the same kind of deployment credential used by the API pipeline
  can be reused; a separate token per repository is recommended so each can be revoked alone.
- The platforms built by the pipeline are the ones feature 001 already promises (ARM and x86-64);
  the cluster's platform is among them.
- The manual publishing path from feature 001 (`make push`, version tag) remains available; the
  pipeline adds `sha-` and `latest` tags and does not publish the version tag.
- Workflow hosting is GitHub Actions on GitHub-hosted runners, as in the existing pipeline.
