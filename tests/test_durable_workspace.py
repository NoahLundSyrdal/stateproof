import shutil

import pytest

from stateproof_kit.durable_workspace import AgentLinuxSpaceWorkspace, SnapshotWorkspace, agentlinux_binary


def test_agentlinux_binary_uses_override_then_path(tmp_path, monkeypatch):
    binary = tmp_path / "agentlinux"
    binary.touch(mode=0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("AGENTLINUX_BIN", "custom-agentlinux")
    assert agentlinux_binary() == "custom-agentlinux"
    monkeypatch.delenv("AGENTLINUX_BIN")
    assert agentlinux_binary() == str(binary)
    binary.chmod(0o644)
    assert agentlinux_binary() is None


@pytest.mark.parametrize("backend", [SnapshotWorkspace, AgentLinuxSpaceWorkspace])
def test_restore_saved_workspace_version(tmp_path, backend):
    if backend is AgentLinuxSpaceWorkspace and agentlinux_binary() is None:
        pytest.skip("agentlinux CLI not installed")
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "empty").mkdir()
    draft = workspace / "draft"
    draft.write_bytes(b"one")
    store = backend(tmp_path / "store")
    first = store.commit(workspace, "first")
    draft.write_bytes(b"two")
    second = store.commit(workspace, "second")
    assert first != second
    shutil.rmtree(workspace)

    fresh = backend(tmp_path / "store")
    fresh.restore(workspace, first)
    assert draft.read_bytes() == b"one"
    assert (workspace / "empty").is_dir()
    draft.write_bytes(b"changed")
    fresh.restore(workspace, second)
    assert draft.read_bytes() == b"two"
    fresh.restore(workspace, first)
    assert draft.read_bytes() == b"one"


def test_snapshot_empty_and_deduplicated(tmp_path):
    workspace = tmp_path / "work"
    workspace.mkdir()
    store = SnapshotWorkspace(tmp_path / "store")
    ref = store.commit(workspace, "empty")
    assert ref == store.commit(workspace, "also empty")
    (workspace / "extra").touch()
    store.restore(workspace, ref)
    assert not list(workspace.iterdir())


def test_snapshot_rejects_invalid_or_corrupt_refs_without_replacing_workspace(tmp_path):
    workspace = tmp_path / "work"
    workspace.mkdir()
    draft = workspace / "draft"
    draft.write_bytes(b"original")
    store = SnapshotWorkspace(tmp_path / "store")
    ref = store.commit(workspace, "original")
    with pytest.raises(ValueError, match="invalid workspace ref"):
        store.restore(workspace, "../store")
    with pytest.raises(FileNotFoundError):
        store.restore(workspace, "0" * 64)
    (store.store_dir / ref / "draft").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="snapshot contents"):
        store.restore(workspace, ref)
    assert draft.read_bytes() == b"original"
