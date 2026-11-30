---
name: automated-qa
description: Run automated QA on a web app or build and report defects
version: 1
triggers: [run qa, test the app, automated qa]
inputs:
  - target (string, required) — URL of a local or staging app, or a project folder
  - scenarios (list) — User flows to test
tools: [browser_open, browser_click, browser_type, browser_snapshot, browser_screenshot, code_run_tests]
permissions: [browser, read_files, terminal]
steps:
  - Run the existing automated tests if a project folder was given
  - Walk through each scenario in the browser with test data only
  - Capture screenshots and console errors for failures
  - Retest failures once to rule out flakiness
  - Report defects with steps to reproduce
validation:
  - Each defect has reproduction steps and evidence
  - Only test data was used
output_format: QA report with pass/fail per scenario and a defect list
failure_recovery:
  - If the app is not running, report how to start it and stop
examples:
  - QA the checkout flow on http://localhost:3000
---

# Automated Qa

Run automated QA on a web app or build and report defects.

## Rules

Use local or staging environments with test data only. Never use real payment details or real accounts.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
