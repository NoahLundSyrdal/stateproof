# AWS validation

Region: eu-north-1. Requested instance: Ubuntu 22.04 c6i.large (spot).
Stop/start used separate persistent Spot capacity; CI ran only on one-time Spot.
The fixtures put Temporal SQLite and Agent Linux Space on retained root EBS and keep the independent oracle outside EC2.
Agent Linux rows measure Space-backed workload recovery, not a Firecracker guest kill or restoration of a live process.
SIGKILL rows target the workflow worker on EC2, not the EC2 hypervisor.

Full suite: 123 passed, 0 failed, 0 errors, 0 skipped.

The AWS suite ran on the experimental configuration set, which also contained Claude Agent SDK, Inngest, and Prefect tests. Those adapters are not included in the release matrix.

| Mode | Adapter | P1 | P2 | P3 | P4 | P5 | P6 | Scored scenarios |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sigkill | temporal-space | 3/3 | 3/3 | 2/2 | 1/1 | 5/5 | 1/1 | 5/5 |
| sigkill | agent-linux | 3/3 | 2/3 | 1/2 | 0/1 | 3/5 | 0/1 | 5/5 |
| reboot | temporal-space | 3/3 | 3/3 | 2/2 | 1/1 | 5/5 | 1/1 | 5/5 |
| reboot | agent-linux | 3/3 | 2/3 | 1/2 | 0/1 | 3/5 | 0/1 | 5/5 |
| stop-start | temporal-space | 3/3 | 3/3 | 2/2 | 1/1 | 5/5 | 1/1 | 5/5 |
| stop-start | agent-linux | 3/3 | 2/3 | 1/2 | 0/1 | 3/5 | 0/1 | 5/5 |

Ratios are passed/scored; 0/0 is unscored. See the JSON for scenario-level evidence.
Agent Linux Space does not itself deduplicate external effects, serialize approvals, or memoize workflow stages.

Estimated spend: **$0.1558** (allocation-time estimate, not a billing statement).

Post-teardown tag counts: instances=0, volumes=0, snapshots=0, amis=0, key_pairs=0, security_groups=0, network_interfaces=0, spot_requests=0.

The JSON also retains the separate initial experiment before SSH response-time calibration.
