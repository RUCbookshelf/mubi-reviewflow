"""The switch on the server for saving decisions in the background (coscreen.runtime_switches) and the item
/api/runtime reports for it: the page reads that item once when it enters the app.
"""
from __future__ import annotations

import importlib
import os
from unittest import mock

from coscreen import runtime_switches

NAMES = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_DECISION_SAVE_IN_BACKGROUND")


def _switch(master: str | None = None, single: str | None = None) -> bool:
    """The switch as a server reads it with the given environment; the environment is put back."""
    saved = {name: os.environ.get(name) for name in NAMES}
    try:
        for name in NAMES:
            os.environ.pop(name, None)
        if master is not None:
            os.environ["REVIEWFLOW_FAST_PATHS"] = master
        if single is not None:
            os.environ["REVIEWFLOW_DECISION_SAVE_IN_BACKGROUND"] = single
        importlib.reload(runtime_switches)
        return runtime_switches.DECISION_SAVE_IN_BACKGROUND
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(runtime_switches)


def test_the_switch_is_on_unless_it_is_turned_off():
    assert _switch() is True
    assert _switch(single="on") is True
    assert _switch(single="off") is False
    assert _switch(single=" OFF ") is False


def test_the_master_switch_turns_it_off_as_well():
    assert _switch(master="off") is False
    assert _switch(master="off", single="on") is False, "the master switch comes first"
    assert _switch(master="on", single="off") is False


def test_the_answer_about_the_runtime_reports_the_switch():
    from custom_backend import main

    for value in (True, False):
        with mock.patch.object(runtime_switches, "DECISION_SAVE_IN_BACKGROUND", value):
            assert main.runtime()["decision_save_in_background"] is value
