"""Acceptance cases that need a real Docker daemon, the built image and nginx (tasks 8.3 to 8.8).

These run only on request, on a disposable Linux host:

    RR_LIVEDRILL_ACCEPTANCE=1 python -m pytest -q -rs apps/livedrill/tests/test_livedrill_acceptance.py

Without ``RR_LIVEDRILL_ACCEPTANCE=1`` every case skips, so an ordinary run never starts a container. With
it, a missing prerequisite (docker, the image ``rr-livedrill:1``, nginx) is a failure, not a skip.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from livedrill import config, validator
from livedrill.runner import DockerRunner, docker_argv
from livedrill.scrub import shape_result

ON = os.environ.get("RR_LIVEDRILL_ACCEPTANCE") == "1"
pytestmark = pytest.mark.skipif(not ON, reason="acceptance run only: set RR_LIVEDRILL_ACCEPTANCE=1 on a disposable host")
REPO = Path(__file__).resolve().parents[3]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"
RABBITS = [("sc-rabbit-1", "AC-1"), ("sc-rabbit-2", "AC-2"), ("sc-rabbit-3", "AC-3"),
           ("sc-rabbit-4", "AC-4"), ("sc-rabbit-5", "AC-6"), ("sc-rabbit-6", "AC-7")]


def _need(tool: str) -> str:
    found = shutil.which(tool)
    assert found, tool + " is a prerequisite of the acceptance run"
    return found


@pytest.fixture(scope="module")
def docker() -> str:
    assert sys.platform.startswith("linux"), "the acceptance run needs Linux"
    path = _need("docker")
    done = subprocess.run([path, "image", "inspect", config.DEFAULT_IMAGE], capture_output=True, check=False)
    assert done.returncode == 0, "the image " + config.DEFAULT_IMAGE + " is a prerequisite"
    return path


def _records() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for gate, folder in (("before", "results-before"), ("after", "results-after")):
        data = json.loads((EXHIBIT / folder / "drill-record.json").read_text(encoding="utf-8"))
        for entry in data["answers"]:
            if entry["gate"] == "full":
                out[(gate, entry["rabbit_id"])] = entry["answer"]
    return out


def _live(ctx_dir, docker: str, text: str) -> dict:
    outcome = DockerRunner(context=ctx_dir, docker=docker, scratch=tempfile.mkdtemp(prefix="rrs", dir="/dev/shm")).run(text.encode("utf-8"))
    assert outcome.reason == ""
    return shape_result(outcome.data)


@pytest.mark.parametrize("rabbit,promise", RABBITS)
def test_the_real_container_matches_both_records(ctx_dir, pin, docker, rabbit: str, promise: str) -> None:
    request = validator.validate(json.dumps({"promise": promise, "source": pin.recorded[promise]}).encode("utf-8"), pin)
    live = _live(ctx_dir, docker, request.parser_text)
    for gate in live["gates"]:
        recorded = _records()[(gate["id"], rabbit)]
        assert gate["verdict"] == recorded["verdict"]
        assert gate["exit_code"] == recorded["exit_code"]
        assert sorted(gate["failing"]) == sorted(recorded["detail"]["failing_test_ids"])
        assert (gate["selected"], gate["executed"]) == (recorded["detail"]["tests_selected"], recorded["detail"]["tests_executed"])


def test_the_real_container_passes_the_pinned_parser(ctx_dir, pin, docker) -> None:
    live = _live(ctx_dir, docker, pin.parser_text)
    assert [(g["verdict"], g["selected"], g["executed"]) for g in live["gates"]] == [("ESCAPED", 28, 28), ("ESCAPED", 42, 42)]
    assert all(v.startswith(("applied", "unavailable")) for v in live["layers"].values())


def test_the_candidate_container_has_no_pytest(docker) -> None:
    argv = list(docker_argv("rrdrill-" + "a" * 32, config.DEFAULT_IMAGE, docker))
    argv[argv.index(config.DEFAULT_IMAGE):] = ["--entrypoint", "python", config.DEFAULT_IMAGE, "-c", "import pytest"]
    done = subprocess.run(argv, capture_output=True, check=False, timeout=60)
    assert done.returncode != 0


# --- nginx on loopback (items 2 and 4) --------------------------------------------------------

NGINX_CONF = """
worker_processes 1;
pid {root}/nginx.pid;
error_log {root}/main-error.log;
events {{ worker_connections 2048; }}
http {{
    access_log {root}/main-access.log;
    client_body_temp_path {root}/body;
    proxy_temp_path {root}/proxy;
    fastcgi_temp_path {root}/fcgi;
    uwsgi_temp_path {root}/uwsgi;
    scgi_temp_path {root}/scgi;
    include {zone};
    server {{
        listen 127.0.0.1:{port};
        server_name rrdrill-acceptance;
        location = /static.txt {{ return 200 "static\\n"; }}
        include {snippet};
    }}
}}
"""


@pytest.fixture(scope="module")
def upstream(pin):
    import threading

    from livedrill.runner import Outcome
    from livedrill.service import Service, make_server

    class Quick:
        def run(self, parser_bytes: bytes) -> Outcome:
            return Outcome(reason="timeout")

    server = make_server(Service(pin, Quick()), config.PORT)  # the snippet proxies to 127.0.0.1:8788
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


PRODUCTION_SNIPPET = (REPO / "apps" / "livedrill" / "deploy" / "nginx-snippet.conf").read_text(encoding="utf-8")


@contextlib.contextmanager
def _nginx_with(root: Path, snippet: str, h2: bool = False):
    import socket

    binary = _need("nginx")
    if h2:
        built = subprocess.run([binary, "-V"], capture_output=True, text=True, check=False)
        assert "--with-http_v2_module" in built.stderr + built.stdout, "nginx with HTTP/2 is a prerequisite"
    (root / "snippet.conf").write_text(snippet.replace("/run/rrdrill-nginx-body", str(root / "drillbody")), encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    conf = root / "nginx.conf"
    text = NGINX_CONF.format(root=root, port=port, zone=REPO / "apps" / "livedrill" / "deploy" / "nginx-zone.conf",
                             snippet=root / "snippet.conf")
    if h2:  # cleartext HTTP/2 with prior knowledge (the listen flag works on old and new nginx)
        text = text.replace("listen 127.0.0.1:%d;" % port, "listen 127.0.0.1:%d http2;" % port)
    conf.write_text(text, encoding="utf-8")
    assert subprocess.run([binary, "-t", "-c", str(conf), "-p", str(root)], capture_output=True, check=False).returncode == 0
    subprocess.run([binary, "-c", str(conf), "-p", str(root)], check=True)
    try:
        yield root, port
    finally:
        subprocess.run([binary, "-c", str(conf), "-p", str(root), "-s", "stop"], check=False)


@pytest.fixture(scope="module")
def nginx(tmp_path_factory, upstream):
    with _nginx_with(tmp_path_factory.mktemp("nginx"), PRODUCTION_SNIPPET) as running:
        yield running


def _valid_body(pin, canary: str = "") -> bytes:
    source = pin.function_texts["_legacy_id"]
    if canary:
        source = source.rstrip("\n") + "  # " + canary + "\n"
    return json.dumps({"promise": "AC-2", "source": source}).encode("utf-8")


def _open(port: int, source: str, body: bytes, short: int = 1):
    """A POST from ``source`` with its headers and all of ``body`` but the last ``short`` bytes."""
    import socket

    sock = socket.socket()
    sock.bind((source, 0))
    sock.settimeout(10)
    sock.connect(("127.0.0.1", port))
    head = (b"POST /api/drill HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nConnection: close\r\n"
            b"Content-Length: %d\r\n\r\n" % len(body))
    sock.sendall(head + body[:len(body) - short])
    return sock


def _status(sock, wait: float = 10.0) -> int | None:
    sock.settimeout(wait)
    try:
        line = sock.recv(64)
    except OSError:
        return None
    return int(line.split(b" ")[1]) if line.startswith(b"HTTP/1.") else None


def _send(port: int, source: str, body: bytes) -> int | None:
    sock = _open(port, source, body, short=0)
    try:
        return _status(sock)
    finally:
        sock.close()


class _Creates:
    """inotify (through ctypes, Linux only): any file created or moved into the watched folders."""

    def __init__(self, folders) -> None:
        import ctypes

        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK)
        assert self.fd >= 0
        for folder in folders:
            folder.mkdir(exist_ok=True)
            assert self.libc.inotify_add_watch(self.fd, str(folder).encode(), 0x100 | 0x80) >= 0  # IN_CREATE | IN_MOVED_TO

    def seen(self) -> bool:
        try:
            return bool(os.read(self.fd, 65536))
        except BlockingIOError:
            return False

    def close(self) -> None:
        os.close(self.fd)


def test_nginx_writes_no_canary_to_logs_or_temp(nginx, pin) -> None:
    root, port = nginx
    canary = "NGXCANARY51"
    watch = _Creates([root / "body", root / "drillbody"])  # the inherited and the drill-specific body folders
    try:
        for payload, expected in ((_valid_body(pin, canary), 200), (("x" * 20000 + canary).encode(), 413)):
            sock = _open(port, "127.0.3.1", payload, short=0)
            try:
                assert _status(sock) == expected
            finally:
                sock.close()
        assert not watch.seen()  # not even a file that was created and unlinked again
    finally:
        watch.close()
    for path in root.rglob("*"):
        if path.is_file():
            assert canary.encode("ascii") not in path.read_bytes(), path.name


def _aggregate_case(port: int, body: bytes, net: str) -> None:
    import http.client

    held = [_open(port, f"{net}.{i}", body) for i in range(1, 13)]
    try:
        assert all(_status(s, 0.5) is None for s in held)  # all twelve are admitted and wait for one byte
        extra = _open(port, f"{net}.13", body)
        try:
            assert _status(extra, 3) == 429  # the thirteenth, from a fresh address, is refused at once
        finally:
            extra.close()
        for path in ("/api/health", "/static.txt"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", path)
            assert conn.getresponse().status == 200, path
            conn.close()
        held[0].sendall(body[-1:])
        assert _status(held[0]) == 200  # the upstream's known answer: it really was admitted
        held[0].close()
        time.sleep(0.5)
        held[0] = _open(port, f"{net}.14", body)
        assert _status(held[0], 0.5) is None  # the freed place admits a replacement
        for sock in held:
            sock.sendall(body[-1:])
            assert _status(sock) == 200
    finally:
        for sock in held:
            sock.close()


def _per_address_case(port: int, body: bytes, source: str) -> None:
    answers = [_send(port, source, body) for _ in range(5)]
    assert answers == [200, 200, 200, 200, 429]  # the first and the burst of three, then refused


def test_nginx_admits_exactly_twelve_uploads_in_all(nginx, pin) -> None:
    _aggregate_case(nginx[1], _valid_body(pin), "127.0.1")


def test_nginx_limits_each_address_to_a_burst_of_three(nginx, pin) -> None:
    _per_address_case(nginx[1], _valid_body(pin), "127.0.2.1")


@pytest.mark.parametrize("relax", ["limit_conn", "limit_req"])
def test_each_limit_case_fails_when_only_its_limit_is_relaxed(tmp_path, upstream, pin, relax: str) -> None:
    if relax == "limit_conn":
        snippet = PRODUCTION_SNIPPET.replace("limit_conn rrdrill_uploads 12;", "limit_conn rrdrill_uploads 1000;")

        def case(port: int) -> None:
            _aggregate_case(port, _valid_body(pin), "127.0.4")
    else:
        snippet = PRODUCTION_SNIPPET.replace("limit_req zone=rrdrill burst=3 nodelay;", "limit_req zone=rrdrill burst=1000 nodelay;")

        def case(port: int) -> None:
            _per_address_case(port, _valid_body(pin), "127.0.5.1")
    assert snippet != PRODUCTION_SNIPPET
    with _nginx_with(tmp_path, snippet) as (_, port):
        with pytest.raises(AssertionError):
            case(port)


def test_nginx_stays_responsive_under_a_thousand_held_uploads(nginx) -> None:
    import http.client
    import socket

    _, port = nginx
    held = []
    for _ in range(1000):  # slow, deeply nested bodies: headers sent, the body never completes
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(b"POST /api/drill HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     b"Content-Length: 9000\r\n\r\n{\"a\":" + b"[" * 50)
        held.append(sock)
    try:
        for path in ("/api/health", "/static.txt"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", path)
            assert conn.getresponse().status == 200, path
            conn.close()
    finally:
        for sock in held:
            sock.close()


def _health_status(port: int, head: bytes) -> bytes:
    import socket

    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(head)  # headers only: a body is never sent
        return sock.recv(12)


@pytest.mark.parametrize("extra,status", [(b"", b"200"), (b"Content-Length: 0\r\n", b"200"),
                                          (b"Content-Length: 5\r\n", b"413"),
                                          (b"Transfer-Encoding: chunked\r\n", b"413")])
def test_nginx_health_takes_no_body(nginx, extra: bytes, status: bytes) -> None:
    _, port = nginx
    head = b"GET /api/health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n" + extra + b"\r\n"
    assert _health_status(port, head) == b"HTTP/1.1 " + status


@pytest.fixture(scope="module")
def nginx_h2(tmp_path_factory, upstream):
    with _nginx_with(tmp_path_factory.mktemp("nginxh2"), PRODUCTION_SNIPPET, h2=True) as running:
        yield running


def _h2_frame(kind: int, flags: int, stream: int, payload: bytes) -> bytes:
    return len(payload).to_bytes(3, "big") + bytes([kind, flags]) + stream.to_bytes(4, "big") + payload


def _h2_literal(index: int, value: bytes) -> bytes:
    """HPACK: a literal header field without indexing, with an indexed name and a raw value."""
    return bytes([index]) + bytes([len(value)]) + value


def _h2_health_with_body(port: int, body: bytes) -> bytes:
    """A GET /api/health over cleartext HTTP/2 whose DATA frames carry ``body`` and whose HEADERS
    hold neither Content-Length nor Transfer-Encoding. Returns the response header block."""
    import socket

    block = b"\x82" + _h2_literal(4, b"/api/health") + b"\x86" + _h2_literal(1, b"x")  # GET, :path, http, :authority
    out = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + _h2_frame(4, 0, 0, b"") + _h2_frame(1, 0x4, 1, block)
    chunks = [body[i:i + 16000] for i in range(0, len(body), 16000)]
    for n, chunk in enumerate(chunks):
        out += _h2_frame(0, 0x1 if n == len(chunks) - 1 else 0, 1, chunk)
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        with contextlib.suppress(OSError):
            sock.sendall(out)
        data = b""
        while True:
            while len(data) >= 9 and len(data) >= 9 + int.from_bytes(data[:3], "big"):
                size, kind, stream = int.from_bytes(data[:3], "big"), data[3], int.from_bytes(data[5:9], "big") & 0x7FFFFFFF
                if kind == 1 and stream == 1:
                    return data[9:9 + size]
                data = data[9 + size:]
            more = sock.recv(65536)
            assert more, "the HTTP/2 connection closed before a response"
            data += more


def test_nginx_health_over_http2_spills_no_body(nginx_h2) -> None:
    root, port = nginx_h2
    canary = b"H2CANARY77"
    watch = _Creates([root / "body", root / "drillbody"])  # the inherited and the drill-specific body folders
    try:
        block = _h2_health_with_body(port, canary + b"y" * 48000)  # well past every default body buffer
        assert block[:1] != b"\x88" and b"413" in block  # refused, not proxied as a 200
        time.sleep(0.5)
        assert not watch.seen()  # not even a file that was created and unlinked again
    finally:
        watch.close()
    for path in root.rglob("*"):
        if path.is_file():
            assert canary not in path.read_bytes(), path.name


def test_the_real_container_has_no_log_driver(docker) -> None:
    argv = list(docker_argv("rrdrill-" + "b" * 32, config.DEFAULT_IMAGE, docker))
    argv[argv.index("--rm")] = "-d"
    argv.remove("-i")
    started = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)
    try:
        assert started.returncode == 0
        shown = subprocess.run([docker, "inspect", "-f", "{{.HostConfig.LogConfig.Type}}", "rrdrill-" + "b" * 32],
                               capture_output=True, text=True, check=False, timeout=30)
        assert shown.stdout.strip() == "none"
    finally:
        subprocess.run([docker, "rm", "-f", "rrdrill-" + "b" * 32], capture_output=True, check=False, timeout=30)