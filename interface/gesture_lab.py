"""Dashboard-only canvas and manual controls for the virtual cursor."""

import time
import tkinter as tk
from collections import deque
from dataclasses import replace
from math import hypot
from statistics import median
from tkinter import messagebox, ttk

from interface.air_click import AirClick, MAX_SAMPLE_GAP, OPEN_DISTANCE
from interface.gesture_cursor import DEFAULT_CALIBRATION, TRACKING_TIMEOUT, Calibration, CursorMotion
from interface.grab_drag import GrabDrag
from interface.grab_objects import GrabObjects
from interface.swipe import SWIPE_POSE, Swipe
from interface.swipe_panels import SwipePanels
from vision.state import Fingertip

SENSITIVITIES = {"Low": 0.75, "Normal": 1.0, "High": 1.35}
OFF = "OFF"
WAITING = "WAITING FOR HAND"
ACTIVE = "ACTIVE"
PAUSED = "PAUSED - TRACKING LOST"
RESUME_SECONDS = 0.12


class GestureLab:
    def __init__(self, parent, camera, button, label, toggle_debug):
        self.camera = camera
        self.frame = tk.Frame(parent, bg="#081522")
        self.motion = CursorMotion()
        self.air_click = AirClick()
        self.air_started = None
        self.air_consent = None
        self.approved_air_session = None
        self.air_pending_disable = None
        self.click_count = 0
        self.clicked_target = None
        self.click_until = 0.0
        self.air_text = ""
        self.cursor_color = None
        self.swipe = Swipe()
        self.swipe_started = None
        self.swipe_consent = None
        self.swipe_count = 0
        self.swipe_direction = "—"
        self.swipe_last_speed = 0.0
        self.swipe_text = ""
        self.grab = GrabDrag()
        self.grab_started = None
        self.grab_consent = None
        self.approved_grab_session = None
        self.grab_pending_disable = None
        self.grab_text = ""
        self.session = None
        self.pending_disable = None
        self.pending_consent = None
        self.approved_cursor_session = None
        self.started = 0.0
        self.sample = None
        self.tracking_state = OFF
        self.resume_sample = None
        self.corner_samples = deque(maxlen=5)
        self.calibration_step = 0
        self.upper_corner = None
        self.tracking_text = ""
        self.diagnostic_text = ""
        self.position_text = ""
        self.rendered = None
        self.cursor_updates = deque(maxlen=32)
        self.calibration_text = "Keep your hand inside the camera frame."

        banner = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        banner.pack(fill="x")
        self.air_toggle = button(banner, "Air Click OFF", self.toggle_air_click)
        self.air_toggle.configure(font=("Segoe UI", 8), padx=4, pady=0, state="disabled")
        self.air_toggle.pack(side="right", padx=4)
        self.status = label(banner, "", size=9, padx=5, width=1)
        self.status.pack(side="left", fill="x", expand=True)
        diagnostic_row = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        diagnostic_row.pack(fill="x")
        self.swipe_toggle = button(diagnostic_row, "Swipe Control OFF", self.toggle_swipe)
        self.swipe_toggle.configure(font=("Segoe UI", 8), padx=4, pady=0, state="disabled")
        self.swipe_toggle.pack(side="right", padx=4)
        self.diagnostic = label(diagnostic_row, "", size=8, pady=0, width=1)
        self.diagnostic.pack(side="left", fill="x", expand=True, padx=5)
        coordinate_row = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        coordinate_row.pack(fill="x")
        self.grab_toggle = button(coordinate_row, "Grab & Drag OFF", self.toggle_grab)
        self.grab_toggle.configure(font=("Segoe UI", 8), padx=4, pady=0, state="disabled")
        self.grab_toggle.pack(side="right", padx=4)
        self.coordinates = label(coordinate_row, "", size=8, pady=0, width=1)
        self.coordinates.pack(side="left", fill="x", expand=True, padx=5)
        self.instructions = label(self.frame, self.calibration_text, size=9, width=1)
        self.instructions.pack(fill="x", padx=5)
        tools = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        tools.pack(fill="x")
        self.tools = tools
        self.toggle = button(tools, "Gesture Control OFF", self.toggle_tracking)
        self.toggle.pack(side="left", padx=(3, 4))
        self.calibrate = button(tools, "Calibrate", self.capture_corner)
        self.calibrate.pack(side="left")
        self.calibrate.configure(state="disabled")
        button(tools, "Reset range", self.reset_calibration).pack(side="left", padx=3)

        options = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        options.pack(fill="x")
        self.mirror = tk.BooleanVar(master=self.frame, value=True)
        tk.Checkbutton(options, text="Mirror", variable=self.mirror, command=self.update_mapping,
                       bg="#081522", fg="#E2F5FF", activebackground="#081522", activeforeground="#63E3FA",
                       selectcolor="#10273B", highlightthickness=0).pack(side="left")
        label(options, "Sensitivity", size=9).pack(side="left", padx=(5, 3))
        self.sensitivity = ttk.Combobox(options, width=8, state="readonly", values=tuple(SENSITIVITIES),
                                        style="HUD.TCombobox")
        self.sensitivity.set("Normal")
        self.sensitivity.pack(side="left")
        self.sensitivity.bind("<<ComboboxSelected>>", self.update_mapping)
        self.debug_button = button(options, "Live debug", toggle_debug)
        self.debug_button.pack(side="left", padx=4)

        self.surface = tk.Frame(self.frame, bg=self.frame.cget("bg"))
        self.surface.pack(fill="both", expand=True, padx=4)
        self.surface.grid_rowconfigure(0, weight=1)
        self.surface.grid_columnconfigure(0, weight=1, uniform="lab_surface")
        self.canvas = tk.Canvas(self.surface, bg="#091D2E", width=1, height=1, highlightthickness=0)
        self.air_diagnostic = label(self.frame, "", size=8, pady=0, width=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.border = self.canvas.create_rectangle(0, 0, 0, 0, outline="#2C5970", dash=(3, 4))
        self.targets = tuple(self.canvas.create_oval(0, 0, 0, 0, outline="#33687D", width=1) for _ in range(5))
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline="#63E3FA", width=2, tags="cursor")
        self.halo = self.canvas.create_oval(0, 0, 0, 0, outline="#347B92", dash=(2, 4), tags="cursor")
        self.dot = self.canvas.create_oval(0, 0, 0, 0, fill="#C8F9FF", outline="", tags="cursor")
        self.swipe_panels = SwipePanels(self.canvas)
        self.grab_objects = GrabObjects(self.canvas)
        self.grab_readout = self.canvas.create_text(0, 0, anchor="s", fill="#D4E7F3",
                                                   font=("Segoe UI", 8), state="hidden")
        self.swipe_readout = self.canvas.create_text(0, 0, anchor="n", fill="#D4E7F3",
                                                    font=("Segoe UI", 8), state="hidden")
        self.canvas.tag_raise("cursor")
        self.canvas.itemconfigure("cursor", state="hidden")
        self.canvas.bind("<Configure>", self.resize)
        self._status("OFF · Start Track hand to enable")
        self._diagnose("Consent required")
        self._show_positions(time.monotonic())

    def _status(self, text):
        if text != self.tracking_text:
            self.status.configure(text=text)
            self.tracking_text = text

    def _instruction(self, text):
        if text != self.calibration_text:
            self.instructions.configure(text=text)
            self.calibration_text = text

    def _diagnose(self, reason, event=None, now=None):
        available = ("yes" if event.landmarks else "no") if event else "—"
        confidence = f"{event.confidence:.0%}" if event and event.confidence is not None else "—"
        age = f"{(now - event.timestamp):.1f}s" if event else "—"
        text = f"Landmark 8: {available} | Confidence: {confidence} | Age: {age} | {reason}"
        if text != self.diagnostic_text:
            self.diagnostic.configure(text=text)
            self.diagnostic_text = text

    def _bounds(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        return min(15, width * 0.15), min(15, height * 0.15), width, height

    def _show_positions(self, now):
        while self.cursor_updates and now - self.cursor_updates[0] >= 1:
            self.cursor_updates.popleft()
        tip = self.sample.value if self.sample is not None else None
        raw = f"{tip.x:.3f}, {tip.y:.3f}" if tip is not None else "—"
        mapped = f"{self.motion.mapped[0]:.3f}, {self.motion.mapped[1]:.3f}" if self.motion.mapped else "—"
        rendered = f"{self.rendered[0]:.1f}, {self.rendered[1]:.1f}" if self.rendered else "—"
        text = f"Raw {raw} | Mapped {mapped} | Canvas {rendered} px | {len(self.cursor_updates)} FPS"
        if text != self.position_text:
            self.coordinates.configure(text=text)
            self.position_text = text

    def resize(self, _event):
        pad_x, pad_y, width, height = self._bounds()
        self.canvas.coords(self.border, pad_x, pad_y, width - pad_x, height - pad_y)
        for item, (x, y) in zip(self.targets, ((0.14, 0.23), (0.86, 0.23), (0.5, 0.5),
                                                (0.14, 0.77), (0.86, 0.77)), strict=True):
            radius = min(10, width * 0.08, height * 0.13)
            self.canvas.coords(item, x * width - radius, y * height - radius,
                               x * width + radius, y * height + radius)
        self._draw()
        self.canvas.coords(self.swipe_readout, width / 2, 2)
        self.canvas.itemconfigure(self.swipe_readout, width=max(1, width - 8))
        self.swipe_panels.draw()
        self.canvas.coords(self.grab_readout, width / 2, height - 2)
        self.canvas.itemconfigure(self.grab_readout, width=max(1, width - 8))
        self.grab_objects.draw(self.grab, time.monotonic())

    def _target_under_cursor(self):
        if self.rendered is None:
            return None
        x, y = self.rendered
        for item in self.targets:
            left, top, right, bottom = self.canvas.coords(item)
            radius = (right - left) / 2
            if radius > 0 and hypot(x - (left + right) / 2, y - (top + bottom) / 2) <= radius:
                return item
        return None

    def toggle_grab(self):
        if self.grab_started is not None or self.approved_grab_session is not None:
            self._disable_grab()
            return
        if self.session is None or self.grab_consent is not None or not self._flush_grab_disable():
            return
        session = self.session
        request = self.grab_consent = object()
        try:
            approved = messagebox.askyesno(
                "AETHER Grab & Drag permission",
                "Use the hand's palm center to move virtual objects inside Gesture Lab for this tracking session?",
                parent=self.frame, default="no",
            )
            if approved and self.grab_consent is request and self.session == session:
                self.approved_grab_session = session
                self._apply_grab_approval()
        finally:
            self.grab_consent = None

    def _apply_grab_approval(self):
        session = self.approved_grab_session
        if session is None:
            return
        started = time.monotonic()
        try:
            enabled = self.camera.set_grab_drag(session, True)
        except BlockingIOError:
            self.grab_toggle.configure(text="Grab & Drag pending")
            return
        self.approved_grab_session = None
        if not enabled:
            self.grab_toggle.configure(text="Grab & Drag OFF")
            return
        self.grab_started = started
        self.grab.cancel()
        self.grab.tracking_cancelled = False
        self.grab_toggle.configure(text="Grab & Drag ON")
        self.grab_objects.visible = True
        self.swipe_panels.title_position = (0.17, 0.55)
        self.swipe_panels.draw()
        self.canvas.itemconfigure(self.grab_readout, state="normal")
        self._show_grab(started)

    def _flush_grab_disable(self):
        if self.grab_pending_disable is not None:
            try:
                self.camera.set_grab_drag(self.grab_pending_disable, False)
            except BlockingIOError:
                return False
            self.grab_pending_disable = None
        return True

    def _disable_grab(self):
        self.grab_consent = None
        self.approved_grab_session = None
        if self.grab_started is not None:
            self.grab_pending_disable, self.grab_started = self.session, None
            self._flush_grab_disable()
        self.grab.cancel()
        self.grab_toggle.configure(text="Grab & Drag OFF")
        self.grab_objects.hide()
        self.swipe_panels.title_position = (0.5, 0.82)
        self.swipe_panels.draw()
        self.canvas.itemconfigure(self.grab_readout, state="hidden")

    def _show_grab(self, now):
        if self.grab_started is None:
            return
        self.grab_objects.draw(self.grab, now)
        selected = self.grab.selected
        position = self.grab.positions.get(selected)
        coords = f"{position[0]:.2f}, {position[1]:.2f}" if position else "—"
        confidence = f"{self.sample.value.confidence:.0%}" if self.sample is not None else "—"
        if self.grab.tracking_cancelled:
            state = "Drag cancelled - tracking lost"
        else:
            state = self.grab.state if self.tracking_state == ACTIVE else self.tracking_state
        text = f"{selected or 'No object'} | {state} | XY {coords} | Drags {self.grab.count} | Conf {confidence}"
        if text != self.grab_text:
            self.canvas.itemconfigure(self.grab_readout, text=text)
            self.grab_text = text

    def toggle_swipe(self):
        if self.swipe_started is not None:
            self._disable_swipe()
            return
        if self.session is None or self.swipe_consent is not None:
            return
        session = self.session
        request = self.swipe_consent = object()
        try:
            approved = messagebox.askyesno(
                "AETHER Swipe Control permission",
                "Allow two-finger swipes to switch panels inside Gesture Lab for this tracking session?",
                parent=self.frame, default="no",
            )
            if not approved or self.swipe_consent is not request or self.session != session:
                return
            self.swipe_started = time.monotonic()
            self.swipe = Swipe()
            self.air_click.reset()
            self.swipe_toggle.configure(text="Swipe Control ON")
            self.swipe_panels.show(True)
            self.canvas.itemconfigure(self.swipe_readout, state="normal")
            self._show_swipe(self.swipe_started)
        finally:
            self.swipe_consent = None

    def _disable_swipe(self):
        self.swipe_consent = None
        self.swipe_started = None
        self.swipe.reset()
        self.swipe_toggle.configure(text="Swipe Control OFF")
        self.swipe_panels.show(False)
        self.canvas.itemconfigure(self.swipe_readout, state="hidden")

    def _show_swipe(self, now):
        if self.swipe_started is None:
            return
        remaining = max(0.0, self.swipe.cooldown_until - now)
        state = f"Cooldown {remaining:.1f}s" if remaining else (
            self.tracking_state if self.tracking_state != ACTIVE else ("Armed" if self.swipe.armed else "Hold two fingers")
        )
        confidence = f"{self.sample.value.confidence:.0%}" if self.sample is not None else "—"
        speed = self.swipe_last_speed if remaining else self.swipe.speed
        text = f"Swipe {self.swipe_direction} | {speed:.2f}/s | Count {self.swipe_count} | Conf {confidence} | {state}"
        if text != self.swipe_text:
            self.canvas.itemconfigure(self.swipe_readout, text=text)
            self.swipe_text = text

    def toggle_air_click(self):
        if self.air_started is not None or self.approved_air_session is not None:
            self._disable_air_click()
            return
        if self.session is None or self.air_consent is not None or not self._flush_air_disable():
            return
        session = self.session
        request = self.air_consent = object()
        try:
            approved = messagebox.askyesno(
                "AETHER Air Click permission",
                "Allow pinch-and-release to select the circles inside Gesture Lab for this tracking session?",
                parent=self.frame, default="no",
            )
            if not approved or self.air_consent is not request or self.session != session:
                return
            self.approved_air_session = session
            self._apply_air_approval()
        finally:
            self.air_consent = None

    def _apply_air_approval(self):
        session = self.approved_air_session
        if session is None:
            return
        started = time.monotonic()
        try:
            enabled = self.camera.set_air_click(session, True)
        except BlockingIOError:
            self.air_toggle.configure(text="Air Click pending")
            return
        self.approved_air_session = None
        if enabled:
            self.air_started = started
            self.air_toggle.configure(text="Air Click ON")
            self._show_instruction_row()
            self._show_air(started)
        else:
            self.air_toggle.configure(text="Air Click OFF")
            self._diagnose("Air Click approval no longer matches an active camera session")

    def _flush_air_disable(self):
        if self.air_pending_disable is not None:
            try:
                self.camera.set_air_click(self.air_pending_disable, False)
            except BlockingIOError:
                return False
            self.air_pending_disable = None
        return True

    def _disable_air_click(self):
        self.air_consent = None
        self.approved_air_session = None
        if self.air_started is not None:
            self.air_pending_disable = self.session
            self.air_started = None
            self._flush_air_disable()
        self.air_click.reset()
        self.click_until = 0
        self.air_toggle.configure(text="Air Click OFF")
        self._show_instruction_row()
        self._show_air(time.monotonic())

    def _show_instruction_row(self):
        if self.air_started is not None and not self.calibration_step:
            self.instructions.pack_forget()
            self.air_diagnostic.pack(fill="x", padx=5, before=self.tools)
        else:
            self.air_diagnostic.pack_forget()
            self.instructions.pack(fill="x", padx=5, before=self.tools)

    def _show_air(self, now):
        clicked = now < self.click_until
        pinched = self.air_started is not None and self.air_click.state in {"Closing", "Pinched"}
        color = "#62F59A" if clicked else "#FFD65C" if pinched else "#63E3FA"
        if color != self.cursor_color:
            self.canvas.itemconfigure(self.ring, outline=color)
            self.canvas.itemconfigure(self.halo, outline=color)
            self.canvas.itemconfigure(self.dot, fill=color)
            if self.clicked_target is not None:
                self.canvas.itemconfigure(self.clicked_target, fill=color if clicked else "")
            self.cursor_color = color
        if self.air_started is not None:
            tip = self.sample.value if self.sample is not None else None
            distance = f"{tip.pinch:.2f}" if tip is not None and tip.pinch is not None else "—"
            state = self.air_click.state if self.tracking_state == ACTIVE else self.tracking_state
            text = f"Pinch {distance} | {state} | Clicks {self.click_count}"
            if text != self.air_text:
                self.air_diagnostic.configure(text=text)
                self.air_text = text

    def _draw(self):
        if self.motion.position is None:
            if self.rendered is not None:
                self.canvas.itemconfigure("cursor", state="hidden")
            self.rendered = None
            return
        pad_x, pad_y, width, height = self._bounds()
        u, v = self.motion.position
        x = pad_x + u * (width - 2 * pad_x)
        y = pad_y + v * (height - 2 * pad_y)
        if self.rendered is None:
            for item, radius in ((self.ring, 8), (self.halo, 13), (self.dot, 2)):
                self.canvas.coords(item, x - radius, y - radius, x + radius, y + radius)
            self.canvas.itemconfigure("cursor", state="normal")
        elif (x, y) != self.rendered:
            self.canvas.move("cursor", x - self.rendered[0], y - self.rendered[1])
        self.rendered = x, y

    def toggle_tracking(self):
        if self.session is not None or self.approved_cursor_session is not None:
            self.stop()
            return
        if self.pending_consent is not None or not self.flush_disable():
            return
        try:
            reading = self.camera.cursor_reading()
        except BlockingIOError:
            self._status("OFF · Camera is changing. Retry shortly.")
            self._diagnose("Camera session is changing")
            return
        if reading is None:
            self._status("OFF · Start Track hand first")
            self._diagnose("No active dashboard hand session")
            return
        request = self.pending_consent = object()
        try:
            approved = messagebox.askyesno(
                "AETHER gesture permission",
                "Enable index fingertip tracking in the Gesture Lab for this hand camera session? "
                "Coordinates are processed locally and control only the canvas cursor.",
                parent=self.frame, default="no",
            )
            if self.pending_consent is not request:
                return
            if not approved:
                self._status("OFF · Consent declined")
                self._diagnose("Consent declined")
                return
            self.approved_cursor_session = reading.session
            self._apply_cursor_approval()
        finally:
            self.pending_consent = None

    def _apply_cursor_approval(self):
        session = self.approved_cursor_session
        if session is None:
            return
        started = time.monotonic()
        try:
            enabled = self.camera.set_cursor_tracking(session, True)
        except BlockingIOError:
            self._status(WAITING)
            self.toggle.configure(text="Gesture Control pending")
            self._diagnose("Waiting for the camera worker to apply approval")
            return
        self.approved_cursor_session = None
        if not enabled:
            self._status("OFF · Hand camera changed. Retry to enable.")
            self.toggle.configure(text="Gesture Control OFF")
            self._diagnose("Consent could not be applied to this camera session")
            return
        self.session = session
        self.tracking_state = WAITING
        self.started = started
        self.toggle.configure(text="Gesture Control ON")
        self.air_toggle.configure(state="normal")
        self.swipe_toggle.configure(state="normal")
        self.grab_toggle.configure(state="normal")
        self._status(WAITING)
        self._diagnose("Waiting for a post-consent sample")

    def flush_disable(self) -> bool:
        if self.pending_disable is not None:
            try:
                self.camera.set_cursor_tracking(self.pending_disable, False)
            except BlockingIOError:
                return False
            self.pending_disable = None
        return True

    def stop(self, reason="Paused"):
        self.pending_consent = None
        if self.session is None and self.approved_cursor_session is None:
            return
        self.approved_cursor_session = None
        self._disable_air_click()
        self._disable_swipe()
        self._disable_grab()
        self.air_toggle.configure(state="disabled")
        self.swipe_toggle.configure(state="disabled")
        self.grab_toggle.configure(state="disabled")
        self.pending_disable, self.session = self.session, None
        self.flush_disable()
        self.tracking_state = OFF
        self._clear_tracking()
        self.toggle.configure(text="Gesture Control OFF")
        self._status(f"OFF · {reason}")
        self._diagnose(reason)
        self._instruction("Keep your hand inside the camera frame.")

    def _clear_tracking(self):
        self.sample = None
        self.resume_sample = None
        self.air_click.reset()
        self.swipe.reset()
        self.grab.cancel(tracking_lost=self.tracking_state == PAUSED)
        self.swipe_panels.finish()
        self.click_until = 0
        self.corner_samples.clear()
        self.motion.reset()
        self.cursor_updates.clear()
        self._draw()
        self._show_positions(time.monotonic())
        self.calibration_step = 0
        self.upper_corner = None
        self.calibrate.configure(text="Calibrate", state="disabled")
        self._show_instruction_row()

    def _pause_tracking(self):
        if self.tracking_state == ACTIVE:
            self.tracking_state = PAUSED
            self._clear_tracking()
        else:
            self.resume_sample = None
        self._status(self.tracking_state)
        self._instruction("Keep your hand in view to resume automatically." if self.tracking_state == PAUSED
                          else "Show your hand to start tracking.")

    def poll(self):
        self.flush_disable()
        self._flush_air_disable()
        self._flush_grab_disable()
        self._apply_cursor_approval()
        self._apply_air_approval()
        self._apply_grab_approval()
        if self.session is None:
            return
        self._poll_tracking()
        now = time.monotonic()
        self._show_positions(now)
        self._show_air(now)
        self._show_swipe(now)
        self._show_grab(now)

    def _poll_tracking(self):
        try:
            reading = self.camera.cursor_reading(self.started)
        except BlockingIOError:
            self.air_click.reset()
            self.swipe.reset()
            self.grab.cancel()
            self.resume_sample = None
            if self._expired(time.monotonic()):
                self._pause_tracking()
            self._diagnose("Camera session is changing")
            return
        now = time.monotonic()
        if reading is None or reading.session != self.session:
            self.stop("Hand camera stopped")
            return
        sample = reading.tip
        event = reading.diagnostic
        reason = event.reason if event else "Waiting for a post-consent sample"
        if event is None and reading.pose is not None and reading.pose.timestamp >= self.started:
            reason = "Pose stream active. Landmark 8 sample missing"
        if sample is None or sample.timestamp < self.started or sample.value is None:
            self._pause_tracking()
            self._diagnose(reason, event, now)
            return
        if now - sample.timestamp > TRACKING_TIMEOUT:
            self._pause_tracking()
            self._diagnose("Last valid sample exceeded 850 ms", event, now)
            return
        if self.sample is not None and (
            sample.value.continuity != self.sample.value.continuity
            or sample.timestamp - self.sample.timestamp > TRACKING_TIMEOUT
        ):
            self._pause_tracking()
        if self.tracking_state == PAUSED:
            first = self.resume_sample
            if (first is None or first.value.continuity != sample.value.continuity
                    or sample.timestamp - first.timestamp > TRACKING_TIMEOUT):
                self.resume_sample = sample
                first = sample
            if sample.timestamp - first.timestamp < RESUME_SECONDS:
                self._diagnose("Hand found. Waiting for stable tracking", event, now)
                return
            self.resume_sample = None
            self._instruction("Keep your hand inside the camera frame.")
        self.tracking_state = ACTIVE
        self.calibrate.configure(state="normal")
        if now - sample.timestamp > MAX_SAMPLE_GAP:
            self.air_click.reset()
            self.swipe.reset()
            self.grab.cancel(tracking_lost=True)
        if sample != self.sample:
            self.sample = sample
            self.corner_samples.append(sample)
            previous = self.motion.position
            if self.motion.update(sample) != previous:
                rendered = self.rendered
                self._draw()
                if self.rendered != rendered:
                    self.cursor_updates.append(now)
            if not self.calibration_step and now - sample.timestamp <= MAX_SAMPLE_GAP:
                self._handle_actions(sample, now)
        pose = sample.value.gesture
        label = f"Pose: {pose}" if pose != "Hand detected" else "Pose unclassified"
        self._status(f"ACTIVE · Tracking index tip · {label} · Hand {sample.value.confidence:.0%}")
        self._diagnose(reason, event, now)

    def _expired(self, now):
        return self.sample is not None and now - self.sample.timestamp > TRACKING_TIMEOUT

    def _handle_actions(self, sample, now):
        tip = sample.value
        if self.grab_started is not None and sample.timestamp >= self.grab_started:
            palm = None
            if tip.palm is not None:
                palm = self.motion.calibration.map(Fingertip(*tip.palm, tip.confidence),
                                                   mirrored=self.motion.mirrored,
                                                   sensitivity=self.motion.sensitivity)
            reserved = self.grab.grabbed
            consumed = self.grab.update(sample.timestamp, tip.continuity, tip.gesture, palm,
                                        self.grab_objects.target(self.rendered))
            if reserved or consumed:
                self.air_click.reset()
                self.swipe.reset()
                return
        if self.swipe_started is not None and sample.timestamp >= self.swipe_started:
            two_fingers = tip.gesture == SWIPE_POSE
            released = self.air_started is None or (tip.pinch is not None and tip.pinch >= OPEN_DISTANCE)
            position = (1 - tip.x if self.motion.mirrored else tip.x, tip.y) if two_fingers and released else None
            direction = self.swipe.update(sample.timestamp, position, tip.continuity)
            if direction is not None:
                self.swipe_direction = direction
                self.swipe_last_speed = self.swipe.speed
                self.swipe_count += 1
                self.swipe_panels.navigate(direction)
            if two_fingers or sample.timestamp < self.swipe.cooldown_until:
                self.air_click.reset()
                return
        if self.air_started is not None and sample.timestamp >= self.air_started:
            clicked = self.air_click.update(sample.timestamp, tip.pinch, tip.continuity, self._target_under_cursor())
            if clicked is not None:
                self.click_count += 1
                if self.clicked_target is not None:
                    self.canvas.itemconfigure(self.clicked_target, fill="")
                self.clicked_target = clicked
                self.click_until = now + 0.30

    def update_mapping(self, _event=None):
        self.air_click.reset()
        self.swipe.reset()
        self.grab.cancel()
        mirrored = self.mirror.get()
        if mirrored != self.motion.mirrored and self.calibration_step:
            self.calibration_step = 0
            self.upper_corner = None
            self.calibrate.configure(text="Calibrate")
            self._instruction("Mirror changed. Restart corner capture.")
        self.motion.mirrored = mirrored
        self.motion.sensitivity = SENSITIVITIES[self.sensitivity.get()]
        self.motion.reset()
        if self.sample is not None and not self._expired(time.monotonic()):
            self.motion.update(self.sample)
        self._draw()
        self._show_positions(time.monotonic())
        self._show_instruction_row()

    def capture_corner(self):
        if self.sample is None or self._expired(time.monotonic()):
            return
        if self.calibration_step == 0:
            self.air_click.reset()
            self.swipe.reset()
            self.grab.cancel()
            self.calibration_step = 1
            self._show_instruction_row()
            self.calibrate.configure(text="Set upper left")
            self._instruction("Hold at your upper left, then set it.")
        elif self.calibration_step == 1:
            self.calibration_step = 2
            self.upper_corner = self._corner_tip()
            self.calibrate.configure(text="Set lower right")
            self._instruction("Hold at your lower right, then set it.")
        else:
            try:
                self.motion.calibration = Calibration.from_corners(
                    self.upper_corner, self._corner_tip(), mirrored=self.motion.mirrored,
                )
            except ValueError as error:
                self._instruction(str(error))
                return
            self.calibration_step = 0
            self.upper_corner = None
            self.calibrate.configure(text="Calibrate")
            self._instruction("Calibrated · Move between the test targets.")
            self.update_mapping()

    def reset_calibration(self):
        self.calibration_step = 0
        self.upper_corner = None
        self.calibrate.configure(text="Calibrate")
        self.motion.calibration = DEFAULT_CALIBRATION
        self._instruction("Full camera range restored.")
        self.update_mapping()

    def _corner_tip(self):
        tip = self.sample.value
        nearby = [
            sample.value for sample in self.corner_samples
            if self.sample.timestamp - sample.timestamp <= 0.35
            and hypot(sample.value.x - tip.x, sample.value.y - tip.y) <= 0.035
        ]
        return replace(tip, x=median(point.x for point in nearby), y=median(point.y for point in nearby))
