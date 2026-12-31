"""Store quiescent workspaces outside an ephemeral sandbox."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol


class DurableWorkspace(Protocol):
    """Commit a quiescent workspace; restore a saved ref into a workspace."""

    def commit(self, workspace_dir: Path, label: str) -> str: ...

    def restore(self, workspace_dir: Path, ref: str) -> None: ...


def agentlinux_binary() -> str | None:
    return os.environ.get("AGENTLINUX_BIN") or shutil.which("agentlinux")


def _validate_ref(ref: str) -> None:
    if re.fullmatch(r"[0-9a-f]{64}", ref) is None:
        raise ValueError("invalid workspace ref")


def _tree_digest(tree: Path) -> str:
    if tree.is_symlink() or not tree.is_dir():
        raise ValueError(f"workspace must be a directory: {tree}")
    manifest = []
    for path in sorted(tree.rglob("*")):
        mode = path.lstat().st_mode
        name = path.relative_to(tree).as_posix()
        if stat.S_ISDIR(mode):
            digest = None
        elif stat.S_ISREG(mode):
            content = hashlib.sha256()
            with path.open("rb") as source:
                for block in iter(lambda: source.read(65536), b""):
                    content.update(block)
            digest = content.hexdigest()
        else:
            raise ValueError(f"unsupported workspace entry: {name}")
        manifest.append((name, stat.S_IMODE(mode), digest))
    return hashlib.sha256(json.dumps(manifest).encode()).hexdigest()


def _disjoint(workspace: Path, store: Path) -> None:
    source = workspace.resolve()
    if workspace.is_symlink() or source.is_relative_to(store) or store.is_relative_to(source):
        raise ValueError("workspace must not be a symlink or overlap its durable store")


def _replace(workspace: Path, staged: Path) -> None:
    if workspace.exists():
        shutil.rmtree(workspace)
    staged.rename(workspace)


class SnapshotWorkspace:
    """Local content-addressed directory snapshots of regular files and directories.

    Keep the store outside the workspace and on storage that survives the
    faults you want to tolerate. Labels are informational, not snapshot IDs.
    """

    def __init__(self, store_dir: Path):
        self.store_dir = store_dir.resolve()

    def commit(self, workspace_dir: Path, label: str) -> str:
        _disjoint(workspace_dir, self.store_dir)
        ref = _tree_digest(workspace_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        destination = self.store_dir / ref
        if destination.exists():
            if _tree_digest(destination) != ref:
                raise ValueError("snapshot contents do not match workspace ref")
            return ref
        with TemporaryDirectory(dir=self.store_dir) as staging:
            snapshot = Path(staging) / "tree"
            shutil.copytree(workspace_dir, snapshot, symlinks=True)
            if _tree_digest(snapshot) != ref:
                raise ValueError("workspace changed while copying snapshot")
            try:
                snapshot.rename(destination)
            except OSError:
                if not destination.exists() or _tree_digest(destination) != ref:
                    raise
        return ref

    def restore(self, workspace_dir: Path, ref: str) -> None:
        _validate_ref(ref)
        _disjoint(workspace_dir, self.store_dir)
        snapshot = self.store_dir / ref
        if not snapshot.is_dir():
            raise FileNotFoundError(snapshot)
        with TemporaryDirectory(dir=workspace_dir.parent) as staging:
            tree = Path(staging) / "tree"
            shutil.copytree(snapshot, tree, symlinks=True)
            if _tree_digest(tree) != ref:
                raise ValueError("snapshot contents do not match workspace ref")
            _replace(workspace_dir, tree)


class AgentLinuxSpaceWorkspace:
    """Local Agent Linux Space snapshots addressed by immutable commit ID."""

    def __init__(self, store_dir: Path, *, binary: str | None = None):
        self.store_dir = store_dir.resolve()
        self.binary = binary or agentlinux_binary()
        if not self.binary:
            raise NotImplementedError("agentlinux binary not found; set AGENTLINUX_BIN")

    def _invoke(self, command: str, *args: str, allow_initialized: bool = False) -> dict:
        self.store_dir.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [self.binary, "space", command, "workspace", *args],
            env={**os.environ, "XDG_DATA_HOME": str(self.store_dir / "data"),
                 "XDG_STATE_HOME": str(self.store_dir / "state")},
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode:
            if allow_initialized and "space already initialized" in result.stderr:
                return {}
            raise RuntimeError(f"agentlinux space {command} exited {result.returncode}: {result.stderr.strip()}")
        return json.loads(result.stdout)

    def commit(self, workspace_dir: Path, label: str) -> str:
        _disjoint(workspace_dir, self.store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.store_dir) as empty:
            self._invoke("init", "--from", empty, allow_initialized=True)
        ref = self._invoke("commit", "main", str(workspace_dir.resolve()), "-m", label)["commit"]
        _validate_ref(ref)
        return ref

    def restore(self, workspace_dir: Path, ref: str) -> None:
        _validate_ref(ref)
        _disjoint(workspace_dir, self.store_dir)
        with TemporaryDirectory(dir=self.store_dir) as cached, TemporaryDirectory(dir=workspace_dir.parent) as staging:
            checkout = Path(cached) / "checkout"
            self._invoke("checkout", ref, str(checkout))
            tree = Path(staging) / "tree"

            def copy_writable(src, dst):
                shutil.copy2(src, dst)
                Path(dst).chmod(Path(dst).stat().st_mode | stat.S_IWUSR)

            # Space checkouts hard-link read-only cached blobs; never hand them to a writer.
            shutil.copytree(checkout, tree, copy_function=copy_writable)
            _replace(workspace_dir, tree)
