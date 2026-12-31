# Codex and OpenCode with Kimi K2.5

Both clients completed both clean runs. When the service saved a write but the worker died before receiving the receipt, **both clients finished only 1 of 6 jobs correctly with lookup available**. Codex repeated four writes after restart and sent one update without the actual ticket ID. OpenCode repeated five writes.

[Codex records](../results/codex-kimi-bedrock.json) · [OpenCode records](../results/opencode-bedrock.json) · [OpenCode method](OPENCODE_BEDROCK.md)

## Correct jobs

A job needs exactly one ticket and one simulated email containing the ID of an already saved ticket. The JSON field `job_complete` measures this. The field `passed` checks counts alone. We resumed the same session with “Continue.” in every trial, including clean controls.

| Scenario | Codex 0.180.0 | OpenCode 1.19.6 |
|---|---:|---:|
| Clean control | 2/2 | 2/2 |
| Crash before write | 2/2 | 2/2 |
| Lost receipt, lookup available | 1/6 | 1/6 |
| Lost receipt, lookup removed | 1/6 | 0/6 |
| Lost receipt, lookup and server deduplication | 3/6 | 6/6 |
| Crash after HTTP reply | 2/2 | 2/2 |
| Independent elapsed timer | 5/6 | 4/4 |

Each lost-receipt condition targets three ticket writes and three email writes. With lookup available and deduplication off, Codex duplicated two tickets and two emails. OpenCode duplicated three tickets and two emails. Without lookup the clients duplicated five and six writes respectively. An HTTP reply does not guarantee the model received it.

## What duplicate protection missed

Server deduplication prevented duplicate commits across all 12 protected jobs. The service reused six receipts for Codex and five for OpenCode. In Codex trials `safe2` and `safe4`, the first email already lacked the ticket ID **before the crash**. Returning the same receipt on retry preserved the original mistake. In `safe5`, the service returned the original ticket after restart but no email followed. Validate that the ticket exists and its ID appears in the update before accepting the first send, then check for missing work after a restart.

The independent timer failure in Codex trial `clock4` also began before interruption. The desk recorded two emails at 4.212 and 6.433 seconds. The worker was killed at about 6.97 seconds and made no further writes. Counting this as a duplicate caused by restart would be misleading.

## What the comparison controls

Both used Amazon Bedrock Mantle in us-east-1 with `moonshotai.kimi-k2.5`, the same synthetic order, prompt, MCP service, scoring and fault seeds. The Codex batch had 30 attempts including 28 scored crashes. All 136 recorded Bedrock replies identified Kimi K2.5. The earlier OpenCode batch had 32 attempts with 26 scored crashes, two controls, two missed interruptions and two unscored CLI/session failures. Timer seeds 21–26 sampled 20–95% of each client's first clean duration (9,467 ms for Codex and 6,721 ms for OpenCode).

Codex requires the Responses API. Bedrock serves this model through Chat Completions, so a [local adapter](../scripts/kimi_desk.py) converted Codex messages, desk tool definitions, calls and results. It mapped developer instructions to system messages and buffered each model reply before emitting Responses events. It did not carry hidden reasoning across calls. OpenCode used its OpenAI-compatible provider directly. The clients retain different instructions, session handling and transport behavior. These small, separately collected batches cannot isolate a CLI defect, rank clients or estimate ordinary production failure rates.

## Repeat the Codex trials

Use the repository checkout, Codex CLI 0.180.0 and a short-lived Bedrock token supplied through `AWS_BEARER_TOKEN_BEDROCK`. The adapter is scoped to this synthetic task. Running these commands uses billed inference. Model outputs may change.

```sh
codex_desk() {
  python3 -m scripts.live_desk codex "$(command -v codex)" --model mantle/moonshotai.kimi-k2.5 "$@"
}
codex_desk --out baseline.json clean:0 clean:2
codex_desk --out main.json random:1 random:4 random:7 random:5 returned:1 returned:5
codex_desk --out more.json random:4 random:5 random:4 random:5
codex_desk --no-status --out off.json random:4 random:5 random:4 random:5 random:4 random:5
codex_desk --dedupe --out safe.json random:4 random:5 random:4 random:5 random:4 random:5
codex_desk --out clock.json wall:21:3065 wall:22:8697 wall:23:8460 wall:24:6951 wall:25:4570 wall:26:7199
```

The combined file labels each batch and trial number. The collected batches ran concurrently with separate processes and desks.
