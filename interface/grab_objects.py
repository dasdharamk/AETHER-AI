"""Render and hit-test the lab's lightweight canvas objects."""

from math import sin, tau

from interface.grab_drag import OBJECTS


class GrabObjects:
    def __init__(self, canvas):
        self.canvas = canvas
        self.visible = False
        self.cache = None
        self.hit_boxes = {}
        self.glows = {
            name: canvas.create_oval(0, 0, 0, 0, outline="", state="hidden")
            for name in OBJECTS
        }
        self.items = (
            (canvas.create_line(0, 0, 0, 0), canvas.create_line(0, 0, 0, 0)),
            (canvas.create_oval(0, 0, 0, 0), canvas.create_oval(0, 0, 0, 0)),
            (canvas.create_rectangle(0, 0, 0, 0), canvas.create_line(0, 0, 0, 0)),
        )
        self.hide()

    def hide(self):
        self.visible = False
        self.cache = None
        self.hit_boxes.clear()
        for item in (*self.glows.values(), *(item for pair in self.items for item in pair)):
            self.canvas.itemconfigure(item, state="hidden")

    def target(self, cursor):
        if cursor is not None:
            x, y = cursor
            for name, (left, top, right, bottom) in reversed(tuple(self.hit_boxes.items())):
                if left <= x <= right and top <= y <= bottom:
                    return name
        return None

    def draw(self, drag, now):
        if not self.visible:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        phase = int(now * 16) if drag.grabbed else 0
        key = (width, height, tuple(drag.positions.values()), drag.selected, drag.grabbed, phase)
        if key == self.cache:
            return
        self.cache = key
        for index, (name, (u, v)) in enumerate(drag.positions.items()):
            x, y = u * width, v * height
            rx, ry = min(22, width * .065), min(15, height * .105)
            if index == 2:
                rx *= 1.4
            color = "#63E3FA"
            if name == drag.selected:
                color = "#62F59A" if drag.grabbed else "#FFD65C"
            self.hit_boxes[name] = (x - rx, y - ry, x + rx, y + ry)
            first, second = self.items[index]
            if index == 0:
                self.canvas.coords(first, x-rx, y-ry/2, x, y-ry, x+rx, y-ry/2, x+rx, y+ry/2,
                                   x, y+ry, x-rx, y+ry/2, x-rx, y-ry/2, x, y, x+rx, y-ry/2)
                self.canvas.coords(second, x, y, x, y+ry)
                self.canvas.itemconfigure(first, fill=color)
            elif index == 1:
                self.canvas.coords(first, x-rx, y-ry, x+rx, y+ry)
                self.canvas.coords(second, x-rx, y-ry/3, x+rx, y+ry/3)
                self.canvas.itemconfigure(first, outline=color)
            else:
                self.canvas.coords(first, x-rx, y-ry, x+rx, y+ry)
                self.canvas.coords(second, x-rx*.7, y-ry*.25, x+rx*.7, y-ry*.25)
                self.canvas.itemconfigure(first, outline=color)
            self.canvas.itemconfigure(second, **({"outline": color} if index == 1 else {"fill": color}))
            for item in (first, second):
                self.canvas.itemconfigure(item, state="normal")
            glow = self.glows[name]
            if name == drag.selected and drag.grabbed:
                spread = 2 + 4 * (1 + sin(phase * tau / 12)) / 2
                self.canvas.coords(glow, x-rx-spread, y-ry-spread, x+rx+spread, y+ry+spread)
                self.canvas.itemconfigure(glow, outline=color, state="normal")
            else:
                self.canvas.itemconfigure(glow, state="hidden")
