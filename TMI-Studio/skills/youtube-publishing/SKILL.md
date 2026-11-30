---
name: youtube-publishing
description: Prepare a video for YouTube and upload it as PRIVATE only after owner approval
version: 1
triggers: [publish to youtube, upload to youtube, youtube upload]
inputs:
  - video_path (file, required) — Rendered video file
  - title (string, required) — Video title
  - description (text) — Video description
  - tags (list) — Tags
tools: [web_search]
permissions: [read_files, network, youtube_upload]
steps:
  - Check the video file exists and plays, and read its duration and resolution
  - Draft the title, description, tags and chapters
  - Show the owner the final metadata and thumbnail for review
  - Upload as private (needs approval)
  - Report the video link and remind the owner that it stays private until they publish it
validation:
  - Privacy status is private
  - The owner approved the upload
  - Title is at most 100 characters
output_format: Metadata summary and the private video link
failure_recovery:
  - If YouTube credentials are missing, stop and ask the owner to connect YouTube in Settings
  - If the upload fails, keep the drafted metadata and report the error
examples:
  - Upload renders/episode12.mp4 as private with a Telugu title
---

# Youtube Publishing

Prepare a video for YouTube and upload it as PRIVATE only after owner approval.

## Rules

Uploads are ALWAYS private. Never set public or unlisted, never schedule publishing; the owner publishes manually.

## How to run

Follow the steps in order. Steps marked (needs approval) pause for the owner. Check every validation item before reporting, and use the failure recovery notes when a step fails.
