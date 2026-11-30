---
name: repository-audit
description: Complete audit of a code repository for structure, tests, security and maintainability
version: 1
triggers: [repository audit, audit the repo, code audit]
inputs:
  - path (folder, required) — Repository folder
  - focus (string) — Optional focus area such as security or tests
tools: [code_list_files, code_search, code_read_file, code_run_tests]
permissions: [read_files, terminal]
steps:
  - List the files and identify languages, frameworks and entry points
  - Read the README, dependency manifests and CI configuration
  - Search for hard-coded secrets, unsafe calls and outdated dependencies
  - Run the existing test suite (needs approval)
  - Review error handling, logging and duplicated code
  - Summarize risks with file paths and suggested fixes
validation:
  - Every issue cites a file path
  - Secrets are reported by location only, never by value
  - No files were modified
output_format: Markdown report with Overview, Findings by severity, Test results and Recommendations
failure_recovery:
  - If tests cannot run, report the command and error and continue the static review
  - Skip binary and vendored folders
examples:
  - Audit the projects/shop folder with a focus on security
---

# Repository Audit

Complete audit of a code repository for structure, tests, security and maintainability.

## Rules

Read-only unless the owner approves a fix. Never print secret values found in files.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
