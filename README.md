# proxce

An HTTP proxy that turns web pages into the small HTML that
[browse](https://github.com/cagscalclabs/browse), the TI-84 Plus CE text
browser, actually renders. Point browse's HTTP proxy setting at it and pages
arrive already stripped and styled, with no style sheets to fetch.

Give it a certificate and the calculator reaches it over TLS. browse then
sends every page through it, `https://` included, so the whole web arrives
simplified, and the hop to the proxy is encrypted.

## What it does to a page

1. Fetches it (an `http://` page over HTTPS when the site has it).
2. Applies the page's CSS (inline `<style>` and linked sheets) to every
   element ([premailer](https://github.com/peterbe/premailer)), resolving CSS
   variables set on `:root`/`html`. Dark-mode, print and `min-width`
   variants are skipped, as browse would.
3. Rebuilds the page with only what browse draws:
   - tags browse skips (`script`, `img`, `svg`, form controls, ...) are
     dropped with their content; an image's `alt` text is kept as `[alt]`
   - `display:none` and `hidden` elements are dropped
   - grouping tags become `<div>`; inline tags with no effect are unwrapped;
     elements that end up empty are removed
   - each element keeps only `color`, `background-color`, and on blocks
     `margin` and `padding`, as hex colours and pixels in the shortest form.
     A colour equal to the inherited one is dropped, and declarations most
     elements of a tag share become a single `tag{...}` rule in one small
     `<style>`, a selector browse handles
   - `class`, `id` and every other attribute go; links become absolute.
     On a plain listener `https://` links are turned into `http://`, so
     following one comes back through the simplifier; over TLS they stay
     as they are. Fragment and `javascript:` links become plain text
4. Keeps the result for two minutes and answers browse's 4 KB `Range`
   requests from that copy (`206`, strong `ETag`, `If-Range`), so every
   piece of a page comes from the same version.

Pages typically shrink to 40 to 90% of their original size. The bigger
saving on the calculator is that browse never fetches or parses style
sheets.

## Plain or TLS

| | Plain listener | TLS listener (`PROXCE_TLS_CERT` + `PROXCE_TLS_KEY`) |
| --- | --- | --- |
| Calculator to proxy | plain HTTP | TLS, checked against the certificate's public CA |
| `http://` pages | simplified | simplified |
| `https://` pages | tunnelled (`CONNECT`), not simplified | simplified (browse sends `GET https://...`) |
| Proxy to sites | HTTPS where available | HTTPS where available |

The TLS listener needs a certificate for the proxy's own hostname that
chains to a root in lwIP-CE's trust store (`lwIPCERT`). Certificates from
CagsCalcLabs hosting (production intermediate under the CagsCalcLabs root)
qualify, as do those from public CAs the store includes. Nothing is added
to the calculator: browse connects to the proxy by name and checks its
certificate like any site.

- `PROXCE_TLS_CERT` must hold the full chain, leaf first, then the
  intermediate. lwIP-CE anchors the topmost certificate it receives, so
  the intermediate has to be sent.
- The leaf's subjectAltName must match the host name entered in browse.
- The key may be ECDSA (P-256 or P-384) or RSA. lwIP-CE checks TLS 1.3's
  CertificateVerify with ECDSA or RSA-PSS.
- The files are re-read when they change, so a host renewing them in place
  needs no restart.

In TLS mode the proxy decrypts what the calculator sends and receives
(that's how it simplifies `https://` pages), so run it somewhere you trust.
It checks every site's certificate itself (with the `certifi` CA bundle).

`CONNECT` is a tunnel in either mode, and everything else (`POST`, including
lwIP-CE's certificate revocation lookups through the proxy, and non-HTML
responses) is passed through unchanged.

## Running

With Docker:

```sh
docker build -t proxce .
docker run -p 8080:8080 proxce            # or: docker compose up -d
docker run -p 8080:8080 proxce -v --auth user:pass

# Over TLS, with the host's certificate files:
docker run -p 8080:8080 \
  -v /etc/letsencrypt/live/proxy.example.com:/certs:ro \
  -e PROXCE_TLS_CERT=/certs/fullchain.pem -e PROXCE_TLS_KEY=/certs/privkey.pem \
  proxce
```

Without Docker (Python 3.10+):

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m proxce --port 8080 -v
```

### On CagsCalcLabs hosting

Deploy the Dockerfile and enable the app's TLS certificate. Nothing else is
needed: the platform sets `CCL_HTTP_PORT`, `CCL_TLS_CERT`
(`/app/tls/fullchain.crt`, leaf and intermediate) and `CCL_TLS_KEY` in the
container, and proxce uses them whenever the `PROXCE_` variables aren't
set. To spell the mapping out instead, paste
[`deploy/ccl.env`](deploy/ccl.env) into the app's Environment settings.
`docker-compose.yml` is only for running proxce yourself.

Every option can also be set in the environment; an option on the command
line wins.

| Option | Environment | Default | |
| --- | --- | --- | --- |
| `--host` | `PROXCE_HOST` | `0.0.0.0` | address to listen on |
| `--port` | `PROXCE_PORT` | `8080` | port |
| `--tls-cert FILE` | `PROXCE_TLS_CERT` | none | PEM certificate chain (leaf first): serve over TLS |
| `--tls-key FILE` | `PROXCE_TLS_KEY` | none | PEM private key for the certificate |
| `--no-upgrade` | | | fetch `http://` pages over plain HTTP instead of trying HTTPS first |
| `--auth USER:PASS` | `PROXCE_AUTH` | none | require these proxy credentials |
| `--cache-ttl` | | `120` | seconds a simplified page is kept for Range requests |
| `-v` | | | log requests |

## Using it from browse

On the calculator: `Mode` → **Enable HTTP proxy** → **Configure proxy...**:

- **Host** and **Port**: the proxy's address. For a TLS listener, use the
  hostname its certificate is for, not an IP address.
- **Connect with TLS**: on for a TLS listener. Every page then goes through
  the simplifier.
- Username and password: blank unless proxce was started with `--auth`.

With a plain listener, type `http://` addresses to get simplified pages.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests
```

The tests run offline.

## Limits

- Only `:root`/`html` custom properties are resolved; variables set on
  other elements are not.
- Media queries other than those skipped above are not applied, so the
  desktop layout's colours are what browse gets.
- Pages built by JavaScript arrive as their initial HTML, as browse would
  see them anyway.
