"""A response read failure is an unknown POST result, never an IP-fallback signal."""
import io
import urllib.error
from unittest import mock

import pytest


@pytest.mark.parametrize("lane", ["llm", "decision"])
def test_response_timeout_does_not_replay_post_on_another_ip_or_outer_retry(lane):
    from custom_backend import ai_keys, ai_suggest_api as ai, decision_model_adapter as decision

    class ReadTimeout(io.BytesIO):
        def read(self, *args):
            raise TimeoutError("timed out after response headers")

    provider = ai if lane == "llm" else decision
    with mock.patch.object(ai_keys, "_resolve_host", return_value=["93.184.216.34", "93.184.216.35"]), \
            mock.patch.object(provider, "_OPENER") as opener:
        opener.open.side_effect = [ReadTimeout(), io.BytesIO(b'{}')]
        with pytest.raises(ai.ProviderError):
            if lane == "llm":
                ai._call_provider("s", "u", api_key="sk-audit-only",
                                  base_url="https://audit.invalid/v1", model="m")
            else:
                decision.call_decision({}, api_key="sk-audit-only",
                                       base_url="https://audit.invalid", model="m", timeout=1)
    assert opener.open.call_count == 1


@pytest.mark.parametrize("lane", ["llm", "decision"])
def test_http_500_does_not_trigger_an_inner_post_on_another_ip(lane):
    from custom_backend import ai_keys, ai_suggest_api as ai, decision_model_adapter as decision

    provider = ai if lane == "llm" else decision
    error = urllib.error.HTTPError("https://audit.invalid", 500, "error", {}, None)
    with mock.patch.object(ai_keys, "_resolve_host", return_value=["93.184.216.34", "93.184.216.35"]), \
            mock.patch.object(provider, "_OPENER") as opener:
        opener.open.side_effect = error
        with pytest.raises(ai.ProviderError) as caught:
            if lane == "llm":
                ai._provider_generate("s", "u", api_key="sk-audit-only",
                                      base_url="https://audit.invalid/v1", model="m")
            else:
                decision.post_decision({}, api_key="sk-audit-only",
                                       base_url="https://audit.invalid", model="m", timeout=1)
    assert caught.value.status == 500
    assert opener.open.call_count == 1
