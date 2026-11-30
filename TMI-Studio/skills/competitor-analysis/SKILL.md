---
name: competitor-analysis
description: Compare competitors on product, pricing, positioning and channels
version: 1
triggers: [competitor analysis, compare competitors]
inputs:
  - company (string, required) — Our company or product
  - competitors (list) — Known competitors; found automatically if empty
tools: [web_search, web_fetch_page, browser_open, browser_snapshot]
permissions: [network, browser]
steps:
  - Identify the top competitors if none were given
  - Collect product features, pricing and target customers for each
  - Review their websites, social channels and recent news
  - Build a comparison table
  - Recommend where we can differentiate
validation:
  - Each competitor row cites a source
  - Pricing shows the date it was checked
output_format: Comparison table plus SWOT-style notes and recommendations
failure_recovery:
  - If pricing is hidden, mark it as not public
examples:
  - Compare our meal-kit service with the top 4 competitors in Hyderabad
---

# Competitor Analysis

Compare competitors on product, pricing, positioning and channels.

## Rules

Public information only. Do not create accounts or contact competitors.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
