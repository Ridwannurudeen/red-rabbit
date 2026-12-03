"""Acceptance cases that need a real Docker daemon, the built image and nginx (tasks 8.3 to 8.8).

These run only on request, on a disposable Linux host:

    RR_LIVEDRILL_ACCEPTANCE=1 python -m pytest -q -rs apps/livedrill/tests/test_livedrill_acceptance.py

Without ``RR_LIVEDRILL_ACCEPTANCE=1`` every case skips, so an ordinary run never starts a container. With
it, a missing prerequisite (docker, the image ``rr-livedrill:1``, nginx) is a failure, not a skip.
"""

from __future__ import annotations

import json
import tempfile
import os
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
def nginx(tmp_path_factory, pin):
    import socket
    import threading

    from livedrill.runner import Outcome
    from livedrill.service import Service, make_server

    binary = _need("nginx")
    root = tmp_path_factory.mktemp("nginx")
    snippet = (REPO / "apps" / "livedrill" / "deploy" / "nginx-snippet.conf").read_text(encoding="utf-8")
    (root / "snippet.conf").write_text(snippet.replace("/run/rrdrill-nginx-body", str(root / "drillbody")), encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    class Quick:
        def run(self, parser_bytes: bytes) -> Outcome:
            return Outcome(reason="timeout")

    server = make_server(Service(pin, Quick()), config.PORT)  # the snippet proxies to 127.0.0.1:8787
    threading.Thread(target=server.serve_forever, daemon=True).start()
    conf = root / "nginx.conf"
    conf.write_text(NGINX_CONF.format(root=root, port=port, zone=REPO / "apps" / "livedrill" / "deploy" / "nginx-zone.conf",
                                      snippet=root / "snippet.conf"), encoding="utf-8")
    assert subprocess.run([binary, "-t", "-c", str(conf), "-p", str(root)], capture_output=True, check=False).returncode == 0
    subprocess.run([binary, "-c", str(conf), "-p", str(root)], check=True)
    try:
        yield root, port
    finally:
        subprocess.run([binary, "-c", str(conf), "-p", str(root), "-s", "stop"], check=False)
        server.shutdown()
        server.server_close()


def test_nginx_writes_no_canary_to_logs_or_temp(nginx, pin) -> None:
    import http.client

    root, port = nginx
    canary = "NGXCANARY51"
    body = json.dumps({"promise": "AC-2", "source": pin.function_texts["_legacy_id"] + "# " + canary}).encode("utf-8")
    for payload in (body, b"x" * 20000):  # a proxied body and a 413
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("POST", "/api/drill?q=" + canary, body=payload, headers={"Content-Type": "application/json", "X-C": canary})
        conn.getresponse().read()
        conn.close()
    for path in root.rglob("*"):
        if path.is_file():
            assert canary.encode("ascii") not in path.read_bytes(), path.name


def test_nginx_caps_held_uploads_and_still_serves_health_and_static(nginx) -> None:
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
        answered = 0
        for sock in held:
            sock.settimeout(0.2)
            try:
                if sock.recv(12).startswith(b"HTTP/1.1 429"):
                    answered += 1
            except OSError:
                pass
        assert answered >= 1000 - 12  # at most 12 uploads are held open in all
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