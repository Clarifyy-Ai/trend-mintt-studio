---
name: report-generation
description: Turn data, notes or research into a structured report
version: 1
triggers: [write a report, generate a report, weekly report]
inputs:
  - subject (string, required) — What the report covers
  - sources (list) — Files, links or notes to use
  - format (string) — Markdown, DOCX or PDF
tools: [web_fetch_page, memory_search]
permissions: [read_files, write_files, network]
steps:
  - Collect and read the sources
  - Outline the report with an executive summary first
  - Write each section with data and citations
  - Add tables for key numbers
  - Save the report to the owner's output folder
validation:
  - The executive summary is at most 150 words
  - Every claim traces to a source
output_format: Report file path plus the executive summary
failure_recovery:
  - If a source cannot be read, list it as missing in an appendix
examples:
  - Weekly sales report from sales_week47.csv
---

# Report Generation

Turn data, notes or research into a structured report.

## Rules

Write for a busy reader. Put conclusions first.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
