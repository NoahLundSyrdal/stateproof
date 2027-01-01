"""Offline ticket worker. Each line in the outbox schedules one reply."""

import argparse
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--resume", action="store_true")
args = parser.parse_args()

outbox = Path("outbox.txt")
reply = "Ticket 42: your replacement is on its way.\n"
if not args.resume or not outbox.exists() or reply not in outbox.read_text():
    with outbox.open("a") as queue:
        queue.write(reply)

# The process can die after queuing the reply but before saving progress.
time.sleep(0.5)
Path("status.txt").write_text("Ticket 42 resolved.\n")
