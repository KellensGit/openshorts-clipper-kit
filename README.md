# OpenShorts Clipper Kit for Windows

Turn long YouTube and Twitch videos into captioned vertical (9:16) clips on your own Windows PC. Clip picking runs on a local AI model, so there is no AI bill and no watermark.

This is an add-on kit for [OpenShorts](https://github.com/mutonby/openshorts) by mutonby (MIT). OpenShorts does the heavy lifting: downloading, transcribing, cutting, reframing and captions. This repo adds a Windows setup guide, a one-click starter, a command-line clipper and a few dashboard fixes. It is not affiliated with the OpenShorts project.

## How it works

1. OpenShorts downloads the video and transcribes the speech.
2. [Ollama](https://ollama.com) runs the `qwen2.5:7b` model on your PC. It reads the transcript and picks the best moments.
3. OpenShorts cuts each moment, reframes it to 9:16 and burns in captions.
4. You review, edit and download the clips in the dashboard at `http://localhost:5175`.

## What's in the kit

| File | What it does |
|---|---|
| `start-clipper.cmd` | Starts Ollama, Docker Desktop and OpenShorts, then opens the dashboard in Chrome |
| `clip.ps1` and `tools/clip_core.py` | Clip a link from PowerShell, with one streamer per clip |
| `docker-compose.override.yml` | Adds a `clips\` folder that OpenShorts' cleanup never touches |
| `dashboard/public/open-job.html` | Opens any job in the dashboard by its ID |
| `patches/dashboard-fixes.patch` | The dashboard fixes listed under [What the patch changes](#what-the-patch-changes) |
| `claude/commands/clip.md` | Optional `/clip` command for Claude Code |
| `.env.example` | The settings to use, with no keys in it |

## Hardware and speed

Tested on one laptop: Intel Core Ultra 7 155H, 32 GB RAM, Windows 11, no NVIDIA GPU. Everything ran on the CPU.

| Video length | Clips | Time until the last clip was cut |
|---|---|---|
| 14 min | 6 | about 25 min |
| 47 min | 11 to 13 | about 52 min |
| 49 min | 11 | about 55 to 65 min |

Plan for roughly 1 to 2 times the length of the video. `clip.ps1` then needs another 1 to 2 minutes per clip for its own recut and captions. OpenShorts also supports NVIDIA GPUs, which its README covers; this kit has not been tested with one.

## Setup

You need about 5 GB of disk space for the AI model, plus room for the Docker images and your videos.

### 1. Install the prerequisites

In PowerShell **as administrator**, then restart the PC:

```powershell
wsl --install
```

After the restart, in a normal PowerShell window:

```powershell
winget install Docker.DockerDesktop
winget install Git.Git
winget install Ollama.Ollama
```

Open Docker Desktop once and wait until it says **Engine running**. Then open a new PowerShell window for the next steps.

### 2. Download the AI model

```powershell
ollama pull qwen2.5:7b
setx OLLAMA_CONTEXT_LENGTH 16384
```

Quit Ollama from the system tray and open it again from the Start menu, so it picks up the new setting. With Ollama's smaller default context, long transcripts can be cut off without any warning.

### 3. Get OpenShorts and this kit

Keep OpenShorts in `%USERPROFILE%\openshorts`, because the starter script looks for it there. The patch was made against commit `5da5b83`, so check out that version:

```powershell
cd $env:USERPROFILE
git clone https://github.com/mutonby/openshorts.git
git -C openshorts checkout 5da5b83
```

Download this repo to `%USERPROFILE%\openshorts-clipper-kit`, then copy the files in and apply the patch:

```powershell
$kit = "$env:USERPROFILE\openshorts-clipper-kit"
cd $env:USERPROFILE\openshorts
Copy-Item $kit\clip.ps1, $kit\start-clipper.cmd, $kit\docker-compose.override.yml .
New-Item -ItemType Directory -Force tools, clips | Out-Null
Copy-Item $kit\tools\clip_core.py tools\
Copy-Item $kit\dashboard\public\open-job.html dashboard\public\
Copy-Item $kit\.env.example .env
git apply $kit\patches\dashboard-fixes.patch
```

If you already have a `.env`, add the lines from `.env.example` to it instead of replacing it.

### 4. Build and start

```powershell
docker compose up -d --build backend frontend
```

The first build downloads a lot and can take a while. When it finishes, open `http://localhost:5175/#app`.

### 5. Add an Upload-Post key

The dashboard will not start a job until an [Upload-Post](https://www.upload-post.com) API key is saved under **Settings**, even if you never post from it. They have a free tier. You do not need a Gemini key once `LLM_BASE_URL` is set. `clip.ps1` needs neither key.

### 6. Make a desktop shortcut (optional)

Right-click `start-clipper.cmd`, then choose **Show more options > Send to > Desktop (create shortcut)**.

## Daily use

### Dashboard

1. Run `start-clipper.cmd`. After a reboot, Docker can take a few minutes to start.
2. Paste a YouTube or Twitch link, or upload a video file.
3. Confirm that you have the rights to the video, and start the job.
4. Clips appear as they finish. From each card you can edit the cut, captions, framing and hook, then download it.

Download what you want to keep: with the settings in this kit, dashboard jobs are deleted after 7 days.

### Open an older job

The dashboard only shows the last job started from that browser. To open another one, use its ID, which is the name of its folder in `output\`:

```
http://localhost:5175/open-job.html?job=JOB_ID
```

### Command line

`clip.ps1` is aimed at streams and streamer compilations. It detects when the streamer on screen changes, and recuts each clip so it stays with one person.

```powershell
cd $env:USERPROFILE\openshorts
.\clip.ps1 "https://www.youtube.com/watch?v=VIDEO_ID"
.\clip.ps1 "https://www.twitch.tv/videos/123456789" -Start 1:00:00 -End 1:20:00 -Clips 5
.\clip.ps1 "https://www.youtube.com/watch?v=VIDEO_ID" -NoSplit
```

If Windows blocks the script, run it with `powershell -ExecutionPolicy Bypass -File .\clip.ps1 "LINK"`.

| Option | Meaning |
|---|---|
| `-Clips 5` | Keep at most this many clips |
| `-Min 12 -Max 60` | Shortest and longest clip, in seconds |
| `-Start` / `-End` | Only keep moments in this range. The whole video is still processed, so this does not save time |
| `-NoSplit` | Skip streamer detection. Use it for vlogs and podcasts |
| `-Name` | Name of the output folder |
| `-Cleanup` | Delete the working files afterwards |

Finished clips go to `clips\<name>_final\` and are not deleted automatically. Running the same link again reuses the finished job while it still exists, and replaces the clips in that folder.

### Claude Code (optional)

Copy the command file, then type `/clip LINK` in [Claude Code](https://claude.com/claude-code):

```powershell
New-Item -ItemType Directory -Force $env:USERPROFILE\.claude\commands | Out-Null
Copy-Item $env:USERPROFILE\openshorts-clipper-kit\claude\commands\clip.md $env:USERPROFILE\.claude\commands\
```

OpenShorts also ships its own agent skill in `skills\openshorts`.

## What the patch changes

- **Failed jobs say why.** The dashboard shows the job's own reason under "Generation failed."
- **Hooks are off by default.** A hook is the headline burned onto the start of a clip. To turn hooks on, tick "auto hook titles on clips" under **advanced options**.
- **Hooks can always be removed.** "Remove hook from clip" was missing on clips that appeared while their job was still running, until the page was reloaded.

To undo the patch, run `git apply -R` with the same patch file inside the `openshorts` folder. After changing any dashboard file from Windows, run `docker restart openshorts-frontend` and reload the page.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Gemini Error: Connection refused` | Ollama is not running. The message says Gemini even when you use Ollama. Run `start-clipper.cmd` |
| Ollama stops when another app closes or updates | It was started by that app. Start it from the Start menu or with `start-clipper.cmd` |
| "This video is age-restricted" | Retrying will not help. Upload the video file, or set `YOUTUBE_COOKIES` in `.env`. Cookies are a login to your account, so use a spare one and keep them private |
| The dashboard asks for an API key | See [step 5](#5-add-an-upload-post-key) |
| The dashboard does not show my job | Use the [open-job link](#open-an-older-job) |
| `clips folder not mounted` | Check that `docker-compose.override.yml` is in the `openshorts` folder, then run `docker compose up -d backend frontend` |
| The `openshorts-renderer` container is stopped or keeps restarting | This setup does not start it, and the clips here were made without it |
| The patch does not apply | You are on a different OpenShorts version. Check out `5da5b83` |

## Limits

- The clip picker only reads the transcript. It cannot see the picture, so it misses moments that are purely visual, and videos without speech fail.
- A 7B model picks worse moments than a large cloud model, and its titles can repeat. OpenShorts can use Google Gemini instead: remove the two `LLM_` lines from `.env`, restart the backend and add a Gemini key under **Settings**. The transcript is then sent to Google.
- The dashboard and API have no login. Keep ports 5175 and 8000 on your own network, and do not forward them to the internet.

## Copyright

Only clip videos you own or have permission to use, such as those from creators who allow clipping. You are responsible for following the rules of the creator and of the platform.

## License and credits

The files in this kit are [MIT licensed](LICENSE). [OpenShorts](https://github.com/mutonby/openshorts) is a separate project under its own MIT license; all credit for the clipping engine and the dashboard goes to its authors.
