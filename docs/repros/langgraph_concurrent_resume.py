"""Demonstrate an OSS concurrency limitation, not a LangGraph bug."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class State(TypedDict, total=False):
    committed: bool


def run(*, concurrent: bool) -> tuple[int, int, int]:
    boundary = Barrier(2, timeout=10) if concurrent else None
    sink_lock = Lock()
    attempts = commits = rejected = 0

    def gated_action(state: State) -> State:
        nonlocal attempts, commits, rejected
        token = interrupt("approve this action")
        if boundary is not None:
            boundary.wait()
        with sink_lock:
            attempts += 1
            if token != "single-use-approval" or commits:
                rejected += 1
                return {"committed": False}
            commits += 1
        return {"committed": True}

    with TemporaryDirectory() as temp:
        with SqliteSaver.from_conn_string(str(Path(temp) / "checkpoints.sqlite")) as saver:
            builder = StateGraph(State)
            builder.add_node("gated_action", gated_action)
            builder.add_edge(START, "gated_action")
            builder.add_edge("gated_action", END)
            graph = builder.compile(checkpointer=saver)
            config = {"configurable": {"thread_id": "one-thread"}}
            initial = graph.invoke({}, config, durability="sync")
            assert len(initial["__interrupt__"]) == 1

            def resume() -> None:
                graph.invoke(Command(resume="single-use-approval"), config, durability="sync")

            if concurrent:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first, second = pool.submit(resume), pool.submit(resume)
                    first.result()
                    second.result()
            else:
                resume()
                resume()
    return attempts, commits, rejected


if __name__ == "__main__":
    for mode, expected in [(True, (2, 1, 1)), (False, (1, 1, 0))]:
        actual = run(concurrent=mode)
        attempts, commits, rejected = actual
        print(f"{'concurrent' if mode else 'serialized'}: {attempts=} {commits=} {rejected=}")
        assert actual == expected, (actual, expected)
