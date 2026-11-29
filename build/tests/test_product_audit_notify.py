"""Notifications must use the validated DNS answer, including SMTP STARTTLS.

Socket and DNS seams are replaced. These tests never contact a real service.
"""
import io
import socket
import ssl
from unittest import mock

import pytest


PUBLIC_IP = "93.184.216.34"


def test_webhook_connects_to_checked_address_without_another_hostname_lookup():
    from coscreen import notify

    destinations = []

    def probe(address, *args, **kwargs):
        destinations.append(address)
        raise OSError("isolated socket probe")

    with mock.patch.object(notify, "_resolve_host", return_value=[PUBLIC_IP]) as dns, \
            mock.patch.object(socket, "create_connection", side_effect=probe), \
            mock.patch.object(notify, "_OPENER", notify._build_opener()):
        result = notify.send({"enabled": True, "type": "webhook",
                              "url": "https://audit.invalid/hook"}, {}, timeout=1)
    assert result["ok"] is False
    assert destinations == [(PUBLIC_IP, 443)]
    dns.assert_called_once_with("audit.invalid", 443)


def test_smtp_connects_to_checked_address_without_another_hostname_lookup():
    from coscreen import notify

    destinations = []

    def probe(address, *args, **kwargs):
        destinations.append(address)
        raise OSError("isolated socket probe")

    with mock.patch.object(notify, "_resolve_host", return_value=[PUBLIC_IP]) as dns, \
            mock.patch.object(socket, "create_connection", side_effect=probe):
        result = notify.send({"enabled": True, "type": "smtp", "host": "audit.invalid",
                              "port": 587, "from_addr": "from@example.test",
                              "to_addr": "to@example.test"}, {}, timeout=1)
    assert result["ok"] is False
    assert destinations == [(PUBLIC_IP, 587)]
    dns.assert_called_once_with("audit.invalid", 587)


class SmtpSocket:
    def __init__(self, responses):
        self.responses = responses

    def makefile(self, mode):
        return io.BytesIO(self.responses)

    def getpeername(self):
        return (PUBLIC_IP, 587)

    def sendall(self, payload):
        pass

    def close(self):
        pass


def test_smtp_starttls_checks_original_hostname_after_connecting_to_ip():
    from coscreen import notify

    before_tls = SmtpSocket(b"220 ready\r\n250-hello\r\n250 STARTTLS\r\n220 tls\r\n")
    after_tls = SmtpSocket(b"250 hello\r\n250 sender\r\n250 recipient\r\n354 data\r\n250 queued\r\n221 bye\r\n")
    original_context = ssl.create_default_context()
    seen = []

    def wrap(sock, *, server_hostname):
        seen.append((sock, server_hostname))
        return after_tls

    with mock.patch.object(notify, "_resolve_host", return_value=[PUBLIC_IP]), \
            mock.patch.object(socket, "create_connection", return_value=before_tls) as connect, \
            mock.patch.object(notify.ssl, "create_default_context", return_value=original_context), \
            mock.patch.object(original_context, "wrap_socket", side_effect=wrap):
        result = notify.send({"enabled": True, "type": "smtp", "host": "audit.invalid",
                              "port": 587, "from_addr": "from@example.test",
                              "to_addr": "to@example.test"}, {}, timeout=1)
    assert result["ok"] is True, result
    assert connect.call_args.args[0] == (PUBLIC_IP, 587)
    assert seen == [(before_tls, "audit.invalid")]
    assert original_context.check_hostname is True
    assert original_context.verify_mode == ssl.CERT_REQUIRED


def test_pinned_transport_preserves_timeout_and_tries_other_checked_addresses():
    from coscreen import outbound_transport as transport

    with mock.patch.object(socket, "create_connection", side_effect=TimeoutError("timed out")):
        with pytest.raises(TimeoutError):
            transport.create_pinned_connection([PUBLIC_IP], 443, 1)
    sock = SmtpSocket(b"")
    with mock.patch.object(socket, "create_connection", side_effect=[OSError("down"), sock]) as connect:
        result = transport.create_pinned_connection(["93.184.216.35", PUBLIC_IP], 443, 1)
    assert result is sock
    assert [call.args[0] for call in connect.call_args_list] == [
        ("93.184.216.35", 443), (PUBLIC_IP, 443)]


def test_pinned_transport_closes_a_socket_whose_peer_does_not_match_its_pin():
    from coscreen import outbound_transport as transport

    sock = mock.Mock()
    sock.getpeername.return_value = ("127.0.0.1", 443)
    with mock.patch.object(socket, "create_connection", return_value=sock):
        with pytest.raises(OSError, match="peer"):
            transport.create_pinned_connection([PUBLIC_IP], 443, 1)
    sock.close.assert_called_once()


def test_webhook_timeout_retains_its_structured_error():
    from coscreen import notify

    with mock.patch.object(notify, "_resolve_host", return_value=[PUBLIC_IP]), \
            mock.patch.object(socket, "create_connection", side_effect=TimeoutError("timed out")), \
            mock.patch.object(notify, "_OPENER", notify._build_opener()):
        result = notify.send({"enabled": True, "type": "webhook",
                              "url": "https://audit.invalid/hook"}, {}, timeout=1)
    assert result["status"] == "timeout"


def test_webhook_https_keeps_original_host_header_and_tls_hostname():
    from coscreen import notify

    sent = []

    class HttpSocket(SmtpSocket):
        def setsockopt(self, *args):
            pass

        def sendall(self, data):
            sent.append(data)

    sock = HttpSocket(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    context = ssl.create_default_context()
    with mock.patch.object(notify, "_resolve_host", return_value=[PUBLIC_IP]), \
            mock.patch.object(socket, "create_connection", return_value=sock) as connect, \
            mock.patch.object(ssl, "_create_default_https_context", return_value=context), \
            mock.patch.object(context, "wrap_socket", return_value=sock) as wrap, \
            mock.patch.object(notify, "_OPENER", notify._build_opener()):
        result = notify.send({"enabled": True, "type": "webhook",
                              "url": "https://audit.invalid/hook"}, {}, timeout=1)
    assert result["ok"] is True, result
    assert connect.call_args.args[0] == (PUBLIC_IP, 443)
    assert wrap.call_args.kwargs["server_hostname"] == "audit.invalid"
    assert b"Host: audit.invalid\r\n" in b"".join(sent)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
