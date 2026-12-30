from __future__ import annotations

import hashlib
import logging
import os
import sys
import traceback
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtGui import QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from src import APP_VERSION
from src.core.config_manager import ConfigManager
from src.core.downloader import detect_js_runtimes
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import set_language, tr
from src.ui.main_window import MainWindow, apply_theme
from src.utils.logger import setup_logger
from src.utils.paths import get_app_data_dir, get_ffmpeg_path, get_resource_path

APP_TITLE = "MediaDock"
APP_USER_MODEL_ID = "MediaDock.App"


def _show_fatal_error(title: str, message: str) -> None:
    """Display a native Windows error dialog so console=False never fails silently."""
    if os.name == "nt":
        try:
            import ctypes

            # MB_ICONERROR (0x10) | MB_TOPMOST (0x40000)
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10 | 0x40000)
            return
        except Exception:
            pass
    sys.stderr.write(f"{title}: {message}\n")


def _install_exception_hook(logger: Optional[logging.Logger] = None) -> None:
    default_hook = sys.excepthook

    def _handle_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            default_hook(exc_type, exc_value, exc_tb)
            return
        details = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        if logger is not None:
            logger.critical("Unhandled exception:\n%s", details)
        _show_fatal_error(
            tr("fatal.title", app=APP_TITLE),
            tr("fatal.unexpected", error=exc_value),
        )

    sys.excepthook = _handle_exception


def _check_writable_dir(target: Path) -> None:
    probe = target / ".write_test"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)


def single_instance_server_name(app_data_dir: Path) -> str:
    """Derive a deterministic IPC socket/pipe name scoped to one portable data directory."""
    norm = os.path.normcase(str(app_data_dir.resolve()))
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"mediadock-{digest}"


def try_notify_existing_instance(server_name: str, timeout_ms: int = 300) -> bool:
    """Return True if an already-running instance accepted our activation ping."""
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(timeout_ms):
        sock.abort()
        return False
    sock.write(b"activate\n")
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


def create_single_instance_server(
    server_name: str,
    on_activate: Callable[[], None],
    parent=None,
) -> Optional[QLocalServer]:
    """Start listening for activation pings from secondary launches."""
    QLocalServer.removeServer(server_name)
    server = QLocalServer(parent)
    if not server.listen(server_name):
        return None

    def _on_new_connection() -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                continue
            conn.waitForReadyRead(100)
            try:
                conn.readAll()
            except Exception:
                pass
            conn.disconnectFromServer()
            conn.deleteLater()
            on_activate()

    server.newConnection.connect(_on_new_connection)
    return server


def main() -> int:
    _install_exception_hook()
    logger: Optional[logging.Logger] = None

    try:
        app_data_dir = get_app_data_dir(portable=True)
        _check_writable_dir(app_data_dir)
    except PermissionError as exc:
        _show_fatal_error(
            tr("fatal.no_permission_title", app=APP_TITLE),
            tr("fatal.no_permission_msg", error=exc),
        )
        return 1
    except OSError as exc:
        _show_fatal_error(
            tr("fatal.startup_title", app=APP_TITLE),
            tr("fatal.startup_prep_msg", error=exc),
        )
        return 1

    try:
        logger = setup_logger(app_data_dir / "logs")
        _install_exception_hook(logger)

        config_manager = ConfigManager(app_data_dir / "config.json")
        config = config_manager.load()
        set_language(config.language)

        db_path = app_data_dir / "app.db"
        run_migrations(db_path)
        repo = DownloadRepository(db_path)

        ffmpeg_path = get_ffmpeg_path(config.ffmpeg_custom_path)
        js_runtimes = detect_js_runtimes()
        js_summary = ", ".join(f"{name}={info['path']}" for name, info in js_runtimes.items()) or "NOT FOUND"
        logger.info(
            "Starting YT Music Desktop | data_dir=%s | ffmpeg=%s | js_runtimes=%s",
            app_data_dir,
            ffmpeg_path or "NOT FOUND",
            js_summary,
        )

        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
            except Exception:
                pass

        app = QApplication(sys.argv)
        app.setApplicationName(APP_TITLE)
        app.setApplicationVersion(APP_VERSION)

        ipc_name = single_instance_server_name(app_data_dir)
        if try_notify_existing_instance(ipc_name):
            logger.info("Existing instance detected for %s; activated and exiting.", app_data_dir)
            return 0

        icon_path = get_resource_path("app_icon.ico")
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
        apply_theme(app, config.theme)

        window = MainWindow(
            app_data_dir=app_data_dir,
            config_manager=config_manager,
            config=config,
            repo=repo,
        )
        ipc_server = create_single_instance_server(
            ipc_name,
            on_activate=window.restore_from_activation,
            parent=app,
        )

        def _cleanup_ipc() -> None:
            if ipc_server is not None:
                ipc_server.close()
                QLocalServer.removeServer(ipc_name)

        app.aboutToQuit.connect(_cleanup_ipc)
        window.show()
        try:
            return app.exec()
        finally:
            _cleanup_ipc()
    except Exception as exc:
        if logger is not None:
            logger.exception("Fatal startup error")
        _show_fatal_error(
            tr("fatal.startup_title", app=APP_TITLE),
            tr("fatal.startup_msg", error=exc, log_path=app_data_dir / "logs" / "app.log"),
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
