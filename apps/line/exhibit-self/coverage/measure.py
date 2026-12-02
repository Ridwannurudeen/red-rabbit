import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import trace
import xml.etree.ElementTree as ET


if sys.argv[1] == "child":
    arm = sys.argv[2]
    target = "/opt/ct/skeleton/redrabbit/parser.py"
    assert "redrabbit.parser" not in sys.modules
    assert importlib.util.find_spec("coverage") is None
    tracer = trace.Trace(count=1, trace=0)

    def target_trace(frame, event, arg):
        if event == "call" and frame.f_code.co_filename == target:
            return tracer.localtrace_count
        return None

    tracer.globaltrace = target_trace
    args = ["--rootdir=/opt/ct", "--confcutdir=/opt/ct", "--hypothesis-seed=0",
            f"--junitxml=/opt/out/{arm}.xml"]
    if arm == "examples":
        args += ["-m", "not hypothesis"]
    args += ["/opt/ct"]
    boot = "/opt/rr-source/skeleton/redrabbit/_gate_boot.py"
    sys.argv = [boot, *args]
    status = 0
    try:
        tracer.runfunc(runpy.run_path, boot, run_name="__main__")
    except SystemExit as exc:
        status = exc.code
    assert sys.modules["redrabbit.parser"].__file__ == target
    executable = {n for n in trace._find_executable_linenos(target) if n > 0}
    hits = {n for (filename, n), count in tracer.counts.items() if filename == target and count}
    covered = executable & hits
    report = {
        "arm": arm, "pytest_args": args, "pytest_exit": status,
        "target": target, "target_sha256": hashlib.sha256(Path(target).read_bytes()).hexdigest(),
        "covered": len(covered), "executable": len(executable),
        "covered_lines": sorted(covered), "executable_lines": sorted(executable),
        "uncovered_lines": sorted(executable - covered),
        "line_hits": {str(n): count for (filename, n), count in sorted(tracer.counts.items())
                      if filename == target},
        "method": "trace.Trace line events intersected with positive line numbers from trace._find_executable_linenos",
    }
    Path(f"/opt/out/{arm}-coverage.json").write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(status)


from redrabbit.gate import _import_roots
from redrabbit.gateenv import build_gate_env, pin_cwd

os.chdir("/opt/ct")
counts = (("full", 42), ("examples", 40)) if sys.argv[1:] == ["after"] else (("full", 28), ("examples", 26))
for arm, expected in counts:
    env = build_gate_env(os.environ, Path(f"/opt/out/{arm}-env"))
    pin_cwd(env, Path("/opt/ct"))
    env["PYTHONPATH"] = os.pathsep.join(str(p) for p in _import_roots(Path("/opt/ct")))
    subprocess.run([sys.executable, "-B", "-P", str(Path(__file__).resolve()), "child", arm],
                   cwd="/opt/ct", env=env, check=True)
    cases = list(ET.parse(f"/opt/out/{arm}.xml").getroot().iter("testcase"))
    assert len(cases) == expected
    assert all(c.find("failure") is None and c.find("error") is None and c.find("skipped") is None
               for c in cases)
    path = Path(f"/opt/out/{arm}-coverage.json")
    report = json.loads(path.read_text())
    report["tests_executed"] = len(cases)
    report["test_cases"] = [{"classname": c.get("classname"), "name": c.get("name")} for c in cases]
    report["import_roots"] = env["PYTHONPATH"].split(os.pathsep)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("arm", "tests_executed", "covered", "executable", "uncovered_lines")}))
