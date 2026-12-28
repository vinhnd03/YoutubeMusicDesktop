from __future__ import annotations

import io
from pathlib import Path

from mutagen.id3 import ID3
from PIL import Image

from src.core.downloader import crop_and_encode_thumbnail, write_id3_tags


def test_crop_and_encode_thumbnail_outputs_square_jpeg() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (10, 80, 160)).save(buf, format="PNG")

    jpeg_bytes = crop_and_encode_thumbnail(buf.getvalue(), square=True, max_size=500)
    with Image.open(io.BytesIO(jpeg_bytes)) as result:
        assert result.format == "JPEG"
        assert result.size == (500, 500)


def test_write_id3_tags_writes_v23_unicode_and_cover(tmp_path: Path) -> None:
    mp3_file = tmp_path / "sample.mp3"
    mp3_file.write_bytes(b"\x00" * 128)

    buf = io.BytesIO()
    Image.new("RGB", (300, 300), (200, 50, 50)).save(buf, format="JPEG")
    cover = buf.getvalue()

    write_id3_tags(mp3_file, title="Nơi Này Có Anh", artist="Sơn Tùng M-TP", cover_jpeg=cover)

    tags = ID3(str(mp3_file))
    assert tags.version == (2, 3, 0)
    assert str(tags["TIT2"].text[0]) == "Nơi Này Có Anh"
    assert str(tags["TPE1"].text[0]) == "Sơn Tùng M-TP"
    apics = tags.getall("APIC")
    assert len(apics) == 1
    assert apics[0].data == cover
