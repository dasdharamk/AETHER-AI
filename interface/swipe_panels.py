"""Animate a small grid of safe navigation panels inside the lab canvas."""

import time

DIRECTIONS = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}
PANEL_NAMES = (
    ("Northwest", "North", "Northeast"),
    ("West", "Home", "East"),
    ("Southwest", "South", "Southeast"),
)


class SwipePanels:
    def __init__(self, canvas):
        self.canvas = canvas
        self.selected = (1, 1)
        self.animation = None
        self.job = None
        self.visible = False
        self.title_position = (0.5, 0.82)
        self.cards = tuple(
            (canvas.create_rectangle(0, 0, 0, 0, outline="", state="hidden"),
             canvas.create_text(0, 0, fill="#9BBACD", font=("Segoe UI", 8), state="hidden"))
            for _ in range(2)
        )
        for rectangle, title in reversed(self.cards):
            canvas.tag_lower(title)
            canvas.tag_lower(rectangle)

    def show(self, visible):
        self.visible = visible
        self.finish()

    def finish(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None
        self.animation = None
        self.draw()

    def navigate(self, direction):
        col, row = self.selected
        dx, dy = DIRECTIONS[direction]
        self.animation = (self.selected, dx, dy, time.monotonic())
        self.selected = ((col + dx) % 3, (row + dy) % 3)
        self._tick()

    def _tick(self):
        self.job = None
        self.draw()
        if self.animation is not None:
            self.job = self.canvas.after(16, self._tick)

    def draw(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        outgoing, incoming = self.cards
        if not self.visible:
            self._hide(outgoing)
            self._hide(incoming)
            return
        if self.animation is not None:
            previous, dx, dy, began = self.animation
            progress = min(1.0, max(0.0, (time.monotonic() - began) / 0.22))
            if progress < 1.0:
                eased = 1 - (1 - progress) ** 3
                self._draw_card(outgoing, previous, -dx * width * eased, -dy * height * eased, width, height)
                self._draw_card(incoming, self.selected, dx * width * (1 - eased),
                                dy * height * (1 - eased), width, height)
                return
            self.animation = None
        self._hide(outgoing)
        self._draw_card(incoming, self.selected, 0, 0, width, height)

    def _hide(self, card):
        for item in card:
            self.canvas.itemconfigure(item, state="hidden")

    def _draw_card(self, card, panel, x, y, width, height):
        rectangle, title = card
        col, row = panel
        color = ("#10283D", "#152C45", "#133349")[(col + row) % 3]
        self.canvas.coords(rectangle, x, y, x + width, y + height)
        self.canvas.itemconfigure(rectangle, fill=color, state="normal")
        title_x, title_y = self.title_position
        self.canvas.coords(title, x + width * title_x, y + height * title_y)
        self.canvas.itemconfigure(title, text=PANEL_NAMES[row][col], state="normal")
