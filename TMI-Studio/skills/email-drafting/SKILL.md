---
name: email-drafting
description: Draft emails for the owner to review; never sends
version: 1
triggers: [draft an email, write an email, reply to this email]
inputs:
  - purpose (text, required) — What the email should achieve
  - recipient (string) — Who it is for
  - tone (string) — Formal, friendly or brief
tools: [memory_search]
permissions: [email_draft, memory]
steps:
  - Gather context from the request and memory
  - Write a subject line and a clear draft
  - Offer one shorter alternative
  - Save the draft for the owner to review
validation:
  - Nothing was sent
  - The draft has a subject and a clear ask
output_format: Subject, draft body and a short alternative
failure_recovery:
  - If the recipient or purpose is unclear, ask one question before drafting
examples:
  - Draft a polite reminder to a client about an overdue invoice
---

# Email Drafting

Draft emails for the owner to review; never sends.

## Rules

DRAFT ONLY. This skill never sends, schedules or forwards email. The owner sends it themselves.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
