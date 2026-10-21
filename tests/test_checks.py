import asyncio
import ssl

import httpx

from healthcheck import checks
from healthcheck.evals import run_eval


def test_page_parser():
    p = checks.Page("https://x.com/")
    p.feed('<html lang="en"><title>Hi</title><meta name="description" content="d">'
           '<a href="/a">a</a><img src="/i.png"><img src="/j.png" alt=""><script src="/s.js"></script>'
           '<link rel="stylesheet" href="/c.css"><a data-copy-href="nav.key" href="/b">b</a>')
    assert (p.title, p.description, p.lang) == ("Hi", "d", "en")
    assert p.links == {"/a", "/b"} and p.assets == {"/i.png", "/j.png", "/s.js", "/c.css"}
    assert p.imgs_without_alt == 1  # alt="" is a valid choice for decorative images


def test_absolute_skips_non_pages():
    assert checks.absolute("https://x.com/a/", "b#top") == "https://x.com/a/b"
    for href in ["mailto:me@x.com", "tel:123", "javascript:void(0)", "/cdn-cgi/l/email-protection#abc"]:
        assert checks.absolute("https://x.com/", href) is None


def test_parse_robots():
    disallow, sitemaps = checks.parse_robots(
        "User-agent: Googlebot\nDisallow: /g\n\nUser-agent: *\nDisallow: /private # no\nAllow: /\n"
        "Sitemap: https://x.com/sitemap.xml")
    assert disallow == ["/private"] and sitemaps == ["https://x.com/sitemap.xml"]


def test_security_headers():
    r = httpx.Response(200, headers={"server": "nginx/1.18.0"}, request=httpx.Request("GET", "https://x.com/"))
    problems = {f.problem for f in checks.check_headers(r)}
    assert {"missing HSTS header", "missing Content-Security-Policy header",
            "missing X-Content-Type-Options header", "server software version exposed"} <= problems
    good = httpx.Response(200, request=httpx.Request("GET", "https://x.com/"), headers={
        "strict-transport-security": "max-age=31536000", "x-content-type-options": "nosniff",
        "content-security-policy": "default-src 'self'; frame-ancestors 'none'", "server": "cloudflare"})
    assert checks.check_headers(good) == []


def test_tls_expiry_levels(monkeypatch):
    def tls_with(days):
        if isinstance(days, Exception):
            def broken(host):
                raise days
            monkeypatch.setattr(checks, "cert_days_left", broken)
        else:
            monkeypatch.setattr(checks, "cert_days_left", lambda host: days)
        return [f.severity for f in asyncio.run(checks.check_tls("https://x.com"))]

    assert tls_with(5) == ["critical"] and tls_with(10) == ["high"] and tls_with(20) == ["medium"]
    assert tls_with(90) == []
    assert tls_with(ssl.SSLError("certificate has expired")) == ["critical"]
    assert asyncio.run(checks.check_tls("http://x.com")) == []  # no TLS to check


def test_planted_fault_eval(tmp_path):
    m = run_eval(use_llm=False, out=tmp_path / "eval.md")
    assert m["recall"] == 1.0 and m["precision"] == 1.0, (m["missed"], m["unexpected"])
    assert m["false_alarms_on_healthy_site"] == 0
    assert m["covered"] == m["findings"]  # every finding ends up in an incident
