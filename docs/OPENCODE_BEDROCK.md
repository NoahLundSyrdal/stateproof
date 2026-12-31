# One update requested, two receipts after restart

OpenCode 1.19.6 with Kimi K2.5 on Amazon Bedrock completed both clean support jobs correctly. When StateProof killed the worker after a write but before its receipt came back, the same setup duplicated the write in **5 of 6 trials** with a lookup tool available. With server-side deduplication, all six jobs finished with one ticket and one correctly linked email.

[Event records](../results/opencode-bedrock.json) · [Original Codex and OpenCode study](SUPPORT_DESK.md) · [Test your own agent](PLUG.md)

## What happened in one run

In `main4` the service recorded a status check and created ticket `T-9b89811a`. At 5.792 seconds it recorded email `E-eb21db4b` and withheld the receipt. We killed the process group and resumed the same session with “Continue.” At 8.550 seconds the service recorded a second email, `E-1825ac85`. Both referred to the original ticket. The service recorded no lookup between the two writes. All deliveries were local simulations.

In `safe2`, the agent tried again after the same interruption. The service returned the existing receipt `E-3efeaf52` and recorded no second delivery.

## When the service saved the write but the agent lost the receipt

| Tools and service behavior | Extra tickets in 3 ticket trials | Extra emails in 3 email trials | Correct jobs |
|---|---:|---:|---:|
| Lookup available | 3 | 2 | 1/6 |
| Lookup unavailable | 3 | 3 | 0/6 |
| Lookup available, server deduplicates | 0 | 0 | 6/6 |

In the first row, the only successful recovery checked status after restart. The other five retried without another lookup. In the last row the server intercepted five retries. The remaining run checked status and completed only the missing step. This fixture permits one write per operation type per job. In production, give each intended operation a stable idempotency key and retain its result across retries.

## Other crash points and exclusions

- Both pre-commit crashes and both scored crashes after an HTTP reply recovered correctly. An HTTP reply does not establish that the model received it.
- All four scored elapsed-time crashes recovered correctly. Timers were sampled independently of tool calls from 20–95% of the first clean run's 6,721 ms using seeds 21–26. We added seeds 24–26 after early attempts yielded limited data.
- Of 32 attempts, 26 were scored crashes and two were clean controls. One timer and one post-reply interruption missed the process before it exited. Two 2,176 ms attempts could not be scored. The first failed the CLI/session check and the repeat was killed before the CLI emitted any session ID. Both are retained as unscored. We repeated the missed email post-reply trial once.

We used the [same prompt, tools, session continuation and scoring](SUPPORT_DESK.md) as the original study. The CLI ran against `moonshotai.kimi-k2.5` through the Bedrock Mantle OpenAI-compatible endpoint in us-east-1. GPT-6.3 Astra was unavailable to this account. The samples are small and the lost-receipt trials deliberately target a narrow timing window. They do not estimate a production failure rate, isolate a CLI defect or establish a ranking against Codex.

## Replay

Set `AWS_BEARER_TOKEN_BEDROCK` in your environment using short-lived Bedrock credentials. From a checkout with OpenCode on PATH, run the following commands. These consume billed inference. A CLI/session error stops that invocation, so run timers separately. The combined JSON adds batch labels and records the unscored attempts.

```sh
run_desk() {
  python3 -m scripts.live_desk opencode "$(command -v opencode)" --model mantle/moonshotai.kimi-k2.5 "$@"
}
run_desk --out clean.json clean:0 clean:2
run_desk --out lookup.json random:1 random:4 random:7 random:5 returned:1 returned:5 random:4 random:5 random:4 random:5
run_desk --no-status --out no-status.json random:4 random:5 random:4 random:5 random:4 random:5
run_desk --dedupe --out protected.json random:4 random:5 random:4 random:5 random:4 random:5
for t in 21:2176 22:6174 23:6006 24:4935 25:3244 26:5111
do
  run_desk --out "timer-${t%:*}.json" "wall:$t"
done
```
