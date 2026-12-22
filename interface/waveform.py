"""A fixed-size canvas renderer for captured microphone envelopes."""

import math


class WaveformView:
    def __init__(self, canvas):
        self.canvas = canvas
        self.zero = canvas.create_line(0, 0, 0, 0, fill="#28566C")
        self.bars = tuple(canvas.create_line(0, 0, 0, 0, fill="#65E5FA", state="hidden") for _ in range(64))
        self.envelope = ()
        self._rendered = None
        self._visible_count = 0
        canvas.bind("<Configure>", lambda _: self.render())

    def show(self, envelope):
        self.envelope = envelope[:len(self.bars)]
        self.render()

    def clear(self):
        self.show(())

    def render(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        signature = (width, height, self.envelope)
        if signature == self._rendered:
            return
        middle = height / 2
        if self._rendered is None or self._rendered[:2] != signature[:2]:
            self.canvas.coords(self.zero, 0, middle, width, middle)
        self._rendered = signature
        count = len(self.envelope)
        for index, (lo, hi) in enumerate(self.envelope):
            item = self.bars[index]
            x = (index + 0.5) * width / count
            # Compress the display scale to keep quiet speech visible. dBFS stays unscaled.
            y0 = middle - math.copysign(math.sqrt(abs(hi)), hi) * middle * 0.9
            y1 = middle - math.copysign(math.sqrt(abs(lo)), lo) * middle * 0.9
            self.canvas.coords(item, x, y0, x, y1)
        for item in self.bars[self._visible_count:count]:
            self.canvas.itemconfigure(item, state="normal")
        for item in self.bars[count:self._visible_count]:
            self.canvas.itemconfigure(item, state="hidden")
        self._visible_count = count
