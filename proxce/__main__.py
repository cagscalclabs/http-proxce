"""python -m proxce [--host H] [--port P] [--tls-cert F --tls-key F] [...]

Every option can also come from the environment (PROXCE_HOST, PROXCE_PORT,
PROXCE_TLS_CERT, PROXCE_TLS_KEY, PROXCE_AUTH); a command-line option wins.
On CagsCalcLabs hosting, the platform's CCL_HTTP_PORT, CCL_TLS_CERT and
CCL_TLS_KEY are used when the PROXCE_ ones aren't set.
"""

import argparse
import logging
import os
import sys

from .server import Config, TLSFiles, serve


def main():
    ap = argparse.ArgumentParser(prog="proxce",
                                 description="HTTP proxy that simplifies pages for browse")
    def env(name, default=None):
        """PROXCE_<name>, else the hosting platform's CCL_ equivalent."""
        platform = {"PROXCE_PORT": "CCL_HTTP_PORT", "PROXCE_TLS_CERT": "CCL_TLS_CERT",
                    "PROXCE_TLS_KEY": "CCL_TLS_KEY"}.get(name)
        return os.environ.get(name) or (platform and os.environ.get(platform)) or default

    ap.add_argument("--host", default=env("PROXCE_HOST", "0.0.0.0"),
                    help="address to listen on (default all)")
    ap.add_argument("--port", type=int, default=int(env("PROXCE_PORT", "8080")),
                    help="port (default 8080)")
    ap.add_argument("--tls-cert", default=env("PROXCE_TLS_CERT"), metavar="FILE",
                    help="PEM certificate chain: clients reach the proxy over TLS")
    ap.add_argument("--tls-key", default=env("PROXCE_TLS_KEY"), metavar="FILE",
                    help="PEM private key for --tls-cert")
    ap.add_argument("--no-upgrade", action="store_true",
                    help="fetch http:// pages over plain HTTP instead of trying HTTPS first")
    ap.add_argument("--auth", metavar="USER:PASS", default=env("PROXCE_AUTH"),
                    help="require these proxy credentials (default: none)")
    ap.add_argument("--cache-ttl", type=float, default=120.0,
                    help="seconds a simplified page is kept for Range requests")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(message)s")
    tls = None
    if bool(args.tls_cert) != bool(args.tls_key):
        sys.exit("proxce: set both the TLS certificate and key, or neither")
    if args.tls_cert:
        try:
            tls = TLSFiles(args.tls_cert, args.tls_key)
        except Exception as e:
            sys.exit("proxce: can't load the TLS certificate: %s" % e)
    serve(args.host, args.port,
          Config(upgrade=not args.no_upgrade, auth=args.auth, cache_ttl=args.cache_ttl,
                 tls=tls))


if __name__ == "__main__":
    main()
