"""Product audit: outbound credentials stay on checked addresses and typed errors survive retries.

All DNS and sockets are replaced; no real external service or user data is used.
Product imports happen inside tests, after the build/tests session isolation.
"""
import io
import os
import socket
from unittest import mock

import pytest


FAKE_KEY = "sk-product-audit-only"
PUBLIC_IP = "93.184.216.34"


@pytest.mark.parametrize("failure,expected_status,expected_code,attempts", [
    ("dns", 503, "ai_provider_dns_unavailable", 2),
    ("blocked", 422, "ai_base_url_blocked", 1),
])
def test_llm_retry_preserves_typed_http_error(failure, expected_status, expected_code, attempts):
    from custom_backend import ai_suggest_api as ai

    error = (ai._ProviderDnsUnavailableError() if failure == "dns"
             else ai._ProviderBaseUrlBlockedError("blocked"))
    with mock.patch.object(ai, "_provider_generate", side_effect=error) as provider:
        with pytest.raises(ai.ProviderError) as caught:
            ai._call_provider("s", "u", api_key=FAKE_KEY,
                              base_url="https://audit.invalid/v1", model="m")
    response = ai._provider_http_error(caught.value, FAKE_KEY)
    assert (response.status_code, response.detail["code"]) == (expected_status, expected_code)
    assert provider.call_count == attempts


@pytest.mark.parametrize("failure,expected_status,expected_code,attempts", [
    ("dns", 503, "ai_provider_dns_unavailable", 2),
    ("blocked", 422, "ai_base_url_blocked", 1),
])
def test_decision_retry_preserves_typed_http_error(failure, expected_status, expected_code, attempts):
    from custom_backend import ai_suggest_api as ai, decision_model_adapter as decision

    error = (ai._ProviderDnsUnavailableError() if failure == "dns"
             else ai._ProviderBaseUrlBlockedError("blocked"))
    with mock.patch.object(decision, "post_decision", side_effect=error) as provider:
        with pytest.raises(ai.ProviderError) as caught:
            decision.call_decision({}, api_key=FAKE_KEY,
                                   base_url="https://audit.invalid", model="m", timeout=1)
    response = ai._provider_http_error(caught.value, FAKE_KEY)
    assert (response.status_code, response.detail["code"]) == (expected_status, expected_code)
    assert provider.call_count == attempts


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254"])
def test_decision_rechecks_dns_before_sending_credentials(address):
    from custom_backend import ai_keys, ai_suggest_api as ai, decision_model_adapter as decision

    with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}), \
            mock.patch.object(ai_keys, "_resolve_host", return_value=[address]), \
            mock.patch.object(decision, "_OPENER") as opener:
        with pytest.raises(ai._ProviderBaseUrlBlockedError):
            decision.post_decision({}, api_key=FAKE_KEY,
                                   base_url="https://audit.invalid", model="m", timeout=1)
    opener.open.assert_not_called()


def test_decision_dns_failure_never_opens_a_connection():
    from custom_backend import ai_keys, ai_suggest_api as ai, decision_model_adapter as decision

    with mock.patch.object(ai_keys, "_resolve_host", side_effect=OSError("SERVFAIL")), \
            mock.patch.object(decision, "_OPENER") as opener:
        with pytest.raises(ai._ProviderDnsUnavailableError):
            decision.post_decision({}, api_key=FAKE_KEY,
                                   base_url="https://audit.invalid", model="m", timeout=1)
    opener.open.assert_not_called()


def test_decision_real_handler_connects_to_validated_ip_without_resolving_hostname_again():
    from custom_backend import ai_keys, ai_suggest_api as ai, decision_model_adapter as decision

    destinations = []

    def socket_probe(address, *args, **kwargs):
        destinations.append(address)
        raise OSError("isolated socket probe")

    with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}), \
            mock.patch.object(ai_keys, "_resolve_host", return_value=[PUBLIC_IP]) as dns, \
            mock.patch.object(socket, "create_connection", side_effect=socket_probe), \
            mock.patch.object(decision, "_OPENER", ai._build_opener()):
        with pytest.raises(ai.ProviderError):
            decision.post_decision({}, api_key=FAKE_KEY,
                                   base_url="https://audit.invalid", model="m", timeout=1)
    assert destinations == [(PUBLIC_IP, 443)]
    dns.assert_called_once_with("audit.invalid", 443)


def test_decision_desktop_loopback_remains_supported():
    from custom_backend import decision_model_adapter as decision

    with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "desktop"}), \
            mock.patch.object(decision, "_OPENER") as opener:
        opener.open.return_value = io.BytesIO(b'{"model":"m","answers":{}}')
        result = decision.post_decision({}, api_key=FAKE_KEY,
                                        base_url="http://127.0.0.1:11434/v1", model="m", timeout=1)
    request = opener.open.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:11434/v1/systemone"
    assert request.pinned_address == "127.0.0.1"
    assert request.pinned_allow_private is True
    assert result["model"] == "m"
