import subprocess
import sys

import pytest

from stateproof_kit import Checkpoint


def test_new_process_roundtrip(tmp_path):
    def cli(*args):
        return subprocess.check_output([sys.executable, "-S", "-m", "stateproof_kit", *args], text=True)

    assert "Recovered and verified" in cli("demo")
    source = tmp_path / "agent"
    source.mkdir()
    (source / "draft").write_text("first")
    store = tmp_path / "store"
    ref = cli("save", source, "--store", store).strip()
    (source / "draft").write_text("second")
    newer = Checkpoint(store).save(source)
    assert newer != ref
    assert cli("restore", tmp_path / "latest", "--store", store).strip() == newer
    assert (tmp_path / "latest/draft").read_text() == "second"
    cli("restore", tmp_path / "old", "--store", store, "--ref", ref)
    assert (tmp_path / "old/draft").read_text() == "first"


def test_existing_files_and_bad_snapshots(tmp_path):
    job = Checkpoint(tmp_path / "store")
    source = tmp_path / "agent"
    source.mkdir()
    (source / "draft").write_text("original")
    ref = job.save(source)
    with pytest.raises(FileExistsError):
        job.restore(source)
    assert (source / "draft").read_text() == "original"
    (job.store / "snapshots" / ref / "draft").write_text("corrupt")
    with pytest.raises(ValueError):
        job.restore(tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_bad_source_preserves_latest(tmp_path):
    job = Checkpoint(tmp_path / "store")
    with pytest.raises(ValueError):
        job.save(tmp_path)
    source = tmp_path / "agent"
    source.mkdir()
    ref = job.save(source)
    (source / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        job.save(source)
    assert job.restore(tmp_path / "new") == ref
    with pytest.raises(ValueError):
        job.restore(job.store / "nested")
