"""The server tells the page whether it may show the article tags: /api/runtime reports the switch
(coscreen.runtime_switches.ARTICLE_TAGS) as ``article_tags``. The page reads that item once when it
enters the app; off, unreadable or missing (an older server) it shows nothing of the tags.
"""
from __future__ import annotations

import os
from unittest import mock

from coscreen import runtime_switches

NAMES = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_ARTICLE_TAGS")


def test_the_runtime_answer_reports_the_switch_as_it_is():
    from custom_backend import main

    body = main.runtime()
    assert set(body) >= {"version", "mode", "article_tags"}, body
    assert body["article_tags"] is runtime_switches.ARTICLE_TAGS
    for value in (True, False):
        with mock.patch.object(runtime_switches, "ARTICLE_TAGS", value):
            assert main.runtime()["article_tags"] is value


def test_turning_the_switch_off_by_name_or_with_the_master_switch_turns_the_answer_off():
    import importlib

    from custom_backend import main

    saved = {name: os.environ.get(name) for name in NAMES}
    try:
        for name in NAMES:
            os.environ.pop(name, None)
        importlib.reload(runtime_switches)
        assert runtime_switches.ARTICLE_TAGS is True, "on unless it is turned off"
        assert main.runtime()["article_tags"] is True
        os.environ["REVIEWFLOW_ARTICLE_TAGS"] = "off"
        importlib.reload(runtime_switches)
        assert main.runtime()["article_tags"] is False
        os.environ["REVIEWFLOW_ARTICLE_TAGS"] = "on"
        os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
        importlib.reload(runtime_switches)
        assert main.runtime()["article_tags"] is False, "the master switch comes first"
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(runtime_switches)
