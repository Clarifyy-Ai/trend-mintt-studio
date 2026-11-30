---
name: market-research
description: Research a market with sizing, trends, customers and sources
version: 1
triggers: [market research, research the market]
inputs:
  - market (string, required) — Market or product category
  - region (string) — Geography, default India
tools: [web_search, web_fetch_page, web_answer]
permissions: [network]
steps:
  - Define the market scope and key questions
  - Search for size, growth, trends and regulation with dated sources
  - Identify customer segments and their needs
  - List the main players and pricing ranges
  - Summarize opportunities and risks
validation:
  - Every number has a source and a year
  - Sources are listed with links
output_format: Markdown brief with Market size, Trends, Customers, Players, Opportunities, Sources
failure_recovery:
  - If data is missing, say so instead of estimating silently
  - Prefer official statistics and reports over blogs
examples:
  - Market research for organic snacks in South India
---

# Market Research

Research a market with sizing, trends, customers and sources.

## Rules

Free web search tools first. Clearly separate facts from estimates.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
