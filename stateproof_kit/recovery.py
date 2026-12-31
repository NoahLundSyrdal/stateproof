"""Dependency-free recovery for a single writer and a trusted store per job."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .durable_workspace import SnapshotWorkspace, _disjoint


class Checkpoint:
    """Publish a workspace snapshot and recover it into a fresh directory."""

    def __init__(self, store: str | Path):
        self.store = Path(store).resolve()
        self.snapshots = SnapshotWorkspace(self.store / "snapshots")

    def save(self, workspace: str | Path) -> str:
        source = Path(workspace)
        _disjoint(source, self.store)
        ref = self.snapshots.commit(source, "checkpoint")
        with TemporaryDirectory(dir=self.store) as tmp:
            pointer = Path(tmp) / "latest"
            pointer.write_text(ref, encoding="ascii")
            pointer.replace(self.store / "latest")
        return ref

    def restore(self, destination: str | Path, ref: str | None = None) -> str:
        target = Path(destination)
        _disjoint(target, self.store)
        if target.exists():
            raise FileExistsError(f"Choose a new directory for recovery: {target}")
        if ref is None:
            ref = (self.store / "latest").read_text(encoding="ascii")
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp) / "recovered"
            self.snapshots.restore(staged, ref)
            staged.rename(target)
        return ref


def demo() -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        draft = root / "agent" / "draft.txt"
        draft.parent.mkdir()
        draft.write_text("Ready for review", encoding="utf-8")
        Checkpoint(root / "store").save(draft.parent)
        draft.unlink()
        print("Draft deleted from the agent workspace.")
        Checkpoint(root / "store").restore(root / "recovered")
        value = (root / "recovered" / draft.name).read_text(encoding="utf-8")
        if value != "Ready for review":
            raise ValueError("recovered draft differs from the original")
        print(f"Recovered and verified: {value}")
