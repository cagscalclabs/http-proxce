"""The proxy.

- GET http://host/path or GET https://host/path (absolute-form requests):
  the page is fetched, simplified for browse and cached briefly, so
  browse's 4 KB Range requests are answered from one copy (206 with a
  strong ETag, honouring If-Range). http:// pages are fetched over HTTPS
  when the site has it.
- With a certificate (PROXCE_TLS_CERT / PROXCE_TLS_KEY), the proxy itself
  is reached over TLS. browse then sends every page, https:// included, as
  an absolute-form request inside that connection, so all of them are
  simplified and the hop to the proxy is encrypted.
- CONNECT host:443 (browse's https:// pages through a plain proxy): a
  tunnel. The traffic is TLS end to end, so nothing can be simplified.
- Anything else (POST, including lwIP-CE's OCSP lookups, and non-HTML
  responses): passed through unchanged.
"""

import base64
import hashlib
import logging
import os
import select
import socket
import ssl
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, urlunsplit

import requests

from .simplify import Options, simplify_html

log = logging.getLogger("proxce")

UPSTREAM_TIMEOUT = 20
USER_AGENT = ("Mozilla/5.0 (compatible; proxce/0.1; +simplifying proxy for "
              "browse on the TI-84 Plus CE)")
HOP_HEADERS = {"connection", "keep-alive", "proxy-connection", "proxy-authorization",
               "proxy-authenticate", "te", "trailer", "transfer-encoding", "upgrade"}


class PageCache:
    """Simplified pages by URL, for a short time (Range pieces of one load)."""

    def __init__(self, ttl=120.0, size=64):
        self.ttl = ttl
        self.size = size
        self.items = OrderedDict()
        self.lock = threading.Lock()

    def get(self, url):
        with self.lock:
            hit = self.items.get(url)
            if hit and time.monotonic() - hit[0] < self.ttl:
                self.items.move_to_end(url)
                return hit[1]
            self.items.pop(url, None)
            return None

    def put(self, url, page):
        with self.lock:
            self.items[url] = (time.monotonic(), page)
            self.items.move_to_end(url)
            while len(self.items) > self.size:
                self.items.popitem(last=False)


class Page:
    def __init__(self, status, body, ctype, location=None):
        self.status = status
        self.body = body
        self.ctype = ctype
        self.location = location
        self.etag = '"%s"' % hashlib.sha1(body).hexdigest()[:20]


def _with_scheme(url, scheme):
    return urlunsplit(urlsplit(url)._replace(scheme=scheme))


def build_page(url, config):
    """Fetch url (an absolute http:// or https:// address) and return what
    browse gets."""
    secure = url.lower().startswith("https://")
    tries = [url]
    if config.upgrade and not secure:
        tries.insert(0, _with_scheme(url, "https"))
    resp = None
    for target in tries:
        try:
            resp = requests.get(target, timeout=UPSTREAM_TIMEOUT,
                                headers={"User-Agent": USER_AGENT,
                                         "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"})
            break
        except requests.RequestException as e:
            log.info("fetch %s failed: %s", target, e)
    if resp is None:
        return Page(502, b"<!doctype html><p>The proxy couldn't reach that site.</p>",
                    "text/html; charset=utf-8")

    # Followed redirects to a different address: send browse there, so its
    # base URL (for relative links) is right. A page asked for as http://
    # stays http:// (it was upgraded here, not by browse).
    final = resp.url if secure else _with_scheme(resp.url, "http")
    if resp.history and final.rstrip("/") != url.rstrip("/"):
        return Page(302, b"", "text/html; charset=utf-8", location=final)

    ctype = resp.headers.get("Content-Type", "text/html")
    if "html" not in ctype.lower():
        return Page(resp.status_code, resp.content, ctype)
    # Over a plain listener, https:// links are turned into http:// so that
    # following them comes back through the simplifier. Clients that reach
    # the proxy over TLS send https:// addresses here as they are.
    body = simplify_html(resp.text, resp.url,
                         Options(allow_network=True,
                                 rewrite_https=config.upgrade and not config.tls))
    return Page(resp.status_code, body, "text/html; charset=utf-8")


class Config:
    def __init__(self, upgrade=True, auth=None, cache_ttl=120.0, tls=None):
        self.upgrade = upgrade
        self.auth = auth            # "user:pass" required from clients, or None
        self.cache = PageCache(ttl=cache_ttl)
        self.tls = tls              # TLSFiles, or None for a plain listener


class TLSFiles:
    """The proxy's own certificate chain and key (PEM files), reloaded when
    either file changes, so certificates the host renews in place are
    picked up without a restart."""

    def __init__(self, cert, key):
        self.cert = cert
        self.key = key
        self.lock = threading.Lock()
        self.stamp = None
        self.ctx = None
        self.context()      # fail at startup on a bad pair

    def _mtimes(self):
        return (os.stat(self.cert).st_mtime_ns, os.stat(self.key).st_mtime_ns)

    def context(self):
        with self.lock:
            try:
                stamp = self._mtimes()
            except OSError as e:
                if self.ctx is None:
                    raise
                log.warning("TLS files unreadable (%s); keeping the loaded ones", e)
                return self.ctx
            if stamp != self.stamp:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                try:
                    ctx.load_cert_chain(self.cert, self.key)
                except (OSError, ssl.SSLError) as e:
                    if self.ctx is None:
                        raise
                    log.warning("TLS files invalid (%s); keeping the loaded ones", e)
                    return self.ctx
                if self.ctx is not None:
                    log.info("reloaded TLS certificate %s", self.cert)
                self.ctx, self.stamp = ctx, stamp
            return self.ctx


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "proxce/0.1"
    config = None   # set by serve()

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def setup(self):
        # A TLS client handshakes here, in the connection's own thread.
        if isinstance(self.request, ssl.SSLSocket):
            self.request.settimeout(UPSTREAM_TIMEOUT)
            try:
                self.request.do_handshake()
            except (OSError, ssl.SSLError) as e:
                log.info("TLS handshake with %s failed: %s", self.client_address[0], e)
                self.request.close()
                raise
            self.request.settimeout(None)
        super().setup()

    # -- helpers ------------------------------------------------------------

    def _authorized(self):
        if not self.config.auth:
            return True
        want = "Basic " + base64.b64encode(self.config.auth.encode()).decode()
        if self.headers.get("Proxy-Authorization", "") == want:
            return True
        self.send_response(407)
        self.send_header("Proxy-Authenticate", 'Basic realm="proxce"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _send(self, status, body, ctype, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -- GET: simplified pages ----------------------------------------------

    def do_GET(self):
        if not self._authorized():
            return
        url = self.path
        if not url.lower().startswith(("http://", "https://")):
            self._send(400, b"proxce: send the full URL (use it as a proxy)\n",
                       "text/plain")
            return
        if "text/css" in self.headers.get("Accept", ""):
            self._passthrough()     # a style sheet: browse parses it itself
            return
        page = self.config.cache.get(url)
        if page is None:
            page = build_page(url, self.config)
            if page.status < 500:
                self.config.cache.put(url, page)
        if page.location:
            self._send(302, b"", page.ctype, [("Location", page.location)])
            return
        self._send_ranged(page)

    do_HEAD = do_GET

    def _send_ranged(self, page):
        body = page.body
        rng = self.headers.get("Range", "")
        if_range = self.headers.get("If-Range")
        extra = [("ETag", page.etag), ("Accept-Ranges", "bytes")]
        if not rng.startswith("bytes=") or page.status != 200 or \
                (if_range and if_range != page.etag):
            self._send(page.status, body, page.ctype, extra)
            return
        try:
            first, _, last = rng[6:].split(",")[0].partition("-")
            start = int(first)
            end = int(last) if last else len(body) - 1
        except ValueError:
            self._send(page.status, body, page.ctype, extra)
            return
        if start >= len(body):
            self._send(416, b"", page.ctype,
                       extra + [("Content-Range", "bytes */%d" % len(body))])
            return
        end = min(end, len(body) - 1)
        self._send(206, body[start:end + 1], page.ctype,
                   extra + [("Content-Range", "bytes %d-%d/%d" % (start, end, len(body)))])

    # -- everything else: passed through --------------------------------------

    def _passthrough(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        data = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in HOP_HEADERS and k.lower() != "host"}
        try:
            resp = requests.request(self.command, self.path, data=data, headers=headers,
                                    timeout=UPSTREAM_TIMEOUT, allow_redirects=False)
        except requests.RequestException as e:
            self._send(502, ("proxce: %s\n" % e).encode(), "text/plain")
            return
        extra = [(k, v) for k, v in resp.headers.items()
                 if k.lower() not in HOP_HEADERS |
                 {"content-length", "content-type", "content-encoding"}]
        self._send(resp.status_code, resp.content,
                   resp.headers.get("Content-Type", "application/octet-stream"), extra)

    def do_POST(self):
        if self._authorized():
            self._passthrough()

    do_PUT = do_POST

    # -- CONNECT: plain tunnel ----------------------------------------------

    def do_CONNECT(self):
        if not self._authorized():
            return
        host, _, port = self.path.rpartition(":")
        try:
            upstream = socket.create_connection((host, int(port or 443)),
                                                timeout=UPSTREAM_TIMEOUT)
        except (OSError, ValueError) as e:
            self._send(502, ("proxce: %s\n" % e).encode(), "text/plain")
            return
        self.send_response(200, "Connection established")
        self.end_headers()
        self.close_connection = True
        conns = [self.connection, upstream]
        tls_client = isinstance(self.connection, ssl.SSLSocket)
        try:
            while True:
                if tls_client and self.connection.pending():
                    ready, err = [self.connection], []   # already decrypted
                else:
                    ready, _, err = select.select(conns, [], conns, 300)
                if err or not ready:
                    break
                for s in ready:
                    data = s.recv(65536)
                    if not data:
                        return
                    (upstream if s is self.connection else self.connection).sendall(data)
        except OSError:
            pass
        finally:
            upstream.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, tls=None):
        self.tls = tls
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        if self.tls:
            # The handshake runs later, in the connection's thread.
            sock = self.tls.context().wrap_socket(sock, server_side=True,
                                                  do_handshake_on_connect=False)
        return sock, addr

    def handle_error(self, request, client_address):
        log.info("connection from %s ended: %s", client_address[0],
                 __import__("sys").exc_info()[1])


def serve(host, port, config):
    Handler.config = config
    httpd = Server((host, port), Handler, config.tls)
    log.info("proxce listening on %s:%d (%s)", host, port,
             "TLS" if config.tls else "plain HTTP")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
