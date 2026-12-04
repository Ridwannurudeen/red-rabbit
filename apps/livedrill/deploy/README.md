# Deploying the live drill

These are the exact commands for the driver. Nothing here is run by the repository's tests, and
nothing in the repository contacts a host.

## What runs where

| Part | Where | Notes |
|---|---|---|
| `docs/drill.html` and the rest of the site | nginx, static | one inline script, hashed in the page's own CSP meta tag |
| `livedrill.service` | `127.0.0.1:8788`, user `rrdrill` | stdlib Python, no framework, no stored data |
| the image `rr-livedrill:1` | docker | built once, run once per request, removed after |
| nginx locations | `/api/drill` (POST), `/api/health` (GET) | 16 KB body, 6 requests per minute per address, burst 3 |

> **The `docker` group is root-equivalent.** A process that can start containers can mount the
> host's root file system. The unit gives the service the `docker` group (`SupplementaryGroups=docker`),
> so the service must stay small and strict: standard library only, loopback only, `NoNewPrivileges`,
> `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, no capabilities. It never builds a docker
> argument from request text; the visitor's code goes to the container's standard input only. Do not
> add the `rrdrill` user to the `docker` group with `usermod`; the unit does it for the service alone.

## 1. User and folders

```sh
sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin rrdrill
sudo mkdir -p /opt/rrdrill
# Either a full clone of the fixed branch (not --depth, not --single-branch of another branch) ...
sudo git clone --branch kiro-live-drill <the repository url> /opt/rrdrill/app
# ... or a self-contained bundle, made where the branch is and moved for the approved deployment:
#   git bundle create rrdrill.bundle kiro-live-drill
sudo git clone --branch kiro-live-drill /path/to/rrdrill.bundle /opt/rrdrill/app
```

Preflight: the history must hold the pinned commit (an ancestor of the branch). The Context_Dir is
built from its commit, trees and blobs, and every pinned file is checked against `pin.json`. Stop
here if this fails:

```sh
git -C /opt/rrdrill/app cat-file -e '51296d916ca671e0e1fbe711e9657ae0b956eec3^{commit}'
```

The trusted grader runs pytest and Hypothesis outside the container, in its own Python 3.12
environment with exactly the pinned packages:

```sh
sudo python3.12 -m venv /opt/rrdrill/venv
sudo /opt/rrdrill/venv/bin/python -m pip install --no-deps -r /opt/rrdrill/app/apps/livedrill/requirements-image.txt
/opt/rrdrill/venv/bin/python -c "import pytest, hypothesis; assert (pytest.__version__, hypothesis.__version__) == ('9.2.0', '6.150.0')"
```

The unit gives the grader a memory-backed scratch folder (`RuntimeDirectory=rrdrill`, `/run/rrdrill`,
a tmpfs) and keeps the two slot names in `/var/lib/rrdrill/slots.json` (`StateDirectory=rrdrill`),
which the service creates on its first start and keeps across restarts. The unit sets `MemorySwapMax=0` and the containers set `--memory-swap` equal to `--memory`, so neither swaps even when the host keeps swap on; check with `systemctl show livedrill.service -p MemorySwapMax`.

## 2. The Context_Dir and the image

```sh
cd /opt/rrdrill/app
sudo rm -rf /opt/rrdrill/ctx   # always a fresh context folder
sudo env PYTHONPATH=skeleton:apps/livedrill python3 -m livedrill.context --repo . --out /opt/rrdrill/ctx
sudo chmod -R a+rX /opt/rrdrill/ctx

# Pin the base image by digest. This repository holds no digest for python:3.12-slim.
docker pull python:3.12-slim
BASE=$(docker image inspect --format '{{index .RepoDigests 0}}' python:3.12-slim)
sudo docker build -f apps/livedrill/Dockerfile --build-arg BASE="$BASE" -t rr-livedrill:1 /opt/rrdrill/ctx
```

Check the image before you start the service. The container holds only the candidate worker, which
sends its second-layer status before it takes any source. The whole path (candidate container, trusted
grader, both gates) is the acceptance test `apps/livedrill/tests/test_livedrill_acceptance.py`; the quick
check is the worker alone:

```sh
docker run --rm -i --pull never --log-driver none --network none --read-only \
  --tmpfs /tmp:rw,size=64m,noexec,nosuid,nodev --memory 512m --memory-swap 512m --cpus 1 \
  --pids-limit 128 --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges \
  rr-livedrill:1 < /dev/null | head -c 200
```

The first frame holds the `landlock` and `seccomp` fields. If the host's docker profile does not allow
the Landlock calls, they say `unavailable: ...`; the container flags are the same either way and must
never be loosened to change that. The grader (pytest and Hypothesis, outside the container) gives both
gates `ESCAPED` (28 and 42 tests) for the pinned file.

## 3. The service

```sh
sudo cp apps/livedrill/deploy/livedrill.service /etc/systemd/system/livedrill.service
sudo systemctl daemon-reload
sudo systemctl enable --now livedrill.service
sudo systemctl status livedrill.service --no-pager
curl -s http://127.0.0.1:8788/api/health            # {"ok":true}
journalctl -u livedrill.service -n 20 --no-pager
```

The log has one line for each run: the promise, the verdicts, the seconds and the number of bytes
of the source. It holds no address, no header and no source.

## 4. nginx

Create the nginx body folder with a tmpfiles rule, e.g. a file `/etc/tmpfiles.d/rr-livedrill.conf` holding `d /run/rrdrill-nginx-body 0700 www-data www-data -`, then run `systemd-tmpfiles --create`.

```sh
sudo cp apps/livedrill/deploy/nginx-zone.conf    /etc/nginx/conf.d/rr-livedrill-zone.conf        # included in http { }
sudo cp apps/livedrill/deploy/nginx-snippet.conf /etc/nginx/snippets/rr-livedrill.conf
# in the server { } block of the site add:   include /etc/nginx/snippets/rr-livedrill.conf;
sudo nginx -t && sudo systemctl reload nginx
curl -s https://<the site>/api/health                # {"ok":true}
```

Check that the limits are in force (these requests start no container, because the body is invalid):

```sh
curl -s -o /dev/null -w '%{http_code}\n' -X GET  https://<the site>/api/drill                       # 403
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' \
     --data '{}' https://<the site>/api/drill                                                          # 400
head -c 20000 /dev/zero | curl -s -o /dev/null -w '%{http_code}\n' -X POST \
     -H 'Content-Type: application/json' --data-binary @- https://<the site>/api/drill                # 413
```

## 5. The Content-Security-Policy

The site sets its policy in a `<meta http-equiv="Content-Security-Policy">` tag on each page.
`drill.html` carries its own: `default-src 'none'; style-src 'self' file:; ...; script-src
'sha256-...'; connect-src 'self'`. The hash is the one of the page's single inline script. After a
rebuild of `docs/`, read it from the page:

```sh
grep -o "sha256-[A-Za-z0-9+/=]*" docs/drill.html
```

If nginx also sends a `Content-Security-Policy` header for the site, that header must allow the same
hash and `connect-src 'self'` for `/drill.html`, or the browser applies the stricter of the two and
the page cannot post to `api/drill`. If it sends none, nothing changes. Every other page keeps its
own policy, which has no `connect-src`, so `default-src 'none'` still blocks all requests there.

## 6. Roll back

```sh
sudo systemctl disable --now livedrill.service
sudo rm /etc/nginx/snippets/rr-livedrill.conf /etc/nginx/conf.d/rr-livedrill-zone.conf   # and the include line
sudo nginx -t && sudo systemctl reload nginx
docker rm -f $(docker ps -aq --filter label=rrdrill=1) 2>/dev/null
docker rmi rr-livedrill:1
```

With the service off, the page still works as a reader: Run answers "the live service is not
reachable" and the recorded results stay on the page.
