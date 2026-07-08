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
"""FOCUS pre-bout attention primer.

An isolated, additive overlay module: at the start of the *first* Pomodoro in a
focus set it paints a frameless, translucent, always-on-top full-screen window on
the primary monitor that blanks the HUD and shows the word "FOCUS" drifting along
a slow, continuous path (a Lissajous curve) for the configured duration, then
dissolves back to reveal the normal HUD.

The point is *smooth pursuit*, not random jumps: the eye locks onto the word and
follows it. It's a start-ritual / visual warm-up that marks the boundary into deep
work -- not a neuroscience claim. It is never a cage: any key or click skips it, it
only ever fires on the first pomodoro of a set, and it can be switched off entirely.
"""
import logging
import math

from PySide6.QtCore import Qt, QTimer, QElapsedTimer, QRect
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

# Without a module-level reference Qt would garbage-collect the overlay before the
# user gets to see it (the same trick info_overlay.py uses for its tooltips).
_PRIMER_INSTANCE: 'FocusPrimerOverlay | None' = None


class FocusPrimerOverlay(QWidget):
    # Seconds of fade-in (lock-on) and fade-out (dissolve back to the HUD).
    FADE_IN = 0.9
    FADE_OUT = 1.6
    # How quickly we dissolve when the user skips.
    SKIP_FADE = 0.45
    # Opacity of the backdrop fill, before the global window-opacity envelope.
    BACKDROP_ALPHA = 244

    def __init__(self,
                 screen,
                 duration_seconds: float,
                 fg_color: QColor,
                 bg_color: QColor,
                 accent_color: QColor,
                 font_family: str | None = None,
                 word: str = 'FOCUS',
                 on_finished=None):
        super().__init__(None)
        self._word = word
        self._fg_color = QColor(fg_color)
        self._bg_color = QColor(bg_color)
        self._accent_color = QColor(accent_color)
        self._on_finished = on_finished
        self._finished = False

        # The full visible lifetime, fades included. Clamp so the fades always fit.
        self._total_s = max(float(duration_seconds), self.FADE_IN + self.FADE_OUT + 0.2)
        self._fade_out = self.FADE_OUT
        self._skip_from = None   # opacity captured at skip, so the dissolve is continuous

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.setWindowOpacity(0.0)

        # Pin to the primary screen, full-bleed.
        geo = screen.geometry()
        if hasattr(self, 'setScreen'):
            self.setScreen(screen)
        self.setGeometry(geo)
        w, h = geo.width(), geo.height()

        # Fonts: title-sized word, small subdued skip hint.
        self._base_px = max(48, int(h * 0.13))
        self._font = QFont(font_family) if font_family else QFont()
        self._font.setBold(True)
        self._font.setPixelSize(self._base_px)
        self._hint_font = QFont(font_family) if font_family else QFont()
        self._hint_font.setPixelSize(max(11, int(h * 0.018)))

        fm = QFontMetricsF(self._font)
        tw = fm.horizontalAdvance(self._word)
        th = fm.height()
        self._glow_radius = max(tw, th) * 0.85

        # Lissajous amplitudes: keep the word fully on-screen with a comfortable
        # margin (extra at the bottom so it never collides with the skip hint).
        margin_x = tw / 2 + max(40, int(w * 0.03))
        margin_y = th / 2 + max(80, int(h * 0.10))
        self._ax = max(0.0, (w / 2 - margin_x)) * 0.92
        self._ay = max(0.0, (h / 2 - margin_y)) * 0.92

        # Slow, mutually-incommensurate angular frequencies -> a gentle, non-repeating
        # wander with smooth direction changes (smooth pursuit, never saccades).
        self._wx = 2 * math.pi / 17.0
        self._wy = 2 * math.pi / 11.0
        self._wb = 2 * math.pi / 6.0   # breathing pulse

        self._clock = QElapsedTimer()
        self._anim = QTimer(self)
        self._anim.setInterval(16)   # ~60 fps
        self._anim.timeout.connect(self._on_tick)

    # --- lifecycle ---------------------------------------------------------

    def show(self):
        super().show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._clock.start()
        self._anim.start()

    def _on_tick(self):
        e = self._clock.elapsed() / 1000.0
        self.setWindowOpacity(self._eased_opacity(e))
        self.update()
        if e >= self._total_s:
            self._finish()

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        self._anim.stop()
        cb = self._on_finished
        self.close()
        if cb is not None:
            cb()

    def _skip(self):
        if self._finished:
            return
        e = self._clock.elapsed() / 1000.0
        # Re-shape the envelope so it dissolves quickly and continuously from
        # whatever opacity it's currently at (e.g. mid fade-in).
        self._skip_from = self._eased_opacity(e)
        self._fade_out = self.SKIP_FADE
        self._total_s = e + self.SKIP_FADE

    # --- animation maths ---------------------------------------------------

    @staticmethod
    def _smoothstep(t: float) -> float:
        t = max(0.0, min(1.0, t))
        return t * t * (3 - 2 * t)

    def _eased_opacity(self, e: float) -> float:
        if e >= self._total_s:
            return 0.0
        if self._skip_from is not None:
            # Once skipped, ignore the fade-in entirely and dissolve monotonically
            # from whatever opacity we'd captured down to zero over SKIP_FADE.
            remaining = (self._total_s - e) / self._fade_out
            return self._skip_from * self._smoothstep(max(0.0, min(1.0, remaining)))
        if e < self.FADE_IN:
            return self._smoothstep(e / self.FADE_IN)
        if e > self._total_s - self._fade_out:
            return self._smoothstep((self._total_s - e) / self._fade_out)
        return 1.0

    def _word_pos(self, e: float) -> tuple[float, float]:
        # Starts dead-centre (sin 0 == 0) so the eye locks on, then drifts outward.
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        x = cx + self._ax * math.sin(self._wx * e)
        y = cy + self._ay * math.sin(self._wy * e)
        return x, y

    # --- painting ----------------------------------------------------------

    def paintEvent(self, event):
        e = self._clock.elapsed() / 1000.0 if self._clock.isValid() else 0.0
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = self.rect()
        backdrop = QColor(self._bg_color)
        backdrop.setAlpha(self.BACKDROP_ALPHA)
        painter.fillRect(rect, backdrop)

        cx, cy = self._word_pos(e)

        # Soft accent glow behind the word -- a gentle thing for the eye to settle on.
        if self._accent_color.isValid():
            grad = QRadialGradient(cx, cy, self._glow_radius)
            inner = QColor(self._accent_color)
            inner.setAlpha(85)
            outer = QColor(self._accent_color)
            outer.setAlpha(0)
            grad.setColorAt(0.0, inner)
            grad.setColorAt(1.0, outer)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(self._ellipse_rect(cx, cy, self._glow_radius))

        # Subtle "breathing" so the word feels alive without distracting.
        scale = 1.0 + 0.025 * math.sin(self._wb * e)
        self._font.setPixelSize(max(8, int(self._base_px * scale)))
        painter.setFont(self._font)
        painter.setPen(self._fg_color)
        # A generous box centred on (cx, cy) so alignment handles the exact metrics.
        box = QRect(int(cx) - 2000, int(cy) - 400, 4000, 800)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._word)

        # Skip hint, low and quiet.
        hint = QColor(self._fg_color)
        hint.setAlpha(110)
        painter.setFont(self._hint_font)
        painter.setPen(hint)
        hint_box = QRect(0, self.height() - max(50, int(self.height() * 0.08)),
                         self.width(), max(30, int(self.height() * 0.05)))
        painter.drawText(hint_box, Qt.AlignmentFlag.AlignCenter,
                         'Press any key or click to skip')

    @staticmethod
    def _ellipse_rect(cx: float, cy: float, r: float) -> QRect:
        return QRect(int(cx - r), int(cy - r), int(2 * r), int(2 * r))

    # --- input: any key or click skips ------------------------------------

    def keyPressEvent(self, event):
        self._skip()

    def mousePressEvent(self, event):
        self._skip()


def _clear_primer_instance():
    global _PRIMER_INSTANCE
    _PRIMER_INSTANCE = None


def show_focus_primer(app, duration_seconds: float) -> 'FocusPrimerOverlay | None':
    """Build and show the primer on the primary screen, styled from the active theme.

    `app` is the fk Application (a QApplication subclass). Safe to call repeatedly --
    any in-flight primer is dismissed first.
    """
    global _PRIMER_INSTANCE
    if _PRIMER_INSTANCE is not None:
        _PRIMER_INSTANCE.close()   # WA_DeleteOnClose -> _clear_primer_instance via on_finished
        _PRIMER_INSTANCE = None

    screen = app.primaryScreen()
    if screen is None:
        logger.warning('Cannot show focus primer: no primary screen')
        return None

    variables = app.get_theme_variables()
    overlay = FocusPrimerOverlay(
        screen,
        duration_seconds,
        QColor(variables.get('FOCUS_TEXT_COLOR', '#ffffff')),
        QColor(variables.get('FOCUS_BG_COLOR', '#27282e')),
        QColor(variables.get('SELECTION_BG_COLOR', '#3366cc')),
        variables.get('FONT_HEADER_FAMILY'),
        on_finished=_clear_primer_instance,
    )
    _PRIMER_INSTANCE = overlay
    overlay.show()
    return overlay
