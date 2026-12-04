<p align="center"><img src="docs/icon.png" width="110" alt="WallShell icon"></p>
<h1 align="center">WallShell</h1>
<p align="center"><i>your desktop, alive with every moment</i></p>

WallShell is a free Windows app that changes your desktop wallpaper — pictures **and** live videos — by
date, date range, Hijri date, weekday, or time of day. Example: the UAE flag on 2 December, a calm
video every evening, a special picture on your birthday.

## Features
- **Smart schedule** – Gregorian and Hijri (Umm al-Qura) dates, ranges, weekdays, every day, time of day
- **Live wallpapers** – any video file or link, looping, with a built-in FFmpeg player (Lively optional)
- **Quality boost** – fit any picture to your screen and upscale to 2K / 4K / 8K, on your own PC
- **AI Studio** – fix, sharpen and "make it live" effects (fog, sparks, snow, rain…)
- **Styles** – very realistic, semi-cartoon or cartoon, for pictures and videos
- **AI redraw** – real photo, realistic game graphics or cinematic look (your OpenRouter account, or free with a local Stable Diffusion Forge)
- **Upright pictures** – sideways/upside-down photos are turned the right way automatically
- **AI Assistant (optional)** – sign in with **your own** AI account (ChatGPT, OpenRouter, Ollama…); no API key needed for the main options
- **Private local accounts** – security questions and Google/Microsoft recovery, all stored only on your PC
- **English & العربية**, light/dark themes, clock, backups

## Privacy
Everything stays on your PC. No ads, no analytics, no tracking.
Read the [Terms of Use and Privacy Policy](https://mub7ark399.github.io/WallShell/privacy.html).

## Run from source
```
pip install customtkinter pillow hijridate yt-dlp numpy opencv-python "pyjwt[crypto]"
winget install Gyan.FFmpeg
python wallpaper_calendar.py
```

## Build the Microsoft Store package
See `store_kit/` — copy `package_identity.example.json` → `package_identity.json` and
`wallshell_release.example.json` → `wallshell_release.json`, fill them in, then run
`Build Store Package.bat`.

## License
MIT — see [LICENSE](LICENSE). Third-party components: [ThirdPartyNotices.txt](ThirdPartyNotices.txt).
