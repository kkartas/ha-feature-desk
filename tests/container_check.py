"""Run inside the built image with --network none and an empty disposable /data."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import agent

data = Path("/data")
data.mkdir(exist_ok=True)
data.chmod(0o711)
cli = agent.Codex(data / "codex")
assert cli.status == "Signed out"
assert set(cli.opts["env"]) == {"HOME", "CODEX_HOME", "PATH", "NO_COLOR"}
for review in (True, False):
    run = subprocess.run

    def report(*a, run=run, **k):
        result = run(*a, **k)
        print(result.returncode, result.stderr[:700])
        assert result.returncode != 0
        assert b"permission denied" not in result.stderr.lower()
        assert b"unknown feature" not in result.stderr.lower()
        assert b"unexpected argument" not in result.stderr.lower()
        assert (
            b"login" in result.stderr.lower()
            or b"not logged in" in result.stderr.lower()
            or b"authentication" in result.stderr.lower()
            or b"sign in" in result.stderr.lower()
        )
        return result

    with (
        patch.object(cli, "check", return_value=True),
        patch.object(subprocess, "run", report),
    ):
        try:
            cli.generate({}, review)
        except agent.Problem:
            continue
        raise AssertionError("Expected sign-in requirement")
