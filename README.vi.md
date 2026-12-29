# YouTube Music Desktop

[English](./README.md) | **Tiếng Việt**

Ứng dụng desktop Windows giúp tải, quản lý và nghe nhạc / video từ YouTube, viết bằng Python 3.10+, PyQt6, `yt-dlp`, `FFmpeg`, `Pillow`, `mutagen` và `SQLite`.

## Hướng dẫn cho người dùng cuối (Bản Portable)

- **Tiếng Việt:** [HUONG_DAN.txt](./HUONG_DAN.txt)
- **English:** [GUIDE_EN.txt](./GUIDE_EN.txt)

## Tính năng chính

- **Tách kiến trúc rõ ràng:** Control Plane (`src/ui/`) ↔ Data Plane (`src/core/`, `src/database/`, `src/utils/`).
- **Chống đơ giao diện (anti-freeze):** Quét metadata và tải file chạy nền trên `QThread`, giao tiếp với UI bằng `pyqtSignal`.
- **Chế độ Nhạc (MP3) & Video:**
  - Nhạc MP3 (128 / 192 / 256 / 320 kbps), tự cắt ảnh bìa vuông 1:1 (`Pillow`) và gắn tag **ID3v2.3** (UTF-16 tiếng Việt + ảnh bìa `APIC` bằng `mutagen`).
  - Video (`mp4` / `mkv` / `webm`, chất lượng `best` hoặc `360p`–`2160p`) kèm tùy chọn nhúng phụ đề (`vi,en` mặc định), thumbnail và metadata.
- **Smart Caching:** Kiểm tra `video_id` trong SQLite và xác minh file thực tế trên ổ đĩa; phát ngay nếu đã có cache hợp lệ.
- **Hàng đợi & tải trước (Prefetch Queue):** Hỗ trợ link đơn và playlist — tải và tùy chọn phát bài #1 ngay trong khi tải ngầm các bài tiếp theo; hỗ trợ hủy, thử lại, ưu tiên và thao tác hàng loạt.
- **Trình phát cân đối & đầy đủ:** Màn hình Đang phát tự cân đối tỷ lệ (40/60 cho đĩa nhạc vuông; 13:7 màn hình rộng cho video kèm nút Toàn màn hình & mở ngoài), Trộn bài (Shuffle), Lặp (`off` / `all` / `one`), chỉnh âm lượng, chọn thiết bị phát âm thanh (tự động fallback về mặc định hệ thống), chống giật thanh tua (Seek Bar).
- **Xem trước & tự động tải mô tả (description):** Hỗ trợ link đơn, playlist và tìm kiếm; tự động tải mô tả cho bài đang chọn (nhấp vào tiêu đề bài hát hoặc nút `i` trong playlist để xem chi tiết).
- **Cookie YouTube tối giản & hướng dẫn người mới:** Nút **Đăng nhập & Lấy Cookie** 1 chạm mở hồ sơ trình duyệt riêng, tự động chỉ giữ cookie xác thực YouTube/Google cần thiết (lọc bỏ cookie hết hạn, trùng lặp, theo dõi và website thừa). File `cookies.txt` thủ công được kiểm tra chỉ đọc để cảnh báo nếu có cookie thừa.
- **Playlist & Media trên máy:** Tạo/quản lý playlist âm thanh cục bộ (`.mp3`, `.wav`, `.flac`, `.m4a`, `.ogg`, `.aac`) và duyệt thư mục local (`.mp3`, `.mp4`, `.webp`), hỗ trợ xóa vào Recycle Bin.
- **Chống khóa file Windows:** Tự giải phóng file handle khỏi `QMediaPlayer` trước khi xóa hoặc ghi đè file.
- **Song ngữ & Giao diện sáng/tối:** Chuyển đổi nhanh Tiếng Việt (`vi`) / English (`en`) và theme Dark / Light (`src/ui/styles/`).
- **Đóng gói `.exe` Portable:** Tự tìm `ffmpeg.exe` / `ffprobe.exe` theo thứ tự ưu tiên: `config.json` (`ffmpeg_custom_path`) → `sys._MEIPASS/tool` → `<exe_dir>/tool` → `./tool` → `PATH`.

## Cấu trúc dự án

```text
.
├── main.py                  # Điểm khởi chạy & bắt lỗi startup
├── src/
│   ├── core/                # Config, downloader, player, queue, cache, local library, shuffle
│   ├── database/            # SQLite connection, migrations, download & playlist repositories
│   ├── i18n/                # Chuỗi song ngữ (vi.py, en.py)
│   ├── resources/           # Icon ứng dụng, ảnh bìa mặc định, asset UI
│   ├── ui/                  # MainWindow, widgets, icons, theme Dark/Light QSS
│   └── utils/               # Đường dẫn, log, chuẩn hóa tên file, thao tác file
├── tests/                   # Bộ kiểm thử pytest (24 file test)
├── tool/                    # Thư mục công cụ local (các file .exe được ignore khỏi Git)
├── build.spec               # Cấu hình PyInstaller (YTMusicDesktop.exe)
├── build.ps1 / build.bat    # Build local (tự sao lưu dữ liệu người dùng trong dist\)
├── release.ps1              # Build bản release sạch + nén zip + tạo mã SHA-256
├── HUONG_DAN.txt            # Hướng dẫn sử dụng bản portable (Tiếng Việt)
├── GUIDE_EN.txt             # Hướng dẫn sử dụng bản portable (English)
├── LICENSE                  # Thông báo giấy phép GPL-3.0
└── THIRD_PARTY_NOTICES.md   # Danh sách thư viện mã nguồn mở đi kèm
```

## Bắt đầu nhanh (Chạy từ mã nguồn)

### 1. Yêu cầu môi trường

- Windows 10/11 (64-bit)
- Python 3.10+
- `FFmpeg` / `FFprobe` và JavaScript runtime (khuyên dùng `Deno`, hoặc `Node.js`)

### 2. Cài đặt thư viện

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### 3. Chuẩn bị công cụ bên ngoài

Đặt `ffmpeg.exe`, `ffprobe.exe` và `deno.exe` (khuyên dùng để xử lý challenge JS từ YouTube) vào thư mục `tool/` — hoặc cài FFmpeg toàn hệ thống:

```powershell
winget install Gyan.FFmpeg
```

Xem chi tiết tại [tool/README.md](./tool/README.md). Các file nhị phân `tool/*.exe` không được đưa lên Git.

### 4. Chạy ứng dụng

```powershell
.venv\Scripts\python.exe main.py
```

### 5. Cập nhật `yt-dlp` khi YouTube thay đổi

```powershell
.venv\Scripts\python.exe -m pip install -U yt-dlp
```

## Cấu hình (`config.json`)

Ứng dụng chạy ở chế độ **Portable**, tự tạo `config.json`, `app.db`, `downloads\` và `logs\app.log` ngay cạnh `main.py` (hoặc cạnh `YTMusicDesktop.exe`).

| Khóa | Mô tả | Mặc định |
|---|---|---|
| `download_mode` | Chế độ tải mặc định (`audio` / `video`) | `"audio"` |
| `download_dir` | Thư mục lưu nhạc mặc định | `"downloads"` |
| `bitrate_kbps` | Chất lượng MP3 (`128`, `192`, `256`, `320`) | `320` |
| `video_format` | Định dạng video (`mp4`, `mkv`, `webm`) | `"mp4"` |
| `video_quality` | Độ phân giải video (`best`, `2160`..`360`) | `"best"` |
| `embed_subtitles` | Nhúng phụ đề vào file video | `false` |
| `subtitle_langs` | Ngôn ngữ phụ đề (phân cách bằng dấu phẩy) | `"vi,en"` |
| `filename_template` | Mẫu đặt tên file tải về | `"%(title)s - %(artist)s.%(ext)s"` |
| `theme` | Giao diện (`dark` / `light`) | `"dark"` |
| `language` | Ngôn ngữ UI (`vi` / `en`) | `"en"` |
| `max_concurrent_downloads` | Số luồng tải đồng thời (`1`–`3`) | `1` |
| `cookies_file` | Đường dẫn file cookie Netscape (`cookies.txt`) | `""` |
| `ffmpeg_custom_path` | Đường dẫn FFmpeg tùy chỉnh (file hoặc thư mục) | `""` |

## Chạy kiểm thử

```powershell
.venv\Scripts\pytest.exe -v
```

## Build & Đóng gói (`.exe` Windows)

### Build nội bộ (`dist\YTMusicDesktop\`)

Tự giữ nguyên dữ liệu cá nhân (`app.db`, `config.json`, `downloads\`, `logs\`) khi build lại:

```powershell
.\build.ps1
# hoặc nhấn đúp build.bat
```

Các cờ hỗ trợ: `-Clean`, `-ResetData`, `-SkipTests`, `-Launch`.

### Đóng gói bản phát hành sạch (`release\`)

Build độc lập không dính dữ liệu cá nhân, tự chép `HUONG_DAN.txt`, `GUIDE_EN.txt`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, nén `.zip` và xuất mã kiểm tra `.sha256`:

```powershell
.\release.ps1 -Version 1.0.4
```

## Hướng dẫn lấy Cookie YouTube (Cho người mới bắt đầu)

Bạn chỉ cần cookie khi YouTube yêu cầu xác minh không phải bot, giới hạn truy cập (HTTP 429), hoặc khi tải video riêng tư / hội viên.

1. **Khuyên dùng (1 chạm, không cần tiện ích):** Mở **Cài đặt → Mạng & Tài khoản → Tài khoản YouTube & Cookies**, bấm **Đăng nhập & Lấy Cookie** và đăng nhập YouTube trong cửa sổ trình duyệt riêng. App sẽ tự động lọc bỏ cookie thừa / hết hạn / theo dõi, chỉ giữ lại cookie xác thực YouTube/Google cần thiết và lưu vào `cookies.txt` (nếu chưa tự lưu thì bấm **Lưu ngay**).
2. **Thủ công (`cookies.txt`):** Đăng nhập `youtube.com`, cài tiện ích **Get cookies.txt LOCALLY**, **chỉ xuất cookie của `youtube.com`** (không xuất toàn bộ website) ở định dạng Netscape, sau đó chọn file tại **Cài đặt → File cookie (cookies.txt)**. App sẽ kiểm tra chỉ đọc và cảnh báo nếu file có cookie thừa hoặc domain lạ.
3. **Bảo mật:** Không chia sẻ file `cookies.txt`. Nên dùng tài khoản Google phụ nếu tải nhiều. Dùng **Làm mới Cookie** khi hết hạn hoặc **Đăng xuất & Xóa** để xóa cả `cookies.txt` và `yt_auth_profile\`.

## Khắc phục lỗi thường gặp

- **Lỗi "xác minh không phải bot" / HTTP 429:** Nhấn nút **Hướng dẫn lấy cookie** trên thẻ lỗi hoặc mở **Cài đặt → Mạng & Tài khoản → Hướng dẫn lấy cookie** và làm theo các bước trên. Không nên ưu tiên đọc cookie trực tiếp từ Chrome/Edge mới trên Windows do bảo mật DPAPI/App-Bound.
- **Không thấy mô tả (description) với URL playlist / `watch?v=...&list=...`:** App tự động tải chi tiết và mô tả cho bài đang chọn khi mở playlist; bạn có thể nhấp trực tiếp vào tiêu đề bài hát hoặc nút `(i)` để xem bài khác.
- **Lỗi tải sau một thời gian sử dụng:** Cập nhật `yt-dlp` tại **Cài đặt → Hệ thống & Bảo trì → Kiểm tra & Cập nhật yt-dlp** (hoặc `pip install -U yt-dlp` nếu chạy từ mã nguồn).
- **Lỗi khởi động / cần báo lỗi:** Kiểm tra file `logs\app.log` trong thư mục ứng dụng.

## Giấy phép & Tuân thủ

- Phân phối theo giấy phép **GPL-3.0** đối với phần hợp nhất có chứa PyQt6 và FFmpeg — xem [LICENSE](./LICENSE) và [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
- Người dùng tự chịu trách nhiệm tuân thủ Điều khoản dịch vụ của YouTube và luật bản quyền hiện hành.
