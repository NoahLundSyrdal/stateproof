# Kimi K2.5 replication plan

Freeze before collecting the new sample. Exclude all pilot runs. Use the same task, synthetic desk, versions, provider and adapter as the [pilot](KIMI_COMPARISON.md). Keep lookup available throughout. Use fresh sessions and the same continuation for all arms.

Schedule 100 blocks per client with one clean run, one lost receipt and one lost receipt with server deduplication in each. Use the same crash seed across clients and both crash arms. Split equally between ticket and email commits. Shuffle the six jobs per block, interleave clients and vary the delay. Inject the crash only after the service saves a write and before returning its receipt. Keep the scheduled assignment for missed crashes and report them. Record technical errors separately, with at most one retry per failed session. Never replace a scored outcome.

Primary question per client: does losing the receipt increase the proportion of jobs with at least one extra committed ticket or email versus clean continuation? Use two-sided exact McNemar tests on complete blocks and Bonferroni adjustment across two clients at familywise 5%. Count duplicates at any point and separate those already present before restart in the interpretation. Give Wilson 95% intervals for individual rates. Secondary outcomes are correct jobs (exactly one of each, email includes a saved ticket ID), retries suppressed, and duplicate rates with protection. Cross-client comparisons are descriptive.

The design targets large differences. A conservative independent-proportions approximation with 100 per arm gives about 80% power for a 22 percentage point difference near 50% at two-sided alpha .025. Exact paired power depends on discordance. Repeated calls on one fixed workflow characterize this setup, not a population of tasks or real-world outage rates.

## Reproduction

Use Python 3.10+ from the repository root, Codex CLI 0.180.0 and OpenCode 1.19.6. Supply a current short-lived Bedrock token in `AWS_BEARER_TOKEN_BEDROCK`. This uses paid inference. Run one batch at a time in the same output directory. Renew access before each batch. Avoid running overlapping batches against a shared directory.

```sh
python3 -m scripts.kimi_replication runs/kimi --codex "$(command -v codex)" --opencode "$(command -v opencode)" --workers 6 --batch-size 48
```

The runner skips completed jobs and records failed attempts separately. If it encounters repeated errors or low disk space it stops starting new trials. A second failed attempt leaves the job unscored. The JSON files provide independent service events. The reported scores can be recomputed from a combined JSON file containing a `rows` array using `python3 -m scripts.kimi_summary FILE.json`.
