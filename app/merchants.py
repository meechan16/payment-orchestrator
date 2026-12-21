"""Merchants, their API keys and their webhook URLs.

A key is 256 random bits shown once, at creation. Only its SHA-256 is stored: with that much entropy a fast hash
is enough, and lookups stay one indexed read. A merchant can hold several keys, so rotating is "create the new
key, deploy it, revoke the old one", with no moment where nothing works.
"""
import ipaddress
import secrets
import socket
from urllib.parse import urlsplit

from . import config
from .db import hash_key, new_id, tx

KEY_PREFIX_LEN = 12


def new_api_key():
    return "sk_" + secrets.token_urlsafe(32)


def add_key(c, merchant_id, api_key=None):
    """Store a key for a merchant. Returns (key row, the key itself)."""
    api_key = api_key or new_api_key()
    row = c.execute("""INSERT INTO api_keys (id, merchant_id, prefix, key_hash) VALUES (%s,%s,%s,%s)
                       ON CONFLICT (key_hash) DO UPDATE SET revoked_at=NULL
                         WHERE api_keys.merchant_id = excluded.merchant_id
                       RETURNING id, merchant_id, prefix, created_at, last_used_at, revoked_at""",
                    (new_id("key"), merchant_id, api_key[:KEY_PREFIX_LEN], hash_key(api_key))).fetchone()
    return row, api_key


def create(name, webhook_url=None, merchant_id=None, api_key=None, webhook_secret=None):
    """Create a merchant with one API key. Returns (merchant, api key, webhook secret); show both secrets once."""
    if webhook_url:
        check_webhook_url(webhook_url)
    webhook_secret = webhook_secret or "whsec_" + secrets.token_urlsafe(24)
    with tx() as c:
        m = c.execute("""INSERT INTO merchants (id, name, webhook_url, webhook_secret) VALUES (%s,%s,%s,%s)
                         ON CONFLICT (id) DO UPDATE SET name=excluded.name, webhook_url=excluded.webhook_url,
                           webhook_secret=excluded.webhook_secret, disabled_at=NULL
                         RETURNING id, name, webhook_url, disabled_at""",
                      (merchant_id or new_id("mer"), name, webhook_url, webhook_secret)).fetchone()
        _, api_key = add_key(c, m["id"], api_key)
    return m, api_key, webhook_secret


def authenticate(api_key):
    """The merchant that owns this key, or None if the key is unknown, revoked or its merchant is disabled."""
    with tx() as c:
        m = c.execute("""SELECT m.*, k.id AS key_id FROM api_keys k JOIN merchants m ON m.id = k.merchant_id
                         WHERE k.key_hash=%s AND k.revoked_at IS NULL AND m.disabled_at IS NULL""",
                      (hash_key(api_key),)).fetchone()
        if m:  # at most one write a minute per key, so busy keys don't turn every read into a write
            c.execute("""UPDATE api_keys SET last_used_at=now() WHERE id=%s
                         AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')""", (m["key_id"],))
    return m


def revoke_key(key_id, merchant_id=None):
    with tx() as c:
        return c.execute("""UPDATE api_keys SET revoked_at=coalesce(revoked_at, now())
                            WHERE id=%s AND (%s::text IS NULL OR merchant_id=%s)
                            RETURNING id, merchant_id, prefix, created_at, last_used_at, revoked_at""",
                         (key_id, merchant_id, merchant_id)).fetchone()


# ---- webhook URLs --------------------------------------------------------------------------------

class UnsafeWebhookUrl(ValueError):
    pass


def _is_mock_shop(parts):
    """The demo's own receiver, configured by the operator rather than by a merchant."""
    mocks = urlsplit(config.MOCKS_URL)
    return (parts.scheme, parts.hostname, parts.port) == (mocks.scheme, mocks.hostname, mocks.port)


def check_webhook_url(url):
    """Refuse URLs that would make our servers call themselves or the private network (SSRF).

    Checked when a URL is saved and again before every delivery, because DNS can change in between.
    ALLOW_PRIVATE_WEBHOOKS lets the local demo deliver to the mock shop.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise UnsafeWebhookUrl("Webhook URL must be an absolute http(s) URL")
    if parts.username or parts.password:
        raise UnsafeWebhookUrl("Webhook URL must not contain credentials")
    if config.ALLOW_PRIVATE_WEBHOOKS or _is_mock_shop(parts):
        return
    if parts.scheme != "https":
        raise UnsafeWebhookUrl("Webhook URL must use https")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as e:
        raise UnsafeWebhookUrl(f"Webhook host does not resolve: {parts.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise UnsafeWebhookUrl(f"Webhook host {parts.hostname} points at a private or reserved address")
