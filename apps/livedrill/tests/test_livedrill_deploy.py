"""The deploy files and the Dockerfile (tasks 3.2 and 4.1; requirements 9 and 10)."""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
DEPLOY = APP / "deploy"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def unit() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for raw in read(DEPLOY / "livedrill.service").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "[")) or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out.setdefault(key, []).append(value)
    return out


def test_the_unit_has_the_required_hardening() -> None:
    u = unit()
    assert u["User"] == ["rrdrill"]
    assert u["NoNewPrivileges"] == ["yes"]
    assert u["ProtectSystem"] == ["strict"]
    assert u["ProtectHome"] == ["yes"]
    assert u["PrivateTmp"] == ["yes"]
    assert u["SupplementaryGroups"] == ["docker"]
    assert u["CapabilityBoundingSet"] == [""]
    assert u["MemorySwapMax"] == ["0"]
    assert "AF_INET6" not in u["RestrictAddressFamilies"][0] and "AF_UNIX" in u["RestrictAddressFamilies"][0]


def test_the_unit_starts_the_module_with_no_host_option_and_a_loopback_only_service() -> None:
    exec_start = unit()["ExecStart"][0]
    assert "-m livedrill" in exec_start and "--context /opt/rrdrill/ctx" in exec_start
    for part in ("--slots /var/lib/rrdrill/slots.json", "--scratch /run/rrdrill", "--grader-python /opt/rrdrill/venv/bin/python"):
        assert part in exec_start, part
    text = read(DEPLOY / "livedrill.service")
    assert "StateDirectory=rrdrill" in text and "RuntimeDirectory=rrdrill" in text
    assert "--host" not in exec_start and "0.0.0.0" not in read(DEPLOY / "livedrill.service")


def test_the_unit_says_why_the_docker_group_matters() -> None:
    assert "root-equivalent" in read(DEPLOY / "livedrill.service")


def test_the_nginx_snippet_limits() -> None:
    text = read(DEPLOY / "nginx-snippet.conf")
    drill = text[text.index("location = /api/drill"):text.index("location = /api/health")]
    health = text[text.index("location = /api/health"):]
    assert "proxy_pass http://127.0.0.1:8788;" in drill and "proxy_pass http://127.0.0.1:8788;" in health
    assert re.search(r"limit_except POST \{\s*deny all;\s*\}", drill)
    assert "client_max_body_size 16k;" in drill
    assert "limit_req zone=rrdrill burst=3" in drill
    assert re.search(r"limit_except GET \{\s*deny all;\s*\}", health)
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "limit_req_zone" not in code  # an http-level directive: it lives in nginx-zone.conf
    zone = read(DEPLOY / "nginx-zone.conf")
    assert "limit_req_zone $binary_remote_addr zone=rrdrill:10m rate=6r/m;" in zone


def test_nginx_writes_no_submission_anywhere() -> None:
    text = read(DEPLOY / "nginx-snippet.conf")
    drill = text[text.index("location = /api/drill"):text.index("location = /api/health")]
    health = text[text.index("location = /api/health"):]
    for block in (drill, health):
        assert "access_log off;" in block and "error_log /dev/null crit;" in block
    for line in ("client_body_buffer_size 32k;", "client_body_in_file_only off;", "proxy_buffering off;",
                 "proxy_cache off;", "proxy_request_buffering on;", "client_body_temp_path /run/rrdrill-nginx-body;"):
        assert line in drill, line


def test_nginx_bounds_slow_uploads() -> None:
    text = read(DEPLOY / "nginx-snippet.conf")
    drill = text[text.index("location = /api/drill"):text.index("location = /api/health")]
    health = text[text.index("location = /api/health"):]
    for line in ("limit_conn rrdrill_uploads 12;", "limit_conn_status 429;", "client_body_timeout 10s;",
                 "limit_req zone=rrdrill burst=3"):
        assert line in drill, line
    assert "limit_conn" not in health and "limit_req" not in health
    assert "limit_conn_zone $server_name zone=rrdrill_uploads:1m;" in read(DEPLOY / "nginx-zone.conf")


def test_nginx_proxies_nothing_else() -> None:
    text = read(DEPLOY / "nginx-snippet.conf")
    assert re.findall(r"^location (.*) \{$", text, re.M) == ["= /api/drill", "= /api/health"]
    assert len(re.findall(r"proxy_pass ", text)) == 2


def test_the_deploy_readme_has_the_commands_and_the_warning() -> None:
    text = read(DEPLOY / "README.md")
    assert "root-equivalent" in text
    for needle in ("python3 -m livedrill.context", "docker build -f apps/livedrill/Dockerfile", "systemctl enable --now livedrill.service",
                   "nginx -t", "connect-src 'self'", "--build-arg BASE", "rr-livedrill:1"):
        assert needle in text, needle
    assert "usermod" in text and "Do not" in text


def test_the_dockerfile() -> None:
    text = read(APP / "Dockerfile")
    assert re.search(r"^ARG BASE=python:3\.12-slim$", text, re.M) and "FROM ${BASE}" in text
    assert re.search(r"^USER 65534:65534$", text, re.M)
    assert 'ENTRYPOINT ["python", "-I", "/opt/rr/entry.py"]' in text
    assert "COPY tree /opt/rr/tree" in text and "wire.py" in text
    for absent in ("COPY after", "COPY setup", "pip install", "_gate_boot.py", "requirements-image.txt"):
        assert absent not in text, absent  # the image holds the worker only; pytest is the grader's
    assert "ADD " not in text and "curl" not in text and "http://" not in text.replace("# ", "")


def test_the_image_requirements_pin_every_package() -> None:
    lines = [ln for ln in read(APP / "requirements-image.txt").splitlines() if ln.strip()]
    assert lines[:2] == ["pytest==9.2.0", "hypothesis==6.150.0"]
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*", ln) for ln in lines)


def test_nginx_health_refuses_any_request_body() -> None:
    text = read(DEPLOY / "nginx-snippet.conf")
    health = text[text.index("location = /api/health"):]
    assert 'if ($http_transfer_encoding != "") {' in health and "return 413;" in health
    assert 'if ($http_content_length ~ "^0*[1-9]") {' in health
    assert health.index("return 413;") < health.index("proxy_pass")

def test_nginx_health_body_handling_does_not_depend_on_the_request_headers() -> None:
    """R3 item 2: an HTTP/2 GET can carry DATA with neither header set, so the location itself must
    keep any body tiny, in memory and away from the service."""
    text = read(DEPLOY / "nginx-snippet.conf")
    health = text[text.index("location = /api/health"):]
    for line in ("client_max_body_size 1;", "client_body_buffer_size 1k;", "client_body_in_file_only off;",
                 "client_body_temp_path /run/rrdrill-nginx-body;", "proxy_pass_request_body off;",
                 'proxy_set_header Content-Length "";', 'proxy_set_header Transfer-Encoding "";'):
        assert line in health, line
        assert health.index(line) < health.index("proxy_pass http://")
