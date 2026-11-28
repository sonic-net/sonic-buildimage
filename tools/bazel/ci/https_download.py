"""Read build inputs from an expected HTTPS origin using the system trust store."""

from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_https(url, host, *, timeout, headers=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != host or parsed.fragment:
        raise ValueError(f"expected an HTTPS URL on {host}")
    # These are direct artifact and API URLs. A redirect must never forward
    # authorization or replace the pinned origin with another download source.
    request = Request(url, headers=headers or {})
    return build_opener(NoRedirects()).open(request, timeout=timeout)
