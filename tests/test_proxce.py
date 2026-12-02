"""Offline tests: python -m unittest discover -s tests"""

import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
import urllib.request

from proxce import cssvalues as V
from proxce.server import Config, Handler, Page, Server, TLSFiles, ThreadingHTTPServer
from proxce.simplify import Options, simplify_html

OFFLINE = Options(allow_network=False)


def simplify(html, url="https://example.com/dir/"):
    return simplify_html(html, url, OFFLINE).decode()


class CssValues(unittest.TestCase):
    def test_colors(self):
        self.assertEqual(V.color("#abc"), "#aabbcc")
        self.assertEqual(V.color("rebeccapurple"), "#663399")
        self.assertEqual(V.color("rgb(255 0 0)"), "#ff0000")
        self.assertEqual(V.color("hsl(120, 100%, 25%)"), "#008000")
        self.assertIsNone(V.color("rgba(0,0,0,.1)"))
        self.assertIsNone(V.color("transparent"))
        self.assertEqual(V.first_color("url(x.png) #fff no-repeat"), "#ffffff")

    def test_lengths(self):
        self.assertEqual(V.box("1em 2px"), [16, 2, 16, 2])
        self.assertEqual(V.box("0 auto"), [0, 0, 0, 0])
        self.assertEqual(V.box("10% 3pt -4px"), [0, 4, 0, 4])
        self.assertIsNone(V.box("calc(1px + 2px)"))

    def test_vars(self):
        self.assertEqual(V.resolve_vars("var(--a)", {"--a": "red"}), "red")
        self.assertEqual(V.resolve_vars("var(--b, #fff)", {}), "#fff")
        self.assertEqual(V.resolve_vars("var(--a)", {"--a": "var(--b)", "--b": "x"}), "x")
        self.assertIsNone(V.resolve_vars("var(--none)", {}))


class Simplify(unittest.TestCase):
    def test_strips_and_inlines(self):
        out = simplify("""<html><head><title> T </title>
            <style>:root{--fg:#333} html{color:var(--fg)} .box{background:#eef;padding:10px 20px}
            @media (prefers-color-scheme: dark){:root{--fg:#fff}}
            .hide{display:none}</style><script>x()</script></head>
            <body><section class=box><p>Hi <span>plain</span> <img alt=logo src=a.png></p>
            <div class=hide>secret</div><svg><text>no</text></svg></section></body></html>""")
        self.assertIn("<title>T</title>", out)
        self.assertIn('<body style="color:#333;background-color:#fff">', out)
        self.assertIn('<div style="background-color:#eef;padding:10px 20px"><p>Hi plain [logo]</p></div>', out)
        for gone in ("script", "secret", "svg", "<span", "<section", "class="):
            self.assertNotIn(gone, out)

    def test_links(self):
        out = simplify('<body><a href="/x">x</a> <a href="#top">t</a> '
                       '<a href="javascript:go()">j</a> <a href="https://o.example/y">y</a></body>')
        self.assertIn('<a href="http://example.com/x">x</a>', out)
        self.assertIn('<a href="http://o.example/y">y</a>', out)
        self.assertNotIn("#top", out)
        self.assertNotIn("javascript", out)

    def test_no_body_tag(self):
        # OpenBSD's front page: no <head> or <body> tags at all.
        out = simplify("<!doctype html><html><meta charset=utf-8><title>O</title>"
                       "<main><nav><p>side</p></nav><p>main text</p></main>")
        self.assertIn("side", out)
        self.assertIn("main text", out)

    def test_factoring(self):
        links = "".join('<li><a href="/%d">l%d</a></li>' % (i, i) for i in range(8))
        out = simplify("<style>a{color:#a00} .w{color:#fff}</style><body><ul>%s"
                       '<li><a class=w href="/w">w</a></li></ul></body>' % links)
        self.assertIn("<style>a{color:#a00}</style>", out)
        self.assertIn('<a href="http://example.com/w" style="color:#fff">w</a>', out)
        self.assertEqual(out.count("#a00"), 1)

    def test_empty_elements_pruned(self):
        out = simplify("<body><div><div> </div></div><p>x</p>"
                       '<div style="background:#000;padding:4px"></div></body>')
        self.assertEqual(out.count("<div"), 1)     # only the painted bar is left


class Ranges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Handler.config = Config()
        cls.page = Page(200, b"0123456789" * 10, "text/html; charset=utf-8")
        Handler.config.cache.put("http://cached.test/", cls.page)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        port = cls.httpd.server_address[1]
        cls.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": "http://127.0.0.1:%d" % port}))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, headers):
        req = urllib.request.Request("http://cached.test/", headers=headers)
        try:
            with self.opener.open(req) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_piece(self):
        status, h, body = self.get({"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"0123456789")
        self.assertEqual(h["Content-Range"], "bytes 10-19/100")
        self.assertEqual(h["ETag"], self.page.etag)

    def test_if_range_mismatch_sends_all(self):
        status, _, body = self.get({"Range": "bytes=10-19", "If-Range": '"other"'})
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 100)

    def test_past_end(self):
        status, h, _ = self.get({"Range": "bytes=100-199"})
        self.assertEqual(status, 416)
        self.assertEqual(h["Content-Range"], "bytes */100")


@unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a test certificate")
class TLSListener(unittest.TestCase):
    """The proxy reached over TLS, with an absolute https:// request."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cert = os.path.join(self.dir, "cert.pem")
        self.key = os.path.join(self.dir, "key.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                        "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", self.key, "-out", self.cert],
                       check=True, capture_output=True)
        config = Config(tls=TLSFiles(self.cert, self.key))
        config.cache.put("https://cached.test/", Page(200, b"secure page", "text/html"))
        Handler.config = config
        self.httpd = Server(("127.0.0.1", 0), Handler, config.tls)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.dir)

    def test_absolute_https_request(self):
        ctx = ssl.create_default_context(cafile=self.cert)
        ctx.check_hostname = False
        raw = socket.create_connection(self.httpd.server_address)
        with ctx.wrap_socket(raw, server_hostname="localhost") as s:
            s.sendall(b"GET https://cached.test/ HTTP/1.1\r\nHost: cached.test\r\n"
                      b"Range: bytes=0-5\r\nConnection: close\r\n\r\n")
            data = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 206"))
        self.assertEqual(body, b"secure")


if __name__ == "__main__":
    unittest.main()
