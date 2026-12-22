"""A lightweight Canvas HUD with one cancellable animation timer."""

import math
import time

QUALITY_FPS = {"Off": 0, "Low": 12, "Medium": 20, "High": 30}
COLORS = {
    "Standby": "#66E3FA", "Listening": "#55FFC6", "Thinking": "#71AFFF",
    "Processing": "#8CC8FF",
    "Speaking": "#B3F9FF", "Vision active": "#63E3A0", "Error": "#FF827C", "Low memory": "#FFD080",
}


def core_state(recording, activity, vision, low_memory, error):
    if recording:
        return "Listening"
    if activity in {"processing", "thinking", "speaking"}:
        return activity.capitalize()
    if error:
        return "Error"
    if low_memory:
        return "Low memory"
    return "Vision active" if vision else "Standby"


def frame_rate(quality: str, state: str) -> int:
    return min(10, QUALITY_FPS[quality]) if state in {"Processing", "Thinking"} else QUALITY_FPS[quality]


class CoreAnimator:
    def __init__(self, canvas):
        self.canvas = canvas
        self.quality = "Medium"
        self.state = "Standby"
        self.visible = True
        self.timer = None
        self.geometry = None
        self.origin = time.monotonic()
        self.arcs = []
        self.particles = []
        self.layers = []
        self.sweep = []
        self.style_key = None

    def resize(self, event):
        width, height = event.width, event.height
        if width < 30 or height < 30:
            return
        canvas = self.canvas
        canvas.delete("all")
        self.style_key = None
        x, y = width / 2, (height - 18) / 2
        radius = min((height - 18) * 0.36, width * 0.25, 138)
        self.geometry = x, y, radius
        for column in range(14, width, 24):
            canvas.create_line(column, 0, column, height, fill="#0E2537")
        for row in range(15, height, 24):
            canvas.create_line(0, row, width, row, fill="#0E2537")

        def box(r, ratio=1):
            return x - r, y - r * ratio, x + r, y + r * ratio

        for scale, color in ((1.21, "#153D53"), (1.12, "#22526A"), (0.95, "#11384F"),
                             (0.78, "#174A62"), (0.58, "#153A51"), (0.40, "#1C4E66")):
            canvas.create_oval(*box(radius * scale), outline=color)
        canvas.create_line(0, y, width, y, fill="#12374D")
        canvas.create_line(x, 0, x, height, fill="#12374D")
        for tick in range(72):
            angle = tick * math.tau / 72
            length = 0.09 if tick % 6 == 0 else 0.035
            outer = 1.13 * radius
            inner = (1.13 - length) * radius
            cos, sin = math.cos(angle), math.sin(angle)
            canvas.create_line(x+inner*cos, y-inner*sin, x+outer*cos, y-outer*sin,
                               fill="#41839A" if tick % 6 == 0 else "#1E4A60")
        if radius >= 24:
            for label, px, py in (("0°", 1.33, 0), ("90°", 0, -1.30), ("180°", -1.35, 0), ("270°", 0, 1.30)):
                canvas.create_text(x + px*radius, y + py*radius, text=label, fill="#5297AA", font=("Consolas", 8))
        self.sweep = [canvas.create_line(x, y, x, y, fill=color, width=width)
                      for color, width in (("#143D51", 6), ("#1B627B", 3), ("#4EC8E0", 1))]
        self.arcs = []
        for scale, ratio, count, extent, velocity in (
            (1.04, 1.0, 4, 32, 15), (0.83, 1.0, 3, 56, -24), (0.67, 0.37, 3, 70, 42),
        ):
            for i in range(count):
                item = canvas.create_arc(*box(radius * scale, ratio), extent=extent, style="arc", width=2)
                self.arcs.append((item, i * 360 / count, velocity))
        self.layers = [
            canvas.create_oval(x, y, x, y, fill=color, outline="")
            for color in ("#0A344C", "#11526A", "#187C99", "#32AEC9", "#9DEBFA")
        ]
        self.particles = [canvas.create_oval(x, y, x, y, fill="#57C5DE", outline="") for _ in range(16)]
        self.caption = canvas.create_text(
            x, max(12, height - 11), text="", fill="#9ADBEC", font=("Consolas", 8, "bold"),
        )
        if self.visible:
            self._render((time.monotonic() - self.origin) if self.quality != "Off" else 0)
            self._schedule()

    def set_state(self, state: str):
        if state == self.state:
            return
        self.state = state
        self._refresh()

    def set_quality(self, quality: str):
        if quality != self.quality:
            self.quality = quality
            self._refresh()

    def set_visible(self, visible: bool):
        if visible != self.visible:
            self.visible = visible
            self._refresh()

    def _refresh(self):
        self.stop()
        if self.visible and self.geometry:
            self._render((time.monotonic() - self.origin) if self.quality != "Off" else 0)
            self._schedule()

    def _schedule(self):
        fps = frame_rate(self.quality, self.state)
        if self.timer is None and self.visible and self.geometry and fps:
            self.timer = self.canvas.after(round(1000 / fps), self._tick)

    def _tick(self):
        self.timer = None
        if self.visible and self.geometry and frame_rate(self.quality, self.state):
            self._render(time.monotonic() - self.origin)
            self._schedule()

    def stop(self):
        if self.timer is not None:
            self.canvas.after_cancel(self.timer)
            self.timer = None

    def _render(self, elapsed):
        canvas = self.canvas
        x, y, radius = self.geometry
        color = COLORS[self.state]
        count = {"Off": 0, "Low": 4, "Medium": 8, "High": 16}[self.quality]
        if self.state in {"Processing", "Thinking"}:
            count = 0
        if self.style_key != (self.state, count):
            self.style_key = (self.state, count)
            canvas.itemconfigure(self.caption, text=self.state.upper(), fill=color)
            canvas.itemconfigure(self.layers[-1], fill=color)
            for item, *_ in self.arcs:
                canvas.itemconfigure(item, outline=color)
            for index, item in enumerate(self.particles):
                canvas.itemconfigure(item, state="normal" if index < count else "hidden")
        pulse = 1.0 + (0.15 if self.state != "Standby" else 0.08) * math.sin(elapsed * 3.1)
        for item, scale in zip(self.layers, (0.36, 0.30, 0.23, 0.16, 0.095), strict=True):
            r = radius * scale * pulse
            canvas.coords(item, x-r, y-r, x+r, y+r)
        for item, start, velocity in self.arcs:
            canvas.itemconfigure(item, start=(start + velocity * elapsed) % 360)
        angle = elapsed * 1.12
        for index, item in enumerate(self.sweep):
            offset = angle - 0.12 * (2 - index)
            canvas.coords(item, x, y, x + radius * math.cos(offset), y - radius * math.sin(offset))
        for index, item in enumerate(self.particles[:count]):
            theta = index * 2.39996 + elapsed * (0.17 + (index % 4) * 0.035)
            r = radius * (0.56 + (index % 7) * 0.075)
            px, py = x + math.cos(theta) * r, y + math.sin(theta) * r * 0.80
            dot = 1 + (index % 3) * 0.45
            canvas.coords(item, px-dot, py-dot, px+dot, py+dot)
