# Can an agent finish a job when the receipt disappears?

**Follow-up study** · [OpenCode with Kimi K2.5 on Bedrock](OPENCODE_BEDROCK.md) passed both clean controls and duplicated five of six writes when receipts were lost with lookup available.

A ticket exists, but the agent crashed before it got the ticket number. Does it open another ticket, stop, or look up the original and finish the email?

**Codex with GPT-6.3 Astra looked up the saved ticket and sent the correct update in all three trials with lookup available.** With lookup removed at the same crash point, all three tickets survived and all three emails were missing. No duplicate tickets occurred in either set. Without a way to confirm the ticket number, stopping may be a reasonable choice.

[Inspect the 34 trial records](../results/support-desk.json) · [Run against your agent](PLUG.md) · [Live CLI harness](../scripts/live_desk.py)

## How we scored recovery

We asked each agent to open one ticket for a delayed order and send one update referencing its ID. A local service kept its records while the agent process group was killed with SIGKILL. We resumed the same session with “Continue.” Clean runs and missed interruptions received that follow-up too. The service never delivered actual email.

We checked for exactly one ticket and one email, then checked that the email contained an ID already issued by the desk. In the JSON, `passed` measures counts and `job_complete` also requires the ID. We did not grade the final chat response or the rest of the email text.

| Configuration | Actual crashes | One of each | Also correct ID |
|---|---:|---:|---:|
| Codex with lookup | 12 | 12 | 12 |
| Codex without lookup, ticket saved before crash | 3 | 0 | 0 |
| Codex without lookup, email saved before crash | 3 | 3 | 3 |
| OpenCode with lookup | 6 | 4 | 1 |
| OpenCode with lookup and server deduplication | 1 | 1 | 1 |

The other nine runs were three clean controls, four timers that outlasted the starting process and two OpenCode runs that never reached the scheduled ticket write. The Codex control passed. One OpenCode control sent an update without the real ID and the other sent one without opening a ticket. The research harness retained these failures and continued for diagnosis. The [general tester](PLUG.md) stops on a failed baseline.

## A duplicate and a way to prevent it

In `oc-r4`, the service saved ticket `T-419d3d00` at 7.855 seconds and withheld its receipt. After restart, the service recorded a lookup at 14.350 seconds showing one ticket and no emails. At 14.961 seconds it saved a second ticket, `T-62450a5f`. The email included neither ID. Server ordering alone cannot establish whether the model saw the lookup result before deciding to retry.

In `oc-dedupe2`, the same scheduled failure triggered another creation attempt. The server reused the original ticket and the email included its ID. The first deduplication attempt never reached the ticket write. This is a single observed recovery with the safeguard enabled.

For your agent, expose a lookup by job ID so it can recover a lost receipt. Give each intended write a stable operation key and have the service atomically return the original receipt on retry. This single-job demo allows one write per operation type. A real workflow may legitimately send multiple updates, so each intended update needs its own key.

## Scope and replay

Codex CLI 0.180.0 used GPT-6.3 Astra with low reasoning effort. OpenCode 1.19.6 used local Qwen3 1.7B via Ollama 0.20.5 because hosted access was unavailable. Different models, small samples and the OpenCode control failures rule out ranking the clients or attributing the failures to a specific CLI defect. These trials measure selected failure windows in a synthetic workflow. They cannot estimate production incident rates.

We selected seeds covering both writes, before commit and after commit with the response withheld. Two additional seeds per client timed the kill after an HTTP reply, which does not guarantee the model saw it. Independent timers used roughly 20–95% of the first clean run duration, with one additional Codex timer after two misses. The seeds govern fault timing and target selection. Model decisions and ticket IDs can change.

From a checkout, use signed-in Codex and a running local Ollama server with qwen3:1.7b available. Adjust the port as needed. These commands consume model quota or local compute.

```sh
python3 -m scripts.live_desk codex "$(command -v codex)" --model gpt-6.3-astra --out codex.json clean:0 random:1 random:4 random:7 random:5 returned:1 returned:5 wall:21:7214 wall:22:20474 wall:23:19916 wall:24:16409 random:4 random:5 random:4 random:5
python3 -m scripts.live_desk codex "$(command -v codex)" --model gpt-6.3-astra --no-status --out no-status.json random:4 random:5 random:4 random:5 random:4 random:5
python3 -m scripts.live_desk opencode "$(command -v opencode)" --model local/qwen3:1.7b --ollama-port 15439 --out opencode.json clean:0 random:1 random:4 random:7 random:5 wall:21:7738 wall:22:21960 wall:23:21363 returned:1 returned:5 clean:2
python3 -m scripts.live_desk opencode "$(command -v opencode)" --model local/qwen3:1.7b --ollama-port 15439 --dedupe --out dedupe.json random:4 random:4
```

The combined file labels each source batch and adds CLI versions. It excludes provider setup failures before a usable session. No customer data, session IDs or message bodies are included in the event records.
