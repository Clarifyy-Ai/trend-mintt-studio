---
name: bug-fixing
description: Reproduce, diagnose and fix a reported bug with a test
version: 1
triggers: [fix the bug, bug fix, debug this]
inputs:
  - path (folder, required) — Repository folder
  - bug (text, required) — What goes wrong and how to reproduce it
tools: [code_search, code_read_file, code_run_tests, code_propose_fix, code_apply_patch]
permissions: [read_files, code_write, terminal]
steps:
  - Reproduce the bug or write a failing test that shows it
  - Find the root cause by reading the relevant code paths
  - Propose the smallest fix and explain why it works
  - Apply the patch (needs approval)
  - Run the tests and confirm the failing test now passes
validation:
  - A test covers the bug
  - The full test suite passes after the fix
  - The patch changes only what the fix needs
output_format: Root cause, patch diff, test results
failure_recovery:
  - If the bug cannot be reproduced, report what was tried and ask for details
  - If tests fail after the patch, undo it with code_undo and report
examples:
  - Fix the crash when the cart is empty in the projects/shop folder
---

# Bug Fixing

Reproduce, diagnose and fix a reported bug with a test.

## Rules

Never apply a patch without the owner's approval. Prefer a failing test first.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
