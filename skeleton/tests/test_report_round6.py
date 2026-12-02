"""Every leak probe of the round 4, 5 and 6 reviews and of the web test, as a regression (task 7.7).

The probes use the fake user name ``zqx`` (and the fake credit figure ``7301``). Each one is checked
twice: ``redact`` alone under a strict Privacy_Record, and a whole Site built with the probe in a
criterion, a claim and an answer reason, which must hold no trace of it and pass the Output_Scan.
"""

from __future__ import annotations

import dataclasses
import json
import time

import pytest

from _report_site import drill_source, fixture_privacy, golden_drill_dict
from redrabbit.report import allow, build, scan
from redrabbit.report.allow import Privacy
from redrabbit.report.plan import SitePlan
from redrabbit.report.redact import redact

STRICT = Privacy(logins=frozenset({"zqx"}))
CF = ("\u2065", "\U00013430", "\u034f", "\ufe0f", "\U000e0100", "\u200b", "\u2800", "\u202e")

# (review id, probe). The private parts are the atom zqx (any case) and the credit figure 7301.
PROBES = [
    # Round 6, blockers
    *[("R6-B3", f"zqx@{ch}example.com") for ch in CF],
    *[("R6-B3", f"C{ch}:\\Projects\\zqx\\a.txt") for ch in CF],
    *[("R6-B3", f"\\{ch}\\nas\\share\\zqx") for ch in CF],
    *[("R6-B3", f"7301{ch} credits used") for ch in CF],
    *[("R6-B3", f"credits:{ch}7301") for ch in CF],
    *[("R6-B4", f'"{p}/home/zqx/private.json"') for p in ",;|&!*+#$%^?@-"],
    ("R6-B4", "'@/home/zqx/args.txt'"),
    ("R6-B4", "x,/zqx"),
    ("R6-B4", "a|/zqx"),
    ("R6-B4", "x#/a/`zqx`"),
    # Round 6, majors
    ("R6-M1", "7301 /4,000 credits used"),
    ("R6-M1", "0.7301 /4,000 credits used"),
    ("R6-M1", "7301 /4e3 credits used"),
    ("R6-M1", "7301 /4.5k credits used"),
    ("R6-M1", "7,301 /4,000 credits used"),
    ("R6-M2", "zqx@localhost.zqxcorp.com"),
    ("R6-M2", "zqx@10.0.0.5.zqxcorp.com"),
    ("R6-M2", "zqx@localhost.localdomain"),
    ("R6-M2", "zqx@Localhost"),
    ("R6-M2", "zqx@DESKTOP-Bob"),
    ("R6-M2", "zqx@WorkstationZqx"),
    ("R6-M2", "zqx@mu\u0308nchen.de"),
    ("R6-M2", "zqi\u0308x@example.com"),
    ("R6-M2", "zqx@site.xn--p1ai"),
    ("R6-M3", "/home/zqx smith/a.py"),
    ("R6-M3", "C:/Users/John Zqxsmith/proj/test_a.py"),
    ("R6-M3", "C:\\Users\\OneDrive - ZqxCorp\\proj\\test_a.py"),
    ("R6-M3", "C:\\Users\\Alice\\my secret zqx.txt"),
    ("R6-M3", "C:\\Users\\John  Zqxsmith\\proj\\test_a.py"),
    ("R6-M3", "C:\\Users\\John\u00a0Zqxsmith\\proj\\a.py"),
    ("R6-M3", "`C:\\Users\\O'Brien\\zqx'"),
    ("R6-M3", "</home/zqx smith/a.py>"),
    ("R6-M3", "\u201c/home/zqx smith/a.py\""),
    ("R6-M3", "'/home/Jones' zqx/a'"),
    ("R6-M4", "\\users\\zqx\\a.txt"),
    ("R6-M4", "\\USERS\\zqx\\a.txt"),
    ("R6-M4", "\\Home\\zqx\\a.txt"),
    ("R6-M4", "1C:\\users\\zqx"),
    ("R6-M4", "1C:\\Projects\\zqx\\a.txt"),
    ("R6-M4", "xD:\\Secret\\zqx\\a.txt"),
    ("R6-M5", '"`/home/Alice` zqx/private.json"'),
    ("R6-M5", "\u300c`/home/Alice` zqx/x\u300d"),
    ("R6-M5", "C:\\Users\\`zqx`\\a.txt"),
    ("R6-M5", "\\\\nas\\share\\`zqx`\\a.txt"),
    ("R6-M5", "~/`zqx`/a.txt"),
    ("R6-M5", "file:///home/`zqx`/a.txt"),
    ("R6-M5", "/home/a`zqx`/notes.txt"),
    # Round 6, minors
    ("R6-m3", "7.3b of 7301 credits"),
    ("R6-m3", "7_301 credits used"),
    # Round 6, blockers B1 and B2 (the inputs, at a small size; the timing is below)
    ("R6-B1", "1" + ",111" * 50 + " credits 7301"),
    ("R6-B2", "\u300c/home/zqx is open; see \u300chello world\u300d"),
    # Round 5
    ("R5-1", "zqx@\u034fexample.com"),
    ("R5-1", "zqx\ufe0f@example.com"),
    ("R5-1", "zqx@example\U000e0100.com"),
    ("R5-1", "C\u034f:\\Users\\zqx\\a.txt"),
    ("R5-1", "\\\u034f\\nas\\share\\zqx"),
    ("R5-1", "~\ufe0f/zqx/a"),
    ("R5-1", "7301\u034f credits used"),
    ("R5-1", "credits:\ufe0f7301"),
    ("R5-2", "\u300c/home/zqx/a.txt\u300d"),
    ("R5-2", "\uff0c/home/zqx\uff0c"),
    ("R5-2", "\u3001/home/zqx/x"),
    ("R5-2", "\u00e9/home/zqx"),
    ("R5-2", "\u2014/home/zqx"),
    ("R5-2", "\u00a9~/zqx"),
    ("R5-3", "C:\\Users\\John Zqxsmith\\proj\\test_a.py:12: AssertionError"),
    ("R5-3", "(C:\\Users\\John Zqxsmith\\proj)"),
    ("R5-3", "[/home/zqx smith/a.py]"),
    ("R5-3", "'\u2019zqx's"),
    ("R5-4", "/home/`zqx`/notes.txt"),
    ("R5-4", "C:\\Users\\**zqx**"),
    ("R5-4", "https://example.com/#/settings/zqx"),
    ("R5-6", "7,301 credits used"),
    ("R5-6", "7e3 credits used 7301"),
    ("R5-6", "7.3k credits used 7301"),
    ("R5-7", "\\Users\\zqx\\a.txt"),
    ("R5-7", "zqx@DESKTOP-ABC1"),
    ("R5-7", "ssh zqx@10.0.0.5"),
    ("R5-7", "zqx@localhost"),
    # Round 4
    ("R4-2", "/home/`zqx`/notes.txt"),
    ("R4-2", "C:\\Users\\`zqx`\\notes.txt"),
    ("R4-2", '"C:\\Users\\`zqx`\\notes.txt"'),
    ("R4-1", "zqx\u00ad@example.com"),
    ("R4-1", "C:\\Users\\zq\u200dx\\a"),
    ("R4-4", "7301 credits used"),
    ("R4-4", "Credits (7301 of 9000 covered in plan)"),
    ("R4-4", "credits: 7301"),
    ("R4-4", "7301/9000 credits used"),
    # The web test (lane 6), the redact leak list
    ("WEB-1", "<path> Smith\\proj\\zqx.py"),
    ("WEB-1", "C:\\Users\\O'Brien\\zqx"),
    *[("WEB-1", f"a{p}/home/zqx/x") for p in ",;*!&#$@\\"],
    ("WEB-1", "\\Users\\zqx\\x"),
    ("WEB-1", "zqx@DESKTOP-ABC1"),
    ("WEB-1", "ssh zqx@10.0.0.5"),
    ("WEB-1", "zqx@m\u00fcnchen.de"),
    ("WEB-1", "r\u00efzqx@example.com"),
    ("WEB-1", "//server/share/zqx"),
    ("WEB-1", "//home/zqx/x"),
    ("WEB-1", "\u202e/home/zqx\u202c"),
    ("WEB-1", "\uff0fhome\uff0fzqx"),
    ("WEB-1", "zqx\uff20example.com"),
    ("WEB-1", "/home/zq*x/a"),
    ("WEB-4", "\u202ezqx\u202c"),
]

IDS = [f"{n}-{probe_id}" for n, (probe_id, _probe) in enumerate(PROBES)]


def _leaks(text: str) -> bool:
    low = text.lower()
    return "zqx" in low or "7301" in low or "7,301" in low or "zq*x" in low


@pytest.mark.parametrize("probe_id, probe", PROBES, ids=IDS)
def test_redaction_hides_the_probe(probe_id, probe):
    once = redact(probe, STRICT)
    assert not _leaks(once), (probe_id, probe, once)
    assert redact(once, STRICT) == once


def _site(probe: str):
    d = golden_drill_dict()
    privacy = fixture_privacy(d).merged(STRICT)  # the sidecar of the clean record; zqx is a Login_Name
    d["criteria"][0]["text"] = "Reads " + probe
    d["rabbits"][0]["claim"] = probe
    for entry in d["answers"]:
        entry["answer"]["reason"] = "saw " + probe
    plan = SitePlan(title="Red Rabbit report", drills=(drill_source(d),), privacy=privacy)
    # The scan reads the record that the build used, as the command gives it (``build.site_privacy``).
    return build.build_site(plan).files, build.site_privacy(plan)


@pytest.mark.parametrize("probe_id, probe", PROBES, ids=IDS)
def test_a_whole_site_holds_no_trace_of_the_probe_and_passes_the_scan(probe_id, probe):
    files, privacy = _site(probe)
    for name, data in files.items():
        assert not _leaks(data.decode("utf-8")), (probe_id, probe, name)
    assert scan.violations(dict(files), privacy=privacy) == []


# ---------------------------------------------------------------------------
# R6-B1 and R6-B2: the inputs that were quadratic, at 200,000 characters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "1" + ",111" * 50_000 + " credits",
        "\u300c/a" * 66_000,
        "\u300c/a " * 50_000,
        "\u300e/a " * 50_000,
        "\u300cC:/a " * 33_000,
    ],
    ids=["comma-groups", "corner-a", "corner-a-space", "white-corner", "corner-drive"],
)
def test_the_round_6_redos_inputs_are_linear(text):
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        redact(text, STRICT)
        scan.violations({"map-1.html": ("<p>" + text + "</p>").encode("utf-8")}, privacy=STRICT)
        best = min(best, time.perf_counter() - start)
    assert best < 20, best


# ---------------------------------------------------------------------------
# R6-M6: the root location cannot come out as a slash
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("location", ["/", "//", "///", "/\x0c", "/\u200b", "/\u034f", "/\ufe0f", "///\u200b", " / ", "\\", "/\t"])
def test_the_root_location_is_always_path(location):
    d = golden_drill_dict()
    source = drill_source(d)
    source = dataclasses.replace(source, source=dataclasses.replace(source.source, location=location))
    files = build.build_site(SitePlan(title="T", drills=(source,), privacy=fixture_privacy(d))).files
    (entry,) = json.loads(files["rr-site.json"])["sources"]
    assert entry["location"] == "<path>"
    how = files["how.html"].decode("utf-8")
    assert "--drill &#x27;/" not in how and "--drill '/" not in how


# ---------------------------------------------------------------------------
# R6-M7: the colour scan fails closed for every attribute but aria-label, title and alt
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        '<svg><path stroke="#ff0000" d="M0 0"/></svg>',
        '<svg><rect stroke="rgb(255, 0, 0)"/></svg>',
        '<body text="#ff0000">x</body>',
        '<body link="#00ff00">x</body>',
        '<body alink="#0000ff">x</body>',
        '<body vlink="#112233">x</body>',
        '<meta name="theme-color" content="#ff0000">',
        '<meta name="theme-color" content="red">',
        '<svg><animate attributeName="fill" from="#ff0000"/></svg>',
        '<svg><animate attributeName="fill" to="#00ff00"/></svg>',
        '<svg><animate attributeName="fill" values="#111;#222"/></svg>',
        '<svg><animate attributeName="fill" values="red;blue"/></svg>',
        '<input autofill="#106;">',
        '<p class="x" lang="#abc">t</p>',
    ],
)
def test_the_colour_scan_fails_closed(snippet):
    found = {v.construct for v in scan.violations({"x.html": snippet.encode("utf-8")}, privacy=STRICT)}
    assert "colour literal" in found


@pytest.mark.parametrize("attribute", ["aria-label", "title", "alt"])
def test_the_three_text_attributes_may_hold_a_hash(attribute):
    snippet = f'<p {attribute}="see #106; and #abc">t</p>'
    found = {v.construct for v in scan.violations({"x.html": snippet.encode("utf-8")}, privacy=STRICT)}
    assert "colour literal" not in found


def test_the_open_record_of_conftest_is_not_in_force_for_these_probes():
    # The probes above pass their own record; a bare redact under the record in force must not be
    # what makes them pass.
    assert redact("zqx", STRICT) == "<redacted>"
    with allow.using(STRICT):
        assert redact("zqx") == "<redacted>"
