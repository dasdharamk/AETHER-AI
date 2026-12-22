"""AETHER's native Windows dashboard. All Tk operations stay on the main thread."""

import hashlib
import json
import os
import queue
import sys
import time
import tkinter as tk
from collections import deque
from functools import cache
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from core.academy import CATALOG_PATH, WORKPLACE_PATH, load_catalog
from core.academy_roleplay import assess_scheduling
from core.commands import reply_for
from core.intent import recognize_intent
from core.workplace import assess_workplace
from core.keigo import register_checks
from core.interview import InterviewPractice
from core.workplace_grammar import analyze as analyze_workplace
from core.conversation import Conversation
from core.controller import ApplicationController
from core.japanese_grammar import correction as japanese_correction
from core.learning import LearningTurn, generate_feedback, parse_feedback
from core.ollama import STARTUP_NOTICE, OllamaProvider
from interface.gesture_lab import GestureLab
from interface.hud import COLORS, QUALITY_FPS, CoreAnimator, core_state
from interface.learning import LearningWindow
from interface.waveform import WaveformView
from main import command_loop
from vision.frames import FRAME_MAX_AGE, PerformanceSample
from vision.performance import MODES, budget
from vision.state import FINGER_NAMES
from voice.listener import transcribe_pcm

BG = "#07111D"
PANEL = "#0B1928"
WELL = "#081522"
BORDER = "#1C354B"
CYAN = "#63E3FA"
BLUE = "#298DB4"
TEXT = "#E2F5FF"
MUTED = "#91AEC2"
LANGUAGE_NAMES = {"auto": "Auto", "en": "English", "ne": "नेपाली", "ja": "日本語"}
DEFAULT_MIC = "Windows default"
GESTURE_VIEW = "Gesture Lab"
VIEWS = ("AI Core", "Camera", "Split", GESTURE_VIEW)
VISION_SIZES = {"Low": (320, 240), "Medium": (480, 360), "High": (640, 480)}
STOP_SPEAKING_SHORTCUTS = {
    "F8": "<F8>", "F9": "<F9>", "Ctrl+Shift+S": "<Control-Shift-S>", "Disabled": None,
}


class Dashboard:
    def __init__(self, root: tk.Tk, controller: ApplicationController):
        self.root = root
        self.controller = controller
        self.closing = False
        self.fullscreen = False
        self.recording = False
        self.live_requested = False
        self.live_stopping = False
        self.reply_interrupt_pending = False
        self.reply_interruptible = False
        self.activity_state = None
        self.vision_active = False
        self.low_memory = False
        self.health = None
        self.working = False
        self._layout_mode = None
        self.last_reply = None
        self.selected_mic = None
        self.selected_language = "auto"
        self.microphones = {DEFAULT_MIC: None}
        self.camera_active = False
        self.preview_expanded = False
        self.preview_size = None
        self.preview_key = None
        self.preview_timestamp = None
        self.preview_dimensions = None
        self.preview_caption = "CAMERA OFF"
        self.preview_updates = deque(maxlen=64)
        self.performance_checked = 0.0
        self.performance_text = ""
        self.hand_debug_session = None
        self._debug_request = None
        self._debug_disable = None
        self.settings = None
        self.learning = None
        self.vision_quality = tk.StringVar(master=root, value="High")
        self.performance_mode = tk.StringVar(master=root, value="Auto")
        self.mic_value = tk.StringVar(master=root, value=DEFAULT_MIC)
        self.language_value = tk.StringVar(master=root, value=LANGUAGE_NAMES["auto"])
        self.stop_speaking_key = tk.StringVar(master=root, value="F8")
        self.acoustic_interruption = tk.BooleanVar(master=root, value=False)
        self.build = build_info()
        root.title(f"AETHER AI · {self.build['build']}")
        root.configure(bg=BG)
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{min(1180, screen_width - 34)}x{min(760, screen_height - 95)}")
        root.minsize(min(755, screen_width - 34), min(540, screen_height - 95))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<F11>", self.toggle_fullscreen)
        root.bind("<Escape>", self._escape)
        root.bind("<Control-l>", lambda _: self.clear_chat())
        root.bind("<Control-Shift-C>", lambda _: self.copy_reply())
        root.bind("<Control-m>", self._mic_shortcut)
        self.bind_stop_speaking(root)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "HUD.Vertical.TScrollbar", background="#173248", troughcolor=WELL,
            bordercolor=WELL, lightcolor=WELL, darkcolor=WELL, arrowcolor=MUTED, arrowsize=10,
        )
        style.configure(
            "HUD.TCombobox", fieldbackground="#10273B", background="#10273B", foreground=TEXT,
            bordercolor=BORDER, arrowcolor=CYAN, lightcolor=BORDER, darkcolor=BORDER, padding=5,
        )
        style.map("HUD.TCombobox", fieldbackground=[("readonly", "#10273B")], foreground=[("readonly", TEXT)])
        self._build()
        if notice := os.environ.get(STARTUP_NOTICE):
            self._append(self.chat, notice, "notice")
        root.bind("<Configure>", self._responsive)
        root.bind("<Unmap>", self._visibility)
        root.bind("<Map>", self._visibility)
        self._layout_timer = root.after_idle(self._initial_layout)
        self._poll_timer = root.after(60, self._poll_tick)

    def _label(self, parent, text, *, size=10, color=TEXT, bold=False, mono=False, **kwargs):
        return tk.Label(
            parent, text=text, bg=parent.cget("bg"), fg=color,
            font=("Consolas" if mono else "Segoe UI", size, "bold" if bold else "normal"),
            anchor="w", **kwargs,
        )

    def _button(self, parent, text, action, primary=False):
        return tk.Button(
            parent, text=text, command=action, bg=CYAN if primary else "#10273B",
            fg=BG if primary else TEXT, activebackground="#80EDFF" if primary else "#1D4960",
            activeforeground=BG if primary else TEXT, relief="flat", bd=0,
            font=("Segoe UI", 10, "bold"), padx=8, pady=5, cursor="hand2",
            disabledforeground=MUTED, highlightthickness=0,
        )

    def _panel(self, parent, title):
        box = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, padx=13, pady=10)
        if title:
            self._label(box, title, color=CYAN, bold=True, mono=True).pack(fill="x", pady=(0, 8))
        return box

    def _text(self, parent, height):
        container = tk.Frame(parent, bg=WELL, highlightthickness=1, highlightbackground=BORDER)
        container.pack(fill="both", expand=True)
        widget = tk.Text(
            container, height=height, width=1, wrap="word", bg=WELL, fg=TEXT, bd=0,
            font=("Segoe UI", 10), padx=8, pady=7, state="disabled",
            highlightthickness=0, selectbackground=BLUE,
        )
        scroll = ttk.Scrollbar(container, command=widget.yview, style="HUD.Vertical.TScrollbar")
        widget.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        widget.tag_configure("user", foreground=CYAN)
        widget.tag_configure("notice", foreground=MUTED)
        return widget

    def _build(self):
        shell = tk.Frame(self.root, bg=BG, padx=16, pady=12)
        shell.pack(fill="both", expand=True)
        top = tk.Frame(shell, bg=BG)
        top.pack(fill="x", pady=(0, 10))
        self._label(top, "A E T H E R", size=25, color=CYAN, mono=True, bold=True).pack(side="left")
        self.phase = self._label(top, "●  CONNECTING", color=MUTED, mono=True, bold=True)
        self.phase.pack(side="left", padx=12)
        self._button(top, "Exit", self.close).pack(side="right")
        self.fullscreen_button = self._button(top, "Fullscreen · F11", self.toggle_fullscreen)
        self.fullscreen_button.pack(side="right", padx=8)
        self.quality = tk.StringVar(master=self.root, value="Medium")
        quality = ttk.Combobox(top, textvariable=self.quality, values=tuple(QUALITY_FPS),
                               state="readonly", width=8, style="HUD.TCombobox")
        quality.pack(side="right")
        quality.bind("<<ComboboxSelected>>", lambda _: self.visual.set_quality(self.quality.get()))
        self._label(top, "Motion", color=MUTED).pack(side="right", padx=(0, 6))
        self._button(top, "Settings", self.open_settings).pack(side="right", padx=(0, 8))

        command_bar = tk.Frame(shell, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, padx=8, pady=6)
        command_bar.pack(side="bottom", fill="x", pady=(8, 0))
        self._label(command_bar, "COMMAND", color=CYAN, bold=True, mono=True).pack(side="left", padx=(0, 9))
        self.entry = tk.Entry(
            command_bar, bg=WELL, fg=TEXT, insertbackground=CYAN, relief="flat", font=("Segoe UI", 11),
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=BLUE,
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.entry.bind("<Return>", self._send_entry)
        self._button(command_bar, "Send", self._send_entry, primary=True).pack(side="left", padx=(7, 0))
        self._button(command_bar, "Diagnostics", lambda: self.send("/diagnostics")).pack(side="left", padx=(7, 0))
        self._button(command_bar, "Learning", self.open_learning).pack(side="left", padx=(7, 0))
        self.entry.focus_set()

        self._build_audio(shell)

        self.workspace = workspace = tk.Frame(shell, bg=BG)
        workspace.pack(fill="both", expand=True)
        workspace.grid_rowconfigure(0, weight=1)
        for index, (minimum, weight) in enumerate(((195, 1), (255, 6), (170, 2))):
            workspace.grid_columnconfigure(index, weight=weight, minsize=minimum)
        self.left, self.middle, self.right = (tk.Frame(workspace, bg=BG) for _ in range(3))
        middle = self.middle
        left, right = self.left, self.right
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        middle.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
        right.grid(row=0, column=2, sticky="nsew")

        self.system_card = system = self._panel(left, "SYSTEM STATUS")
        system.pack(fill="x")
        self.cpu = self._metric(system, "System CPU")
        self.ram = self._metric(system, "RAM used")
        self.free_ram = self._label(system, "Available RAM: —", color=MUTED)
        self.free_ram.pack(fill="x", pady=(2, 3))
        self.app_cpu = self._label(system, "Dashboard CPU: —", color=MUTED)
        self.app_cpu.pack(fill="x", pady=(0, 3))
        self.ollama = self._label(system, "Ollama: checking…", color=MUTED, wraplength=165, justify="left")
        self.ollama.pack(fill="x", pady=(2, 4))
        self.whisper = self._label(system, "Whisper: checking…", color=MUTED, wraplength=165, justify="left")
        self.whisper.pack(fill="x", pady=(0, 4))

        self.capture_card = capture = self._panel(left, "CAPTURE")
        capture.pack(fill="x", pady=(10, 0))
        mic_buttons = tk.Frame(capture, bg=PANEL)
        mic_buttons.pack(fill="x", pady=(0, 5))
        self.mic_button = self._button(mic_buttons, "Start mic", self.mic, primary=True)
        self.mic_button.pack(side="left", fill="x", expand=True, padx=(0, 2))
        self.stop_mic_button = self._button(mic_buttons, "Stop mic", self.stop_mic)
        self.stop_mic_button.pack(side="left", fill="x", expand=True)
        self.stop_mic_button.configure(state="disabled")
        camera_buttons = tk.Frame(capture, bg=PANEL)
        camera_buttons.pack(fill="x")
        for index, (label, command) in enumerate((
            ("Camera", "/camera"), ("Objects", "/vision objects"),
            ("Track hand", "/hand"), ("Stop preview", None),
        )):
            action = self.stop_camera if command is None else lambda value=command: self.send(value)
            button = self._button(camera_buttons, label, action)
            button.grid(row=index // 2, column=index % 2, sticky="nsew", padx=1, pady=1)
            if index == 3:
                self.stop_preview = button
        for col in range(2):
            camera_buttons.grid_columnconfigure(col, weight=1)

        core = self._panel(middle, None)
        middle.grid_columnconfigure(0, weight=1)
        middle.grid_rowconfigure(0, weight=3, minsize=96)
        middle.grid_rowconfigure(1, weight=2, minsize=75)
        core.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        toolbar = tk.Frame(core, bg=PANEL)
        toolbar.pack(fill="x", pady=(0, 5))
        self._label(toolbar, "AI & VISION", color=CYAN, bold=True, mono=True).pack(side="left")
        self.expand_button = self._button(toolbar, "Expand", self._expand_preview)
        self.expand_button.pack(side="right")
        self.view_choice = ttk.Combobox(toolbar, state="readonly", width=11, values=VIEWS, style="HUD.TCombobox")
        self.view_choice.pack(side="right", padx=(4, 5))
        self.view_choice.set(VIEWS[0])
        self.view_choice.bind("<<ComboboxSelected>>", lambda _: self._set_view(self.view_choice.get()))

        self.stage = tk.Frame(core, bg=PANEL)
        self.stage.pack(fill="both", expand=True)
        self.stage.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self.stage, bg=WELL, width=1, height=1, highlightthickness=1, highlightbackground=BORDER)
        self.visual = CoreAnimator(self.canvas)
        self.canvas.bind("<Configure>", self.visual.resize)
        self.preview_card = tk.Frame(self.stage, bg=WELL, highlightthickness=1, highlightbackground=BORDER)
        self.preview_stats = self._label(self.preview_card, self.preview_caption, color=MUTED, mono=True,
                                         size=8, width=1)
        self.preview_stats.pack(side="bottom", fill="x", padx=5)
        self.preview = tk.Canvas(self.preview_card, bg=WELL, width=1, height=1, highlightthickness=0)
        self.preview.pack(fill="both", expand=True)
        self.preview_photo = tk.PhotoImage(master=self.root)
        self.preview_item = self.preview.create_image(0, 0, image=self.preview_photo)
        self.preview.bind("<Configure>", lambda _: self._size_preview())
        self.gesture_lab = GestureLab(self.stage, self.controller.camera, self._button, self._label,
                                     self._toggle_hand_debug)
        self._set_view(VIEWS[0])

        chat = self._panel(middle, None)
        chat.grid(row=1, column=0, sticky="nsew")
        toolbar = tk.Frame(chat, bg=PANEL)
        toolbar.pack(fill="x", pady=(0, 5))
        self._label(toolbar, "CONVERSATION", color=CYAN, bold=True, mono=True).pack(side="left")
        self._button(toolbar, "Clear", self.clear_chat).pack(side="right", padx=(4, 0))
        self.copy_button = self._button(toolbar, "Copy reply", self.copy_reply)
        self.copy_button.pack(side="right")
        self.copy_button.configure(state="disabled")
        self.chat = self._text(chat, 1)
        self.chat.tag_configure("user_head", foreground=CYAN, font=("Consolas", 9, "bold"), spacing1=6)
        self.chat.tag_configure("assistant_head", foreground="#AFF4DB", font=("Consolas", 9, "bold"), spacing1=6)
        self.chat.tag_configure("user_body", foreground="#CFEFFB", background="#102739", lmargin1=7, lmargin2=7)
        self.chat.tag_configure("assistant_body", foreground=TEXT, background="#112432", lmargin1=7, lmargin2=7)

        self.vision_card = vision = self._panel(right, "VISION STATUS")
        vision.pack(fill="x", pady=(0, 10))
        self.vision = self._label(vision, "Camera off", color=TEXT, width=24, wraplength=190, justify="left")
        self.vision.pack(fill="x")
        self.vision_performance = self._label(vision, "", color=MUTED, size=8, mono=True, width=27, justify="left")
        self._button(vision, "What can you see?", lambda: self.send("What can you see?")).pack(fill="x", pady=(9, 0))
        self.activity_card = activity = self._panel(right, "ACTIVITY")
        activity.pack(fill="both", expand=True)
        self.activity = self._text(activity, 1)
        self._append(self.activity, "Dashboard initialized. Capture is off.", "notice")

    def _build_audio(self, shell):
        strip = tk.Frame(shell, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, padx=8, pady=5)
        strip.pack(side="bottom", fill="x", pady=(7, 0))
        right = tk.Frame(strip, bg=PANEL)
        right.pack(side="right", padx=(8, 0))
        self.input_caption = self._label(right, "INPUT", color=MUTED, mono=True, width=21)
        self.input_caption.grid(row=0, column=0, sticky="w")
        self._label(right, "LANGUAGE", color=MUTED, mono=True).grid(row=0, column=1, sticky="w", padx=(7, 0))
        self.mic_choice = ttk.Combobox(right, textvariable=self.mic_value, state="readonly", width=20,
                                       values=(DEFAULT_MIC,), style="HUD.TCombobox")
        self.mic_choice.grid(row=1, column=0, sticky="ew")
        self.mic_choice.set(DEFAULT_MIC)
        self.mic_choice.bind("<<ComboboxSelected>>", self._select_mic)
        self.language_choice = ttk.Combobox(
            right, textvariable=self.language_value, state="readonly", width=9,
            values=tuple(LANGUAGE_NAMES.values()), style="HUD.TCombobox",
        )
        self.language_choice.grid(row=1, column=1, sticky="ew", padx=(7, 0))
        self.language_choice.set(LANGUAGE_NAMES["auto"])
        self.language_choice.bind("<<ComboboxSelected>>", self._select_language)
        readout = tk.Frame(strip, bg=PANEL)
        readout.pack(side="left", fill="both", expand=True)
        audio_tools = tk.Frame(readout, bg=PANEL)
        audio_tools.pack(fill="x")
        self.live_stop_button = self._button(audio_tools, "Stop Conversation", self.stop_conversation)
        self.stop_speaking_button = self._button(audio_tools, "Stop Speaking", self.stop_speaking, primary=True)
        self.live_start_button = self._button(audio_tools, "Start Conversation", self.start_conversation)
        for button in (self.live_stop_button, self.stop_speaking_button, self.live_start_button):
            button.configure(font=("Segoe UI", 8), padx=4, pady=0)
            button.pack(side="right", padx=(3, 0))
        self.live_stop_button.configure(state="disabled")
        self.stop_speaking_button.configure(state="disabled")
        self._update_stop_speaking_label()
        self.meter = self._label(audio_tools, "MIC IDLE · Standby", color=CYAN, mono=True, bold=True)
        self.meter.pack(side="left", fill="x", expand=True)
        # Keep the audio toolbar's requested size independent of live controls and shortcut labels.
        audio_tools.configure(
            width=self.meter.winfo_reqwidth() + self.live_stop_button.winfo_reqwidth()
            + self.live_start_button.winfo_reqwidth() + 6,
            height=max(self.meter.winfo_reqheight(), self.stop_speaking_button.winfo_reqheight()),
        )
        audio_tools.pack_propagate(False)
        scope = tk.Canvas(readout, width=1, height=24, bg=WELL, highlightthickness=1, highlightbackground=BORDER)
        scope.pack(fill="both", expand=True, pady=(3, 0))
        self.audio_scope = scope
        self.waveform = WaveformView(scope)
        self.live_feedback = self._label(readout, "", color=CYAN, size=8, width=1, justify="left")
        self.live_stage = "Standby"
        self.live_detail = "Microphone off"
        self.live_timings = ""
        self.live_recovery = {}

    def open_learning(self):
        if self.learning is None:
            self.learning = LearningWindow(self)
        else:
            self.learning.window.deiconify()
            self.learning.window.lift()

    def open_settings(self):
        if self.settings is not None:
            self.settings.lift()
            return
        window = self.settings = tk.Toplevel(self.root, bg=BG)
        window.title("AETHER settings")
        window.transient(self.root)
        panel = self._panel(window, None)
        panel.pack(fill="both", expand=True, padx=12, pady=12)
        for row, (label, variable, choices, callback) in enumerate((
            ("Motion quality", self.quality, tuple(QUALITY_FPS),
             lambda _: self.visual.set_quality(self.quality.get())),
            ("Microphone", self.mic_value, tuple(self.microphones), self._select_mic),
            ("Speech language", self.language_value, tuple(LANGUAGE_NAMES.values()), self._select_language),
            ("Vision preview quality", self.vision_quality, tuple(VISION_SIZES), lambda _: self._size_preview()),
            ("Gesture performance", self.performance_mode, MODES,
             lambda _: self.controller.camera.set_performance_mode(self.performance_mode.get())),
            ("Stop Speaking shortcut", self.stop_speaking_key, tuple(STOP_SPEAKING_SHORTCUTS),
             lambda _: self._update_stop_speaking_label()),
        )):
            self._label(panel, label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            choice = ttk.Combobox(panel, textvariable=variable, values=choices, width=23,
                                  state="readonly", style="HUD.TCombobox")
            choice.grid(row=row, column=1, sticky="ew", pady=4)
            choice.bind("<<ComboboxSelected>>", callback)
            if variable is self.mic_value:
                choice.configure(postcommand=lambda widget=choice: widget.configure(values=tuple(self.microphones)))
        tk.Checkbutton(
            panel, text="Automatic acoustic interruption (experimental)", variable=self.acoustic_interruption,
            command=lambda: self.controller.set_acoustic_interruption(self.acoustic_interruption.get()),
            bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=CYAN, selectcolor=WELL,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=4)
        self._button(panel, "Refresh microphones", lambda: self.send("/mic")).grid(row=7, column=0, sticky="w")
        self._button(panel, "Done", self._close_settings).grid(row=7, column=1, sticky="e")
        window.protocol("WM_DELETE_WINDOW", self._close_settings)
        window.bind("<Escape>", self._escape_settings)

    def _escape_settings(self, _event):
        self.gesture_lab.stop("Escape pressed")
        self._close_settings()
        return "break"

    def _close_settings(self):
        if self.settings is not None:
            self.settings.destroy()
            self.settings = None

    def _metric(self, parent, label):
        value = self._label(parent, f"{label}  —", mono=True, color=TEXT)
        value.pack(fill="x")
        gauge = tk.Canvas(parent, width=1, height=5, bg=BORDER, highlightthickness=0)
        gauge.pack(fill="x", pady=(4, 8))
        return label, value, gauge

    def _responsive(self, event):
        if event.widget is self.root:
            self._apply_layout(event.width, event.height)

    def _initial_layout(self):
        self._layout_timer = None
        self._apply_layout(self.root.winfo_width(), self.root.winfo_height())

    def _apply_layout(self, width, height):
        scale = float(self.root.tk.call("tk", "scaling"))
        narrow = width < (825 if scale < 1.55 else 1040)
        compact = height < (655 if scale < 1.55 else 815)
        lab_sidebar = narrow and self.view_choice.get() == GESTURE_VIEW
        if self._layout_mode == (narrow, compact, lab_sidebar):
            return
        self._layout_mode = narrow, compact, lab_sidebar
        self.fullscreen_button.configure(text="F11" if narrow else "Fullscreen · F11")
        self.left.grid_configure(rowspan=2 if narrow and not lab_sidebar else 1)
        self.middle.grid_configure(rowspan=2 if lab_sidebar else 1)
        sidebar_minimum = (265 if scale < 1.55 else 300) if lab_sidebar else (195 if scale < 1.55 else 235)
        self.workspace.grid_columnconfigure(0, minsize=sidebar_minimum, weight=2 if lab_sidebar else 1)
        self.workspace.grid_columnconfigure(2, weight=0 if narrow else 2, minsize=0 if narrow else 170)
        self.workspace.grid_rowconfigure(0, weight=1, minsize=0)
        self.right.grid_configure(row=1 if narrow else 0, column=0 if lab_sidebar else (1 if narrow else 2),
                                  padx=(0, 10) if narrow else 0, pady=(7, 0) if narrow else 0)
        self.vision_card.pack_forget()
        self.activity_card.pack_forget()
        if narrow:
            self.vision_card.pack(side="left", fill="both", padx=(0, 6))
        else:
            self.vision_card.pack(fill="x", pady=(0, 8))
        self.activity_card.pack(fill="both", expand=True)
        if compact:
            self.system_card.configure(pady=5)
            self.capture_card.configure(pady=5)
            self.system_card.winfo_children()[0].pack_configure(pady=(0, 3))
            self.capture_card.winfo_children()[0].pack_configure(pady=(0, 3))
            self.capture_card.pack_configure(pady=(6, 0))
            self.cpu[2].pack_forget()
            self.ram[2].pack_forget()
            self.free_ram.pack_forget()
            self.app_cpu.pack_forget()
            self.ollama.pack_forget()
            self.whisper.pack_forget()
        elif not self.ollama.winfo_manager():
            self.system_card.configure(pady=10)
            self.capture_card.configure(pady=10)
            self.system_card.winfo_children()[0].pack_configure(pady=(0, 8))
            self.capture_card.winfo_children()[0].pack_configure(pady=(0, 8))
            self.capture_card.pack_configure(pady=(10, 0))
            self.cpu[2].pack(fill="x", pady=(4, 8), after=self.cpu[1])
            self.ram[2].pack(fill="x", pady=(4, 8), after=self.ram[1])
            self.free_ram.pack(fill="x", pady=(2, 3))
            self.app_cpu.pack(fill="x", pady=(0, 3))
            self.ollama.pack(fill="x", pady=(2, 4))
            self.whisper.pack(fill="x", pady=(0, 4))

    def _visibility(self, event):
        if event.widget is self.root:
            visible = event.type.name == "Map"
            self.visual.set_visible(visible and self.view_choice.get() in {"AI Core", "Split"})
            self.controller.camera.set_visible(visible)
            if not visible:
                self.gesture_lab.stop("Dashboard hidden")
                self._stop_hand_debug()
                self._clear_preview()

    def _set_view(self, view):
        self.view_choice.set(view)
        self.canvas.grid_remove()
        self.preview_card.grid_remove()
        self.gesture_lab.frame.grid_remove()
        self.stage.grid_columnconfigure(0, weight=1, uniform="stage")
        if view != GESTURE_VIEW:
            self._stop_hand_debug()
        split = view == "Split"
        debug = view == GESTURE_VIEW and self.hand_debug_session is not None
        self.stage.grid_columnconfigure(1, weight=int(split), uniform="stage" if split else "")
        surface = self.gesture_lab.surface
        surface.grid_columnconfigure(1, weight=int(debug), uniform="lab_surface" if debug else "")
        self.middle.grid_rowconfigure(0, minsize=180 if view == GESTURE_VIEW else 96)
        self._size_stage()
        if view != GESTURE_VIEW:
            self.gesture_lab.stop("Left Gesture Lab")
        if view in {"AI Core", "Split"}:
            self.canvas.grid(row=0, column=0, sticky="nsew", padx=(0, 4) if view == "Split" else 0)
        if view == "Camera" or split:
            self.preview_card.grid(in_=self.stage, row=0, column=int(split), sticky="nsew", padx=0)
        elif debug:
            self.preview_card.grid(in_=surface, row=0, column=1, sticky="nsew", padx=(4, 0))
            self.preview_card.lift(self.gesture_lab.frame)
        else:
            self._clear_preview()
        if view == GESTURE_VIEW:
            self.gesture_lab.frame.grid(row=0, column=0, sticky="nsew")
        self.visual.set_visible(view in {"AI Core", "Split"} and self.root.state() != "iconic")
        self._size_preview()
        if self._layout_mode is not None:
            self._apply_layout(self.root.winfo_width(), self.root.winfo_height())

    def _toggle_hand_debug(self):
        if self.hand_debug_session is not None:
            self._stop_hand_debug()
            self._set_view(GESTURE_VIEW)
            return
        if self._debug_request is not None or not self._flush_debug_disable():
            return
        camera = self.controller.camera
        try:
            reading = camera.cursor_reading()
        except BlockingIOError:
            reading = None
        if reading is None:
            self.gesture_lab._instruction("Start Track hand before opening live debug.")
            return
        request = self._debug_request = object()
        try:
            approved = messagebox.askyesno(
                "AETHER live debug permission",
                "Show this hand camera and local detector diagnostics alongside Gesture Lab? "
                "Nothing is recorded or sent. Gesture Control requires its own permission.",
                parent=self.root, default="no",
            )
            if not approved or self._debug_request is not request:
                return
            try:
                enabled = camera.set_hand_debug(reading.session, True)
            except BlockingIOError:
                enabled = False
            if enabled:
                self.hand_debug_session = reading.session
                self.gesture_lab.debug_button.configure(text="Close debug")
                self._set_view(GESTURE_VIEW)
        finally:
            self._debug_request = None

    def _stop_hand_debug(self):
        self._debug_request = None
        if self.hand_debug_session is not None:
            self._debug_disable, self.hand_debug_session = self.hand_debug_session, None
            self.gesture_lab.debug_button.configure(text="Live debug")
            self._clear_preview()
        self._flush_debug_disable()

    def _flush_debug_disable(self):
        if self._debug_disable is not None:
            try:
                self.controller.camera.set_hand_debug(self._debug_disable, False)
            except BlockingIOError:
                return False
            self._debug_disable = None
        return True

    def _shows_camera(self):
        return self.view_choice.get() in {"Camera", "Split"} or self.hand_debug_session is not None

    def _size_preview(self):
        width, height = self.preview.winfo_width(), self.preview.winfo_height()
        if self.preview_dimensions != (width, height):
            self.preview.coords(self.preview_item, width / 2, height / 2)
            self.preview_dimensions = (width, height)
        max_width, max_height = VISION_SIZES[self.vision_quality.get()]
        size = (0, 0) if not self._shows_camera() else (
            min(width, max_width), min(height, max_height)
        )
        if self.preview_size != size and self.controller.camera.set_viewport(*size):
            self.preview_size = size

    def _clear_preview(self):
        if self.preview_key is not None:
            self.preview_photo.blank()
        self.preview_key = self.preview_timestamp = None
        self.preview_updates.clear()
        self._set_preview_caption("WAITING FOR FRAMES" if self.camera_active else "CAMERA OFF")

    def _set_preview_caption(self, caption):
        if caption != self.preview_caption:
            self.preview_caption = caption
            self.preview_stats.configure(text=caption)

    def _refresh_frame(self):
        if self.root.state() == "iconic":
            self.controller.camera.set_visible(False)
            return
        if not self.camera_active or not self._shows_camera():
            return
        self._size_preview()
        frame = self.controller.camera.latest_frame(self.preview_key)
        if frame is not None:
            self.preview_photo.configure(data=frame.ppm(), format="PPM")
            self.preview_updates.append(time.monotonic())
            self.preview_key, self.preview_timestamp = frame.key, frame.timestamp
            self._set_preview_caption(f"{frame.fps:.1f} FPS  ·  {frame.inference_ms:.1f} ms inference")
        elif self.preview_timestamp is not None and time.monotonic() - self.preview_timestamp > FRAME_MAX_AGE:
            self._clear_preview()

    def _update_vision_performance(self, now):
        if now - self.performance_checked < 0.5:
            return
        self.performance_checked = now
        sample = self.controller.camera.latest_performance() if self.camera_active else None
        if not isinstance(sample, PerformanceSample):
            if self.performance_text:
                self.vision_performance.pack_forget()
                self.performance_text = ""
            return
        while self.preview_updates and now - self.preview_updates[0] >= 1:
            self.preview_updates.popleft()
        video = self._shows_camera()
        render = len(self.preview_updates if video else self.gesture_lab.cursor_updates)
        text = (f"Camera {sample.camera_fps:4.1f} · Tracking {sample.tracking_fps:4.1f} FPS\n"
                f"{'Preview' if video else 'Cursor'} {render:2d} FPS · Infer {sample.inference_ms:3.0f} ms\n"
                f"CPU {sample.cpu:3.0f}%/core · RAM {sample.ram_mib:3.0f} MiB")
        if text != self.performance_text:
            if not self.performance_text:
                self.vision_performance.pack(fill="x", pady=(3, 0), after=self.vision)
            self.vision_performance.configure(text=text)
            self.performance_text = text

    def _expand_preview(self):
        self.preview_expanded = not self.preview_expanded
        if self.preview_expanded and self.view_choice.get() == "AI Core":
            self._set_view("Camera")
        self._size_stage()

    def _size_stage(self):
        lab = self.view_choice.get() == GESTURE_VIEW
        expanded = self.preview_expanded or lab
        self.middle.grid_rowconfigure(0, weight=7 if expanded else 3)
        self.middle.grid_rowconfigure(1, weight=1 if expanded else 2)
        self.expand_button.configure(text="Collapse" if self.preview_expanded else "Expand")

    def stop_camera(self):
        self.gesture_lab.stop("Camera stop requested")
        if self.hand_debug_session is not None:
            self._stop_hand_debug()
            self._set_view(GESTURE_VIEW)
        if self.controller.camera.request_stop():
            self._clear_preview()
            self._append(self.activity, "Camera stop requested.", "notice")
        else:
            self.send("/camera stop")

    @staticmethod
    def _append(widget, text, tag=""):
        if not text:
            return
        widget.configure(state="normal")
        widget.insert("end", text + "\n", tag)
        if int(widget.index("end-1c").split(".")[0]) > 200:
            widget.delete("1.0", "35.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _send_entry(self, event=None):
        if self.send(self.entry.get()):
            self.entry.delete(0, "end")
        return "break"

    def send(self, command):
        command = command.strip()
        if not command or self.closing:
            return False
        if not self.controller.submit(command):
            self._append(self.activity, "Command not accepted. Wait for the current task to finish.", "notice")
            return False
        self._append(self.activity, f"{time.strftime('%H:%M:%S')}  Command queued", "notice")
        return True

    def mic(self):
        if not self.recording and not self.live_requested:
            self.send("/talk")

    def stop_mic(self):
        if self.live_requested:
            self.stop_conversation()
        elif self.learning is not None and self.learning.voice_job is not None and not self.learning.voice_job.speech:
            self.learning.cancel()
        elif self.recording:
            self.controller.capture_stop.set()

    def start_conversation(self):
        if not self.live_requested and not self.recording and self.send("/conversation"):
            self.live_timings = ""
            self.live_recovery.clear()
            self._show_live_state("Paused", "Waiting for microphone consent")

    def stop_conversation(self):
        if self.live_requested:
            self.controller.stop_conversation()
            self._show_live_state("Paused", "Stopping microphone capture")
            self.live_stopping = True
            self._sync_audio_controls()

    def stop_speaking(self):
        if self.controller.interrupt_reply():
            learning = getattr(self, "learning", None)
            if learning is not None and learning.voice_job is not None and learning.voice_job.speech:
                learning._voice_state("Standby", "Stopping spoken feedback")
                return True
            self.reply_interrupt_pending = True
            self._show_live_state("Interrupted", "Cancelling the current reply")
            return True
        return False

    def bind_stop_speaking(self, window):
        for label, sequence in STOP_SPEAKING_SHORTCUTS.items():
            if sequence is not None:
                window.bind(sequence, lambda _, key=label: self._stop_speaking_shortcut(key))

    def _update_stop_speaking_label(self):
        key = self.stop_speaking_key.get()
        suffix = f" ({key})" if STOP_SPEAKING_SHORTCUTS[key] is not None else ""
        self.stop_speaking_button.configure(text=f"Stop Speaking{suffix}")

    def _stop_speaking_shortcut(self, key):
        if self.stop_speaking_key.get() == key and self.stop_speaking():
            return "break"

    def _show_live_state(self, stage, detail):
        if self.live_stopping and stage != "Standby":
            return
        if self.reply_interrupt_pending:
            if stage in {"Thinking", "Speaking"}:
                return
            if stage in {"Resuming Listening", "Speak Now", "Standby"}:
                self.reply_interrupt_pending = False
        self.live_stage, self.live_detail = stage, detail
        self.live_requested = stage != "Standby"
        if not self.live_requested:
            self.live_stopping = False
            if not self.recording:
                self.meter.configure(text="MIC IDLE · Standby")
        self._sync_audio_controls()
        if self.live_requested or self.live_timings:
            self.audio_scope.pack_forget()
            self.live_feedback.pack(fill="both", expand=True, pady=(2, 0))
            recovery = " · ".join(f"{name} {value:.0f} ms" for name, value in self.live_recovery.items())
            self.live_feedback.configure(text=f"{stage} · {detail}\n{self.live_timings or 'Live Conversation'}"
                                         + (f"\n{recovery}" if recovery else ""))
        else:
            self.live_feedback.pack_forget()
            self.audio_scope.pack(fill="both", expand=True, pady=(3, 0))

    def _update_live_timings(self, values):
        stt, ai, voice, total, *first = values
        playback = f"{voice:.0f} ms" if voice is not None else "unavailable"
        if first:
            first_audio = f"{first[0]:.0f} ms" if first[0] is not None else "—"
            self.live_timings = f"First audio {first_audio} · Total {total:.0f} ms\nWhisper {stt:.0f} ms · AI {ai:.0f} ms · Voice {playback}"
        else:
            self.live_timings = f"Whisper {stt:.0f} ms · AI {ai:.0f} ms · Voice {playback} · Total {total:.0f} ms"
        self._show_live_state(self.live_stage, self.live_detail)

    def _mic_shortcut(self, _event):
        self.stop_mic() if self.recording else self.mic()
        return "break"

    def _select_mic(self, _event):
        selection = self.microphones.get(self.mic_choice.get())
        if not self.send("/mic default" if selection is None else f"/mic use {selection}"):
            self._show_mic(self.selected_mic)

    def _show_mic(self, index):
        self.selected_mic = index
        self.mic_choice.set(next(
            (label for label, value in self.microphones.items() if value == index),
            f"{index}: selected device",
        ))

    def _select_language(self, _event):
        selection = self.language_choice.get()
        code = next(code for code, label in LANGUAGE_NAMES.items() if label == selection)
        if not self.send(f"/language {code}"):
            self.language_choice.set(LANGUAGE_NAMES[self.selected_language])

    def copy_reply(self):
        if self.last_reply:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.last_reply)
            self._append(self.activity, "AETHER reply copied to the clipboard.", "notice")
        return "break"

    def clear_chat(self):
        self.send("/reset")
        return "break"

    def _clear_chat_view(self):
        self.last_reply = None
        self.copy_button.configure(state="disabled")
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")

    def _message(self, text, *, role, name):
        self._append(self.chat, f"{time.strftime('%H:%M:%S')}  ·  {name}", f"{role}_head")
        self._append(self.chat, text, f"{role}_body")

    def _capture(self, active):
        self.recording = active
        self._sync_core()
        self._sync_audio_controls()
        if active and not self.live_requested and self.live_feedback.winfo_manager():
            self.live_feedback.pack_forget()
            self.audio_scope.pack(fill="both", expand=True, pady=(3, 0))
        self.waveform.clear()
        self.input_caption.configure(text="INPUT")
        if self.live_requested:
            text = "MIC ON · Awaiting samples" if active else "MIC OFF"
        else:
            text = "WAITING FOR INPUT · — dBFS" if active else "MIC IDLE · Standby"
        self.meter.configure(text=text)

    def _sync_audio_controls(self):
        academy_job = self.learning.voice_job if self.learning is not None else None
        busy = self.recording or self.live_requested or academy_job is not None
        self.mic_button.configure(state="disabled" if busy else "normal")
        self.stop_mic_button.configure(state="normal" if self.recording else "disabled")
        self.live_start_button.configure(state="disabled" if busy else "normal")
        self.live_stop_button.configure(state="normal" if self.live_requested and not self.live_stopping else "disabled")
        reply_active = self.reply_interruptible and (
            bool(academy_job and academy_job.speech)
            or (self.live_requested and not self.live_stopping and self.live_stage in {"Thinking", "Speaking"})
        )
        self.stop_speaking_button.configure(state="normal" if reply_active else "disabled")
        self.mic_choice.configure(state="disabled" if busy else "readonly")
        self.language_choice.configure(state="disabled" if busy else "readonly")

    def _update_status(self, diagnostics, snapshot):
        self._update_usage(diagnostics.cpu, diagnostics.ram_percent, diagnostics.ram_available_gib)
        self.ollama.configure(text=f"Ollama: {diagnostics.ollama}")
        self.whisper.configure(text=f"Whisper: {diagnostics.whisper}")
        self._update_vision(snapshot)

    def _update_usage(self, cpu, ram, free):
        for metric, percent in ((self.cpu, cpu), (self.ram, ram)):
            name, label, gauge = metric
            label.configure(text=f"{name}  {percent:.0f}%" if percent is not None else f"{name}  —")
            gauge.delete("all")
            gauge.create_rectangle(0, 0, gauge.winfo_width() * (percent or 0) / 100, 5, width=0, fill=CYAN)
        self.free_ram.configure(text=f"Available RAM: {free:.2f} GiB" if free is not None else "Available RAM: —")
        if free is not None:
            self.low_memory = free < 2.5
            self._sync_core()

    def _update_vision(self, snapshot):
        hand_session = (self.gesture_lab.session or self.gesture_lab.approved_cursor_session
                        or self.hand_debug_session)
        if snapshot is None and hand_session is not None:
            # Telemetry from another thread can arrive after a new session has started.
            try:
                reading = self.controller.camera.cursor_reading()
            except BlockingIOError:
                return
            if reading is not None and reading.session == hand_session:
                return
        active = snapshot is not None
        if active and not self.camera_active:
            self.camera_active = True
            if self.view_choice.get() == "AI Core":
                self._set_view("Camera")
            self._set_preview_caption("WAITING FOR FRAMES")
        elif not active and self.camera_active:
            self.camera_active = False
            self.gesture_lab.stop("Hand camera stopped")
            if self.hand_debug_session is not None:
                self._stop_hand_debug()
                self._set_view(GESTURE_VIEW)
            if self.view_choice.get() != GESTURE_VIEW:
                if self.preview_expanded:
                    self._expand_preview()
                self._set_view("AI Core")
        self.vision_active = snapshot is not None and any(
            item is not None for item in (snapshot.faces, snapshot.objects, snapshot.gesture)
        )
        self._sync_core()
        lines = []
        if snapshot is None:
            lines.append("Camera off")
        else:
            lines.append(f"Mode: {snapshot.mode}")
            if snapshot.faces is not None:
                lines.append(f"Faces detected: {snapshot.faces.value}")
            if snapshot.objects is not None:
                lines.extend(f"{obj.name}  {obj.confidence:.0%}" for obj in snapshot.objects.value[:6])
                if not snapshot.objects.value:
                    lines.append("No supported objects detected")
            if snapshot.gesture is not None:
                lines.append(f"Gesture: {snapshot.gesture.value or 'No hand'}")
            if snapshot.fingers is not None and snapshot.fingers.value is not None:
                mask = snapshot.fingers.value
                names = [name for index, name in enumerate(FINGER_NAMES) if mask & (1 << index)]
                lines.append(f"Fingers: {len(names)}/5")
                lines.append("Extended: " + (", ".join(names) if names else "None"))
            if len(lines) == 1:
                lines.append("Waiting for fresh detections")
        self.vision.configure(text="\n".join(lines))

    def _sync_core(self):
        state = core_state(
            self.recording, self.activity_state, self.vision_active,
            self.low_memory or self.health == "low_memory", self.health == "error",
        )
        self.visual.set_state(state)
        caption = "WORKING" if self.working and state == "Standby" else state.upper()
        self.phase.configure(text=f"●  {caption}", fg=COLORS[state])

    def _poll_tick(self):
        self._poll_timer = None
        self._poll()

    def _poll(self):
        for _ in range(40):
            try:
                kind, value = self.controller.events.get_nowait()
            except queue.Empty:
                break
            if kind == "closed":
                self.close()
            elif self.closing:
                continue
            elif kind == "prompt":
                answer = (
                    "yes" if messagebox.askyesno("AETHER permission", value.text.strip(), parent=self.root, default="no") else "no"
                ) if value.confirmation else simpledialog.askstring("AETHER input", value.text.strip(), parent=self.root)
                value.answer(answer or "")
            elif kind == "status":
                self._update_status(*value)
            elif kind == "learning" and self.learning is not None:
                self.learning.receive(*value)
            elif kind == "learning_voice" and self.learning is not None:
                self.learning.receive_voice(*value)
            elif kind == "vision":
                self._update_vision(value)
            elif kind == "usage":
                self._update_usage(*value)
            elif kind == "app_cpu":
                self.app_cpu.configure(text=f"Dashboard CPU: {value:.1f}% of one core")
            elif kind == "busy":
                self.working = value
                if value:
                    self.health = None
                self._sync_core()
            elif kind == "activity":
                self.activity_state = value
                self._sync_core()
            elif kind == "health":
                self.health = value
                self._sync_core()
            elif kind == "capture":
                self._capture(value)
            elif kind == "live_state":
                self._show_live_state(*value)
            elif kind == "live_reply_interruptible":
                self.reply_interruptible = value
                self._sync_audio_controls()
            elif kind == "live_timings":
                self._update_live_timings(value)
            elif kind == "live_recovery":
                name, milliseconds = value
                self.live_recovery[name] = milliseconds
                self._show_live_state(self.live_stage, self.live_detail)
            elif kind == "microphones":
                self.microphones = {DEFAULT_MIC: None, **{f"{index}: {label}": index for index, label in value}}
                self.mic_choice.configure(values=tuple(self.microphones))
                self._show_mic(self.selected_mic)
            elif kind == "microphone_selected":
                self._show_mic(value)
            elif kind == "language_selected":
                self.selected_language = value
                self.language_choice.set(LANGUAGE_NAMES[value])
            elif kind == "user":
                text = "/remember …" if value.split(maxsplit=1)[0].casefold() == "/remember" else value
                self._message(text, role="user", name="You")
            elif kind == "transcript":
                text, language = value
                self._message(text, role="user", name=f"Recognized speech [{language}]")
            elif kind == "assistant":
                self.last_reply = value
                self.copy_button.configure(state="normal")
                self._message(value, role="assistant", name="AETHER")
                self._append(self.activity, f"{time.strftime('%H:%M:%S')}  AETHER replied", "notice")
            elif kind == "conversation_reset":
                self._clear_chat_view()
            elif kind == "error":
                self.health = "error"
                self._sync_core()
                messagebox.showerror("AETHER", value, parent=self.root)
            elif kind == "output":
                self._append(self.chat, value, "notice")
        if not self.closing:
            self._flush_debug_disable()
            self._refresh_frame()
            self.gesture_lab.poll()
            self._update_vision_performance(time.monotonic())
            level = self.controller.take_audio()
            if self.recording and level is not None and self.root.state() != "iconic":
                if self.live_requested:
                    self.meter.configure(text=f"MIC ON · {level.dbfs:.1f} dBFS · {level.signal}")
                else:
                    self.waveform.show(level.envelope)
                    self.meter.configure(text=f"{level.dbfs:.1f} dBFS  ·  {level.signal}  ·  {level.elapsed:.1f}/{level.duration:.0f}s")
                self.input_caption.configure(text=f"INPUT · {level.device[:13]}")
            if self._poll_timer is None:
                delay = 60 if self.recording or self.camera_active else 100
                if self.gesture_lab.session is not None:
                    delay = budget(self.performance_mode.get()).poll_ms
                self._poll_timer = self.root.after(delay, self._poll_tick)

    def toggle_fullscreen(self, event=None):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        if event is not None:
            return "break"

    def leave_fullscreen(self, event=None):
        if self.fullscreen:
            return self.toggle_fullscreen(event)

    def _escape(self, event):
        self.gesture_lab.stop("Escape pressed")
        if self.hand_debug_session is not None:
            self._stop_hand_debug()
            self._set_view(GESTURE_VIEW)
        self.leave_fullscreen(event)
        return "break"

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.gesture_lab.stop("Dashboard closing")
        self._stop_hand_debug()
        self._close_settings()
        if self.learning is not None:
            self.learning.close()
        for timer in (self._layout_timer, self._poll_timer):
            if timer is not None:
                self.root.after_cancel(timer)
        self.visual.stop()
        self._clear_preview()
        self.phase.configure(text="●  SHUTTING DOWN", fg=MUTED)
        self.controller.close()
        self._await_shutdown()

    def _await_shutdown(self):
        if self.controller.alive():
            self.root.after(70, self._await_shutdown)
        else:
            self.root.destroy()


@cache
def build_info():
    functions = {
        "dashboard": Dashboard.__init__,
        "command_dispatch": command_loop,
        "command_intents": recognize_intent,
        "command_replies": reply_for,
        "conversation_language": Conversation.messages,
        "academy_catalog": load_catalog.__wrapped__,
        "academy_roleplay": assess_scheduling,
        "workplace_roleplay": assess_workplace,
        "workplace_grammar": analyze_workplace,
        "keigo": register_checks,
        "interview": InterviewPractice.evaluate,
        "learning_window": LearningWindow.receive,
        "learning_controller": ApplicationController._run_learning,
        "learning_voice_controller": ApplicationController._run_academy_voice,
        "learning_voice_recognizer": transcribe_pcm,
        "learning_rules": LearningTurn.authored_correction,
        "japanese_grammar": japanese_correction,
        "learning_generation": generate_feedback,
        "learning_validation": parse_feedback,
        "ollama": OllamaProvider.stream,
    }
    checksum = hashlib.sha256()
    paths = {name: function.__code__.co_filename for name, function in functions.items()}
    source = Path(__file__).resolve().parent
    paths.update({f"learning_voice_{name}": str(source / "voice" / f"{name}.py")
                  for name in ("academy", "live", "realtime", "speaker")})
    for path in sorted(set(paths.values())):
        checksum.update(Path(path).read_bytes())
    for catalog_path in (CATALOG_PATH, WORKPLACE_PATH):
        if catalog_path.is_file():
            checksum.update(catalog_path.read_bytes())
    for launcher_path in ("start-aether.cmd", "scripts/start_aether.py"):
        checksum.update((Path(__file__).resolve().parent / launcher_path).read_bytes())
    for name, function in functions.items():
        checksum.update(name.encode())
        checksum.update(function.__code__.co_code)
    return {
        "build": f"8C.4-{checksum.hexdigest()[:12]}",
        "checkout": str(source),
        "pid": os.getpid(),
        "python": sys.executable,
        "base_python": sys._base_executable,
        "loaded_code_paths": paths,
    }


def main():
    print(json.dumps(build_info()), flush=True)
    if sys.argv[1:] == ["--build-info"]:
        return
    root = tk.Tk()
    controller = ApplicationController(command_loop)
    Dashboard(root, controller)
    controller.start()
    root.mainloop()


if __name__ == "__main__":
    main()
