# Website health: https://aintropy.ai

**Status: DEGRADED** | checked 2026-10-21T04:13:51+00:00 | 15 pages, 56 links | 8.01s | reasoning: rules ($0.0000)

6 findings in 5 groups. Worst: missing HSTS header (medium).

## Incidents

| severity | incident | action | owner | fix |
|---|---|---|---|---|
| medium | missing HSTS header | open_ticket | security | Add the missing header or redirect in the CDN or web server config. |
| low | no DMARC record | ignore | devops | Add SPF and DMARC TXT records at the DNS provider. |
| low | missing Content-Security-Policy header | ignore | security | Add the missing header or redirect in the CDN or web server config. |
| low | no clickjacking protection (X-Frame-Options or frame-ancestors) | ignore | security | Add the missing header or redirect in the CDN or web server config. |
| low | missing meta description (2 places) | ignore | content | Add the missing title or description in the page template. |

## Findings

| id | severity | check | problem | url | evidence |
|---|---|---|---|---|---|
| F1 | medium | security | missing HSTS header | https://aintropy.ai | browsers may try plain http first |
| F2 | low | email | no DMARC record | aintropy.ai | mail from this domain may land in spam |
| F3 | low | security | missing Content-Security-Policy header | https://aintropy.ai |  |
| F4 | low | security | no clickjacking protection (X-Frame-Options or frame-ancestors) | https://aintropy.ai |  |
| F5 | low | seo | missing meta description | https://aintropy.ai/solutions/nj_opendata/ |  |
| F6 | low | seo | missing meta description | https://aintropy.ai/solutions/seattle_legal/ |  |
