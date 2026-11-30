---
name: presentation-creation
description: Create a presentation outline and slides from a brief or document
version: 1
triggers: [make a presentation, create slides, presentation]
inputs:
  - topic (string, required) — Presentation topic or brief
  - audience (string) — Who will watch it
  - slides (integer) — Number of slides, default 10
tools: [web_search, image_generate]
permissions: [network, write_files]
steps:
  - Clarify the goal and audience
  - Draft the storyline and slide titles
  - Write the content and speaker notes for each slide
  - Suggest visuals, using free images unless a budget is approved
  - Export the deck to the owner's output folder
validation:
  - One main idea per slide
  - Every fact has a source in the notes
output_format: Slide-by-slide outline with notes, plus the exported file path
failure_recovery:
  - If image generation is not approved, use placeholders with descriptions
examples:
  - 10 slide investor pitch for a Telugu learning app
---

# Presentation Creation

Create a presentation outline and slides from a brief or document.

## Rules

Keep slides short; put detail in speaker notes.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
