---
description: Clip a YouTube or Twitch link into captioned 9:16 shorts (one streamer per clip) with the local OpenShorts
argument-hint: <url> [--clips N] [--min S] [--max S] [--start h:mm:ss] [--end h:mm:ss] [--name folder]
allowed-tools: PowerShell, Bash, Read
---

Clip this link with the self-hosted OpenShorts on this PC: $ARGUMENTS

1. Turn the arguments into a call to `%USERPROFILE%\openshorts\clip.ps1`. The URL is
   the first argument. Map the options: `--clips N` -> `-Clips N`, `--min S` ->
   `-Min S`, `--max S` -> `-Max S`, `--start T` -> `-Start T`, `--end T` -> `-End T`,
   `--name X` -> `-Name X`, `--cleanup` -> `-Cleanup`, `--no-split` -> `-NoSplit`
   (use `-NoSplit` for vlogs, podcasts and anything that isn't a stream or a streamer
   compilation: it keeps the model's moments whole). Example:
   `& "$env:USERPROFILE\openshorts\clip.ps1" "<url>" -Clips 5`
   If no URL was given, ask for one and stop.
2. Run it in the background. It takes about 1 minute per minute of video on this PC's
   CPU, plus about 1-2 minutes per clip. A rerun with the same link reuses the
   finished job, so it only redoes the cuts.
3. When it finishes, report its summary: each clip's title, length, the one-streamer
   check result, and the output folder (`%USERPROFILE%\openshorts\clips\<name>_final\`).
   If a clip says `CHECK`, open its frame sheet (path in the summary) and look at it
   before you report.
4. If it fails because Docker isn't running, tell the user to start Docker Desktop.
   Don't publish or post anything.
