"""Stdlib transports that connect to validated IPs while retaining protocol hostnames.

Address policy belongs to the caller. This module does no DNS lookup and never
changes HTTP Host, TLS SNI/certificate names, or SMTP STARTTLS hostnames.
"""
from __future__ import annotations

import http.client
import ipaddress
import smtplib
import socket
import urllib.request
from functools import partial


def create_pinned_connection(addresses, port, timeout, source_address=None):
    """Try checked literal IPs, rejecting a peer that differs from its pin."""
    if not addresses:
        raise OSError("No validated outbound addresses.")
    last = None
    for address in addresses:
        # Reject hostnames before invoking socket APIs: they would re-open DNS.
        literal = ipaddress.ip_address(address)
        sock = None
        try:
            sock = socket.create_connection((str(literal), port), timeout, source_address)
            peer = ipaddress.ip_address(str(sock.getpeername()[0]).split("%", 1)[0])
            if peer != literal:
                raise OSError("Outbound peer did not match the validated address.")
            return sock
        except (OSError, ValueError) as exc:
            if sock is not None:
                sock.close()
            last = exc
    if isinstance(last, OSError):
        raise last
    raise OSError("Could not connect to a validated outbound address.") from last


class _PinnedConnectionMixin:
    def __init__(self, *args, pinned_addresses, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = lambda address, timeout, source_address: create_pinned_connection(
            pinned_addresses, address[1], timeout, source_address)


class _PinnedHTTPConnection(_PinnedConnectionMixin, http.client.HTTPConnection):
    pass


class _PinnedHTTPSConnection(_PinnedConnectionMixin, http.client.HTTPSConnection):
    pass


class PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        addresses = getattr(request, "pinned_addresses", None)
        if addresses is None:
            return super().http_open(request)
        return self.do_open(partial(_PinnedHTTPConnection, pinned_addresses=addresses), request)


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        addresses = getattr(request, "pinned_addresses", None)
        if addresses is None:
            return super().https_open(request)
        kwargs = {"context": self._context}
        # Python <=3.11 supports this argument; >=3.12 removed it.
        if hasattr(self, "_check_hostname"):
            kwargs["check_hostname"] = self._check_hostname
        return self.do_open(partial(_PinnedHTTPSConnection, pinned_addresses=addresses),
                            request, **kwargs)


def pinned_smtp(host, port, *, addresses, timeout, smtp_class=None):
    """Keep SMTP's original _host for STARTTLS while overriding its socket only."""
    base = smtplib.SMTP if smtp_class is None else smtp_class

    class PinnedSMTP(base):
        def _get_socket(self, host, port, timeout):
            return create_pinned_connection(addresses, port, timeout, self.source_address)

    return PinnedSMTP(host, port, timeout=timeout)
