"""Sandbox lifecycle. The boot machinery runs for real (a real uvicorn
subprocess on loopback); only the pip-install step is faked, because the
test service is a stdlib-only ASGI app and the venv already has uvicorn.
"""
import hashlib
import os
import subprocess
import sys
import threading
import time

import pytest

from app.services import sandbox

TINY_APP = '''
async def app(scope, receive, send):
    assert scope["type"] == "http"
    body = b'{"status": "ok"}'
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})
'''


@pytest.fixture
def fast_boot(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "_venv_python", lambda req: sys.executable)
    monkeypatch.setenv("SANDBOX_DIR", str(tmp_path / "boxes"))
    yield
    for sb in list(sandbox.REGISTRY.values()):
        sandbox.kill(sb.id)


def test_get_rejects_malformed_ids():
    assert sandbox.get("") is None
    assert sandbox.get("nope") is None
    assert sandbox.get("../../etc/passwd") is None
    assert sandbox.get("a" * 31) is None


def test_kill_unknown_returns_false():
    assert sandbox.kill("0" * 32) is False


def test_child_env_scrubs_secrets(monkeypatch):
    monkeypatch.setenv("SPEC2RUN_GROQ_API_KEY", "shh")
    monkeypatch.setenv("MY_TOKEN", "shh")
    monkeypatch.setenv("DB_PASSWORD", "shh")
    monkeypatch.setenv("SAFE_THING", "keep")
    env = sandbox._child_env("sqlite:///x")
    assert "SPEC2RUN_GROQ_API_KEY" not in env
    assert "MY_TOKEN" not in env
    assert "DB_PASSWORD" not in env
    assert env["SAFE_THING"] == "keep"
    assert env["DATABASE_URL"] == "sqlite:///x"
    assert len(env["JWT_SECRET"]) == 64


def test_boot_rejects_bad_input(fast_boot):
    with pytest.raises(sandbox.SandboxError, match=r"no app\.py"):
        sandbox.boot({"requirements.txt": ""})
    with pytest.raises(sandbox.SandboxError, match="unsafe path"):
        sandbox.boot({"app.py": "x", "../evil.py": "x"})
    with pytest.raises(sandbox.SandboxError, match="unknown database"):
        sandbox.boot({"app.py": "x"}, database="oracle")
    with pytest.raises(sandbox.SandboxError, match="NEON_API_KEY"):
        sandbox.boot({"app.py": "x"}, database="neon")


def test_boot_proxy_logs_kill_cycle(fast_boot):
    sb = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    try:
        assert sandbox.get(sb.id) is sb
        info = sandbox.status(sb)
        assert info["state"] == "running"
        assert info["database"] == "sqlite"  # no Neon keys in test env
        r = sandbox.proxy(sb, "GET", "health", "", {}, b"")
        assert r.status_code == 200 and r.json() == {"status": "ok"}
        assert any("started" in line.lower() or "uvicorn" in line.lower()
                   for line in sandbox.log_tail(sb, 50))
    finally:
        assert sandbox.kill(sb.id) is True
    assert sandbox.get(sb.id) is None


def test_pool_evicts_oldest(fast_boot, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_SANDBOXES", 1)
    first = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    second = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert sandbox.get(first.id) is None  # evicted
    assert sandbox.get(second.id) is second


def test_pool_evicts_least_recently_used_not_oldest(fast_boot, monkeypatch):
    """Fair eviction (v2 item 3): a sandbox in active use survives a
    pool-full boot even when it was created first; the idle one goes."""
    monkeypatch.setattr(sandbox, "MAX_SANDBOXES", 2)
    active = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    idle = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    # Pin the clocks so the test does not depend on boot timing: active
    # is older but was just used through the proxy, idle never was.
    active.created_at = idle.created_at - 100
    idle.last_used_at = active.last_used_at - 100
    r = sandbox.proxy(active, "GET", "health", "", {}, b"")
    assert r.status_code == 200
    third = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert sandbox.get(idle.id) is None  # evicted: least recently used
    assert sandbox.get(active.id) is active
    assert sandbox.get(third.id) is third


def test_pool_evicts_expired_before_live(fast_boot, monkeypatch):
    """An expired sandbox goes before a live one, even if the expired
    one was used more recently."""
    monkeypatch.setattr(sandbox, "MAX_SANDBOXES", 2)
    expired = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    live = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    expired.expires_at = time.time() - 1
    live.last_used_at = expired.last_used_at - 100
    third = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert sandbox.get(expired.id) is None
    assert sandbox.get(live.id) is live
    assert sandbox.get(third.id) is third


def _fake_subprocess_run(monkeypatch, pip_returncode=0, pip_stderr=""):
    """Fake subprocess.run: venv creation materializes a bin/python, pip
    install answers with the given return code."""
    calls = []

    def _run(cmd, **kwargs):
        calls.append(cmd)
        if "-m" in cmd and "venv" in cmd:
            bin_dir = os.path.join(cmd[-1], "bin")
            os.makedirs(bin_dir, exist_ok=True)
            open(os.path.join(bin_dir, "python"), "w").close()
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, pip_returncode,
                                           stdout="", stderr=pip_stderr)

    monkeypatch.setattr(sandbox.subprocess, "run", _run)
    return calls


def test_venv_python_reuses_matching_venv(monkeypatch, tmp_path):
    # Same requirements as the recorded hash: no venv rebuild, no pip run.
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    want = hashlib.sha256(b"uvicorn==1.0").hexdigest()
    (venv / ".spec2run-req-sha").write_text(want)
    monkeypatch.setenv("SANDBOX_VENV", str(venv))
    calls = _fake_subprocess_run(monkeypatch)
    assert sandbox._venv_python("uvicorn==1.0") == str(venv / "bin" / "python")
    assert calls == []


def test_venv_python_rebuilds_on_stale_sha(monkeypatch, tmp_path):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    (venv / ".spec2run-req-sha").write_text("stale")
    monkeypatch.setenv("SANDBOX_VENV", str(venv))
    calls = _fake_subprocess_run(monkeypatch)
    assert sandbox._venv_python("uvicorn==2.0") == str(venv / "bin" / "python")
    assert (venv / ".spec2run-req-sha").read_text() == hashlib.sha256(
        b"uvicorn==2.0").hexdigest()
    assert any(cmd[:3] == [sys.executable, "-m", "venv"] for cmd in calls)
    assert any("pip" in cmd for cmd in calls)


def test_venv_python_pip_failure_raises_and_cleans_up(monkeypatch, tmp_path):
    # A venv whose dependencies cannot install must not linger half-built:
    # the next boot starts from a clean slate instead of a broken venv.
    venv = tmp_path / "venv"
    monkeypatch.setenv("SANDBOX_VENV", str(venv))
    _fake_subprocess_run(monkeypatch, pip_returncode=1,
                         pip_stderr="ERROR: could not find a version\n"
                         "  for badpkg==9.9.9\n")
    with pytest.raises(sandbox.SandboxError, match="could not install"):
        sandbox._venv_python("badpkg==9.9.9")
    assert not venv.exists()


class _FakeProc:
    """Minimal stand-in for subprocess.Popen: only poll()/returncode."""

    def __init__(self, exit_code=None):
        self._exit_code = exit_code
        self.returncode = exit_code

    def poll(self):
        return self._exit_code


def _fake_sandbox(exit_code=None):
    return sandbox.Sandbox(
        id="a" * 32, dir="/tmp/fake-box", port=18080,
        process=_FakeProc(exit_code), database="sqlite",
        branch_id=None, expires_at=9999999999.0,
    )


class _StreamResponse:
    """Minimal httpx streaming-response stand-in for proxy() tests."""

    def __init__(self, chunks, status_code=200, headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = list(chunks)
        self.read_bytes = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        for chunk in self._chunks:
            self.read_bytes += len(chunk)
            yield chunk

    @property
    def request(self):
        import httpx

        return httpx.Request("GET", "http://127.0.0.1:18080/health")


def test_proxy_rejects_exited_sandbox():
    """Proxying to a child that already died must fail cleanly instead
    of dialing a dead port."""
    sb = _fake_sandbox(exit_code=1)
    with pytest.raises(sandbox.SandboxError, match="has exited"):
        sandbox.proxy(sb, "GET", "health", "", {}, b"")


def test_proxy_wraps_unreachable_child(monkeypatch):
    """A loopback dial failure (child hung, port gone) becomes a
    SandboxError, not a raw httpx error."""
    import httpx

    sb = _fake_sandbox()

    def _boom(*args, **kwargs):
        raise httpx.ConnectError("refused", request=None)

    monkeypatch.setattr(sandbox._loopback, "stream", _boom)
    with pytest.raises(sandbox.SandboxError, match="sandbox unreachable"):
        sandbox.proxy(sb, "GET", "health", "", {}, b"")


def test_proxy_rejects_oversize_response(monkeypatch):
    """A child answering with more than 10 MB must be rejected, and the
    response must be streamed with a cap, not buffered whole first:
    the read stops at the chunk that crosses the cap."""
    one_mb = b"x" * (1024 * 1024)
    big = _StreamResponse([one_mb] * 12)
    monkeypatch.setattr(
        sandbox._loopback, "stream",
        lambda *args, **kwargs: big)
    sb = _fake_sandbox()
    with pytest.raises(sandbox.SandboxError, match="exceeded 10 MB"):
        sandbox.proxy(sb, "GET", "health", "", {}, b"")
    # 11 MB read: the 11th chunk crosses the 10 MB cap, the 12th is
    # never pulled. The old code buffered all 12 MB before checking.
    assert big.read_bytes == 11 * 1024 * 1024


def test_read_tail_missing_file_returns_empty():
    assert sandbox._read_tail("/nonexistent/sandbox.log", 5) == []


def test_wait_healthy_child_exited_raises():
    proc = _FakeProc(exit_code=3)
    with pytest.raises(sandbox.SandboxError,
                       match="exited during boot"):
        sandbox._wait_healthy(18080, proc)


def test_wait_healthy_timeout_raises(monkeypatch):
    """No /health answer before the deadline is a boot failure, not a
    hang: the deadline (not the loop) decides."""
    monkeypatch.setattr(sandbox, "BOOT_TIMEOUT", 0)
    proc = _FakeProc()
    with pytest.raises(sandbox.SandboxError,
                       match="did not answer /health"):
        sandbox._wait_healthy(18080, proc)


class _RecordingProc:
    """Fake Popen that records which signals it received."""

    def __init__(self, exit_code=None):
        self._exit = exit_code
        self.returncode = exit_code
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        return self._exit

    def terminate(self):
        self.terminated = True
        self._exit = 0
        self.returncode = 0

    def kill(self):
        self.killed = True
        self._exit = -9
        self.returncode = -9

    def wait(self, timeout=None):
        self.waited = True
        return self.returncode


def _registered_fake(exit_code=None, tmp_path=None):
    proc = _RecordingProc(exit_code)
    box = tmp_path / "box"
    box.mkdir()
    sb = sandbox.Sandbox(
        id="b" * 32, dir=str(box), port=18081, process=proc,
        database="sqlite", branch_id=None, expires_at=9999999999.0,
    )
    sandbox.REGISTRY[sb.id] = sb
    return sb, proc


def test_kill_never_signals_an_already_exited_child(tmp_path):
    """A child reaped by an earlier poll() may have had its pid reused:
    kill must not signal it."""
    sb, proc = _registered_fake(exit_code=1, tmp_path=tmp_path)
    assert sandbox.kill(sb.id) is True
    assert proc.terminated is False
    assert proc.killed is False
    assert proc.waited is True


def test_kill_terminates_a_live_child(tmp_path):
    sb, proc = _registered_fake(exit_code=None, tmp_path=tmp_path)
    assert sandbox.kill(sb.id) is True
    assert proc.terminated is True
    assert proc.killed is False
    assert proc.waited is True


class _StubbornProc(_RecordingProc):
    """Fake Popen that ignores SIGTERM: wait(timeout=5) times out."""

    def __init__(self):
        super().__init__(exit_code=None)
        self._timed_out_once = False

    def terminate(self):
        # Ignores SIGTERM: stays alive, records the signal, sets no exit.
        self.terminated = True

    def wait(self, timeout=None):
        self.waited = True
        if timeout == 5 and not self._timed_out_once:
            self._timed_out_once = True
            raise subprocess.TimeoutExpired(cmd="uvicorn", timeout=5)
        return self.returncode


def test_kill_force_kills_child_ignoring_sigterm(monkeypatch, tmp_path):
    """A child that ignores SIGTERM gets SIGKILL after the 5s wait, and
    a Neon branch that cannot be deleted must not fail the kill."""
    proc = _StubbornProc()
    box = tmp_path / "box"
    box.mkdir()
    sb = sandbox.Sandbox(
        id="c" * 32, dir=str(box), port=18082, process=proc,
        database="neon", branch_id="br-1", expires_at=9999999999.0,
    )
    sandbox.REGISTRY[sb.id] = sb
    deleted = []

    def _delete(branch_id):
        deleted.append(branch_id)
        raise sandbox.neon.NeonError("api down")

    monkeypatch.setattr(sandbox.neon, "delete_branch", _delete)
    assert sandbox.kill(sb.id) is True
    assert proc.terminated is True
    assert proc.killed is True
    assert deleted == ["br-1"]
    assert not box.exists()


def test_boot_neon_branch_failure_cleans_up(monkeypatch, tmp_path, fast_boot):
    """A Neon branch that cannot be created leaves no sandbox dir behind
    and surfaces as a SandboxError, not a raw NeonError."""
    monkeypatch.setattr(sandbox.neon, "configured", lambda: True)

    def _boom_branch(name):
        raise sandbox.neon.NeonError("quota exhausted")

    monkeypatch.setattr(sandbox.neon, "create_branch", _boom_branch)
    with pytest.raises(sandbox.SandboxError, match="Neon branch failed"):
        sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""},
                     database="neon")
    assert not any((tmp_path / "boxes").iterdir())


def test_boot_venv_failure_cleans_up_neon_branch(monkeypatch, tmp_path, fast_boot):
    """A dependency-install failure deletes the sandbox dir and the Neon
    branch created for it, even when the branch delete itself fails."""
    monkeypatch.setattr(sandbox.neon, "configured", lambda: True)
    monkeypatch.setattr(
        sandbox.neon, "create_branch",
        lambda name: {"branch_id": "br-9",
                      "database_url": "postgresql://fake/x"})
    deleted = []

    def _delete(branch_id):
        deleted.append(branch_id)
        raise sandbox.neon.NeonError("api down")

    monkeypatch.setattr(sandbox.neon, "delete_branch", _delete)

    def _boom_install(req):
        raise sandbox.SandboxError(
            "could not install the service's dependencies: boom")

    monkeypatch.setattr(sandbox, "_venv_python", _boom_install)
    with pytest.raises(sandbox.SandboxError, match="could not install"):
        sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""},
                     database="neon")
    assert deleted == ["br-9"]
    assert not any((tmp_path / "boxes").iterdir())


def _fake_popen_factory(monkeypatch):
    """Replace subprocess.Popen with a fake that stays alive until killed;
    returns the list of spawned fakes."""
    spawned = []

    class _Popen:
        def __init__(self, cmd, **kwargs):
            self.cmd = cmd
            self.returncode = None
            self.killed = False
            self.waited = False
            spawned.append(self)

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout=None):
            self.waited = True
            return self.returncode

    monkeypatch.setattr(sandbox.subprocess, "Popen", _Popen)
    return spawned


def test_boot_retries_port_conflict_then_succeeds(monkeypatch, fast_boot):
    """A first boot that fails only because the port was taken is retried
    on a fresh port instead of failing the boot."""
    spawned = _fake_popen_factory(monkeypatch)
    attempts = {"n": 0}

    def _flaky(port, proc):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise sandbox.SandboxError(
                "service did not answer /health within 30s")

    monkeypatch.setattr(sandbox, "_wait_healthy", _flaky)
    monkeypatch.setattr(
        sandbox, "_read_tail",
        lambda path, n: ["OSError: [Errno 98] address already in use"])
    sb = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert attempts["n"] == 2
    assert len(spawned) == 2
    assert spawned[0].killed is True  # first attempt's child reaped
    assert spawned[1].killed is False
    assert sandbox.get(sb.id) is sb


def test_boot_retries_crashed_child_once_then_fails(monkeypatch, tmp_path, fast_boot):
    """A child that crashes during boot gets exactly one clean retry;
    when the retry crashes too, the boot fails cleanly: the child is
    reaped and the sandbox dir is removed (v2 item 3)."""
    spawned = _fake_popen_factory(monkeypatch)

    def _dead(port, proc):
        raise sandbox.SandboxError("service exited during boot (code 1)")

    monkeypatch.setattr(sandbox, "_wait_healthy", _dead)
    monkeypatch.setattr(
        sandbox, "_read_tail",
        lambda path, n: ["Traceback (most recent call last):",
                         "ModuleNotFoundError: no module named 'nope'"])
    with pytest.raises(sandbox.SandboxError, match="service failed to boot"):
        sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert len(spawned) == 2
    assert all(p.killed for p in spawned)
    assert not any((tmp_path / "boxes").iterdir())


def test_boot_retries_crashed_child_then_succeeds(monkeypatch, fast_boot):
    """A first boot that crashes and a second that comes up healthy is
    a booted sandbox, not a failed one."""
    spawned = _fake_popen_factory(monkeypatch)
    attempts = {"n": 0}

    def _flaky(port, proc):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise sandbox.SandboxError("service exited during boot (code 1)")

    monkeypatch.setattr(sandbox, "_wait_healthy", _flaky)
    monkeypatch.setattr(
        sandbox, "_read_tail",
        lambda path, n: ["Traceback (most recent call last):",
                         "ModuleNotFoundError: no module named 'nope'"])
    sb = sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert attempts["n"] == 2
    assert len(spawned) == 2
    assert spawned[0].killed is True  # crashed first attempt reaped
    assert spawned[1].killed is False
    assert sandbox.get(sb.id) is sb


def test_boot_gives_up_after_three_port_conflicts(monkeypatch, tmp_path, fast_boot):
    """Three consecutive port conflicts end the boot instead of looping
    forever."""
    spawned = _fake_popen_factory(monkeypatch)

    def _never_healthy(port, proc):
        raise sandbox.SandboxError(
            "service did not answer /health within 30s")

    monkeypatch.setattr(sandbox, "_wait_healthy", _never_healthy)
    monkeypatch.setattr(
        sandbox, "_read_tail",
        lambda path, n: ["OSError: [Errno 98] address already in use"])
    with pytest.raises(
            sandbox.SandboxError,
            match="could not bind a free loopback port after 3 tries"):
        sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""})
    assert len(spawned) == 3
    assert all(p.killed for p in spawned)
    assert not any((tmp_path / "boxes").iterdir())


def test_proxy_forwards_query_string(monkeypatch):
    """proxy() appends the caller's query string to the child URL."""
    sb = _fake_sandbox()
    seen = {}

    def _capture(method, url, **kwargs):
        seen["method"] = method
        seen["url"] = url
        return _StreamResponse([b"{}"])

    monkeypatch.setattr(sandbox._loopback, "stream", _capture)
    r = sandbox.proxy(sb, "GET", "search", "q=books&page=2", {}, b"")
    assert seen["url"] == "http://127.0.0.1:18080/search?q=books&page=2"
    assert r.status_code == 200 and r.json() == {}


def test_sweeper_reaps_expired_sandbox(monkeypatch, tmp_path):
    """The sweeper thread kills sandboxes past expires_at. The 60s sleep
    is faked only for the sweeper thread: its first call returns so the
    sweep body runs once, its second call raises SystemExit, which ends
    a thread silently. Other threads keep the real sleep."""
    proc = _RecordingProc(exit_code=None)
    box = tmp_path / "box"
    box.mkdir()
    sb = sandbox.Sandbox(
        id="d" * 32, dir=str(box), port=18083, process=proc,
        database="sqlite", branch_id=None,
        expires_at=time.time() - 10,  # already expired
    )
    sandbox.REGISTRY[sb.id] = sb
    monkeypatch.setattr(sandbox, "_sweeper_started", False)
    monkeypatch.setattr(sandbox, "_sweeper_thread", None)

    real_sleep = time.sleep
    calls = {"n": 0}

    def _fake_sleep(seconds):
        if threading.current_thread().name == "sandbox-sweeper":
            calls["n"] += 1
            if calls["n"] > 1:
                raise SystemExit(0)
            return None
        return real_sleep(seconds)

    monkeypatch.setattr(sandbox.time, "sleep", _fake_sleep)

    # The thread ends via SystemExit; keep pytest from reporting that
    # deliberate exit as an unhandled thread exception.
    orig_hook = threading.excepthook

    def _swallow(args):
        if (args.thread is not None
                and args.thread.name == "sandbox-sweeper"
                and isinstance(args.exc_value, SystemExit)):
            return
        orig_hook(args)

    monkeypatch.setattr(threading, "excepthook", _swallow)
    # Join the handle _start_sweeper returns, never enumerate(): with
    # the sleep faked this thread can run its sweep and exit before an
    # enumerate() call would see it (the CI StopIteration flake).
    # Joining an already-finished thread returns at once, and by then
    # the sweep has run, so the assertions below still prove the reap.
    thread = sandbox._start_sweeper()
    assert thread is not None
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert sandbox.get(sb.id) is None
    assert proc.terminated is True
    assert not box.exists()


def test_boot_failure_with_neon_branch_deletes_branch(monkeypatch, tmp_path, fast_boot):
    """A boot failure after the Neon branch exists deletes the branch, so
    a failed boot leaves no orphaned branch behind (even when the delete
    itself fails)."""
    monkeypatch.setattr(sandbox.neon, "configured", lambda: True)
    monkeypatch.setattr(
        sandbox.neon, "create_branch",
        lambda name: {"branch_id": "br-7",
                      "database_url": "postgresql://fake/x"})
    deleted = []

    def _delete(branch_id):
        deleted.append(branch_id)
        raise sandbox.neon.NeonError("api down")

    monkeypatch.setattr(sandbox.neon, "delete_branch", _delete)
    spawned = _fake_popen_factory(monkeypatch)

    def _dead(port, proc):
        raise sandbox.SandboxError("service exited during boot (code 1)")

    monkeypatch.setattr(sandbox, "_wait_healthy", _dead)
    monkeypatch.setattr(
        sandbox, "_read_tail",
        lambda path, n: ["Traceback (most recent call last):"])
    with pytest.raises(sandbox.SandboxError, match="service failed to boot"):
        sandbox.boot({"app.py": TINY_APP, "requirements.txt": ""},
                     database="neon")
    assert len(spawned) == 2  # crashed child retried once, then failed
    assert deleted == ["br-7"]
    assert not any((tmp_path / "boxes").iterdir())


HOG_APP = '''
async def app(scope, receive, send):
    assert scope["type"] == "http"
    if scope["path"] == "/hog":
        # One 200 MB allocation: past the 128 MB test cap, so this raises
        # MemoryError inside the handler instead of eating host RAM.
        blob = bytearray(200_000_000)
        body = b'{"allocated": %d}' % len(blob)
    else:
        body = b'{"status": "ok"}'
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})
'''

SPIN_APP = '''
async def app(scope, receive, send):
    assert scope["type"] == "http"
    if scope["path"] == "/spin":
        while True:
            pass
    body = b'{"status": "ok"}'
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})
'''


def test_child_limits_kill_memory_hog(monkeypatch):
    """v2 item 3 slice 1: the address-space cap makes a 200 MB
    allocation fail inside the child instead of growing into the host."""
    monkeypatch.setattr(sandbox, "CHILD_MEMORY_BYTES", 64 * 1024 * 1024)
    proc = subprocess.run(
        [sys.executable, "-c", "bytearray(200_000_000)"],
        preexec_fn=sandbox._child_limits,
        capture_output=True, timeout=30, check=False,
    )
    assert proc.returncode != 0
    assert b"MemoryError" in proc.stderr


def test_child_limits_kill_cpu_hog(monkeypatch):
    """v2 item 3 slice 1: the CPU cap kills a spinning child instead of
    letting it burn a core forever. Without the cap this would run
    until the 15 s timeout; with it, it dies in about a second."""
    monkeypatch.setattr(sandbox, "CHILD_CPU_SECONDS", 1)
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", "while True: pass"],
        preexec_fn=sandbox._child_limits,
        capture_output=True, timeout=15, check=False,
    )
    assert time.monotonic() - start < 10
    assert proc.returncode != 0


def test_sandbox_memory_hog_is_contained(fast_boot, monkeypatch):
    """v2 item 3 slice 1: a booted sandbox whose handler allocates past
    the cap answers 500 for that request, and the sandbox stays alive
    and healthy afterwards — the limit contained the hog."""
    monkeypatch.setattr(sandbox, "CHILD_MEMORY_BYTES", 128 * 1024 * 1024)
    sb = sandbox.boot({"app.py": HOG_APP, "requirements.txt": ""})
    try:
        r = sandbox.proxy(sb, "GET", "hog", "", {}, b"")
        assert r.status_code == 500
        assert sb.process.poll() is None  # child survived the hog
        r = sandbox.proxy(sb, "GET", "health", "", {}, b"")
        assert r.status_code == 200 and r.json() == {"status": "ok"}
    finally:
        sandbox.kill(sb.id)


def test_sandbox_cpu_hog_dies_cleanly(fast_boot, monkeypatch):
    """v2 item 3 slice 1: a booted sandbox whose handler spins forever
    is killed by the CPU cap, and the proxy reports a clean failure
    instead of hanging on the dead child."""
    monkeypatch.setattr(sandbox, "CHILD_CPU_SECONDS", 3)
    sb = sandbox.boot({"app.py": SPIN_APP, "requirements.txt": ""})
    try:
        start = time.monotonic()
        with pytest.raises(sandbox.SandboxError, match="sandbox unreachable"):
            sandbox.proxy(sb, "GET", "spin", "", {}, b"")
        assert time.monotonic() - start < 15  # never a hung proxy
        assert sb.process.poll() is not None  # the cap killed the child
    finally:
        sandbox.kill(sb.id)


def test_template_requirements_are_exactly_pinned():
    # The sandbox installs this file on the API host; an open-ended
    # floor would let the next upstream release change what runs
    # there without review.
    from pathlib import Path

    path = (Path(__file__).parent.parent
            / "app" / "templates" / "fastapi" / "requirements.txt.j2")
    lines = [line.split("#")[0].strip() for line in path.read_text().splitlines()]
    reqs = [line for line in lines if line]
    assert reqs, "template requirements must not be empty"
    for req in reqs:
        assert "==" in req, f"unpinned template requirement: {req}"


def test_venv_install_is_binary_only_with_scrubbed_env(monkeypatch, tmp_path):
    # pip install must never build an sdist (build code runs as the API
    # user) and must not see API secrets in its environment.
    venv = tmp_path / "venv"
    monkeypatch.setenv("SANDBOX_VENV", str(venv))
    monkeypatch.setenv("GROQ_API_KEY", "dummy-secret")
    seen = []

    def _run(cmd, **kwargs):
        seen.append((cmd, kwargs))
        if "-m" in cmd and "venv" in cmd:
            bin_dir = os.path.join(cmd[-1], "bin")
            os.makedirs(bin_dir, exist_ok=True)
            open(os.path.join(bin_dir, "python"), "w").close()
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(sandbox.subprocess, "run", _run)
    sandbox._venv_python("uvicorn==1.0")
    pip_calls = [(cmd, kw) for cmd, kw in seen if "pip" in cmd]
    assert pip_calls and "--only-binary=:all:" in pip_calls[0][0]
    for _, kwargs in seen:
        env = kwargs.get("env") or {}
        assert "GROQ_API_KEY" not in env
        assert "dummy-secret" not in env.values()
