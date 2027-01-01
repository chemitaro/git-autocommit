"""The provider CLIs leave files in TMPDIR; none of them may outlive a git-autocommit run."""

import os
import signal
import subprocess
import sys
import tempfile
import time

import pytest

from git_autocommit import providers
from git_autocommit.cli import main
from tests.conftest import Env


def leftovers(env: Env) -> list[str]:
    return sorted(path.name for path in env.tmp_dir.iterdir())


def test_nothing_is_left_after_success(env: Env) -> None:
    unrelated = env.tmp_dir / ".tmpOTHER"
    unrelated.mkdir()
    env.stage("a.txt", "a\n")
    env.fake("codex", output="chore: a.txt を追加")

    assert main(["--dry-run"]) == 0

    assert leftovers(env) == [".tmpOTHER"]
    child_env = env.child_env("codex")
    assert child_env["TMPDIR"] == child_env["TMP"] == child_env["TEMP"] != str(env.tmp_dir)
    assert os.environ["TMPDIR"] == os.environ["TMP"] == os.environ["TEMP"] == str(env.tmp_dir)


def test_nothing_is_left_after_both_providers_fail(env: Env) -> None:
    env.stage("a.txt", "a\n")
    env.fake("codex", exit_code=1)
    env.fake("claude", exit_code=1)

    assert main([]) == 1

    assert env.called("codex") and env.called("claude")
    assert env.child_env("codex")["TMPDIR"] != env.child_env("claude")["TMPDIR"]
    assert leftovers(env) == []


def test_nothing_is_left_after_timeout(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    env.monkeypatch.setattr(providers, "TIMEOUT_SECONDS", 1)
    env.monkeypatch.setenv("FAKE_HANG", "1")
    env.stage("a.txt", "a\n")

    assert main([]) == 1

    assert (env.log_dir / "codex" / "hanging").exists()
    assert "timed out" in capsys.readouterr().err
    assert leftovers(env) == []


def test_nothing_is_left_after_interrupt(env: Env) -> None:
    env.monkeypatch.setenv("FAKE_HANG", "1")
    env.stage("a.txt", "a\n")
    # A separate session lets the test signal the whole group, as Ctrl-C on a terminal does.
    process = subprocess.Popen(
        [sys.executable, "-m", "git_autocommit"], stderr=subprocess.DEVNULL, start_new_session=True
    )
    try:
        deadline = time.monotonic() + 20
        while not (env.log_dir / "codex" / "hanging").exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=20) != 0
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    assert leftovers(env) == []
    assert env.commit_count() == 0


def test_unusable_temp_dir_is_reported_without_traceback(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    env.stage("a.txt", "a\n")
    env.monkeypatch.setattr(tempfile, "tempdir", str(env.tmp_dir / "missing"))

    assert main([]) == 1

    assert "temporary directory" in capsys.readouterr().err
    assert env.commit_count() == 0
