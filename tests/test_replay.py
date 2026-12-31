import os

import pytest

from stateproof_kit import replay
from stateproof_kit.cli import main


@pytest.mark.skipif(os.name != "posix", reason="requires a worker SIGKILL")
@pytest.mark.parametrize(
    "flow,key,fault,commits",
    [
        ("graph-resume", "runtime", "after", 1),
        ("graph-redeliver", "runtime", "after", 2),
        ("graph-redeliver", "invoice", "after", 1),
        ("graph-redeliver", "runtime", "before", 1),
        ("agents-redeliver", "runtime", "after", 2),
        ("agents-redeliver", "invoice", "after", 1),
    ],
)
def test_replay_boundary(flow, key, fault, commits):
    row = replay.trial(flow, key, fault)
    assert row["killed"]
    assert row["commits_at_kill"] == int(fault == "after")
    assert len(set(row["receipts"])) == row["commits"] == commits
    assert row["reported"] == row["receipts"][-1]
    assert row["synthetic_cents"] == commits * 1_000_000
    assert len(set(row["evaluated_keys"])) == commits


def test_simulator_opens_only_bundled_file(monkeypatch):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    assert main(["simulator"]) == 0
    assert opened == [
        replay.Path(replay.__file__).with_name("simulator.html").resolve().as_uri()
    ]


def test_replay_rejects_empty_run():
    with pytest.raises(SystemExit) as exc:
        main(["replay", "--repeats", "0"])
    assert exc.value.code == 2
