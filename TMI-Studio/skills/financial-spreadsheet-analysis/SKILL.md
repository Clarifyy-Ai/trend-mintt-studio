---
name: financial-spreadsheet-analysis
description: Analyze a financial spreadsheet for totals, trends, anomalies and ratios
version: 1
triggers: [analyze the spreadsheet, financial analysis, analyze my expenses]
inputs:
  - file (file, required) — XLSX or CSV file
  - period (string) — Period to analyze
tools: [code_read_file, terminal_propose]
permissions: [read_files]
steps:
  - Load the sheets and detect headers, dates and currency columns
  - Clean obvious data issues and list what was changed
  - Compute totals, monthly trends and key ratios
  - Flag anomalies such as duplicates, outliers and missing months
  - Summarize findings with charts described in text
validation:
  - Totals reconcile with the source sheet
  - The original file is not modified
output_format: Markdown summary with tables of totals, trends and anomalies
failure_recovery:
  - If columns are ambiguous, list the assumption made for each
examples:
  - Analyze expenses_2026.xlsx and show the top 5 spending categories
---

# Financial Spreadsheet Analysis

Analyze a financial spreadsheet for totals, trends, anomalies and ratios.

## Rules

Analysis only; this is not investment advice. Work on a copy, never overwrite the owner's file.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
