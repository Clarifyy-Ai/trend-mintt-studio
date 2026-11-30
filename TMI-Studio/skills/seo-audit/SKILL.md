---
name: seo-audit
description: Audit a site's on-page and technical SEO and propose fixes
version: 1
triggers: [seo audit, improve seo]
inputs:
  - url (url, required) — Site to audit
  - keywords (list) — Target keywords
tools: [web_fetch_page, web_search, browser_open, browser_snapshot]
permissions: [network, browser]
steps:
  - Fetch robots.txt and the sitemap
  - Check titles, meta descriptions, headings, canonical tags and structured data
  - Check internal linking, broken links and page speed signals
  - Check how the site ranks for the target keywords with free search
  - Prioritize fixes by effort and impact
validation:
  - Each issue names the page and the exact element
  - No changes were made to the site
output_format: Markdown report with Technical, On-page, Content, Keyword findings and a prioritized fix list
failure_recovery:
  - If the sitemap is missing, crawl from the home page instead
examples:
  - SEO audit for https://example.com targeting handmade sarees
---

# Seo Audit

Audit a site's on-page and technical SEO and propose fixes.

## Rules

Read-only. Free tools only unless the owner provides a paid SEO API budget.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
