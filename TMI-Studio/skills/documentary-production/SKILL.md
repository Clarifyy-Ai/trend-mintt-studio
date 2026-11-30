---
name: documentary-production
description: Produce a documentary episode with the existing research, script, voice and render pipeline
version: 1
triggers: [documentary, episode, make a video about]
inputs:
  - topic (string, required) — Episode topic
  - language (string) — Narration language, default Telugu
  - duration_minutes (number) — Target length
tools: [web_search, web_fetch_page, image_generate, video_slideshow]
permissions: [network, read_files, write_files, media_render, paid_api]
steps:
  - Research the topic with cited sources
  - Write the script and get the owner's review of the outline
  - Generate narration with local voice, or a paid voice only within budget (needs approval)
  - Collect or generate visuals within the budget
  - Render the episode with the existing pipeline
  - Run video QC and report the output file
validation:
  - The script cites its sources
  - The rendered file exists and passes video QC
  - Spend stays within the approved budget
output_format: Episode folder path, script, sources list and QC result
failure_recovery:
  - If a paid step is not approved, fall back to free local voices and stock visuals
  - If rendering fails, keep intermediate assets and report the failing stage
examples:
  - Make a 10 minute Telugu documentary about the Konark Sun Temple
---

# Documentary Production

Produce a documentary episode with the existing research, script, voice and render pipeline.

## Rules

Uses the existing documentary pipeline (research -> script -> voice -> render -> QC). Paid generation needs the owner's spend approval.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
