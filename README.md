# YouTube Music Desktop

**English** | [Tiếng Việt](./README.vi.md)

A Windows desktop application for downloading, organizing, and playing music and videos from YouTube, built with Python 3.10+, PyQt6, `yt-dlp`, `FFmpeg`, `Pillow`, `mutagen`, and `SQLite`.

## End-User Guides (Portable Build)

- **English:** [GUIDE_EN.txt](./GUIDE_EN.txt)
- **Tiếng Việt:** [HUONG_DAN.txt](./HUONG_DAN.txt)

## Key Features

- **Clean architecture:** Separates the Control Plane (`src/ui/`) from the Data Plane (`src/core/`, `src/database/`, `src/utils/`).
- **Responsive UI (anti-freeze):** Metadata fetching and downloads run on background `QThread` workers communicating via `pyqtSignal`.
- **Music (MP3) & Video modes:**
  - Audio MP3 (128 / 192 / 256 / 320 kbps) with square 1:1 cover art cropping (`Pillow`) and **ID3v2.3** tags (UTF-16 + embedded `APIC` cover via `mutagen`).
  - Video (`mp4` / `mkv` / `webm`, quality `best` or `360p`–`2160p`) with optional subtitles (`vi,en` by default), thumbnail, and metadata embedding.
- **Smart caching:** Checks `video_id` in SQLite and verifies file existence on disk to play cached tracks immediately.
- **Prefetch download queue:** Supports single links and playlists — downloads and optionally plays track #1 while prefetching the next items, with pause/cancel/retry/prioritize and bulk actions.
- **Playback controls:** Balanced Now Playing panel (40/60 square vinyl stage for audio; 13:7 widescreen cinema layout for video with fullscreen & external fallback), Shuffle, Repeat (`off` / `all` / `one`), volume control, selectable audio output device (with automatic fallback to system default), and seek-bar jitter protection.
- **Rich preview & auto-loading descriptions:** Single videos, playlists, and search results show track metadata and automatically load the selected track's description (click any track title or its info icon in a playlist to inspect details).
- **Minimal YouTube cookies & beginner guide:** Built-in 1-click isolated sign-in (`Sign in & Export Cookie`) automatically keeps only essential YouTube/Google auth cookies (drops expired, duplicate, tracking, and unrelated-site cookies). Manual `cookies.txt` files are audited read-only to warn about extra cookies.
- **Playlists & Local Media:** Create/manage custom local audio playlists (`.mp3`, `.wav`, `.flac`, `.m4a`, `.ogg`, `.aac`) and browse local folders (`.mp3`, `.mp4`, `.webp`) with Recycle Bin deletion support.
- **Windows file-lock safety:** Releases file handles from `QMediaPlayer` before deleting or overwriting media files.
- **Bilingual UI & themes:** Instant switch between Vietnamese (`vi`) and English (`en`), plus Dark and Light themes (`src/ui/styles/`).
- **Portable `.exe` packaging:** Automatically resolves `ffmpeg.exe` / `ffprobe.exe` in priority order: `config.json` (`ffmpeg_custom_path`) → `sys._MEIPASS/tool` → `<exe_dir>/tool` → `./tool` → `PATH`.

## Project Structure

```text
.
├── main.py                  # Application entry point & startup error handling
├── src/
│   ├── core/                # Config, downloader, player, queue, cache, local library, shuffle
│   ├── database/            # SQLite connection, migrations, download & playlist repositories
│   ├── i18n/                # Bilingual UI strings (vi.py, en.py)
│   ├── resources/           # App icon, default cover, UI assets
│   ├── ui/                  # MainWindow, widgets, icons, Dark/Light QSS themes
│   └── utils/               # Paths, logging, filename sanitization, file operations
├── tests/                   # Automated pytest test suite (24 test files)
├── tool/                    # Local binaries directory (binaries are git-ignored)
├── build.spec               # PyInstaller spec (YTMusicDesktop.exe)
├── build.ps1 / build.bat    # Local build scripts (preserves portable user data in dist\)
├── release.ps1              # Clean shareable release builder + zip + SHA-256
├── HUONG_DAN.txt            # Vietnamese portable end-user guide
├── GUIDE_EN.txt             # English portable end-user guide
├── LICENSE                  # GPL-3.0 license notice
└── THIRD_PARTY_NOTICES.md   # Bundled open-source component notices
```

## Quick Start (Run from Source)

### 1. Prerequisites

- Windows 10/11 (64-bit)
- Python 3.10+
- `FFmpeg` / `FFprobe` and a JavaScript runtime (`Deno` recommended, or `Node.js`)

### 2. Install Dependencies

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### 3. Prepare External Tools

Place `ffmpeg.exe`, `ffprobe.exe`, and `deno.exe` (recommended for YouTube JS challenges) inside `tool/` — or install FFmpeg globally via:

```powershell
winget install Gyan.FFmpeg
```

See [tool/README.md](./tool/README.md) for manual setup instructions. Binaries under `tool/*.exe` are excluded from Git.

### 4. Run the App

```powershell
.venv\Scripts\python.exe main.py
```

### 5. Update `yt-dlp` When YouTube Changes

```powershell
.venv\Scripts\python.exe -m pip install -U yt-dlp
```

## Configuration (`config.json`)

The app runs in **portable mode** and automatically generates `config.json`, `app.db`, `downloads\`, and `logs\app.log` beside `main.py` (or beside `YTMusicDesktop.exe`).

| Key | Description | Default |
|---|---|---|
| `download_mode` | Default download mode (`audio` / `video`) | `"audio"` |
| `download_dir` | Default audio output directory | `"downloads"` |
| `bitrate_kbps` | MP3 bitrate (`128`, `192`, `256`, `320`) | `320` |
| `video_format` | Video container (`mp4`, `mkv`, `webm`) | `"mp4"` |
| `video_quality` | Video resolution (`best`, `2160`..`360`) | `"best"` |
| `embed_subtitles` | Embed subtitles into video downloads | `false` |
| `subtitle_langs` | Comma-separated subtitle languages | `"vi,en"` |
| `filename_template` | Output filename template | `"%(title)s - %(artist)s.%(ext)s"` |
| `theme` | UI theme (`dark` / `light`) | `"dark"` |
| `language` | UI language (`vi` / `en`) | `"en"` |
| `max_concurrent_downloads` | Parallel download slots (`1`–`3`) | `1` |
| `cookies_file` | Path to Netscape `cookies.txt` | `""` |
| `ffmpeg_custom_path` | Custom FFmpeg executable or folder | `""` |

## Testing

```powershell
.venv\Scripts\pytest.exe -v
```

## Building & Packaging (Windows `.exe`)

### Local Build (`dist\YTMusicDesktop\`)

Preserves existing portable user data (`app.db`, `config.json`, `downloads\`, `logs\`) across rebuilds:

```powershell
.\build.ps1
# or double-click build.bat
```

Available flags: `-Clean`, `-ResetData`, `-SkipTests`, `-Launch`.

### Clean Portable Release (`release\`)

Builds an isolated bundle with no personal data, copies `HUONG_DAN.txt`, `GUIDE_EN.txt`, `LICENSE`, and `THIRD_PARTY_NOTICES.md`, and creates a `.zip` archive plus `.sha256` checksum:

```powershell
.\release.ps1 -Version 1.0.4
```

## Beginner Cookie Setup (Optional)

You only need cookies if YouTube asks to confirm you're not a bot, rate-limits requests (HTTP 429), or for private/members-only videos.

1. **Recommended (1-click, no extension):** Open **Settings → Network & Account → YouTube Account & Cookies**, click **Sign in & Export Cookie**, and sign in to YouTube in the isolated browser window. The app automatically filters out unnecessary/expired/tracking cookies, keeps only essential YouTube/Google auth cookies, and saves `cookies.txt` (click **Save Now** if auto-save does not trigger).
2. **Manual (`cookies.txt`):** Sign in to `youtube.com`, install **Get cookies.txt LOCALLY**, export **only `youtube.com`** cookies (do not export all sites) in Netscape format, and select the file under **Settings → Cookies file (cookies.txt)**. The app performs a read-only audit and warns if extra or non-YouTube cookies are present.
3. **Security:** Never share `cookies.txt`. Prefer a secondary Google account for heavy downloading. Use **Refresh Cookie** when expired or **Log out & Delete** to wipe both `cookies.txt` and `yt_auth_profile\`.

## Troubleshooting

- **"Confirm you're not a bot" / HTTP 429:** Click **Cookie setup guide** on the error card or open **Settings → Network & Account → Cookie Guide** and follow the steps above. Avoid direct browser cookie extraction for newer Chrome/Edge on Windows due to DPAPI/App-Bound encryption.
- **Description missing on playlist / `watch?v=...&list=...` URLs:** Click any track title or its `(i)` icon in the playlist preview — the app also automatically fetches full metadata and description for the initially selected track.
- **Downloads fail after some time:** Update `yt-dlp` via **Settings → System & Maintenance → Check & Update yt-dlp** (or `pip install -U yt-dlp` when running from source).
- **Startup or runtime errors:** Check `logs\app.log` in the application folder.

## License & Compliance

- Licensed under **GPL-3.0** where applicable due to bundled PyQt6 and FFmpeg components — see [LICENSE](./LICENSE) and [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
- Users are responsible for complying with YouTube's Terms of Service and applicable copyright laws.
