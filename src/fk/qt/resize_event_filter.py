#  Flowkeeper - Pomodoro timer for power users and teams
#  Copyright (c) 2023 Constantine Kulak
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.
import sys

from PySide6.QtCore import QObject, QEvent, QSize, QAbstractNativeEventFilter
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QWidget, QMainWindow, QSplitter, QApplication

from fk.core.abstract_settings import AbstractSettings
from fk.qt.qt_timer import QtTimer

# Windows interactive move/resize loop messages. The OS brackets a user-driven
# drag of the window border/title with these; programmatic resizes from tools
# like PowerToys / FancyZones (SetWindowPos) do NOT trigger them.
_WM_EXITSIZEMOVE = 0x0232

if sys.platform == 'win32':
    import ctypes.wintypes
    _MSG = ctypes.wintypes.MSG
else:
    _MSG = None


class _WinResizeLoopFilter(QAbstractNativeEventFilter):
    # UC: Persist the window size only when the *user* finishes an interactive
    # resize, so external window managers can't corrupt the saved geometry (#PowerToys).
    def __init__(self, window: QMainWindow, on_user_resize_finished):
        super().__init__()
        self._window = window
        self._on_user_resize_finished = on_user_resize_finished

    def nativeEventFilter(self, event_type, message):
        try:
            if event_type == b'windows_generic_MSG':
                msg = _MSG.from_address(int(message))
                if msg.message == _WM_EXITSIZEMOVE and (msg.hWnd or 0) == int(self._window.winId()):
                    self._on_user_resize_finished()
        except Exception:
            # Never let a parsing hiccup propagate into the native event loop
            pass
        return False, 0


class ResizeEventFilter(QMainWindow):
    _window: QMainWindow
    _timer: QtTimer
    _is_resizing: bool
    _settings: AbstractSettings
    _main_layout: QWidget
    _splitter: QSplitter

    def __init__(self,
                 window: QMainWindow,
                 main_layout: QWidget,
                 settings: AbstractSettings):
        super().__init__()
        self._window = window
        self._settings = settings
        self._main_layout = main_layout
        self._timer = QtTimer("Window resizing")
        self._is_resizing = False

        # Splitter
        # noinspection PyTypeChecker
        self._splitter = window.findChild(QSplitter, "splitter")
        self._splitter.splitterMoved.connect(self.save_splitter_size)

        # On Windows we persist the size only when the user drives the resize,
        # detected via the native move/resize loop -- otherwise tools like
        # PowerToys Dock / FancyZones impose a width that we'd wrongly remember.
        self._native_filter = None
        if sys.platform == 'win32':
            self._native_filter = _WinResizeLoopFilter(window, self.resize_completed)
            QApplication.instance().installNativeEventFilter(self._native_filter)

        self.restore_size()

    def resize_completed(self):
        self._is_resizing = False
        if not self._main_layout.isVisible():  # Avoid saving window size in Timer mode
            return
        if self._window.isMaximized() or self._window.isFullScreen():
            # Don't remember a maximized / snapped size as the normal window size
            return
        # We'll check against the old value to avoid resize loops and spurious setting change events
        new_width = self._window.size().width()
        new_height = self._window.size().height()
        old_width = int(self._settings.get('Application.window_width'))
        old_height = int(self._settings.get('Application.window_height'))
        if old_width != new_width or old_height != new_height:
            self._settings.set({
                'Application.window_width': str(new_width),
                'Application.window_height': str(new_height),
            })

    def eventFilter(self, widget: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and isinstance(event, QResizeEvent):
            if widget == self._window:
                if self._native_filter is not None:
                    # On Windows the native filter persists size on WM_EXITSIZEMOVE
                    # (user-driven resize only), so we ignore raw resize events here.
                    return False
                if self._is_resizing:   # Don't fire those events too frequently
                    return False
                self._timer.schedule(1000,
                                     lambda _1, _2: self.resize_completed(),
                                     None,
                                     True)
                self._is_resizing = True
        return False

    def restore_size(self) -> None:
        w = int(self._settings.get('Application.window_width'))
        h = int(self._settings.get('Application.window_height'))
        splitter_width = int(self._settings.get('Application.window_splitter_width'))
        self._splitter.setSizes([splitter_width, w - splitter_width])
        self._window.resize(QSize(w, h))

    def save_splitter_size(self, new_width: int, index: int) -> None:
        old_width = int(self._settings.get('Application.window_splitter_width'))
        if old_width != new_width:
            self._settings.set({'Application.window_splitter_width': str(new_width)})
