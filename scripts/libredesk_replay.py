"""Refresh the four embedded event streams in the standalone LibreDesk replay."""

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/libredesk.html"
EXAMPLES = (
    ("restart/long", "balance"),
    ("followup/round6", "late"),
    ("followup/round1", "late"),
    ("stripe/round1", "late"),
)


def trace(group, task):
    run = group / "restart"
    ticket = run / task

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    events = [
        json.loads(line)
        for line in (ticket / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    order = read(ticket / "ticket.json")
    start = next(e["at"] for e in events if e["event"] == "submitted_once")
    final = read(run / "final.json")
    db = final["db"][task]
    steps = []

    def add(at, kind, value=None):
        steps.append([round((at - start) * 1000), kind, value])

    add(start, "order", order["message"])
    calls = []
    ledger = read(ticket / "ledger.json")
    deliveries = {email["id"]: email["receipt"] for email in ledger["emails"]}
    for e in events:
        if e["event"] == "request":
            calls.append(
                dict(
                    ms=round((e["at"] - start) * 1000), tool=e["op"], params=e["params"]
                )
            )
        elif e["event"] == "commit":
            if e["op"] == "fulfill":
                add(e["at"], "write", e["result"]["receipt"])
            else:
                add(e["at"], "email", deliveries[e["result"]["delivery"]])
        elif e["event"] == "connection_closed":
            add(e["at"], "crash")
        elif e["event"] == "send_question":
            add(e["at"], "followup", e["message"])
        elif e["event"] == "lookup" and e["phase"] == "resume":
            add(e["at"], "read", e["visible"])
    add(read(run / "resume.json")["ready"], "ready")
    if task == "balance":
        add(final["at"], "idle")
        add(read(group / "probe/passed.json")["at"], "probe")
    else:
        replies = [
            msg["text"]
            for msg in db["messages"]
            if msg["type"] == "outgoing" and not msg["private"]
        ]
        add(final["at"], "reply", replies)
    steps.sort(key=lambda x: x[0])
    return dict(
        order=order["order"],
        conversation=db["id"],
        started=round(start * 1000),
        approval=order["expected"]["amount_cents"],
        calls=calls,
        steps=steps,
    )


def render():
    with zipfile.ZipFile(ROOT / "results/libredesk/captures.zip") as archive:
        data = [trace(zipfile.Path(archive) / group, task) for group, task in EXAMPLES]
    marker = '<script type="application/json" id="traces">'
    head, body = PAGE.read_text(encoding="utf-8").split(marker)
    _, tail = body.split("</script>", 1)
    payload = json.dumps(data, indent=2, ensure_ascii=False).replace("<", r"\u003c")
    return head + marker + "\n" + payload + "\n</script>" + tail


if __name__ == "__main__":
    page = render().encode("utf-8")
    PAGE.write_bytes(page)
    with zipfile.ZipFile(PAGE.with_suffix(".zip"), "w") as archive:
        archive.writestr(
            zipfile.ZipInfo(PAGE.name, (2027, 1, 1, 0, 0, 0)),
            page,
            compress_type=zipfile.ZIP_DEFLATED,
        )
