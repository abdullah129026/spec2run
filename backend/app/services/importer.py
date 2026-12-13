"""OpenAPI import — paste a Swagger URL or document, get an editable project.

No LLM involved; this is the second demo path that cannot fail on model
quality. Every import goes through the same structural validator the model
drafts face, so an imported project is indistinguishable from a generated one.
"""

import ipaddress
import json
import socket
from urllib.parse import urljoin, urlparse

import httpx
import yaml

from app.services.validate import validate_openapi

MAX_IMPORT_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT = 10.0
MAX_REDIRECTS = 3


def _public_url(raw: str) -> str:
    """SSRF guard: only public http(s) hosts. Rejects anything else."""
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"rejected: not a public http(s) URL: {raw!r}")
    try:
        addrs = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        raise ValueError(f"rejected: cannot resolve host: {parsed.hostname!r}")
    for info in addrs:
        ip = ipaddress.ip_address(info[4][0])
        # is_global is True for NAT64 (64:ff9b::/96 embeds an IPv4
        # address a translating egress would route to, loopback and
        # link-local included) and for site-local/multicast ranges;
        # none of those is a public unicast host (2026-12-13 pass).
        if (not ip.is_global or ip.is_multicast or getattr(ip, "is_site_local", False)
                or (ip.version == 6 and (
                    ip in ipaddress.ip_network("64:ff9b::/96")
                    or ip in ipaddress.ip_network("64:ff9b:1::/48")))):
            raise ValueError(f"rejected: not a public host: {parsed.hostname!r}")
    return raw


def _read_capped(resp: httpx.Response) -> bytes:
    """Read a streamed body, aborting past the import cap.

    The old code let httpx.get buffer the whole document and only then
    checked its length, so a 300 MB document cost ~300 MB of API memory
    before the 2 MB rejection ran. Reading chunk by chunk stops at the
    chunk that crosses the cap.
    """
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > MAX_IMPORT_BYTES:
            raise ValueError("document too large (limit 2 MB)")
        chunks.append(chunk)
    return b"".join(chunks)


def _fetch_guarded(url: str) -> httpx.Response:
    """GET a URL with the SSRF guard applied to every redirect hop.

    httpx follows redirects automatically, which would let a public URL
    bounce to an internal host and bypass _public_url entirely; so
    redirects are followed manually here and each hop is re-checked.
    The body is streamed with a cap (see _read_capped); a redirect hop
    only needs its headers, and the final response is read capped.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        _public_url(current)
        with httpx.stream(
            "GET", current, timeout=FETCH_TIMEOUT, follow_redirects=False,
            headers={"User-Agent": "Spec2Run/0.1"},
        ) as resp:
            if resp.status_code not in (301, 302, 303, 307, 308):
                resp.raise_for_status()
                return httpx.Response(
                    status_code=resp.status_code,
                    headers=resp.headers,
                    content=_read_capped(resp),
                    request=resp.request,
                )
            location = resp.headers.get("location")
            if not location:
                return httpx.Response(
                    status_code=resp.status_code,
                    headers=resp.headers,
                    content=_read_capped(resp),
                    request=resp.request,
                )
            current = urljoin(current, location)
    raise ValueError("too many redirects fetching import URL")


def _parse(text: str) -> dict:
    """JSON if it looks like JSON, YAML otherwise. Never yaml.full_load."""
    stripped = text.strip()
    try:
        doc = json.loads(stripped) if stripped[:1] in "{[" else yaml.safe_load(stripped)
    except (json.JSONDecodeError, yaml.YAMLError) as e:
        raise ValueError(f"could not parse as JSON or YAML: {e}")
    if not isinstance(doc, dict):
        raise ValueError("document must be a JSON/YAML object")
    return doc


def import_openapi(url: str | None = None, content: str | None = None) -> dict:
    """Fetch or parse an OpenAPI 3.0 document, validate it, return it.

    Exactly one of url/content is required. Raises ValueError on bad input
    or an unusable document; network failures surface as httpx.HTTPError.
    """
    if bool(url) == bool(content):
        raise ValueError("provide exactly one of 'url' or 'content'")
    if url:
        resp = _fetch_guarded(url)
        resp.raise_for_status()
        text = resp.text
    else:
        if len(content.encode()) > MAX_IMPORT_BYTES:
            raise ValueError("document too large (limit 2 MB)")
        text = content
    doc = _parse(text)
    doc = {k: doc[k] for k in ("openapi", "info", "paths", "components") if k in doc}
    problems = validate_openapi(doc)
    if problems:
        raise ValueError("imported document is not usable OpenAPI 3.0: " + "; ".join(problems))
    return doc
