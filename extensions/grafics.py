from kivy.graphics import Color, RoundedRectangle, Line, Ellipse
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.widget import Widget

THEME = {
    "bg": "#000000",
    "card": "#0B0F14",
    "card_alt": "#111822",
    "border": "#1F2E3D",
    "accent": "#00FFC8",
    "accent_dim": "#007A60",
    "ok": "#00E676",
    "warn": "#FFD600",
    "err": "#FF3D57",
    "text": "#EAF6FF",
    "muted": "#7C90A6"
}


def rgba(hex_color, alpha=1.0):
    h = hex_color.lstrip("#")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
        alpha
    )


class DarkCard(BoxLayout):
    def __init__(self, border_hex=None, bg_hex=None, radius=10, **kwargs):
        super().__init__(**kwargs)
        self._bg_col = rgba(bg_hex or THEME["card"], 1.0)
        self._bd_col = rgba(border_hex or THEME["border"], 1.0)
        self._radius = dp(radius)

        with self.canvas.before:
            self._c_bg = Color(*self._bg_col)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius])
            self._c_bd = Color(*self._bd_col)
            self._line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius),
                width=1.1
            )
        self.bind(pos=self._update_canvas, size=self._update_canvas)

    def set_border_color(self, hex_color):
        self._c_bd.rgba = rgba(hex_color, 1.0)

    def _update_canvas(self, *args):
        self._rect.pos = self.pos
        self._rect.size = self.size
        self._line.rounded_rectangle = (
            self.x, self.y, self.width, self.height, self._radius
        )


class CyanButton(Button):
    def __init__(self, border_hex=None, bg_hex=None, text_hex=None, radius=10, **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.bold = True
        self.color = rgba(text_hex or THEME["text"], 1.0)
        self._base_bg = bg_hex or THEME["card_alt"]
        self._down_bg = THEME["accent_dim"]
        self._border_hex = border_hex or THEME["accent"]
        self._radius = dp(radius)

        with self.canvas.before:
            self._c_bg = Color(*rgba(self._base_bg, 1.0))
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius])
            self._c_bd = Color(*rgba(self._border_hex, 1.0))
            self._line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius),
                width=1.3
            )

        self.bind(pos=self._update_canvas, size=self._update_canvas, state=self._on_state)

    def set_style(self, border_hex=None, bg_hex=None, text_hex=None):
        if border_hex:
            self._border_hex = border_hex
            self._c_bd.rgba = rgba(border_hex, 1.0)
        if bg_hex:
            self._base_bg = bg_hex
            if self.state == "normal":
                self._c_bg.rgba = rgba(bg_hex, 1.0)
        if text_hex:
            self.color = rgba(text_hex, 1.0)

    def _on_state(self, *args):
        col = self._down_bg if self.state == "down" else self._base_bg
        self._c_bg.rgba = rgba(col, 1.0)

    def _update_canvas(self, *args):
        self._rect.pos = self.pos
        self._rect.size = self.size
        self._line.rounded_rectangle = (
            self.x, self.y, self.width, self.height, self._radius
        )


class DualStickCanvas(Widget):
    """Live Left & Right joystick position + L2/R2 trigger bar visualizer."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.lx = 0.0
        self.ly = 0.0
        self.rx = 0.0
        self.ry = 0.0
        self.l2 = 0.0
        self.r2 = 0.0
        self.deadzone = 0.12
        self.bind(pos=self.redraw, size=self.redraw)

    def update_sticks(self, norm, deadzone_pct):
        self.lx = norm.get("lx", 0.0)
        self.ly = norm.get("ly", 0.0)
        self.rx = norm.get("rx", 0.0)
        self.ry = norm.get("ry", 0.0)
        self.l2 = norm.get("l2", 0.0)
        self.r2 = norm.get("r2", 0.0)
        self.deadzone = max(0.0, min(0.5, deadzone_pct / 100.0))
        self.redraw()

    def redraw(self, *args):
        self.canvas.clear()
        if self.width <= 10 or self.height <= 10:
            return

        r = min(self.width * 0.19, self.height * 0.36)
        cy = self.center_y - dp(4)
        left_cx = self.x + self.width * 0.28
        right_cx = self.x + self.width * 0.72

        with self.canvas:
            # Draw Left and Right Stick pads
            for cx, sx, sy in [(left_cx, self.lx, self.ly), (right_cx, self.rx, self.ry)]:
                # Outer ring
                Color(*rgba(THEME["border"], 1.0))
                Line(circle=(cx, cy, r), width=1.4)

                # Crosshair
                Color(*rgba(THEME["border"], 0.6))
                Line(points=[cx - r, cy, cx + r, cy], width=1)
                Line(points=[cx, cy - r, cx, cy + r], width=1)

                # Deadzone ring
                Color(*rgba(THEME["warn"], 0.45))
                Line(circle=(cx, cy, r * self.deadzone), width=1)

                # Stick dot
                dx = max(-1.0, min(1.0, sx)) * (r - dp(8))
                dy = max(-1.0, min(1.0, sy)) * (r - dp(8))
                dot_r = dp(9)
                Color(*rgba(THEME["accent"], 1.0))
                Ellipse(pos=(cx + dx - dot_r, cy + dy - dot_r), size=(dot_r * 2, dot_r * 2))

            # Top L2 & R2 trigger bars
            bar_w = self.width * 0.36
            bar_h = dp(6)
            bar_y = self.top - dp(12)

            for bx, val in [(self.x + dp(12), self.l2), (self.right - bar_w - dp(12), self.r2)]:
                Color(*rgba(THEME["border"], 1.0))
                RoundedRectangle(pos=(bx, bar_y), size=(bar_w, bar_h), radius=[dp(3)])
                Color(*rgba(THEME["ok"], 1.0))
                RoundedRectangle(
                    pos=(bx, bar_y),
                    size=(bar_w * max(0.0, min(1.0, val)), bar_h),
                    radius=[dp(3)]
                )
