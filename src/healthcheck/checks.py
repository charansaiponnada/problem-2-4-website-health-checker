"""Checker agents: fast, free, read-only checks. Each one returns a list of Findings.

Only GET/HEAD requests. Pages are fetched from the target site only; outside links get one HEAD each.
"""
from __future__ import annotations

import asyncio
import re
import socket
import ssl
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse

import httpx

USER_AGENT = "website-health-checker/1.0 (read-only)"
# An honest user agent, plus the Accept header every browser sends: some CDNs block requests without it.
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
BOT_WALL = re.compile(r"captcha|challenge|just a moment|attention required", re.I)
SEVERITIES = ["low", "medium", "high", "critical"]
SLOW_S, VERY_SLOW_S = 2.0, 5.0
CERT_DAYS = [(7, "critical"), (14, "high"), (30, "medium")]
UNVERIFIABLE = {401, 403, 429, 999}  # bot walls on outside sites: not proof that a link is broken
SKIP_PATHS = ("/cdn-cgi/",)  # Cloudflare's own endpoints (e.g. email protection): JavaScript fixes them in a browser


@dataclass
class Finding:
    check: str
    severity: str
    url: str
    problem: str  # stable text, so the same problem gets the same fingerprint run after run
    evidence: str = ""  # the changing details (timings, status codes, days left)
    id: str = ""

    @property
    def key(self) -> str:
        return f"{self.check}|{self.url}|{self.problem}"


class Page(HTMLParser):
    """What the checks need from one HTML page."""

    def __init__(self, url: str):
        super().__init__()
        self.url, self.title, self.description, self.lang = url, None, None, None
        self.links, self.assets, self.imgs_without_alt = set(), set(), 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self._in_title, self.title = True, self.title or ""
        elif tag == "meta" and (a.get("name") or "").lower() == "description":
            self.description = a.get("content")
        elif tag == "a" and a.get("href"):
            self.links.add(a["href"])
        elif tag == "img":
            if a.get("src"):
                self.assets.add(a["src"])
            self.imgs_without_alt += a.get("alt") is None
        elif tag == "script" and a.get("src"):
            self.assets.add(a["src"])
        elif tag == "link" and a.get("href") and {"stylesheet", "icon"} & set((a.get("rel") or "").lower().split()):
            self.assets.add(a["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def absolute(base: str, href: str) -> str | None:
    """Full URL for a link, or None if it is not a web page or file we should test."""
    url = urldefrag(urljoin(base, href.strip()))[0]
    p = urlparse(url)
    if p.scheme not in ("http", "https") or p.path.startswith(SKIP_PATHS):
        return None
    return url


def site(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


async def fetch(client: httpx.AsyncClient, url: str, method: str = "GET"):
    """(response or None, error text, seconds). Never raises."""
    start = time.perf_counter()
    try:
        r = await client.request(method, url)
        return r, "", time.perf_counter() - start
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}: {e}"[:200], time.perf_counter() - start


def parse_robots(text: str) -> tuple[list[str], list[str]]:
    """Disallow rules for all bots, and sitemap URLs."""
    # ponytail: only the "User-agent: *" group, no wildcards; enough to stay out of places we were asked to avoid
    disallow, sitemaps, applies = [], [], False
    for line in text.splitlines():
        key, _, value = line.split("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            applies = value == "*"
        elif key == "disallow" and applies and value:
            disallow.append(value)
        elif key == "sitemap":
            sitemaps.append(value)
    return disallow, sitemaps


async def discover(client, home: str):
    """Planner: robots.txt rules + sitemap pages. Returns (pages, disallow rules, findings)."""
    findings, disallow, sitemaps = [], [], []
    robots_url = urljoin(home, "/robots.txt")
    r, err, _ = await fetch(client, robots_url)
    if r is not None and r.status_code == 200:
        disallow, sitemaps = parse_robots(r.text)
    else:
        findings.append(Finding("site", "low", robots_url, "robots.txt missing", err or f"HTTP {r.status_code}"))
    pages, todo = [], sitemaps or [urljoin(home, "/sitemap.xml")]
    for sm in todo[:5]:
        r, err, _ = await fetch(client, sm)
        if r is None or r.status_code != 200:
            findings.append(Finding("site", "low", sm, "sitemap missing", err or f"HTTP {r.status_code}"))
            continue
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
        if "<sitemapindex" in r.text:
            todo += locs  # one level of sitemap index
        else:
            pages += locs
    return pages, disallow, findings


def pick_pages(home: str, home_page: Page | None, sitemap_pages, disallow, max_pages: int) -> dict[str, str]:
    """Same-site pages from the sitemap and homepage links, minus robots.txt rules, capped.
    Returns {url: where it was found} ("" for the sitemap)."""
    candidates = [(u, "") for u in sitemap_pages]
    if home_page:
        candidates += [(absolute(home_page.url, h), home_page.url) for h in sorted(home_page.links)]
    seen, out = {home.rstrip("/")}, {}
    for u, found_on in candidates:
        if not u or site(u) != site(home) or u.rstrip("/") in seen:
            continue
        if any(urlparse(u).path.startswith(d) for d in disallow):
            continue
        seen.add(u.rstrip("/"))
        out[u] = found_on
    return dict(list(out.items())[: max(0, max_pages - 1)])


async def check_page(client, url: str, is_home: bool = False, found_on: str = ""):
    """Is the page up, fast, and complete? Returns (findings, Page or None, response or None)."""
    where = "homepage" if is_home else "page"
    r, err, secs = await fetch(client, url)
    if r is None:
        return [Finding("availability", "critical" if is_home else "high", url, f"{where} unreachable", err)], None, None
    if found_on and r.status_code in (404, 410):  # a dead page we only know from a link: report the link
        return [Finding("links", "medium", url, "broken link", f"HTTP {r.status_code}, found on {found_on}")], None, r
    if r.status_code in (403, 429, 503) and BOT_WALL.search(r.text[:20000]):  # people may get in; we cannot tell
        return [Finding("availability", "high", url, "checker blocked by bot protection",
                        f"HTTP {r.status_code}; allowlist user agent '{USER_AGENT}' in the CDN/firewall")], None, None
    if r.status_code >= 400:
        return [Finding("availability", "critical" if is_home else "high", url,
                        f"{where} returns HTTP {r.status_code}")], None, r
    findings = []
    if secs >= SLOW_S:
        findings.append(Finding("speed", "high" if secs >= VERY_SLOW_S else "medium", url, "slow page",
                                f"{secs:.1f}s to load"))
    if "html" not in r.headers.get("content-type", ""):
        return findings, None, r
    page = Page(str(r.url))
    page.feed(r.text)
    if not (page.title or "").strip():
        findings.append(Finding("seo", "medium", url, "missing <title>"))
    if not (page.description or "").strip():
        findings.append(Finding("seo", "low", url, "missing meta description"))
    if not page.lang:
        findings.append(Finding("accessibility", "low", url, "missing <html lang>"))
    if page.imgs_without_alt:
        findings.append(Finding("accessibility", "low", url, "images without alt text",
                                f"{page.imgs_without_alt} image(s)"))
    insecure = sorted(a for a in page.assets if a.startswith("http://"))
    if url.startswith("https://") and insecure:
        findings.append(Finding("security", "medium", url, "mixed content (http:// files on an https page)",
                                ", ".join(insecure[:3])))
    return findings, page, r


def check_headers(r: httpx.Response) -> list[Finding]:
    """Security headers on the homepage response."""
    url, h, f = str(r.url), r.headers, []
    csp = h.get("content-security-policy", "")
    if url.startswith("https://") and "strict-transport-security" not in h:
        f.append(Finding("security", "medium", url, "missing HSTS header", "browsers may try plain http first"))
    if not csp:
        f.append(Finding("security", "low", url, "missing Content-Security-Policy header"))
    if "x-content-type-options" not in h:
        f.append(Finding("security", "low", url, "missing X-Content-Type-Options header"))
    if "x-frame-options" not in h and "frame-ancestors" not in csp:
        f.append(Finding("security", "low", url, "no clickjacking protection (X-Frame-Options or frame-ancestors)"))
    if re.search(r"\d", h.get("server", "")):
        f.append(Finding("security", "low", url, "server software version exposed", h["server"]))
    return f


def cert_days_left(host: str, port: int = 443) -> float:
    ctx = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=10) as sock, ctx.wrap_socket(sock, server_hostname=host) as s:
        expires = ssl.cert_time_to_seconds(s.getpeercert()["notAfter"])
    return (expires - time.time()) / 86400


async def check_tls(url: str) -> list[Finding]:
    if not url.startswith("https://"):
        return []
    try:
        days = await asyncio.to_thread(cert_days_left, urlparse(url).hostname)
    except OSError as e:  # includes ssl errors: expired, wrong host, untrusted
        return [Finding("tls", "critical", url, "TLS certificate invalid or unreachable", str(e)[:200])]
    for limit, severity in CERT_DAYS:
        if days < limit:
            return [Finding("tls", severity, url, "TLS certificate expires soon", f"{days:.0f} days left")]
    return []


async def check_https_redirect(client, url: str) -> list[Finding]:
    if not url.startswith("https://"):
        return []
    http_url = "http://" + url[len("https://"):]
    r, err, _ = await fetch(client, http_url)
    if r is None or not str(r.url).startswith("https://"):
        return [Finding("security", "medium", http_url, "http:// does not redirect to https://",
                        err or f"ended at {r.url}")]
    return []


async def check_email_dns(client, url: str) -> list[Finding]:
    """A domain that receives email needs SPF and DMARC, or its mail lands in spam. DNS over HTTPS, no extra library."""
    domain = site(url)
    if not domain or domain == "localhost" or re.fullmatch(r"[\d.]+", domain):
        return []

    async def txt(name, rtype="TXT"):
        r, _, _ = await fetch(client, f"https://dns.google/resolve?name={name}&type={rtype}")
        return None if r is None or r.status_code != 200 else [a.get("data", "") for a in r.json().get("Answer", [])]

    mx, spf, dmarc = await asyncio.gather(txt(domain, "MX"), txt(domain), txt(f"_dmarc.{domain}"))
    if not mx:  # no mail for this domain, or DNS lookup failed: nothing to say
        return []
    f = []
    if spf is not None and not any("v=spf1" in a.lower() for a in spf):
        f.append(Finding("email", "low", domain, "no SPF record", "mail from this domain may land in spam"))
    if dmarc is not None and not any("v=dmarc1" in a.lower() for a in dmarc):
        f.append(Finding("email", "low", domain, "no DMARC record", "mail from this domain may land in spam"))
    return f


async def check_links(client, pages: dict[str, Page], already_checked: set[str], max_links: int):
    """Every link and file on the checked pages, each URL tested once. Returns (findings, number tested)."""
    found: dict[str, tuple[str, str]] = {}  # url -> (link or asset, page it was found on)
    for page in pages.values():
        for kind, hrefs in (("asset", page.assets), ("link", page.links)):
            for href in sorted(hrefs):
                u = absolute(page.url, href)
                if u and u.rstrip("/") not in already_checked and u not in found:
                    found[u] = (kind, page.url)
    todo = list(found)[:max_links]

    async def test(url):
        r, err, _ = await fetch(client, url, "HEAD")
        if r is not None and r.status_code in (405, 501):  # some servers refuse HEAD
            r, err, _ = await fetch(client, url)
        return url, r, err

    findings = []
    for url, r, err in await asyncio.gather(*(test(u) for u in todo)):
        inside = site(url) == site(next(iter(pages), url))
        if r is not None and (r.status_code < 400 or (not inside and r.status_code in UNVERIFIABLE)):
            continue
        kind, source = found[url]
        if kind == "asset":
            severity, problem = ("high" if inside else "medium"), "broken image, script or stylesheet"
        elif not inside:
            severity, problem = "low", "broken outside link"
        elif r is not None and r.status_code >= 500:
            severity, problem = "high", "linked page has a server error"
        else:
            severity, problem = "medium", "broken link"
        findings.append(Finding("links", severity, url, problem,
                                f"{err or 'HTTP ' + str(r.status_code)}, found on {source}"))
    return findings, len(todo)
