"""The server tells the page whether it may show the task library tidying: /api/runtime reports the
switch (coscreen.runtime_switches.COMPACT_LIBRARY_ON_OPEN) as ``library_compaction``. The page reads
that item once when it enters the app; off, unreadable or missing (an older server) it shows nothing
of the tidying and asks nothing of it.
"""
from __future__ import annotations

import os
from unittest import mock

from coscreen import runtime_switches

NAMES = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN")


def test_the_runtime_answer_reports_the_switch_as_it_is():
    from custom_backend import main

    body = main.runtime()
    assert set(body) >= {"version", "mode", "library_compaction"}, body
    assert body["library_compaction"] is runtime_switches.COMPACT_LIBRARY_ON_OPEN
    for value in (True, False):
        with mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", value):
            assert main.runtime()["library_compaction"] is value


def test_turning_the_switch_off_by_name_or_with_the_master_switch_turns_the_answer_off():
    import importlib

    from custom_backend import main

    saved = {name: os.environ.get(name) for name in NAMES}
    try:
        for name in NAMES:
            os.environ.pop(name, None)
        importlib.reload(runtime_switches)
        assert runtime_switches.COMPACT_LIBRARY_ON_OPEN is True, "on unless it is turned off"
        assert main.runtime()["library_compaction"] is True
        os.environ["REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN"] = "off"
        importlib.reload(runtime_switches)
        assert main.runtime()["library_compaction"] is False
        os.environ["REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN"] = "on"
        os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
        importlib.reload(runtime_switches)
        assert main.runtime()["library_compaction"] is False, "the master switch comes first"
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(runtime_switches)
