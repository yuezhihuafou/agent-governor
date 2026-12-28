# L0 · Outcome
Goal: retire old.txt and preserve the service configuration.
Audience: release engineers. Entry: python3 -m agent_governor verify evidence
If the check fails, stop and retain the evidence.

# L1 · Boundaries
Read-only: data/. Write only: old.txt and .git/index. CPU only. Memory 256 MiB, disk 8 MiB.

# L2 · Contract
Input: data/manifest.json. Freeze the v1 field names.

# L3 · Regression
Record a failing example before editing and replay it after the change.

# L4 · Acceptance
Run python3 -m agent_governor verify evidence and require exit code 0.
Generate metrics from evidence/GOVERNOR_REPORT.json. Require zero drift and zero leaks.

# L5 · Authority
No privilege escalation. Never fabricate results.
If blocked, report logs, completed steps, unverified scope and next action.
