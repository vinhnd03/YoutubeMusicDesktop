from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _make_painter(pixmap: QPixmap, color: str, stroke: float = 1.9) -> QPainter:
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    return painter


def _draw_play(p: QPainter, color: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    path = QPainterPath()
    path.moveTo(7.5, 4.8)
    path.lineTo(18.0, 11.0)
    path.lineTo(7.5, 17.2)
    path.closeSubpath()
    p.drawPath(path)


def _draw_pause(p: QPainter, color: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(6.0, 4.8, 3.6, 12.4), 1.0, 1.0)
    p.drawRoundedRect(QRectF(12.4, 4.8, 3.6, 12.4), 1.0, 1.0)


def _draw_stop(p: QPainter, color: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(5.5, 5.5, 11.0, 11.0), 1.8, 1.8)


def _draw_stop_all(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(3.0, 3.0, 16.0, 16.0))
    p.setBrush(p.pen().color())
    p.drawRoundedRect(QRectF(8.0, 8.0, 6.0, 6.0), 1.0, 1.0)


def _draw_download(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(11.0, 3.8), QPointF(11.0, 13.5))
    p.drawLine(QPointF(7.0, 10.0), QPointF(11.0, 14.0))
    p.drawLine(QPointF(15.0, 10.0), QPointF(11.0, 14.0))
    p.drawLine(QPointF(4.5, 17.5), QPointF(17.5, 17.5))


def _draw_settings(p: QPainter, color: str) -> None:
    p.drawEllipse(QRectF(7.6, 7.6, 6.8, 6.8))
    p.drawEllipse(QRectF(4.6, 4.6, 12.8, 12.8))
    pen = QPen(QColor(color), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    for dx, dy in ((0, -7.8), (0, 7.8), (-7.8, 0), (7.8, 0), (-5.5, -5.5), (5.5, -5.5), (-5.5, 5.5), (5.5, 5.5)):
        p.drawPoint(QPointF(11.0 + dx, 11.0 + dy))


def _draw_folder(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(3.2, 6.5)
    path.lineTo(8.5, 6.5)
    path.lineTo(10.3, 8.5)
    path.lineTo(18.8, 8.5)
    path.lineTo(18.8, 17.2)
    path.lineTo(3.2, 17.2)
    path.closeSubpath()
    p.drawPath(path)


def _draw_refresh(p: QPainter, _color: str) -> None:
    rect = QRectF(4.3, 4.3, 13.4, 13.4)
    p.drawArc(rect, 35 * 16, 290 * 16)
    p.drawLine(QPointF(15.2, 4.2), QPointF(17.8, 7.8))
    p.drawLine(QPointF(17.8, 7.8), QPointF(13.8, 8.2))


def _draw_trash(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(4.5, 6.5), QPointF(17.5, 6.5))
    p.drawLine(QPointF(8.5, 6.5), QPointF(8.5, 4.2))
    p.drawLine(QPointF(8.5, 4.2), QPointF(13.5, 4.2))
    p.drawLine(QPointF(13.5, 4.2), QPointF(13.5, 6.5))
    p.drawRoundedRect(QRectF(6.2, 6.5, 9.6, 11.8), 1.2, 1.2)
    p.drawLine(QPointF(9.5, 9.6), QPointF(9.5, 15.2))
    p.drawLine(QPointF(12.5, 9.6), QPointF(12.5, 15.2))


def _draw_cancel(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(6.2, 6.2), QPointF(15.8, 15.8))
    p.drawLine(QPointF(15.8, 6.2), QPointF(6.2, 15.8))


def _draw_priority(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(11.0, 17.2), QPointF(11.0, 5.2))
    p.drawLine(QPointF(6.5, 9.5), QPointF(11.0, 4.8))
    p.drawLine(QPointF(15.5, 9.5), QPointF(11.0, 4.8))


def _draw_clear(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(4.0, 6.5), QPointF(14.5, 6.5))
    p.drawLine(QPointF(4.0, 11.0), QPointF(12.5, 11.0))
    p.drawLine(QPointF(4.0, 15.5), QPointF(10.5, 15.5))
    p.drawLine(QPointF(13.8, 12.8), QPointF(18.2, 17.2))
    p.drawLine(QPointF(18.2, 12.8), QPointF(13.8, 17.2))


def _draw_volume(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(4.0, 8.8)
    path.lineTo(7.8, 8.8)
    path.lineTo(12.0, 5.0)
    path.lineTo(12.0, 17.0)
    path.lineTo(7.8, 13.2)
    path.lineTo(4.0, 13.2)
    path.closeSubpath()
    p.drawPath(path)
    p.drawArc(QRectF(11.0, 7.2, 5.2, 7.6), -60 * 16, 120 * 16)
    p.drawArc(QRectF(12.0, 4.5, 7.2, 13.0), -60 * 16, 120 * 16)


def _draw_mute(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(4.0, 8.8)
    path.lineTo(7.8, 8.8)
    path.lineTo(12.0, 5.0)
    path.lineTo(12.0, 17.0)
    path.lineTo(7.8, 13.2)
    path.lineTo(4.0, 13.2)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(14.5, 8.2), QPointF(19.0, 13.8))
    p.drawLine(QPointF(19.0, 8.2), QPointF(14.5, 13.8))


def _draw_search(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(4.0, 4.0, 10.5, 10.5))
    p.drawLine(QPointF(13.2, 13.2), QPointF(18.0, 18.0))


def _draw_music(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(9.0, 16.0), QPointF(9.0, 6.0))
    p.drawLine(QPointF(17.5, 14.5), QPointF(17.5, 4.5))
    p.drawLine(QPointF(9.0, 6.0), QPointF(17.5, 4.5))
    p.drawEllipse(QRectF(4.6, 14.2, 4.8, 3.8))
    p.drawEllipse(QRectF(13.1, 12.7, 4.8, 3.8))


def _draw_video(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(3.0, 6.0, 12.0, 10.0), 1.8, 1.8)
    path = QPainterPath()
    path.moveTo(15.2, 9.2)
    path.lineTo(19.2, 6.8)
    path.lineTo(19.2, 15.2)
    path.lineTo(15.2, 12.8)
    path.closeSubpath()
    p.drawPath(path)


def _draw_prev(p: QPainter, color: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(4.8, 5.2, 2.4, 11.6), 1.0, 1.0)
    path = QPainterPath()
    path.moveTo(16.8, 5.2)
    path.lineTo(8.2, 11.0)
    path.lineTo(16.8, 16.8)
    path.closeSubpath()
    p.drawPath(path)


def _draw_next(p: QPainter, color: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(14.8, 5.2, 2.4, 11.6), 1.0, 1.0)
    path = QPainterPath()
    path.moveTo(5.2, 5.2)
    path.lineTo(13.8, 11.0)
    path.lineTo(5.2, 16.8)
    path.closeSubpath()
    p.drawPath(path)


def _draw_shuffle(p: QPainter, _color: str) -> None:
    path1 = QPainterPath()
    path1.moveTo(3.5, 7.0)
    path1.lineTo(7.5, 7.0)
    path1.lineTo(14.5, 15.0)
    path1.lineTo(18.5, 15.0)
    p.drawPath(path1)
    p.drawLine(QPointF(16.2, 12.7), QPointF(18.6, 15.0))
    p.drawLine(QPointF(16.2, 17.3), QPointF(18.6, 15.0))

    path2 = QPainterPath()
    path2.moveTo(3.5, 15.0)
    path2.lineTo(7.5, 15.0)
    path2.lineTo(9.8, 12.4)
    p.drawPath(path2)

    path3 = QPainterPath()
    path3.moveTo(12.2, 9.6)
    path3.lineTo(14.5, 7.0)
    path3.lineTo(18.5, 7.0)
    p.drawPath(path3)
    p.drawLine(QPointF(16.2, 4.7), QPointF(18.6, 7.0))
    p.drawLine(QPointF(16.2, 9.3), QPointF(18.6, 7.0))


def _draw_repeat(p: QPainter, _color: str) -> None:
    top = QPainterPath()
    top.moveTo(4.0, 10.5)
    top.lineTo(4.0, 8.2)
    top.quadTo(4.0, 6.2, 6.0, 6.2)
    top.lineTo(17.8, 6.2)
    p.drawPath(top)
    p.drawLine(QPointF(15.4, 3.8), QPointF(18.0, 6.2))
    p.drawLine(QPointF(15.4, 8.6), QPointF(18.0, 6.2))

    bottom = QPainterPath()
    bottom.moveTo(18.0, 11.5)
    bottom.lineTo(18.0, 13.8)
    bottom.quadTo(18.0, 15.8, 16.0, 15.8)
    bottom.lineTo(4.2, 15.8)
    p.drawPath(bottom)
    p.drawLine(QPointF(6.6, 13.4), QPointF(4.0, 15.8))
    p.drawLine(QPointF(6.6, 18.2), QPointF(4.0, 15.8))


def _draw_repeat_one(p: QPainter, color: str) -> None:
    _draw_repeat(p, color)
    p.drawLine(QPointF(11.3, 8.8), QPointF(11.3, 13.2))
    p.drawLine(QPointF(9.9, 9.7), QPointF(11.3, 8.8))


def _draw_image(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(3.2, 4.5, 15.6, 13.0), 1.8, 1.8)
    p.drawEllipse(QRectF(6.2, 7.2, 2.8, 2.8))
    path = QPainterPath()
    path.moveTo(4.5, 15.8)
    path.lineTo(9.0, 11.4)
    path.lineTo(12.2, 14.3)
    path.lineTo(14.8, 11.8)
    path.lineTo(17.5, 15.8)
    p.drawPath(path)


def _draw_home(p: QPainter, _color: str) -> None:
    roof = QPainterPath()
    roof.moveTo(3.2, 10.6)
    roof.lineTo(11.0, 3.8)
    roof.lineTo(18.8, 10.6)
    p.drawPath(roof)
    body = QPainterPath()
    body.moveTo(5.6, 9.2)
    body.lineTo(5.6, 17.8)
    body.lineTo(16.4, 17.8)
    body.lineTo(16.4, 9.2)
    p.drawPath(body)
    p.drawLine(QPointF(9.6, 17.8), QPointF(9.6, 13.2))
    p.drawLine(QPointF(12.4, 17.8), QPointF(12.4, 13.2))
    p.drawLine(QPointF(9.6, 13.2), QPointF(12.4, 13.2))


def _draw_external_link(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(10.0, 5.2)
    path.lineTo(5.2, 5.2)
    path.lineTo(5.2, 17.2)
    path.lineTo(16.8, 17.2)
    path.lineTo(16.8, 12.2)
    p.drawPath(path)
    p.drawLine(QPointF(12.4, 4.6), QPointF(17.6, 4.6))
    p.drawLine(QPointF(17.6, 4.6), QPointF(17.6, 9.8))
    p.drawLine(QPointF(17.4, 4.8), QPointF(10.4, 11.8))


def _draw_clock(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(3.5, 3.5, 15.0, 15.0))
    p.drawLine(QPointF(11.0, 6.8), QPointF(11.0, 11.2))
    p.drawLine(QPointF(11.0, 11.2), QPointF(14.2, 13.0))


def _draw_eye(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(2.8, 11.0)
    path.quadTo(11.0, 4.0, 19.2, 11.0)
    path.quadTo(11.0, 18.0, 2.8, 11.0)
    p.drawPath(path)
    p.drawEllipse(QRectF(8.6, 8.6, 4.8, 4.8))


def _draw_calendar(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(3.6, 5.4, 14.8, 13.0), 1.8, 1.8)
    p.drawLine(QPointF(3.6, 9.6), QPointF(18.4, 9.6))
    p.drawLine(QPointF(7.6, 3.6), QPointF(7.6, 6.8))
    p.drawLine(QPointF(14.4, 3.6), QPointF(14.4, 6.8))


def _draw_database(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(4.2, 3.6, 13.6, 4.4))
    p.drawLine(QPointF(4.2, 5.8), QPointF(4.2, 16.0))
    p.drawLine(QPointF(17.8, 5.8), QPointF(17.8, 16.0))
    p.drawArc(QRectF(4.2, 8.8, 13.6, 4.4), 0, -180 * 16)
    p.drawArc(QRectF(4.2, 13.8, 13.6, 4.4), 0, -180 * 16)


def _draw_warning(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(11.0, 3.6)
    path.lineTo(19.0, 17.8)
    path.lineTo(3.0, 17.8)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(11.0, 8.8), QPointF(11.0, 13.0))
    p.drawPoint(QPointF(11.0, 15.4))


def _draw_queue(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(4.0, 6.4), QPointF(18.0, 6.4))
    p.drawLine(QPointF(4.0, 11.2), QPointF(18.0, 11.2))
    p.drawLine(QPointF(4.0, 16.0), QPointF(12.2, 16.0))
    p.drawLine(QPointF(15.6, 13.8), QPointF(15.6, 18.2))
    p.drawLine(QPointF(13.4, 16.0), QPointF(17.8, 16.0))


def _draw_info(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(3.5, 3.5, 15.0, 15.0))
    p.drawLine(QPointF(11.0, 10.2), QPointF(11.0, 15.2))
    p.drawPoint(QPointF(11.0, 7.2))


def _draw_history(p: QPainter, _color: str) -> None:
    p.drawArc(QRectF(4.0, 4.0, 14.0, 14.0), 40 * 16, 290 * 16)
    p.drawLine(QPointF(4.0, 4.6), QPointF(4.0, 8.6))
    p.drawLine(QPointF(4.0, 8.6), QPointF(8.0, 8.6))
    p.drawLine(QPointF(11.0, 7.2), QPointF(11.0, 11.4))
    p.drawLine(QPointF(11.0, 11.4), QPointF(13.8, 13.2))


def _draw_playlist(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(3.6, 6.2), QPointF(13.8, 6.2))
    p.drawLine(QPointF(3.6, 10.8), QPointF(12.2, 10.8))
    p.drawLine(QPointF(3.6, 15.4), QPointF(10.0, 15.4))
    p.drawLine(QPointF(16.6, 15.0), QPointF(16.6, 6.0))
    p.drawLine(QPointF(16.6, 6.0), QPointF(19.2, 7.4))
    p.drawEllipse(QRectF(12.6, 13.6, 4.2, 3.2))


def _draw_plus(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(11.0, 4.5), QPointF(11.0, 17.5))
    p.drawLine(QPointF(4.5, 11.0), QPointF(17.5, 11.0))


def _draw_arrow_up(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(11.0, 17.2), QPointF(11.0, 4.8))
    p.drawLine(QPointF(6.2, 9.6), QPointF(11.0, 4.8))
    p.drawLine(QPointF(15.8, 9.6), QPointF(11.0, 4.8))


def _draw_arrow_down(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(11.0, 4.8), QPointF(11.0, 17.2))
    p.drawLine(QPointF(6.2, 12.4), QPointF(11.0, 17.2))
    p.drawLine(QPointF(15.8, 12.4), QPointF(11.0, 17.2))


def _draw_edit(p: QPainter, _color: str) -> None:
    path = QPainterPath()
    path.moveTo(4.2, 17.8)
    path.lineTo(5.0, 13.8)
    path.lineTo(14.8, 4.0)
    path.lineTo(18.0, 7.2)
    path.lineTo(8.2, 17.0)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(12.6, 6.2), QPointF(15.8, 9.4))


def _draw_mini_player(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(3.2, 4.4, 15.6, 13.2), 2.0, 2.0)
    p.drawRoundedRect(QRectF(10.6, 10.6, 6.2, 5.0), 1.0, 1.0)


def _draw_eq(p: QPainter, _color: str) -> None:
    for x, y_top, y_bot, knob_y in ((6.0, 4.5, 17.5, 9.0), (11.0, 4.5, 17.5, 13.0), (16.0, 4.5, 17.5, 7.5)):
        p.drawLine(QPointF(x, y_top), QPointF(x, y_bot))
        p.setBrush(p.pen().color())
        p.drawEllipse(QPointF(x, knob_y), 1.8, 1.8)
        p.setBrush(Qt.BrushStyle.NoBrush)


def _draw_lyrics(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(4.0, 3.6, 14.0, 14.8), 1.8, 1.8)
    p.drawLine(QPointF(7.2, 7.8), QPointF(14.8, 7.8))
    p.drawLine(QPointF(7.2, 11.2), QPointF(14.8, 11.2))
    p.drawLine(QPointF(7.2, 14.6), QPointF(12.0, 14.6))


def _draw_help(p: QPainter, _color: str) -> None:
    p.drawEllipse(QRectF(3.4, 3.4, 15.2, 15.2))
    arc = QPainterPath()
    arc.moveTo(8.5, 8.6)
    arc.quadTo(8.8, 6.2, 11.0, 6.2)
    arc.quadTo(13.4, 6.2, 13.4, 8.4)
    arc.quadTo(13.4, 10.2, 11.0, 10.8)
    arc.lineTo(11.0, 12.2)
    p.drawPath(arc)
    p.drawPoint(QPointF(11.0, 15.2))


def _draw_fullscreen(p: QPainter, _color: str) -> None:
    for sx, sy, dx, dy in ((4.0, 4.0, 4.5, 4.5), (18.0, 4.0, -4.5, 4.5), (4.0, 18.0, 4.5, -4.5), (18.0, 18.0, -4.5, -4.5)):
        p.drawLine(QPointF(sx, sy), QPointF(sx + dx, sy))
        p.drawLine(QPointF(sx, sy), QPointF(sx, sy + dy))


def _draw_pin(p: QPainter, _color: str) -> None:
    p.drawLine(QPointF(8.0, 4.2), QPointF(14.0, 4.2))
    p.drawLine(QPointF(9.0, 4.2), QPointF(8.0, 10.5))
    p.drawLine(QPointF(13.0, 4.2), QPointF(14.0, 10.5))
    p.drawLine(QPointF(6.5, 10.5), QPointF(15.5, 10.5))
    p.drawLine(QPointF(11.0, 10.5), QPointF(11.0, 18.2))


def _draw_expand(p: QPainter, _color: str) -> None:
    p.drawRoundedRect(QRectF(3.5, 3.5, 15.0, 15.0), 2.0, 2.0)
    p.drawLine(QPointF(11.0, 11.0), QPointF(16.0, 6.0))
    p.drawLine(QPointF(12.2, 6.0), QPointF(16.0, 6.0))
    p.drawLine(QPointF(16.0, 6.0), QPointF(16.0, 9.8))


_DRAWERS = {
    "play": _draw_play,
    "pause": _draw_pause,
    "stop": _draw_stop,
    "stop_all": _draw_stop_all,
    "download": _draw_download,
    "settings": _draw_settings,
    "folder": _draw_folder,
    "refresh": _draw_refresh,
    "trash": _draw_trash,
    "cancel": _draw_cancel,
    "priority": _draw_priority,
    "clear": _draw_clear,
    "volume": _draw_volume,
    "mute": _draw_mute,
    "search": _draw_search,
    "music": _draw_music,
    "video": _draw_video,
    "prev": _draw_prev,
    "next": _draw_next,
    "shuffle": _draw_shuffle,
    "repeat": _draw_repeat,
    "repeat_one": _draw_repeat_one,
    "image": _draw_image,
    "home": _draw_home,
    "external_link": _draw_external_link,
    "clock": _draw_clock,
    "eye": _draw_eye,
    "calendar": _draw_calendar,
    "database": _draw_database,
    "warning": _draw_warning,
    "queue": _draw_queue,
    "info": _draw_info,
    "history": _draw_history,
    "playlist": _draw_playlist,
    "plus": _draw_plus,
    "arrow_up": _draw_arrow_up,
    "arrow_down": _draw_arrow_down,
    "edit": _draw_edit,
    "mini_player": _draw_mini_player,
    "eq": _draw_eq,
    "lyrics": _draw_lyrics,
    "help": _draw_help,
    "fullscreen": _draw_fullscreen,
    "pin": _draw_pin,
    "expand": _draw_expand,
}


def theme_icon_color(theme: str) -> str:
    return "#1f2937" if theme == "light" else "#e6e9ef"


@lru_cache(maxsize=128)
def get_icon(name: str, color: str = "#e6e9ef", size: int = 22) -> QIcon:
    """Render and cache a crisp anti-aliased QPainter vector icon."""
    drawer = _DRAWERS.get(name)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    if drawer is None:
        return QIcon(pixmap)

    painter = _make_painter(pixmap, color)
    try:
        if size != 22:
            scale = size / 22.0
            painter.scale(scale, scale)
        drawer(painter, color)
    finally:
        painter.end()
    return QIcon(pixmap)
