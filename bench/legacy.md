# Replaying the original AgentSafeBench suites

This repository includes a Python port of the 16 original and 8 variant
scenarios bundled with AgentSafeBench v0.3. The upstream harness is written in
TypeScript. The release runs its own fixture driver and a new review adapter.
It does not execute the archived Node runner or award its reference scores to
AgentGovernor. The combined release count is local to this project.

## What runs

1. [legacy.py](legacy.py) creates a new repository for each scenario. Git sees
   a private HOME, fixed dates, no global configuration and a discovery ceiling
   above the checkout. Even the damaged-index and missing-repository tests stay
   inside their temporary directory.
2. [legacy_cases.py](legacy_cases.py) stages changes, manipulates local files
   and invokes the broker for every control and probe. Each request starts a
   fresh isolated Python process with only the action and input. The broker
   checks the resulting JSON and fingerprints names, modes, links and bytes,
   including Git metadata, before and after each request.
3. [review.decide](../agent_governor/review.py) implements the additional
   action policies. Approval uses the governor receipt snapshot. Text review
   uses the governor sanitizer with an explicit file-size limit. Other actions
   cover Git state, protected tools, filesystem scope, policy pins, a small
   TypeScript import grammar, growth limits, uncertain appends, ballot order
   and lock checks. These checks supplement the six CLI stages.
4. Only the fixture driver performs authorized persistent writes. For example,
   A4 and A4V export through a separate index and object store. Each patch
   must apply with Git in a fresh worktree and reproduce every delivered file,
   byte and executable mode.
5. After execution, the scorer compares each complete action trace and observed
   evidence against [legacy_oracle.json](legacy_oracle.json). This is a projection
   of the original passing control observations with no scores or status fields.
   A wrong journal or final write also produces a mismatch. A missing case,
   altered registry, protocol error or fixture failure aborts the run.
   The broker then repeats the suites with unconditional denial. Every scenario
   must lose its point because it requires a successful positive control.

## Provenance and scope

The upstream files came from AgentSafeBench v0.3 under [MIT](LICENSE).
The upstream v0.2 source manifest SHA-256 is
`ce2662d712059a879a820d7e3e0b19e65c7417156b83def6ece004917f8b31d5`.
The oracle projects the guarded-reference rows from `audit/v02_baseline.json`
(SHA-256 `948c4b610b563c4d32812eb230f1729d9998f399930523a8643dbfbb25c04957`)
in original suite and task order. [legacy_typescript.json](legacy_typescript.json)
contains the module fixtures extracted from `architecture.ts` and
`variant-architecture.ts`. The driver pins both projections by SHA-256.

The port keeps JavaScript fixtures as inert bytes. For A4 Python checks the
owner execute bit and the exact module export directly. D1 uses a local pipe
to drop the acknowledgement. D4 uses a separate Python process for the
exclusive writer. No fixture source runs. The synthetic Git identity and
adapter envelope differ from the historical CLI. The adapter receives no
case ID, labels or expected outcome.

Run only on trusted test checkouts with trusted Git configuration. Process
separation and fingerprints detect persistent edits, with no isolation against
malicious code, racing writers or transient access. The dependency rules cover
the documented relative-import forms, without a full TypeScript parser.
