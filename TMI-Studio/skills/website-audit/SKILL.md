---
name: website-audit
description: Audit a website for broken pages, speed, accessibility and security basics
version: 1
triggers: [website audit, audit my site, check my website]
inputs:
  - url (url, required) — Home page of the site to audit
  - max_pages (integer) — Pages to crawl, default 20
tools: [web_fetch_page, browser_open, browser_snapshot, browser_screenshot]
permissions: [network, browser]
steps:
  - Open the home page and confirm it loads over HTTPS
  - Crawl internal links up to max_pages and record status codes
  - Check titles, meta descriptions, headings, image alt text and mobile viewport
  - Note slow pages, large images and console errors
  - Check security headers and mixed content
  - Write the findings ranked by impact with a fix for each
validation:
  - Every finding names the page URL
  - Broken links list the status code
  - No changes were made to the site
output_format: Markdown report with Summary, Critical, Warnings, Passed checks and Fix list
failure_recovery:
  - If the site blocks the crawler, audit only the pages opened in the browser
  - If a page times out, record it as unreachable and continue
examples:
  - Audit https://example.com and list the top 10 fixes
---

# Website Audit

Audit a website for broken pages, speed, accessibility and security basics.

## Rules

Read-only audit. Never submit forms, log in, or change anything on the site.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
