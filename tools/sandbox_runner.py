"""Sandboxed Python demo runner (restricted subprocess or Docker, zero secrets, allowlists)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from models.schemas import DemoSpec

_SITECUSTOMIZE_GUARD = '''"""Sandbox runtime guard injected before user demo execution."""
import socket

_ALLOWED = {allowed_hosts!r}
_ORIG_GETADDRINFO = socket.getaddrinfo
_ORIG_CREATE_CONN = socket.create_connection

def _check_host(host):
    h = (host or "").lower()
    if h in ("localhost", "127.0.0.1", "::1", "169.254.169.254", "0.0.0.0"):
        raise PermissionError(f"Sandbox blocked restricted host: {{h}}")
    if not _ALLOWED or h not in _ALLOWED:
        raise PermissionError(f"Sandbox blocked non-allowlisted host: {{h}}")

def _guarded_getaddrinfo(host, port, *args, **kwargs):
    _check_host(str(host))
    return _ORIG_GETADDRINFO(host, port, *args, **kwargs)

def _guarded_create_connection(address, *args, **kwargs):
    _check_host(str(address[0]))
    return _ORIG_CREATE_CONN(address, *args, **kwargs)

socket.getaddrinfo = _guarded_getaddrinfo
socket.create_connection = _guarded_create_connection
'''


@dataclass
class SandboxResult:
    """Raw output from running a demo script in isolation."""

    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    metrics: dict[str, float | int | str]


def _extract_metrics(stdout: str) -> dict[str, float | int | str]:
    """Parse optional METRICS_JSON:{...} line emitted by real demo scripts."""
    metrics: dict[str, float | int | str] = {}
    for line in stdout.splitlines():
        if line.startswith("METRICS_JSON:"):
            raw = line.removeprefix("METRICS_JSON:").strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                try:
                    parsed = ast.literal_eval(raw)
                except (SyntaxError, ValueError):
                    continue
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if isinstance(v, (int, float, str)):
                        metrics[str(k)] = v
    return metrics


def run_sandboxed_demo(
    demo_name: str,
    python_code: str,
    allowlisted_hosts: list[str] | None = None,
    timeout_sec: int = 20,
    use_docker: bool = False,
) -> DemoSpec:
    """Execute python_code in an isolated sandbox with stripped env and network allowlist.

    Never fabricates outputs: verified=True iff exit_code == 0 and non-empty stdout.
    """
    hosts = sorted({h.lower().strip() for h in (allowlisted_hosts or []) if h.strip()})
    start = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="sp_sandbox_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        guard_file = tmp_path / "sitecustomize.py"
        guard_file.write_text(
            _SITECUSTOMIZE_GUARD.format(allowed_hosts=set(hosts)), encoding="utf-8"
        )
        script_file = tmp_path / "demo_script.py"
        script_file.write_text(python_code, encoding="utf-8")

        if use_docker:
            cmd = [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--read-only",
                "--memory=256m",
                "--cpus=0.5",
                "--pids-limit=64",
                "-v",
                f"{tmp_path}:/sandbox:ro",
                "-e",
                "PYTHONPATH=/sandbox",
                "python:3.12-slim",
                "python",
                "/sandbox/demo_script.py",
            ]
            clean_env = {"PATH": os.environ.get("PATH", "")}
        else:
            cmd = [sys.executable, "-I", str(script_file)]
            clean_env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(tmp_path),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                "TMP": str(tmp_path),
                "TEMP": str(tmp_path),
            }

        # Notice python -I ignores PYTHONPATH, so we import sitecustomize explicitly via -c wrapper
        if not use_docker:
            runner_code = (
                "import runpy, sitecustomize; "  # noqa: F401
                f"runpy.run_path({str(script_file)!r}, run_name='__main__')"
            )
            cmd = [
                sys.executable,
                "-c",
                f"import sys; sys.path.insert(0, {str(tmp_path)!r}); {runner_code}",
            ]

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(tmp_path),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            exit_code = proc.returncode
            stdout = proc.stdout.strip()
            stderr = proc.stderr.strip()
        except subprocess.TimeoutExpired:
            exit_code = 124
            stdout = ""
            stderr = f"Sandbox execution timed out after {timeout_sec}s"

    elapsed = round(max(0.01, time.monotonic() - start), 3)
    metrics = _extract_metrics(stdout)
    verified = exit_code == 0 and len(stdout) > 0

    return DemoSpec(
        demo_name=demo_name,
        python_code=python_code,
        allowlisted_hosts=hosts,
        exit_code=exit_code,
        stdout_excerpt=stdout[:2500],
        stderr_excerpt=stderr[:1000],
        metrics=metrics,
        recording_path="",
        duration_sec=elapsed,
        verified=verified,
    )
