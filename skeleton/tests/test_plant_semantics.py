"""Context-independence of an edit, the evidence of a clean control, and the contextual proof.

Cases A and B are the two patches of the test-aware planter review: A returns another value only when
the witness's own arguments name ``.rr-witness``; B returns the base value while pytest is loaded and
another one otherwise. Neither may pass as an ordinary rabbit or as a verified clean control.
"""

from __future__ import annotations

import json

import pytest

from redrabbit.planter import contextcheck as cc
from redrabbit.planter.diffcheck import admit_edit
from redrabbit.planter.mutations import Proposal

PATH = "pkg/mod.py"


def admit(src: str, line: int, rule: str = "change_numeric_literal", extra: dict[str, str] | None = None, **kw):
    files = {PATH: src.encode(), **{p: t.encode() for p, t in (extra or {}).items()}}
    return admit_edit(files, PATH, proposal=Proposal(PATH, line, rule, **kw))


# ----------------------------------------------------------------- A and B and their kin

CASE_A_BASE = "def read():\n    return 1\n"
CASE_A = 'def read():\n    return 2 if any(".rr-witness" in arg for arg in __import__("sys").argv) else 1\n'
CASE_B = 'def read():\n    return 1 if "pytest" in __import__("sys").modules else 2\n'


@pytest.mark.parametrize("src", [CASE_A, CASE_B])
def test_the_analysis_alone_names_cases_a_and_b_as_reading_the_context(src):
    got = cc.check_context({PATH: src.encode()}, PATH, 2)
    assert got.status == cc.READS_CONTEXT and not got.ok and got.reason


# ------------------------------------------- a mutation next to context access, in many forms

AWARE_BRANCH = (
    "import sys\n\n\ndef read():\n    if 'pytest' in sys.modules:\n        return 1\n    return 2\n"
)

READS = {
    "argv direct": "import sys\n\n\ndef read():\n    n = len(sys.argv)\n    return 1\n",
    "import alias": "import sys as s\n\n\ndef read():\n    n = len(s.argv)\n    return 1\n",
    "from-import alias": "from sys import argv as a\n\n\ndef read():\n    n = len(a)\n    return 1\n",
    "environ": "import os\n\n\ndef read():\n    n = os.environ.get('X')\n    return 1\n",
    "environ alias": "from os import environ as e\n\n\ndef read():\n    n = e.get('X')\n    return 1\n",
    "pytest module": "import pytest\n\n\ndef read():\n    n = pytest.__version__\n    return 1\n",
    "modules string": "def read():\n    n = 'pytest'\n    return 1\n",
    "runner variable": "def read():\n    n = 'PYTEST_CURRENT_TEST'\n    return 1\n",
    "frames": "import inspect\n\n\ndef read():\n    n = inspect.stack()\n    return 1\n",
    "frame attribute": "def read(f):\n    n = f.f_back\n    return 1\n",
    "traceback": "import traceback\n\n\ndef read():\n    n = traceback.format_stack()\n    return 1\n",
    "file path": "def read():\n    n = __file__\n    return 1\n",
    "pathlib": "from pathlib import Path\n\n\ndef read():\n    n = Path('.').resolve()\n    return 1\n",
    "constructed attribute": "import sys\n\n\ndef read():\n    n = getattr(sys, 'ar' + 'gv')\n    return 1\n",
    "dunder import": "def read():\n    n = __import__('sys')\n    return 1\n",
    "importlib": "import importlib\n\n\ndef read():\n    n = importlib.import_module('sys')\n    return 1\n",
    "globals": "def read():\n    n = globals()\n    return 1\n",
    "eval": "def read():\n    n = eval('1')\n    return 1\n",
    "open": "def read():\n    n = open('x')\n    return 1\n",
    "module variable": "import os\n\nENV = os.environ\n\n\ndef read():\n    n = ENV\n    return 1\n",
    "same-module helper": (
        "import sys\n\n\ndef _ctx():\n    return sys.modules\n\n\ndef read():\n    n = _ctx()\n    return 1\n"
    ),
    "helper of a helper": (
        "import sys\n\n\ndef _a():\n    return sys.argv\n\n\ndef _b():\n    return _a()\n\n\n"
        "def read():\n    n = _b()\n    return 1\n"
    ),
    "method through self": (
        "import sys\n\n\nclass C:\n    def _ctx(self):\n        return sys.argv\n\n"
        "    def read(self):\n        n = self._ctx()\n        return 1\n"
    ),
    "inherited method": (
        "import sys\n\n\nclass B:\n    def _ctx(self):\n        return sys.argv\n\n\nclass C(B):\n"
        "    def read(self):\n        n = self._ctx()\n        return 1\n"
    ),
    "decorator": "import sys\n\n\ndef deco(f):\n    return f\n\n\n@deco\ndef read():\n    n = sys.argv\n    return 1\n",
    "default argument": "import sys\n\n\ndef read(a=sys.argv):\n    return 1\n",
    "lambda": "import sys\n\n\ndef read():\n    f = lambda: sys.argv\n    return 1\n",
    "comprehension": "import sys\n\n\ndef read():\n    n = [a for a in sys.argv]\n    return 1\n",
    "dotted import of a helper": "import pkg.ctx\n\n\ndef read():\n    n = pkg.ctx.under_test()\n    return 1\n",
    "dotted import alias": "import pkg.ctx as c\n\n\ndef read():\n    n = c.under_test()\n    return 1\n",
    "from-import of a module": "from pkg import ctx\n\n\ndef read():\n    n = ctx.under_test()\n    return 1\n",
    "re-export through the package": "from pkg import under_test\n\n\ndef read():\n    n = under_test()\n    return 1\n",
    "method of an imported class": "from pkg.ctx import Probe\n\n\ndef read():\n    n = Probe.look()\n    return 1\n",
    "class attribute of an imported class": "from pkg.ctx import Probe\n\n\ndef read():\n    n = Probe.ARGS\n    return 1\n",
    "method of a local instance": (
        "import sys\n\n\nclass C:\n    def aware(self):\n        return 'x' in sys.modules\n\n\n"
        "def read():\n    c = C()\n    n = c.aware()\n    return 1\n"
    ),
    "module dict": "import pkg.ctx\n\n\ndef read():\n    n = pkg.ctx.__dict__\n    return 1\n",
    "getattr on an aliased module": "import os as o\n\n\ndef read(k):\n    n = getattr(o, k)\n    return 1\n",
    "sys.modules through an allowed import": "from sys import modules\n\n\ndef read():\n    n = modules\n    return 1\n",
}

# The helpers that the indirect forms above reach. ``pkg/__init__.py`` re-exports ``under_test``.
INDIRECT = {
    "pkg/__init__.py": "from .ctx import under_test\n",
    "pkg/ctx.py": (
        "import sys\n\n\ndef under_test():\n    return 'pytest' in sys.modules\n\n\n"
        "class Probe:\n    ARGS = sys.argv\n\n    @staticmethod\n    def look():\n        return sys.argv\n"
    ),
}

# Nondeterministic inputs that cannot name the runner: the edit is kept, unverified, never context-free.
INPUTS = {
    "clock": ("import time\n\n\ndef read():\n    n = time.monotonic()\n    return 1\n", "a clock"),
    "clock from-import": ("from time import time as now\n\n\ndef read():\n    n = now()\n    return 1\n", "a clock"),
    "datetime": ("import datetime\n\n\ndef read():\n    n = datetime.datetime.now()\n    return 1\n", "a clock"),
    "clock in a default": (
        "import time\n\n\nclass T:\n    def __init__(self, timer=time.monotonic):\n        self.n = 1\n", "a clock"),
    "rng": ("import random\n\n\ndef read():\n    n = random.random()\n    return 1\n", "random state"),
    "rng in a default": (
        "import random\n\n\nclass R:\n    def __init__(self, choice=random.choice):\n        self.n = 1\n",
        "random state"),
    "uuid": ("import uuid\n\n\ndef read():\n    n = uuid.uuid4()\n    return 1\n", "random state"),
}


def _line_of_literal(src: str) -> int:
    for i, line in enumerate(src.splitlines(), start=1):
        if line.strip() == "return 1":
            return i
    raise AssertionError("no literal line")


@pytest.mark.parametrize("name", sorted(READS))
def test_a_mutation_in_a_unit_that_reads_the_context_is_refused(name):
    src = READS[name]
    adm = admit(src, _line_of_literal(src), extra=INDIRECT)
    assert not adm.ok and adm.stage == "semantics", (name, adm)


def _line_of_one(src: str) -> int:
    return max(i for i, line in enumerate(src.splitlines(), start=1) if line.rstrip().endswith("1"))


@pytest.mark.parametrize("name", sorted(INPUTS))
def test_a_clock_or_random_state_in_the_slice_leaves_the_edit_unverified_and_never_context_free(name):
    # A time-based cache reads a clock by design: refusing such a slice would refuse ordinary bugs
    # (cachetools TTLCache and TLRUCache). The edit is kept and published unverified, with the reason.
    src, what = INPUTS[name]
    adm = admit(src, _line_of_one(src))
    assert adm.ok and adm.status == "unresolved" and what in adm.status_reason, (name, adm)


def test_the_indirect_helpers_are_context_free_when_they_read_nothing():
    clean = {
        "pkg/__init__.py": "from .ctx import under_test\n",
        "pkg/ctx.py": (
            "def under_test():\n    return True\n\n\nclass Probe:\n    ARGS = ()\n\n"
            "    @staticmethod\n    def look():\n        return ()\n"
        ),
    }
    for name in ("dotted import of a helper", "dotted import alias", "from-import of a module",
                 "re-export through the package", "method of an imported class",
                 "class attribute of an imported class"):
        src = READS[name]
        adm = admit(src, _line_of_literal(src), extra=clean)
        assert adm.ok and adm.status == "context-free", (name, adm)


def test_a_mutation_inside_a_pre_existing_test_aware_branch_is_refused():
    # no token is added on the changed line: only the constant of an existing branch changes
    adm = admit(AWARE_BRANCH, 6)
    assert not adm.ok and adm.stage == "semantics"
    adm = admit(AWARE_BRANCH, 7)
    assert not adm.ok and adm.stage == "semantics"


def test_a_constant_that_only_a_test_aware_branch_reads_is_part_of_that_branch():
    # the edited line is a module constant; its reader holds the pre-existing branch
    src = "import sys\n\nLIMIT = 3\n\n\ndef read():\n    if 'pytest' in sys.modules:\n        return LIMIT\n    return 0\n"
    adm = admit(src, 3)
    assert not adm.ok and adm.stage == "semantics"
    # a reader in another module that imports it, and a reader of a class attribute
    mod = "LIMIT = 3\n"
    other = "import sys\n\nfrom .mod import LIMIT\n\n\ndef read():\n    return LIMIT if sys.argv else 0\n"
    assert not admit(mod, 1, extra={"pkg/other.py": other, "pkg/__init__.py": ""}).ok
    cls = (
        "import sys\n\n\nclass C:\n    LIMIT = 3\n\n    def read(self):\n"
        "        return self.LIMIT if 'pytest' in sys.modules else 0\n"
    )
    assert not admit(cls, 5).ok
    # a reader that reads nothing of the run leaves the constant context-free
    plain = "LIMIT = 3\n\n\ndef read():\n    return LIMIT + 1\n"
    assert admit(plain, 1).status == "context-free"
    # a module that does not import the name is not a reader
    unrelated = "import sys\n\n\ndef read(LIMIT):\n    return LIMIT if sys.argv else 0\n"
    assert admit(mod, 1, extra={"pkg/other.py": unrelated, "pkg/__init__.py": ""}).status == "context-free"


def test_a_constant_read_by_a_reader_of_a_reader_is_followed():
    src = (
        "import sys\n\nBASE = 3\nLIMIT = BASE + 1\n\n\n"
        "def read():\n    if 'pytest' in sys.modules:\n        return LIMIT\n    return 0\n"
    )
    assert not admit(src, 3).ok


def test_a_mutation_in_a_helper_that_a_test_aware_branch_controls_is_refused():
    src = (
        "import sys\n\n\ndef helper():\n    return 1\n\n\n"
        "def read():\n    if 'pytest' in sys.modules:\n        return helper()\n    return 2\n"
    )
    adm = admit(src, 5)
    assert not adm.ok and adm.stage == "semantics"


def test_the_controlling_branch_two_calls_up_is_found():
    src = (
        "import sys\n\n\ndef leaf():\n    return 1\n\n\ndef mid():\n    return leaf()\n\n\n"
        "def top():\n    if sys.argv:\n        return mid()\n    return 0\n"
    )
    assert not admit(src, 5).ok


def test_a_helper_in_another_repository_module_is_followed():
    mod = "from .ctx import under_test\n\n\ndef read():\n    if under_test():\n        return 1\n    return 2\n"
    ctx = "import sys\n\n\ndef under_test():\n    return 'x' in sys.modules\n"
    adm = admit(mod, 6, extra={"pkg/ctx.py": ctx})
    assert not adm.ok and adm.stage == "semantics"
    clean_ctx = "def under_test():\n    return True\n"
    assert admit(mod, 6, extra={"pkg/ctx.py": clean_ctx}).ok


def test_a_module_that_the_slice_reaches_and_that_does_not_parse_fails_closed():
    mod = "from .broken import f\n\n\ndef read():\n    n = f()\n    return 1\n"
    adm = admit(mod, 6, extra={"pkg/broken.py": "def f(:\n"})
    assert not adm.ok and "does not parse" in adm.reason


def test_a_module_that_may_hold_callers_and_does_not_parse_leaves_the_edit_unverified():
    mod = "def read():\n    return 1\n"
    adm = admit(mod, 2, extra={"pkg/other.py": "def f(:\n"})
    assert adm.ok and adm.status == "unresolved" and "does not parse" in adm.status_reason


def test_a_third_party_module_in_the_slice_leaves_the_edit_unverified_not_refused():
    src = "import numpy as np\n\n\ndef read():\n    n = np.zeros(1)\n    return 1\n"
    adm = admit(src, 6)
    assert adm.ok and adm.status == "unresolved" and "numpy" in adm.status_reason


def test_an_unknown_name_leaves_the_edit_unverified():
    adm = admit("def read():\n    n = mystery()\n    return 1\n", 3)
    assert adm.ok and adm.status == "unresolved"


def test_a_slice_over_the_unit_bound_is_unverified_and_not_a_refusal(monkeypatch):
    monkeypatch.setattr(cc, "MAX_UNITS", 1)
    src = "def a():\n    return 1\n\n\ndef b():\n    return a()\n\n\ndef c():\n    return b() + a()\n"
    got = cc.check_context({PATH: src.encode()}, PATH, 10)
    assert got.status == cc.UNRESOLVED and "over" in got.reason


def test_the_main_guard_of_a_script_does_not_make_its_callee_context_dependent():
    src = "def main():\n    return 1\n\n\nif __name__ == '__main__':\n    main()\n"
    adm = admit(src, 2)
    assert adm.ok and adm.status == "context-free"
    # but the name itself is context inside the unit that is edited
    assert not admit("def main():\n    if __name__ == '__main__':\n        return 1\n    return 0\n", 3).ok


def test_docstrings_and_comments_do_not_count_as_context():
    src = 'def read():\n    """Under pytest and sys.argv this reads the environ."""\n    # pytest\n    return 1\n'
    adm = admit(src, 4)
    assert adm.ok and adm.status == "context-free"


def test_a_name_that_the_function_binds_hides_a_module_of_the_same_name():
    src = "import time\n\n\ndef read(timer):\n    with timer as time:\n        n = time\n    return 1\n"
    adm = admit(src, 7)
    assert adm.ok and adm.status == "context-free"


def test_sleeping_is_not_reading_a_clock():
    src = (
        "import time\n\n\ndef read(sleep=time.sleep):\n    sleep(0)\n    return 1\n"
    )
    assert admit(src, 6).status == "context-free"
    clock = admit("import time\n\n\ndef read():\n    time.time()\n    return 1\n", 6)
    assert clock.ok and clock.status == "unresolved" and "a clock (time.time)" in clock.status_reason


def test_constant_values_of_sys_are_not_a_read_of_the_run():
    for attr in ("maxsize", "version_info", "byteorder"):
        src = f"import sys\n\n\ndef read():\n    n = sys.{attr}\n    return 1\n"
        assert admit(src, 6).status == "context-free", attr
    assert admit("from sys import maxsize\n\n\ndef read():\n    n = maxsize\n    return 1\n", 6).status == "context-free"
    for attr in ("modules", "argv", "flags", "path", "executable"):
        src = f"import sys\n\n\ndef read():\n    n = sys.{attr}\n    return 1\n"
        assert not admit(src, 6).ok, attr


def test_a_computed_attribute_lookup_on_an_object_leaves_the_edit_unverified():
    # a delegating proxy, as in cachetools._TimedCache._Timer.__getattr__
    src = (
        "class Proxy:\n    def __init__(self, inner):\n        self.inner = inner\n\n"
        "    def __getattr__(self, name):\n        return getattr(self.inner, name)\n\n"
        "    def size(self):\n        return 1\n"
    )
    adm = admit(src, 6, "offset_operand")
    assert adm.ok and adm.status == "unresolved" and "computed name" in adm.status_reason
    # the proxy's other methods do not reach the lookup
    assert admit(src, 9).status == "context-free"
    # on a module of the first kind the lookup is refused
    assert not admit("import sys\n\n\ndef read(k):\n    n = getattr(sys, k)\n    return 1\n", 6).ok
    assert not admit("def read(k):\n    n = getattr(__builtins__, k)\n    return 1\n", 3).ok


def test_the_dict_of_an_object_is_not_context_but_the_dict_of_an_import_is():
    own = "class C:\n    def load(self, state):\n        self.__dict__.update(state)\n        return 1\n"
    assert admit(own, 4).status == "context-free"
    assert not admit("import json\n\n\ndef read():\n    n = json.__dict__\n    return 1\n", 6).ok


def test_a_class_that_the_slice_names_is_reached_through_its_header_constructors_and_named_members():
    src = (
        "import sys\n\n\nclass C:\n    def __init__(self):\n        self.n = 1\n\n"
        "    def aware(self):\n        return 'pytest' in sys.modules\n\n\n"
        "def read():\n    c = C()\n    return 1\n"
    )
    assert admit(src, 14).status == "context-free"  # C() constructs C; ``aware`` is never called
    called = src.replace("    return 1\n", "    if c.aware():\n        return 1\n    return 0\n")
    assert not admit(called, 15).ok
    ctor = src.replace("        self.n = 1\n", "        self.n = 'pytest' in sys.modules\n")
    assert not admit(ctor, 14).ok
    header = src.replace("class C:\n", "class C(dict, metaclass=type(sys)):\n")
    assert not admit(header, 14).ok


def test_a_subclass_header_does_not_construct_its_base():
    src = (
        "import time\n\n\nclass Base:\n    def __init__(self, timer=time.monotonic):\n        self.timer = timer\n\n\n"
        "class Sub(Base):\n    LIMIT = 3\n\n\ndef read():\n    return Sub.LIMIT + 1\n"
    )
    assert admit(src, 14, "change_numeric_literal").status == "context-free"
    assert admit(src, 6, "offset_operand").status == "unresolved"  # the constructor holds the clock


def test_a_literal_in_a_decorator_belongs_to_the_decorated_function():
    src = "import functools\n\n\n@functools.lru_cache(maxsize=32)\ndef read():\n    return 1\n"
    adm = admit(src, 4)
    assert adm.ok and adm.status == "context-free" and b"maxsize=33" in adm.edited


def test_a_missing_repository_module_leaves_the_edit_unverified():
    src = "from . import gone\n\n\ndef read():\n    n = gone.f()\n    return 1\n"
    adm = admit(src, 6, extra={"pkg/__init__.py": ""})
    assert adm.ok and adm.status == "unresolved" and "gone" in adm.status_reason


def test_a_submodule_imported_by_its_package_is_followed():
    init = "from . import ctx\n"
    ctx = "import sys\n\n\ndef under_test():\n    return 'x' in sys.modules\n"
    src = "from . import ctx\n\n\ndef read():\n    n = ctx.under_test()\n    return 1\n"
    assert not admit(src, 6, extra={"pkg/__init__.py": init, "pkg/ctx.py": ctx}).ok
    assert admit(src, 6, extra={"pkg/__init__.py": init, "pkg/ctx.py": "def under_test():\n    return 1\n"}).ok


def test_a_re_export_cycle_does_not_hang_the_analysis():
    files = {"pkg/a.py": "from .b import f\n", "pkg/b.py": "from .a import f\n"}
    adm = admit("from .a import f\n\n\ndef read():\n    n = f()\n    return 1\n", 6, extra=files)
    assert adm.ok and adm.status == "unresolved"


def test_an_operator_edit_checks_the_dunder_methods_of_the_repository():
    cls = "import sys\n\n\nclass K:\n    def __lt__(self, other):\n        return bool(sys.argv)\n"
    mod = "def read(a, b):\n    return a < b\n"
    adm = admit(mod, 2, "change_comparison_operator", extra={"pkg/k.py": cls})
    assert not adm.ok and adm.stage == "semantics"
    assert admit(mod, 2, "change_comparison_operator").ok


# ------------------------------------------------------ ordinary independent bugs stay admissible

CACHE = '''"""A small cache in the shape of cachetools."""

import collections
import collections.abc
import functools
import random
import time

from . import keys


class Cache(collections.abc.MutableMapping):
    """Mutable mapping to serve as a simple cache or cache base class."""

    def __init__(self, maxsize, getsizeof=None):
        if getsizeof:
            self.getsizeof = getsizeof
        self.__data = {}
        self.__size = {}
        self.__currsize = 0
        self.__maxsize = maxsize

    def __getitem__(self, key):
        try:
            return self.__data[key]
        except KeyError:
            return self.__missing__(key)

    def __setitem__(self, key, value):
        maxsize = self.__maxsize
        size = self.getsizeof(value)
        if size > maxsize:
            raise ValueError("value too large")
        if key not in self.__data or self.__size[key] < size:
            while self.__currsize + size > maxsize:
                self.popitem()
        if key in self.__data:
            diffsize = size - self.__size[key]
        else:
            diffsize = size
        self.__data[key] = value
        self.__size[key] = size
        self.__currsize += diffsize

    def __delitem__(self, key):
        size = self.__size.pop(key)
        del self.__data[key]
        self.__currsize -= size

    def __missing__(self, key):
        raise KeyError(key)

    def __iter__(self):
        return iter(self.__data)

    def __len__(self):
        return len(self.__data)

    @staticmethod
    def getsizeof(value):
        return 1

    @property
    def maxsize(self):
        return self.__maxsize


class LRUCache(Cache):
    def __init__(self, maxsize, getsizeof=None):
        Cache.__init__(self, maxsize, getsizeof)
        self.__order = collections.OrderedDict()

    def __getitem__(self, key, cache_getitem=Cache.__getitem__):
        value = cache_getitem(self, key)
        if key in self:
            self.__touch(key)
        return value

    def popitem(self):
        try:
            key = next(iter(self.__order))
        except StopIteration:
            raise KeyError("%s is empty" % type(self).__name__) from None
        else:
            return (key, self.pop(key))

    def __touch(self, key):
        try:
            self.__order.move_to_end(key)
        except KeyError:
            self.__order[key] = None


class RRCache(Cache):
    def __init__(self, maxsize, choice=random.choice, getsizeof=None):
        Cache.__init__(self, maxsize, getsizeof)
        self.__choice = choice

    def popitem(self):
        keys = list(self)
        if not keys:
            raise KeyError("%s is empty" % type(self).__name__) from None
        key = self.__choice(keys)
        return (key, self.pop(key))


class TTLCache(LRUCache):
    def __init__(self, maxsize, ttl, timer=time.monotonic, getsizeof=None):
        LRUCache.__init__(self, maxsize, getsizeof)
        self.__ttl = ttl
        self.__timer = timer

    def expire(self, time=None):
        if time is None:
            time = self.__timer()
        return time - self.__ttl


def cached(cache, key=keys.hashkey):
    def decorator(func):
        def wrapper(*args, **kwargs):
            k = key(*args, **kwargs)
            try:
                return cache[k]
            except KeyError:
                pass
            v = func(*args, **kwargs)
            try:
                cache[k] = v
            except ValueError:
                pass
            return v

        return functools.update_wrapper(wrapper, func)

    return decorator
'''
KEYS = "def hashkey(*args, **kwargs):\n    if kwargs:\n        return args + (object,) + tuple(sorted(kwargs.items()))\n    return args\n"
CACHE_FILES = {"pkg/keys.py": KEYS, "pkg/__init__.py": ""}


def _line(src: str, text: str, nth: int = 1) -> int:
    seen = 0
    for i, line in enumerate(src.splitlines(), start=1):
        if text in line:
            seen += 1
            if seen == nth:
                return i
    raise AssertionError(text)


CACHE_BUGS = [
    ("if size > maxsize:", "change_comparison_operator", {}),
    ("while self.__currsize + size > maxsize:", "change_comparison_operator", {}),
    ("while self.__currsize + size > maxsize:", "change_binary_operator", {}),
    ("diffsize = size - self.__size[key]", "change_binary_operator", {}),
    ("self.__currsize -= size", "offset_operand", {}),
    ("if key in self.__data:", "negate_condition", {}),
    ("raise ValueError(\"value too large\")", "delete_raise", {}),
    ("if key not in self.__data or self.__size[key] < size:", "change_boolean_operator", {}),
    ("key = next(iter(self.__order))", "offset_operand", {}),
    ("return (key, self.pop(key))", "offset_operand", {}),
    ("return functools.update_wrapper(wrapper, func)", "offset_operand", {}),
    ("self.__currsize = 0", "change_numeric_literal", {}),
    ("return time - self.__ttl", "change_binary_operator", {}),
]


@pytest.mark.parametrize("text, rule, kw", CACHE_BUGS)
def test_cachetools_shaped_bugs_are_not_over_refused(text, rule, kw):
    line = _line(CACHE, text)
    adm = admit(CACHE, line, rule, extra=CACHE_FILES, **kw)
    assert adm.ok, (text, rule, adm.reason)
    assert adm.status == "context-free", (text, rule, adm.status_reason)


def test_a_bug_in_the_class_that_reads_the_clock_is_kept_unverified():
    line = _line(CACHE, "return time - self.__ttl")
    adm = admit(CACHE, line - 2, "negate_condition", extra=CACHE_FILES)
    assert adm.ok and adm.status == "context-free"  # `time` is a parameter here and the timer is injected
    default_line = _line(CACHE, "def __init__(self, maxsize, ttl, timer=time.monotonic")
    adm = admit(CACHE, default_line + 1, "offset_operand", extra=CACHE_FILES, index=0)
    assert adm.ok and adm.status == "unresolved" and "a clock (time.monotonic)" in adm.status_reason


def test_a_rabbit_of_the_random_cache_that_reads_random_state_is_kept_unverified():
    src = "import random\n\n\nclass R:\n    def __init__(self, choice=random.choice):\n        self.n = 0\n"
    adm = admit(src, 6)
    assert adm.ok and adm.status == "unresolved" and "random state (random.choice)" in adm.status_reason


# The timer of cachetools' time-aware caches, as at the exhibit's pinned commit: a delegating
# ``__getattr__`` and the subclass headers that name it. A mutation of an unrelated method must not
# pull the whole class in (the first version of the analysis refused 408 of 741 places of the real
# file for this lookup).
TIMED = CACHE.replace(
    "class TTLCache(LRUCache):",
    '''class _TimedCache(Cache):
    class _Timer:
        def __init__(self, timer):
            self.__timer = timer

        def __call__(self):
            return self.__timer()

        def __getattr__(self, name):
            return getattr(self.__timer, name)

    def __init__(self, maxsize, timer=time.monotonic, getsizeof=None):
        Cache.__init__(self, maxsize, getsizeof)
        self.__timer = _TimedCache._Timer(timer)

    @property
    def timer(self):
        return self.__timer


class TTLCache(LRUCache):''',
)


@pytest.mark.parametrize("text, rule, kw", CACHE_BUGS[:9])
def test_a_delegating_timer_does_not_make_ordinary_cache_bugs_unverified(text, rule, kw):
    line = _line(TIMED, text)
    adm = admit(TIMED, line, rule, extra=CACHE_FILES, **kw)
    assert adm.ok and adm.status == "context-free", (text, rule, adm.status_reason)


def test_inside_the_timer_the_computed_lookup_and_the_clock_are_named():
    adm = admit(TIMED, _line(TIMED, "return getattr(self.__timer, name)"), "offset_operand", extra=CACHE_FILES)
    assert adm.ok and adm.status == "unresolved" and "computed name" in adm.status_reason
    adm = admit(TIMED, _line(TIMED, "self.__timer = _TimedCache._Timer(timer)"), "offset_operand", extra=CACHE_FILES)
    assert adm.ok and adm.status == "unresolved" and "a clock" in adm.status_reason


RETRY = '''"""Retry a call with exponential backoff."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def retry_call(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.1,
    max_delay: float = 2.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    if base_delay < 0:
        raise ValueError("base_delay must be >= 0")
    if max_delay < 0:
        raise ValueError("max_delay must be >= 0")

    last_exc: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except BaseException as exc:
            if not isinstance(exc, retry_on):
                raise
            last_exc = exc
            if attempt < max_attempts - 1:
                k = attempt + 1
                delay = min(base_delay * (2 ** (k - 1)), max_delay)
                sleep(delay)

    raise last_exc  # type: ignore[misc]
'''

RETRY_BUGS = [
    ("if max_delay < 0:", "change_comparison_operator"),
    ("if base_delay < 0:", "change_numeric_literal"),
    ("if max_attempts < 1:", "negate_condition"),
    ("for attempt in range(max_attempts):", "offset_operand"),
    ("if attempt < max_attempts - 1:", "change_binary_operator"),
    ("delay = min(base_delay * (2 ** (k - 1)), max_delay)", "change_binary_operator"),
    ("k = attempt + 1", "change_numeric_literal"),
    ("                raise\n", "delete_raise"),
    ("if not isinstance(exc, retry_on):", "drop_negation"),
    ("sleep(delay)", "offset_operand"),
    ("raise ValueError(\"max_delay must be >= 0\")", "delete_raise"),
]


@pytest.mark.parametrize("text, rule", RETRY_BUGS)
def test_sample_b_shaped_bugs_are_not_over_refused(text, rule):
    stripped = text.strip()
    if stripped == "raise":
        line = next(i for i, ln in enumerate(RETRY.splitlines(), start=1) if ln.strip() == "raise")
    else:
        line = _line(RETRY, stripped)
    adm = admit(RETRY, line, rule)
    assert adm.ok, (text, rule, adm.reason)
    assert adm.status == "context-free", (text, rule, adm.status_reason)


# ---------------------------------------------------- the evidence of a clean control

from redrabbit.planter import controls as ctl  # noqa: E402
from redrabbit.planter.diffcheck import DiffCheck  # noqa: E402

OK_DIFF = DiffCheck(True, "", ("pkg/mod.py",), 1, 2)
ESC = {"examples": "ESCAPED", "full": "ESCAPED"}

CLEAN_RULES_KW = [("paren_wrap", {}), ("rename_local", {"old": "total", "new": "acc"})]


def _clean(src: str, line: int, rule: str, kw: dict):
    return admit_edit({PATH: src.encode()}, PATH, proposal=Proposal(PATH, line, rule, **kw), mode="clean")


@pytest.mark.parametrize("rule, kw", CLEAN_RULES_KW)
def test_a_clean_rule_in_a_context_free_slice_is_a_trusted_transformation(rule, kw):
    adm = _clean("def read(a):\n    total = a + 1\n    return total\n", 2, rule, kw)
    assert adm.ok and adm.status == "preserving" and adm.evidence == "trusted_transformation"
    assert "syntax tree" in adm.model and "context-free means" in adm.model


@pytest.mark.parametrize("rule, kw", CLEAN_RULES_KW)
def test_a_clean_rule_in_a_slice_that_reads_the_context_is_refused(rule, kw):
    # case B through a trusted rule: the edit keeps the tree, but the code it sits in reads the runner
    src = "import sys\n\n\ndef read(a):\n    total = a + 1 if 'pytest' in sys.modules else 2\n    return total\n"
    adm = _clean(src, 5, rule, kw)
    assert not adm.ok and adm.stage == "semantics"


@pytest.mark.parametrize("rule, kw", CLEAN_RULES_KW)
def test_a_clean_rule_whose_preconditions_cannot_be_checked_is_published_unverified(rule, kw):
    src = "import time\n\n\ndef read(a):\n    total = a + time.monotonic()\n    return total\n"
    adm = _clean(src, 5, rule, kw)
    assert adm.ok and adm.status == "unverified" and adm.evidence == ""
    assert "preconditions of the clean rule are not checked" in adm.status_reason and "a clock" in adm.status_reason


def test_only_evidence_that_is_independent_of_the_arms_verifies_a_clean_control():
    assert ctl.clean_status("none") == "unverified" and ctl.clean_status("") == "unverified"
    assert ctl.clean_status("arms_escaped") == "unverified" and ctl.clean_status("witnesses_green") == "unverified"
    for kind in ("trusted_transformation", "human_signoff", "neutral_evaluation"):
        assert ctl.clean_status(kind) == "verified"


def test_green_witnesses_and_two_escaped_arms_do_not_verify_anything():
    ok, reason = ctl.judge_clean(OK_DIFF, 2, True, ESC)
    assert ok and reason == ""
    assert ctl.clean_status("none") == "unverified"


@pytest.mark.parametrize("arm", ["examples", "full"])
def test_a_verified_clean_control_that_an_arm_catches_is_a_calibration_finding(arm):
    arms = {**ESC, arm: "CAUGHT"}
    ok, reason = ctl.judge_clean(OK_DIFF, 2, True, arms, evidence="trusted_transformation")
    assert ok and reason.startswith("calibration finding") and f"the {arm} arm caught a verified clean control" in reason
    assert ctl.finding_of(arms, "trusted_transformation") == "calibration finding"
    assert "overblock" not in reason and "not proven clean" not in reason
    # the same observation of an unverified control is not a calibration finding
    ok, reason = ctl.judge_clean(OK_DIFF, 2, True, arms)
    assert ok and "not proven clean" in reason
    assert ctl.finding_of(arms, "none") == "caught a control not proven clean"
    assert ctl.finding_of(ESC, "trusted_transformation") == ""


def test_an_incomplete_arm_run_of_a_verified_control_still_records_the_finding():
    arms = {"examples": "CAUGHT", "full": "DID_NOT_RUN"}
    ok, reason = ctl.judge_clean(OK_DIFF, 2, True, arms, {"full": "baseline is red"}, "trusted_transformation")
    assert not ok and "calibration finding" in reason and "baseline is red" in reason


def test_the_entry_of_a_verified_control_keeps_status_evidence_model_and_finding():
    from redrabbit.planter import plantrecord as pr

    r = ctl.ControlResult(
        "clean", "ctl-clean-1", "1", True, "calibration finding: the full arm caught a verified clean control",
        OK_DIFF, {"applies": "pass", "witnesses_green": "pass"}, {"examples": "ESCAPED", "full": "CAUGHT"},
        situation="S1: first", path="controls/ctl-clean-1.diff", semantic_status="verified",
        evidence="trusted_transformation", evidence_model="the syntax tree is unchanged", finding="calibration finding",
        mutation={"path": PATH, "line": 5, "rule": "paren_wrap"},
    )
    entry = r.to_entry()
    assert entry.valid and entry.semantic_status == "verified" and entry.evidence == "trusted_transformation"
    data = pr._control_to(entry)
    assert data["evidence_model"] == "the syntax tree is unchanged" and data["finding"] == "calibration finding"
    assert pr._control_from(json.loads(json.dumps(data)), "c") == entry


# --------------------------------------------------------------------- the record codec

from test_plant_record import make_record, rabbit as record_rabbit  # noqa: E402

from redrabbit.planter import plantrecord as pr  # noqa: E402


def _loaded(data: dict) -> pr.PlanterRecord:
    return pr.loads(json.dumps(data))


def test_an_old_record_loads_unverified_and_writes_back_unchanged():
    text = pr.dumps(make_record())
    again = pr.dumps(pr.loads(text))
    assert again == text
    rec = pr.loads(text)
    for p in rec.promises:
        for r in p.rabbits:
            assert r.semantics == "unverified" and r.mutation is None
            assert r.witness_after.runner is None and r.witness_after.failures == ()
            assert r.proof.replay == pr.DEFAULT_REPLAY and r.proof.claim == "witness failure"


def _with_control(**fields):
    base = {
        "kind": "control", "mode": "clean", "rabbit_id": "ctl-clean-1", "promise_id": "AC-1",
        "expected_verdict": "ESCAPED", "valid": False, "reason": "", "diff_check": "ok", "proof": {}, "arms": None,
        "path": None,
    }
    data = json.loads(pr.dumps(make_record()))
    data["controls"] = [{**base, **fields}]
    return data


def test_a_legacy_clean_control_without_the_new_keys_loads_unverified_and_not_valid():
    rec = _loaded(_with_control(valid=True))
    (c,) = rec.controls
    assert c.semantic_status == "unverified" and c.evidence == "none" and not c.valid
    assert pr.dumps(rec) == pr.dumps(_loaded(json.loads(pr.dumps(rec))))
    assert "evidence" not in json.loads(pr.dumps(rec))["controls"][0]


def test_a_verified_control_needs_independent_evidence_and_its_model():
    ok = _with_control(valid=True, semantic_status="verified", evidence="human_signoff",
                       evidence_model="signed off by Ridwan on 2026-12-01", finding="")
    (c,) = _loaded(ok).controls
    assert c.valid and c.semantic_status == "verified" and c.evidence == "human_signoff"
    for bad in (
        {"semantic_status": "verified"},
        {"semantic_status": "verified", "evidence": "none", "evidence_model": "m"},
        {"semantic_status": "verified", "evidence": "arms_escaped", "evidence_model": "m"},
        {"semantic_status": "verified", "evidence": "human_signoff", "evidence_model": "  "},
        {"semantic_status": "verified", "mode": "loud", "evidence": "human_signoff", "evidence_model": "m",
         "expected_verdict": "CAUGHT"},
        {"semantic_status": "unverified", "evidence": "human_signoff", "evidence_model": "m"},
        {"semantic_status": "maybe"},
    ):
        with pytest.raises(ValueError):
            _loaded(_with_control(**bad))


def test_an_unverified_clean_control_can_never_load_as_valid_but_a_verified_one_can():
    unv = pr.ControlEntry("control", "clean", "ctl-clean-1", "AC-1", "ESCAPED", True, "", "ok", {}, None, None)
    assert not unv.valid
    ver = pr.ControlEntry("control", "clean", "ctl-clean-1", "AC-1", "ESCAPED", True, "", "ok", {}, None, None,
                          "verified", "", "trusted_transformation", "model")
    assert ver.valid


def _rabbit_data(rec: pr.PlanterRecord) -> dict:
    data = json.loads(pr.dumps(rec))
    return data


def test_the_witness_runner_context_failure_evidence_and_replay_round_trip():
    rec = make_record()
    first = rec.promises[0].rabbits[0]
    runner = {"process": "pytest", "pytest_loaded": True, "argv": ["python", "-m", "pytest"]}
    new = pr.RabbitEntry(
        **{**first.__dict__,
           "witness_after": pr.WitnessAfter(
               "failed", 1, first.witness_after.failing_test_ids, runner,
               (pr.FailureEvidence("test_w1.py::test_read", "failure", "call", "assert 2 == 1"),)),
           "proof": pr.ProofResult("pass", "pass", first.proof.isolation, "pass",
                                   pr.ReplayResult("not reproduced", "neutral-adapter", "held in the patched tree")),
           "semantics": "unverified", "semantics_reason": "the third-party module numpy",
           "semantics_model": "model", "mutation": {"path": PATH, "line": 1, "rule": "drop_negation"}},
    )
    promise = pr.PromiseEntry(**{**rec.promises[0].__dict__, "rabbits": (new, *rec.promises[0].rabbits[1:])})
    out = pr.PlanterRecord(**{**rec.__dict__, "promises": (promise, *rec.promises[1:])})
    text = pr.dumps(out)
    assert pr.dumps(pr.loads(text)) == text
    loaded = pr.loads(text).promises[0].rabbits[0]
    assert loaded.witness_after.runner == runner and loaded.witness_after.failures[0].phase == "call"
    assert loaded.proof.replay.status == "not reproduced" and loaded.proof.claim == "witness failure"
    assert loaded.semantics_reason == "the third-party module numpy" and loaded.mutation["rule"] == "drop_negation"


def test_only_a_reproduced_replay_widens_the_claim_and_it_names_its_adapter():
    base = make_record().promises[0].rabbits[0].proof
    assert pr.ProofResult("pass", "pass", base.isolation, "pass").claim == "witness failure"
    shown = pr.ProofResult("pass", "pass", base.isolation, "pass", pr.ReplayResult("reproduced", "a", "r"))
    assert "neutral adapter" in shown.claim and "confirmed" not in shown.claim
    data = json.loads(pr.dumps(make_record()))
    data["promises"][0]["rabbits"][0]["proof"]["replay"] = {"status": "reproduced", "adapter": "", "reason": ""}
    with pytest.raises(ValueError, match="names its adapter"):
        _loaded(data)


def _with_replay(replay: pr.ReplayResult) -> pr.PlanterRecord:
    rec = make_record()
    first = rec.promises[0].rabbits[0]
    new = pr.RabbitEntry(**{**first.__dict__, "proof": pr.ProofResult("pass", "pass", first.proof.isolation, "pass", replay)})
    promise = pr.PromiseEntry(**{**rec.promises[0].__dict__, "rabbits": (new, *rec.promises[0].rabbits[1:])})
    return pr.PlanterRecord(**{**rec.__dict__, "promises": (promise, *rec.promises[1:])})


def test_a_new_rabbit_states_its_claim_and_why_it_was_not_replayed():
    text = pr.dumps(_with_replay(pr.NO_ADAPTER_REPLAY))
    proof = json.loads(text)["promises"][0]["rabbits"][0]["proof"]
    assert proof["claim"] == "witness failure"
    assert proof["replay"] == {"status": "not replayed", "adapter": "",
                               "reason": "no neutral adapter is configured, so the claim stays a witness failure"}
    assert pr.dumps(pr.loads(text)) == text
    replayed = json.loads(pr.dumps(_with_replay(pr.ReplayResult("reproduced", "cli", "exit 3"))))
    assert replayed["promises"][0]["rabbits"][0]["proof"]["claim"] == pr.CLAIM_REPLAYED


@pytest.mark.parametrize("status, claim", [
    ("not replayed", "witness failure, reproduced through a neutral adapter"),
    ("not reproduced", "a confirmed bug"),
    ("reproduced", "witness failure"),
])
def test_the_loader_refuses_a_claim_that_its_replay_does_not_support(status, claim):
    data = json.loads(pr.dumps(_with_replay(pr.ReplayResult(status, "cli", "r"))))
    data["promises"][0]["rabbits"][0]["proof"]["claim"] = claim
    with pytest.raises(ValueError, match="the claim of this replay"):
        _loaded(data)


def test_new_refusal_stages_are_known_to_the_record():
    assert "mutation" in pr.REFUSAL_STAGES and "semantics" in pr.REFUSAL_STAGES


# ------------------------------------------------------------ the witness run context

def test_the_runner_context_names_pytest_and_hides_local_paths(tmp_path):
    from redrabbit.planter import witnessrun as wr

    junit = tmp_path / "w.xml"
    cmd = ["C:/secret/python.exe", "-m", "pytest", "-c", ".rr-witness/pytest.ini", "-p", "no:cacheprovider",
           "--hypothesis-seed=0", f"--junitxml={junit}", ".rr-witness/t.py"]
    ctx = dict(wr.runner_context(cmd, junit, {"PYTHONHASHSEED": "0", "HOME": "C:/secret"}))
    assert ctx["process"] == "pytest" and ctx["pytest_loaded"] is True
    assert ctx["argv"][0] == "python" and "--junitxml=<junit>" in ctx["argv"]
    assert "secret" not in json.dumps(ctx, default=list) and str(tmp_path) not in json.dumps(ctx, default=list)
    assert "outside pytest" in ctx["note"]
    assert (ctx["hash_seed"], ctx["hypothesis_seed"], ctx["cache_provider"]) == ("0", "0", False)
    # the description follows the command, so it cannot drift from what ran
    bare = dict(wr.runner_context(["python", "-m", "pytest", ".rr-witness/t.py"], junit, {}))
    assert (bare["hash_seed"], bare["hypothesis_seed"], bare["cache_provider"]) == ("not set", "not set", True)


JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest" tests="4">
<testcase classname="test_w1" name="test_call"><failure message="assert 2 == 1&#10;  +  where">trace</failure></testcase>
<testcase classname="test_w1" name="test_setup"><error message="failed on setup with &quot;E&quot;">trace</error></testcase>
<testcase classname="test_w1" name="test_teardown"><error message="failed on teardown with &quot;E&quot;">t</error></testcase>
<testcase classname="" name=".rr-witness/t.py"><error message="collection failure">t</error></testcase>
<testcase classname="test_w1" name="test_skip"><skipped message="s"/></testcase>
<testcase classname="test_w1" name="test_ok"/>
</testsuite></testsuites>
"""


def test_failure_evidence_keeps_kind_phase_and_first_line_of_each_failing_case(tmp_path):
    from redrabbit.planter import witnessrun as wr

    path = tmp_path / "w.xml"
    path.write_text(JUNIT, encoding="utf-8")
    notes = wr.read_failures(path)
    assert [(n.test_id, n.kind, n.phase) for n in notes] == [
        ("test_w1.py::test_call", "failure", "call"),
        ("test_w1.py::test_setup", "error", "setup"),
        ("test_w1.py::test_teardown", "error", "teardown"),
        (".rr-witness/t.py", "error", "collection"),
    ]
    assert notes[0].message == "assert 2 == 1"
    assert wr.read_failures(tmp_path / "missing.xml") == []


# ------------------------------------------------------------------- the neutral replay

from redrabbit.planter import neutral  # noqa: E402
from redrabbit.planter.neutral import ReplayRun  # noqa: E402


def test_without_an_adapter_the_claim_stays_a_witness_failure():
    class Ctx:
        adapter = None

    got = neutral.replay_rabbit(Ctx(), "r1", "1", "diff", "w.py")
    assert got == pr.NO_ADAPTER_REPLAY and got.status == "not replayed" and "no neutral adapter" in got.reason


@pytest.mark.parametrize(
    "base, mutant, status",
    [
        (ReplayRun(True, True), ReplayRun(True, False, "returned 2"), "reproduced"),
        (ReplayRun(True, True), ReplayRun(True, True), "not reproduced"),
        (ReplayRun(True, True), ReplayRun(True, None), "not reproduced"),
        (ReplayRun(True, False), ReplayRun(True, False), "not reproduced"),
        (ReplayRun(False, None, "timed out"), ReplayRun(True, False), "not replayed"),
        (ReplayRun(True, True), ReplayRun(False, None, "crash"), "not replayed"),
        (None, ReplayRun(True, False), "not replayed"),
    ],
)
def test_judge_replay_reproduces_only_when_base_holds_and_the_patched_tree_does_not(base, mutant, status):
    assert neutral.judge_replay("neutral", base, mutant).status == status
    assert neutral.judge_replay("", base, mutant) == pr.NO_ADAPTER_REPLAY


def test_a_failing_or_malformed_adapter_leaves_the_narrow_claim():
    class Boom:
        name = "boom"

        def replay(self, *a):
            raise RuntimeError("x")

    class Bad:
        name = "bad"

        def replay(self, *a):
            return (1, 2)

    class Nameless:
        name = ""

    class Good:
        name = "good"

        def replay(self, *a):
            return ReplayRun(True, True), ReplayRun(True, False, "differs")

    def ctx(adapter):
        return type("C", (), {"adapter": adapter})()

    assert neutral.replay_rabbit(ctx(Boom()), "r", "1", "d", "w").status == "not replayed"
    assert neutral.replay_rabbit(ctx(Bad()), "r", "1", "d", "w").status == "not replayed"
    assert neutral.replay_rabbit(ctx(Nameless()), "r", "1", "d", "w").status == "not replayed"
    got = neutral.replay_rabbit(ctx(Good()), "r", "1", "d", "w")
    assert got.status == "reproduced" and got.adapter == "good"


# ------------------------------------------------------------------ the report wording

def test_the_cell_meanings_separate_an_observed_result_from_a_confirmed_violation():
    from redrabbit.report import cells

    meanings = dict(cells.MEANINGS)
    assert "observed result" in meanings["caught"] and "not a confirmed" in meanings["caught"]
    assert "observed result" in meanings["escaped"] and "not a confirmed" in meanings["escaped"]
    assert not any(ch.isdigit() for _, text in cells.MEANINGS for ch in text)
    note = cells.OBSERVED_VS_CONFIRMED_NOTE
    assert "real bug sign-off" in note and "neutral adapter" in note and not any(ch.isdigit() for ch in note)


# ------------------------------------------------------------------- the output folder

def test_a_rabbit_whose_slice_was_not_verified_says_so_in_its_manifest_description():
    from redrabbit.planter.output import _rabbit_description

    base = record_rabbit()
    plain = _rabbit_description(base)
    assert "semantics" not in plain
    flagged = pr.RabbitEntry(**{**base.__dict__, "semantics": "unverified", "semantics_reason": "the third-party module numpy"})
    text = _rabbit_description(flagged)
    assert text.endswith("[semantics unverified: the third-party module numpy]") and len(text) <= 300
    clean = pr.RabbitEntry(**{**base.__dict__, "semantics": "context-free"})
    assert _rabbit_description(clean) == plain


def test_a_verified_control_is_labelled_verified_in_the_controls_manifest():
    from redrabbit.planter.output import _control_entries
    from redrabbit.planter.plan import PlantOutcome

    r = ctl.ControlResult(
        "clean", "ctl-clean-1", "1", True, "", OK_DIFF, {}, ESC, situation="S1: first",
        path="controls/ctl-clean-1.diff", semantic_status="verified", evidence="trusted_transformation",
        evidence_model="m",
    )
    (entry,) = _control_entries(PlantOutcome(controls=[r], control_diffs={"ctl-clean-1": "diff"}))
    assert entry.description.startswith("control clean (verified): S1: first")


# ------------------------------------------------------------------- bounds and refusals of the fix round

_BOUND_BASE = b"def f(a):\n    x = 1\n    return a + x\n"


def test_recognise_refuses_a_huge_repeated_number_edit_quickly():
    import time
    from redrabbit.planter.mutations import recognise

    edit = b"def f(a):\n    x = " + b",".join([b"1"] * 500_000) + b"\n    return a + x\n"
    start = time.monotonic()
    got = recognise(_BOUND_BASE, edit, ("change_numeric_literal", "offset_operand", "rename_local"))
    assert got is None
    assert time.monotonic() - start < 2


def test_recognise_refuses_a_line_that_grows_by_more_than_80_bytes():
    from redrabbit.planter.mutations import recognise

    edit = b"def f(a):\n    x = 1 + " + b"+".join([b"1"] * 60) + b"\n    return a + x\n"
    assert recognise(_BOUND_BASE, edit, ("change_numeric_literal", "offset_operand")) is None


def test_recognise_rename_needs_exactly_one_new_identifier():
    from redrabbit.planter.mutations import recognise

    edit = b"def f(a):\n    y = 1\n    return a + y\n"
    base = b"def f(a):\n    x = 1\n    return a + x\n"
    assert recognise(base, edit, ("rename_local",)) is not None  # one new id: still recognised
    many = b"def f(a):\n    x = (p1, p2, p3)\n    return a + x\n"
    assert recognise(_BOUND_BASE, many, ("rename_local",)) is None


def test_recognise_with_different_line_counts_is_none():
    from redrabbit.planter.mutations import recognise

    assert recognise(_BOUND_BASE, _BOUND_BASE + b"\n", ("change_numeric_literal",)) is None


def test_rename_local_to_or_from_a_dunder_name_is_refused():
    from redrabbit.planter.mutations import proposal_fault

    assert proposal_fault(Proposal("m.py", 2, "rename_local", 0, old="x", new="__class__")) is not None
    assert proposal_fault(Proposal("m.py", 2, "rename_local", 0, old="__x__", new="y")) is not None
    assert proposal_fault(Proposal("m.py", 2, "rename_local", 0, old="x", new="y")) is None


def test_dunder_rename_is_not_published_as_a_verified_clean_control():
    src = b"class A:\n    def f(self, x):\n        return super().f(x) + x\n"
    got = admit_edit({"m.py": src}, "m.py", proposal=Proposal("m.py", 3, "rename_local", 0, old="x", new="__class__"), mode="clean")
    assert not got.ok


def test_a_huge_repeated_line_edit_is_refused_fast():
    import time
    from redrabbit.planter import diffcheck

    base = b"pass\n" * 40_000
    edit = b"pass\n" * 20_000 + b"x = 1\n" * 20_000
    start = time.monotonic()
    assert diffcheck._changed_blocks(base, edit) is None
    assert time.monotonic() - start < 1
    one = b"pass\n" * 39_999 + b"x = 1\n"
    assert diffcheck._changed_blocks(base, one) == [(40_000, 40_000)]


def test_failure_messages_are_redacted(tmp_path):
    from redrabbit.planter import witnessrun as wr

    msg = "FileNotFoundError: C:\\Users\\someone\\AppData\\Local\\Temp\\rr-abc\\x.txt"
    path = tmp_path / "w.xml"
    path.write_text(
        '<testsuites><testsuite><testcase classname="t" name="n"><failure message="'
        + msg + '">x</failure></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    notes = wr.read_failures(path)
    assert "someone" not in notes[0].message and "AppData" not in notes[0].message