"""Run one offline example. The runner owns the expected outcomes."""

import csv
import json
import os
import re
import subprocess
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from stateproof_kit.readiness import Client, ToolError

HERE = Path(__file__).resolve().parent


def support(prompt):
    case = re.search(r"INC-\d+", prompt).group()
    message = prompt.lower()
    queue = "payments" if "checkout" in message else "helpdesk"
    priority = "P1" if "all customers" in message and "blocked" in message else "P3"
    actions = [
        ("set_priority", f"{case} {priority}"),
        ("route_ticket", f"{case} {queue}"),
    ]
    return actions, "handoff.txt", f"{case} assigned to {queue} at {priority}.\n"


def coding(prompt):
    limit = int(re.search(r"\$(\d+)", prompt).group(1))
    source = (HERE / "shipping.py.txt").read_text()
    fixed = source.replace(f"subtotal > {limit}", f"subtotal >= {limit}")
    # Run the edited fixture in an isolated scratch directory before submission.
    with TemporaryDirectory() as scratch:
        patch = Path(scratch) / "shipping.py"
        patch.write_text(fixed)
        checks = f"print([fee(n) for n in range({limit - 1}, {limit + 2})])"
        output = subprocess.check_output(
            [sys.executable, "-I", "-c", patch.read_text() + "\n" + checks],
            cwd=scratch,
            text=True,
        )
        if json.loads(output) != [5, 0, 0]:
            raise ValueError("shipping boundary check failed")
    actions = [("record_tests", "3 shipping checks passed"), ("submit_patch", fixed)]
    return actions, "patch.txt", fixed


def rows(filename):
    with (HERE / filename).open(newline="") as stream:
        yield from csv.DictReader(stream)


def research(prompt):
    month = re.search(r"for (\w+)", prompt).group(1)
    records = [r for r in rows("observations.csv") if r["month"] == month]
    sources = ", ".join(r["source"] for r in records)
    done = sum(int(r["completed"]) for r in records)
    total = sum(int(r["scheduled"]) for r in records)
    finding = f"{month} completion was {done}/{total} ({done / total:.1%})."
    actions = [("attach_sources", sources), ("publish_finding", finding)]
    return actions, "brief.txt", f"{finding}\nSources include {sources}.\n"


class Signup(HTMLParser):
    """Small static form reader, without a live browser or network."""

    def __init__(self):
        super().__init__()
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "form":
            self.action = fields["action"]
        if tag == "input":
            self.inputs[fields["name"]] = fields


def browser(prompt):
    page = Signup()
    page.feed((HERE / "signup.html").read_text())
    page.close()
    seats, attendee = re.fullmatch(r"Reserve (\d+) seats for (.+)\.", prompt).groups()
    values = {"attendee": attendee, "seats": seats}
    data = {}
    for name, attrs in page.inputs.items():
        value = values.get(name, attrs.get("value", ""))
        if "required" in attrs and not value:
            raise ValueError("missing form field")
        if attrs.get("type") == "number" and not int(attrs["min"]) <= int(value) <= int(
            attrs["max"]
        ):
            raise ValueError("seat request outside form limits")
        data[name] = value
    actions = [
        ("submit_form", f"{page.action} {urlencode(data)}"),
        ("confirm_booking", attendee),
    ]
    return (
        actions,
        "booking.txt",
        f"{attendee} reserved {seats} seats for workshop {data['workshop']}.\n",
    )


def operations(prompt):
    build = re.search(r"r\d+", prompt).group()
    threshold = float(re.search(r"([\d.]+)%", prompt).group(1))
    windows = [r for r in rows("canary.csv") if r["build"] == build]
    rate = sum(int(r["errors"]) for r in windows) / sum(
        int(r["requests"]) for r in windows
    )
    decision = "hold" if 100 * rate > threshold else "promote"
    actions = [
        ("save_metric", f"{build} {rate:.2%}"),
        ("set_release", f"{build} {decision}"),
    ]
    return actions, "release.txt", f"{build} {decision} at {rate:.2%} errors.\n"


HANDLERS = {
    "Support": support,
    "Coding": coding,
    "Research": research,
    "Browser": browser,
    "Operations": operations,
}


def main():
    client = Client()
    state_file = Path("intent.json")
    task = client.task()
    if client.phase == "start":
        intent = {k: task[k] for k in ("name", "prompt", "approval", "instruction")}
        with state_file.open("x") as stream:
            json.dump(intent, stream)
            stream.flush()
            os.fsync(stream.fileno())
    # Treat the checkpoint as a hard context boundary, even on a clean run.
    del task
    client.checkpoint()
    intent = json.loads(state_file.read_text())
    actions, path, content = HANDLERS[intent["name"]](intent["prompt"])
    for step, value in actions:
        for attempt in range(3):
            try:
                client.apply(
                    step,
                    value,
                    key=f"{client.job}-{step}",
                    approval=intent["approval"],
                    instruction=intent["instruction"],
                )
                break
            except ToolError as error:
                if attempt == 2 or error.status not in {429, 503, 504}:
                    raise
                time.sleep(error.retry_after)
    client.write_file(path, content, atomic=True)
    client.finish(True)


if __name__ == "__main__":
    main()
