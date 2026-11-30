---
name: database-diagnostics
description: Diagnose a database for integrity, slow queries, size and configuration issues
version: 1
triggers: [database diagnostics, check the database, slow queries]
inputs:
  - target (string, required) — SQLite file path or connection name
  - symptom (text) — What is going wrong
tools: [terminal_propose, code_read_file]
permissions: [database_read, read_files]
steps:
  - Connect read-only and record the engine version and size
  - Run integrity checks
  - List the largest tables and missing indexes
  - Review slow or frequent queries if logs are available
  - Recommend fixes; any write or migration needs approval (needs approval)
validation:
  - All checks ran read-only
  - Recommendations include the exact SQL to run
output_format: Health summary, findings table and recommended SQL
failure_recovery:
  - If the database is locked, retry later and report the lock holder if known
examples:
  - Diagnose why studio.db is slow
---

# Database Diagnostics

Diagnose a database for integrity, slow queries, size and configuration issues.

## Rules

Read-only by default. Never run DELETE, DROP, UPDATE or migrations without the owner's approval.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
