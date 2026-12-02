# proxce: HTTP proxy that simplifies web pages for browse (TI-84 Plus CE).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# lxml ships manylinux wheels, so no compiler is needed.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY proxce ./proxce

RUN useradd --system --uid 10001 --no-create-home proxce
USER proxce

# Settings come from the environment (or options after the image name):
#   PROXCE_TLS_CERT, PROXCE_TLS_KEY  paths to the PEM certificate chain and
#                                    key; set both to serve the proxy over TLS
#                                    (renewed files are picked up live)
#   PROXCE_AUTH                      user:pass clients must send (default none)
#   PROXCE_PORT                      listening port (default 8080)
ENV PROXCE_HOST=0.0.0.0 \
    PROXCE_PORT=8080

EXPOSE 8080

ENTRYPOINT ["python", "-m", "proxce"]
CMD []
