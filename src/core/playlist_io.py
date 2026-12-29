from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from src.core.models import PlaylistItemRecord


def export_m3u8(
    target_path: Path,
    items: Iterable[PlaylistItemRecord],
    relative_paths: bool = False,
) -> int:
    """Write playlist items to a UTF-8 .m3u8 file atomically. Returns item count."""
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#EXTM3U"]
    count = 0
    for item in items:
        dur = max(0, int(item.duration_sec or 0))
        display = f"{item.artist} - {item.title}" if (item.artist and item.title) else (item.title or Path(item.file_path).stem)
        lines.append(f"#EXTINF:{dur},{display}")
        fp = Path(item.file_path)
        if relative_paths:
            try:
                entry_str = os.path.relpath(fp, dest.parent)
            except ValueError:
                entry_str = str(fp)
        else:
            entry_str = str(fp)
        lines.append(entry_str)
        count += 1

    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    return count


def parse_m3u8(source_path: Path) -> list[tuple[Path, str, str, int]]:
    """Parse an .m3u/.m3u8 file into (resolved_path, title, artist, duration_sec) tuples."""
    src = Path(source_path)
    base_dir = src.parent
    raw_lines = src.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    results: list[tuple[Path, str, str, int]] = []
    pending_title = ""
    pending_artist = ""
    pending_dur = 0

    for raw in raw_lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            meta = line[len("#EXTINF:") :]
            dur_part, _, label_part = meta.partition(",")
            try:
                pending_dur = max(0, int(float(dur_part.strip())))
            except ValueError:
                pending_dur = 0
            label = label_part.strip()
            if " - " in label:
                artist, title = label.split(" - ", 1)
                pending_artist = artist.strip()
                pending_title = title.strip()
            else:
                pending_artist = ""
                pending_title = label
            continue
        if line.startswith("#"):
            continue

        candidate = Path(line)
        resolved = candidate if candidate.is_absolute() else (base_dir / candidate)
        try:
            resolved = resolved.resolve()
        except OSError:
            pass
        results.append(
            (
                resolved,
                pending_title or resolved.stem,
                pending_artist,
                pending_dur,
            )
        )
        pending_title = ""
        pending_artist = ""
        pending_dur = 0

    return results
