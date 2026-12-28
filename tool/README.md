# Hướng dẫn cài đặt và sử dụng yt-dlp

**yt-dlp** là công cụ dòng lệnh mạnh mẽ giúp tải video, âm thanh, phụ đề và playlist từ YouTube cũng như hàng trăm trang web khác với chất lượng cao nhất.

---

## 1. Cài đặt & Cấu hình

### Cách 1: Cài đặt nhanh qua PowerShell (Khuyên dùng)
Mở **PowerShell** hoặc **Windows Terminal** và chạy lần lượt 2 lệnh sau để cài cả `yt-dlp` và `FFmpeg`:

```powershell
winget install yt-dlp.yt-dlp
winget install Gyan.FFmpeg
```

*Sau khi cài xong, hãy đóng cửa sổ terminal và mở lại một cửa sổ mới để Windows nhận diện lệnh.*

### Cách 2: Cài đặt thủ công (Dùng file `.exe`)
1. Tạo một thư mục cố định, ví dụ: `C:\yt-dlp`.
2. Tải file **`yt-dlp.exe`** mới nhất tại [GitHub Releases](https://github.com/yt-dlp/yt-dlp/releases/latest) và bỏ vào thư mục trên.
3. Tải **`ffmpeg-git-essentials.7z`** tại [gyan.dev (Codex FFmpeg)](https://www.gyan.dev/ffmpeg/builds/).
4. Giải nén file `.7z`, vào thư mục **`bin`**, copy 2 file **`ffmpeg.exe`** và **`ffprobe.exe`** đặt chung vào thư mục `C:\yt-dlp`.
5. *(Tùy chọn)* Thêm đường dẫn `C:\yt-dlp` vào biến môi trường **PATH** của Windows để có thể gọi lệnh `yt-dlp` từ bất kỳ thư mục nào.

### Kiểm tra & Cập nhật
* **Kiểm tra phiên bản:**
  ```powershell
  yt-dlp --version
  ```
* **Cập nhật khi gặp lỗi tải:**
  ```powershell
  yt-dlp -U
  ```
  *(Hoặc dùng `winget upgrade yt-dlp.yt-dlp` nếu bạn cài qua winget).*

---

## 2. Các lệnh tải video thông dụng

### Tải video chất lượng cao nhất (tự động ghép hình và tiếng)
```powershell
yt-dlp "LINK_VIDEO"
```

### Tải video định dạng MP4 (tương thích tốt nhất với Windows/điện thoại)
```powershell
yt-dlp -f "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b" "LINK_VIDEO"
```

### Xem danh sách chất lượng có sẵn trước khi tải
```powershell
yt-dlp -F "LINK_VIDEO"
```
Sau đó tải đúng mã chất lượng (ví dụ mã video là `137`, mã âm thanh là `140`):
```powershell
yt-dlp -f 137+140 "LINK_VIDEO"
```

### Tải video giới hạn độ phân giải (ví dụ tối đa 1080p)
```powershell
yt-dlp -S "res:1080" "LINK_VIDEO"
```

---

## 3. Các lệnh tải âm thanh (Nhạc / Podcast)

### Tải âm thanh và xuất ra file MP3 chất lượng cao nhất
```powershell
yt-dlp -x --audio-format mp3 --audio-quality 0 "LINK_VIDEO"
```

### Tải nhạc kèm ảnh bìa (thumbnail) và thông tin bài hát (metadata)
```powershell
yt-dlp -x --audio-format mp3 --audio-quality 0 --embed-thumbnail --add-metadata "LINK_VIDEO"
```

---

## 4. Tải Playlist & Phụ đề

### Tải cả playlist (tự động đánh số thứ tự)
```powershell
yt-dlp -o "%(playlist_index)02d - %(title)s.%(ext)s" "LINK_PLAYLIST"
```

### Tải video kèm phụ đề (tiếng Việt hoặc tiếng Anh)
```powershell
yt-dlp --write-subs --sub-langs "vi,en" "LINK_VIDEO"
```
*(Thêm `--embed-subs` nếu muốn gắn trực tiếp phụ đề vào trong file video).*

---

## 5. Mẹo hữu ích khác

* **Chỉ định thư mục lưu file (ví dụ lưu vào `D:\Downloads`):**
  ```powershell
  yt-dlp -P "D:\Downloads" "LINK_VIDEO"
  ```
* **Tải video yêu cầu đăng nhập (lấy cookie từ trình duyệt):**
  ```powershell
  yt-dlp --cookies-from-browser chrome "LINK_VIDEO"
  ```
  *(Có thể thay `chrome` bằng `edge`, `firefox`, hoặc `brave`).*
* **Cắt một đoạn video theo thời gian (ví dụ từ 01:00 đến 02:30):**
  ```powershell
  yt-dlp --download-sections "*01:00-02:30" "LINK_VIDEO"
  ```