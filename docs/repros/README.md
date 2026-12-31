# LangGraph audit and reproduction

The source and documentation audit of `langgraph==1.2.25` and `langgraph-checkpoint-sqlite==3.1.3` found no demonstrated violation of LangGraph's documented guarantees in these fixtures. S2 is documented at-least-once execution and requires application-level idempotency or reconciliation. S3 is an application responsibility: the OSS API does not serialize conflicting runs or provide an atomic single-use authorization lease. S4 is a library-scope boundary: the checkpointer persists graph state, not arbitrary workspace files. See the [report](../REPORT.md) for source locations and official documentation.

[`langgraph_concurrent_resume.py`](langgraph_concurrent_resume.py) reproduces the documented **OSS run-concurrency limitation**, not an upstream defect. It aligns two `Command(resume=...)` calls at the effect boundary after each has resumed the same checkpoint, then compares with two serialized calls against a fresh SQLite checkpoint. Its synthetic single-use sink rejects the second concurrent attempt; it does not commit twice. The barrier makes the interleaving repeatable and says nothing about its frequency in production. [Agent Server's run-conflict handling](https://docs.langchain.com/langsmith/double-texting) is not available in the OSS library.

```sh
python -m pip install langgraph==1.2.25 langgraph-checkpoint-sqlite==3.1.3
python docs/repros/langgraph_concurrent_resume.py
```

This reproduction has not been filed publicly.
