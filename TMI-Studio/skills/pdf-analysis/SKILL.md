---
name: pdf-analysis
description: Extract, summarize and answer questions about PDF documents
version: 1
triggers: [analyze this pdf, summarize the pdf, pdf analysis]
inputs:
  - file (file, required) — PDF file path
  - questions (list) — Questions to answer from the document
tools: [vision_ocr, memory_add]
permissions: [read_files]
steps:
  - Extract the text, using OCR for scanned pages
  - Outline the document structure
  - Summarize the key points and figures
  - Answer each question with page references
validation:
  - Every answer cites a page number
  - Quotes match the document text
output_format: Summary, key figures table, answers with page references
failure_recovery:
  - If the PDF is encrypted, ask the owner for an unlocked copy
  - If OCR quality is low, flag the affected pages
examples:
  - Summarize contract.pdf and list all payment deadlines
---

# Pdf Analysis

Extract, summarize and answer questions about PDF documents.

## Rules

Works on local files only. Never upload the document to a third-party service.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
