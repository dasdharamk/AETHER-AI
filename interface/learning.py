"""Dashboard text practice window. Widget updates run on the Tk thread."""

import tkinter as tk
from time import monotonic
from tkinter import messagebox, ttk

from core.academy import LEVELS, WORKPLACE_PATH, AcademyProgress, CatalogError, interview_catalog, load_catalog
from core.controller import AcademyVoiceJob
from core.interview import BY_SKILL, DIFFICULTIES, InterviewPractice
from core.learning import (
    EXERCISES, LANGUAGES, MAX_INPUT, MODES, WORKPLACE_COVERAGE, InterviewFeedback, LearningSession, authored_feedback,
    interview_feedback, workplace_feedback,
)

OPEN_PRACTICE = "Open practice"
INTERVIEW = "Job Interview Practice"
SPECIALTIES = {"Business Japanese": "business", "Keigo": "keigo", INTERVIEW: "interview"}


class LearningWindow:
    def __init__(self, dashboard):
        self.dashboard = dashboard
        self.session = None
        self.response = None
        self.academy = None
        self.interview = None
        self.voice_job = None
        self.voice_stage = "Standby"
        self.voice_review = False
        self.mic_consent = False
        self.auto_listen = False
        self.repeat_target = ""
        self.voice_timings = {}
        self._feedback_started = None
        self._voice_answer = False
        self._repeat_only = False
        try:
            self.catalog = load_catalog()
            catalog_error = ""
        except CatalogError as error:
            self.catalog = None
            catalog_error = str(error)
        try:
            self.workplace_catalog = load_catalog(WORKPLACE_PATH, workplace=True)
        except CatalogError as error:
            self.workplace_catalog = None
            catalog_error = " ".join(filter(None, (catalog_error, str(error))))
        window = self.window = tk.Toplevel(dashboard.root)
        window.title(f"AETHER Language Academy · {dashboard.build['build']}")
        window.geometry("640x510")
        window.minsize(480, 400)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", self.close)
        dashboard.bind_stop_speaking(window)
        parent = dashboard._panel(window, "Language Academy")
        parent.pack(fill="both", expand=True)
        bar = tk.Frame(parent, bg=parent.cget("bg"))
        bar.pack(fill="x")
        self.practice = self._choice(bar, 0, "Practice language", ("English", "Japanese"), 11)
        self.level = self._choice(bar, 1, "Level or track", (OPEN_PRACTICE,), 17)
        self.exercise = self._choice(bar, 2, "Lesson or exercise", (), 24)
        preferences = tk.Frame(parent, bg=parent.cget("bg"))
        preferences.pack(fill="x", pady=(6, 0))
        self.mode = self._choice(preferences, 0, "Mode", tuple(MODES), 9)
        self.explanation = self._choice(preferences, 1, "Explain in", tuple(LANGUAGES.values()), 9)
        self.difficulty = self._choice(preferences, 2, "Difficulty", tuple(DIFFICULTIES), 13)
        self.difficulty_label = preferences.grid_slaves(row=0, column=2)[0]
        bar.columnconfigure(2, weight=1)
        self.practice.bind("<<ComboboxSelected>>", self._exercises)
        self.level.bind("<<ComboboxSelected>>", self._exercises)
        self._exercises()
        self.mode.set("Teacher")
        buttons = tk.Frame(parent, bg=parent.cget("bg"))
        buttons.pack(fill="x", pady=(6, 4))
        self.start = dashboard._button(buttons, "Start", self.start_session)
        self.start.pack(side="left")
        self.end = dashboard._button(buttons, "End session", self.end_session)
        self.end.pack(side="left", padx=4)
        self.next = dashboard._button(buttons, "Next activity", self.advance)
        self.next.pack(side="left")
        self.progress = dashboard._label(parent, "", wraplength=440, justify="left")
        self.progress.pack(fill="x")
        if catalog_error:
            dashboard._label(parent, catalog_error, wraplength=440, justify="left").pack(fill="x")
        self.status = dashboard._label(parent, "Choose an exercise and start.",
                                       wraplength=440, justify="left")
        self.status.pack(fill="x")
        voice = tk.Frame(parent, bg=parent.cget("bg"))
        voice.pack(fill="x", pady=(3, 0))
        self.listen_button = dashboard._button(voice, "Listen", self.listen)
        self.listen_button.pack(side="left")
        self.repeat_button = dashboard._button(voice, "Repeat correction", self.repeat_correction)
        self.repeat_button.pack(side="left", padx=4)
        self.speech_enabled = tk.BooleanVar(master=window, value=False)
        self.speech_toggle = tk.Checkbutton(
            voice, text="Speak feedback", variable=self.speech_enabled, command=self._consent_to_speech,
            bg=voice.cget("bg"), fg=self.status.cget("fg"), activebackground=voice.cget("bg"),
            activeforeground=self.status.cget("fg"), selectcolor=voice.cget("bg"),
        )
        self.speech_toggle.pack(side="left")
        self.voice_status = dashboard._label(parent, "Standby · Voice optional", wraplength=440, justify="left")
        self.voice_status.pack(fill="x")
        history = tk.Frame(parent, bg=parent.cget("bg"))
        history.pack(fill="both", expand=True, pady=6)
        self.log = dashboard._text(history, 8)
        self.entry = ttk.Entry(parent)
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", self.send)
        actions = tk.Frame(parent, bg=parent.cget("bg"))
        actions.pack(fill="x", pady=(6, 0))
        self.send_button = dashboard._button(actions, "Send", self.send, primary=True)
        self.retry = dashboard._button(actions, "Retry", self.retry_turn)
        self.skip = dashboard._button(actions, "Skip feedback", self.skip_feedback)
        self.more = dashboard._button(actions, "More feedback", self.more_feedback)
        self.stop = dashboard._button(actions, "Stop", self.cancel)
        for button in (self.send_button, self.retry, self.skip, self.more, self.stop):
            button.pack(side="left", padx=(0, 4))
        self._sync()

    def _choice(self, parent, column, label, values, width):
        self.dashboard._label(parent, label).grid(row=0, column=column, sticky="w")
        box = ttk.Combobox(parent, values=values, width=width, state="readonly", style="HUD.TCombobox")
        box.grid(row=1, column=column, sticky="ew", padx=(0, 4))
        if values:
            box.current(0)
        return box

    def _exercises(self, _event=None):
        levels = (OPEN_PRACTICE,)
        if self.practice.get() == "Japanese":
            levels += LEVELS if self.catalog else ()
            levels += tuple(label for label in SPECIALTIES if label == INTERVIEW or self.workplace_catalog)
        self.level.configure(values=levels,
                             state="readonly" if self.session is None and len(levels) > 1 else "disabled")
        if self.level.get() not in levels:
            self.level.set(OPEN_PRACTICE)
        lesson_titles = (
            [lesson.title for lesson in self._catalog_lessons() if self._lesson_choice(lesson) == self.level.get()]
            if self.level.get() != OPEN_PRACTICE else
            [item.title for item in EXERCISES if LANGUAGES[item.language] == self.practice.get()]
        )
        self.exercise.configure(values=lesson_titles)
        self.exercise.current(0)
        if self.level.get() == INTERVIEW:
            self.difficulty_label.grid()
            self.difficulty.grid()
        else:
            self.difficulty_label.grid_remove()
            self.difficulty.grid_remove()

    def _catalog_lessons(self):
        track = SPECIALTIES.get(self.level.get())
        if track == "interview":
            return interview_catalog().lessons
        if track:
            return tuple(lesson for lesson in self.workplace_catalog.lessons if lesson.track == track)
        return tuple(lesson for level in LEVELS for lesson in self.catalog.lessons
                     if lesson.track == "jlpt" and lesson.level == level)

    def _lesson_choice(self, lesson):
        return lesson.level or next(label for label, track in SPECIALTIES.items() if track == lesson.track)

    def _append(self, text):
        self.dashboard._append(self.log, text)

    def _voice_state(self, stage, detail):
        self.voice_stage = stage
        self.voice_status.configure(text=f"{stage} · {detail}")
        self.dashboard._sync_audio_controls()

    def _consent_to_speech(self):
        if self.speech_enabled.get() and not messagebox.askyesno(
            "Offline spoken feedback",
            "Allow AETHER to play Academy feedback on the current Windows audio output for this session?",
            parent=self.window, default="no",
        ):
            self.speech_enabled.set(False)

    def _start_voice(self, job):
        if not self.dashboard.controller.submit_academy_voice(job):
            self._voice_state("Standby", "Voice worker is busy. Try again or type an answer.")
            return False
        self.voice_job = job
        stage = "Teaching" if job.speech else "Standby"
        detail = "Preparing offline speech" if job.speech else "Opening the microphone"
        self._voice_state(stage, detail)
        self._sync()
        return True

    def listen(self, *, recovering=False, repeat=False):
        repeat = repeat or (self.voice_review and self._repeat_only)
        if (self.session is None or self.voice_job is not None or self.session.pending is not None
                or self.interview and self.interview.complete and not repeat):
            return
        if self.entry.get().strip() and not self.voice_review:
            self._voice_state("Standby", "Clear or send your typed draft before listening.")
            return
        if not self.mic_consent:
            if recovering or not messagebox.askyesno(
                "Academy microphone",
                "Allow microphone capture when you choose Listen or Repeat, and after spoken feedback to a "
                "reviewed voice answer, for this Academy session? Audio stays in memory on this device.",
                parent=self.window, default="no",
            ):
                return
            self.mic_consent = True
        device = self.dashboard.microphones.get(self.dashboard.mic_value.get())
        job = AcademyVoiceJob(self.session.exercise.language, device_id=device, recovering=recovering)
        previous = self._repeat_only
        self._repeat_only = repeat
        if not self._start_voice(job):
            self._repeat_only = previous

    def _end_voice(self):
        if self.voice_job is not None:
            self.voice_job.stop.set()
        self.voice_job = None
        self.voice_review = self.mic_consent = self.auto_listen = self._repeat_only = False
        self._voice_answer = False
        self._feedback_started = None
        self.repeat_target = ""
        self.voice_timings.clear()
        self.speech_enabled.set(False)
        self._voice_state("Standby", "Voice optional")

    def receive_voice(self, job, kind, value):
        if job is not self.voice_job:
            return
        if kind == "state":
            if not job.stop.is_set():
                self._voice_state(*value)
            return
        if kind == "timing":
            name, milliseconds = value
            self.voice_timings[name] = milliseconds
            return
        self.voice_job = None
        result, error = value
        self._sync()
        if job.stop.is_set():
            self.auto_listen = False
            self._voice_state("Standby", "Voice stopped")
        elif error:
            self.auto_listen = False
            self._voice_state("Standby", "Voice unavailable. Retry or type an answer.")
            self._append(f"Offline voice unavailable: {error}")
        elif job.speech:
            if result.unavailable:
                self._append("Text-only explanation: " + ", ".join(LANGUAGES[code] for code in result.unavailable) + ".")
            for failure in result.failures:
                self._append(f"Offline speech failed ({failure}). Check the Windows output device and volume, or read the feedback above.")
            resume = self.auto_listen and result.played and (not job.repeat or not result.interrupted)
            self.auto_listen = False
            if result.interrupted:
                detail = "Speech stopped"
            elif result.failures:
                detail = "Offline speech failed. See the feedback log."
            else:
                detail = "Model sentence played" if job.repeat else "Feedback ready"
            self._voice_state("Standby", detail)
            if resume:
                self.listen(recovering=True, repeat=job.repeat)
        elif result:
            self.voice_review = True
            self._sync()
            self.entry.delete(0, "end")
            self.entry.insert(0, result)
            self._voice_state("Standby", "Review and edit the transcript, then submit it or retry voice.")
            self.entry.focus_set()
        else:
            self._voice_state("Standby", "No reliable transcript. Try again closer to the microphone, or type your answer.")

    def repeat_correction(self):
        if self.voice_review and (self._repeat_only or self.repeat_target):
            if not self.entry.get().strip():
                return
            self.entry.delete(0, "end")
            self.voice_review = self._repeat_only = False
            self._voice_state("Standby", "Repetition reviewed. Listen again or type to continue.")
            self._sync()
            self.entry.focus_set()
            return
        if not self.repeat_target or self.voice_review or self.voice_job is not None:
            return
        if not self.speech_enabled.get() and not messagebox.askyesno(
            "Play model sentence", "Play the model sentence once on the current Windows audio output?",
            parent=self.window, default="no",
        ):
            return
        language = self.session.exercise.language
        if self._start_voice(AcademyVoiceJob(language, speech=((language, self.repeat_target),), repeat=True)):
            self.auto_listen = self.mic_consent and not self.entry.get().strip()

    def _begin_feedback(self):
        self._feedback_started = monotonic()
        self._voice_answer = self.voice_review
        self.voice_review = False
        self._voice_state("Teaching", "Checking your answer")

    def _feedback_timing(self):
        if self._feedback_started is not None:
            self.voice_timings["feedback"] = (monotonic() - self._feedback_started) * 1000
            self._feedback_started = None

    def _after_feedback(self, sentence, reasons, explanation, *, reply="", question=""):
        self._feedback_timing()
        reviewed = self._voice_answer
        self._voice_answer = False
        self.repeat_target = sentence
        self._voice_state("Standby", "Feedback ready")
        self._sync()
        if not self.speech_enabled.get():
            return
        language = self.session.exercise.language
        speech = [(language, line) for line in (sentence, reply) if line]
        speech.extend((explanation, reason) for reason in reasons)
        if question:
            speech.append((language, question))
        if speech and self._start_voice(AcademyVoiceJob(language, speech=tuple(speech))):
            self.auto_listen = reviewed and self.mic_consent

    def _speak_result(self, turn, feedback):
        if turn.detail:
            self._feedback_timing()
            self._voice_state("Standby", "Feedback ready")
            return
        visible = feedback.issues
        if turn.mode == "Strict" and not isinstance(feedback, InterviewFeedback) and turn.workplace() is None:
            visible = visible[:2]
        self._after_feedback(feedback.model_sentence, tuple(issue.reason for issue in visible), turn.explanation,
                             reply=feedback.reply, question=feedback.next_prompt)

    def _clear(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.entry.configure(state="normal")
        self.entry.delete(0, "end")

    def _sync(self):
        active = self.session is not None
        pending = active and self.session.pending is not None
        voice_busy = self.voice_job is not None
        ready = active and not pending and not voice_busy
        finished = bool(self.interview and self.interview.complete)
        for widget in (self.practice, self.exercise):
            widget.configure(state="disabled" if active else "readonly")
        self.level.configure(state="readonly" if not active and self.practice.get() == "Japanese"
                             else "disabled")
        self.difficulty.configure(state="disabled" if active else "readonly")
        for widget in (self.mode, self.explanation):
            widget.configure(state="disabled" if pending else "readonly")
        self.start.configure(state="disabled" if active else "normal")
        self.end.configure(state="normal" if active else "disabled")
        self.stop.configure(text="Stop Speaking" if voice_busy and self.voice_job.speech else "Stop",
                            state="normal" if pending or voice_busy else "disabled")
        for widget in (self.entry, self.send_button, self.skip):
            widget.configure(state="normal" if ready else "disabled")
        if finished and not (self.voice_review and self._repeat_only):
            self.entry.configure(state="disabled")
            self.send_button.configure(state="disabled")
        submit_label = "Confirm repetition" if self._repeat_only else "Submit transcript"
        self.send_button.configure(text=submit_label if self.voice_review else "Send")
        self.listen_button.configure(text="Retry voice" if self.voice_review else "Listen",
                                     state="normal" if ready and (not finished or self.voice_review and self._repeat_only)
                                     else "disabled")
        confirming = self.voice_review and (self._repeat_only or bool(self.repeat_target))
        self.repeat_button.configure(text="Confirm repetition" if confirming else "Repeat correction",
                                     state="normal" if ready and (confirming or self.repeat_target and not self.voice_review)
                                     else "disabled")
        self.speech_toggle.configure(state="normal" if ready else "disabled")
        self.retry.configure(text="Restart round" if self.interview else "Retry",
                             state="normal" if ready and self.session.previous else "disabled")
        self.more.configure(state="normal" if ready and self.response else "disabled")
        self.skip.configure(text="Review outline" if self.interview else "Review example" if self.academy else "Skip feedback")
        self.next.configure(text=self.academy.next_label if self.academy else "Next lesson",
                            state="normal" if self.academy and ready and self.academy.can_advance else "disabled")
        if self.academy:
            progress = self.academy
            self.progress.configure(text=f"{self._lesson_choice(progress.lesson)} · Activity {progress.activity_index + 1}/"
                                         f"{len(progress.lesson.activities)} · {len(progress.completed)} complete this session")
        else:
            self.progress.configure(text="")

    def start_session(self):
        if self.level.get() != OPEN_PRACTICE:
            ordered = self._catalog_lessons()
            lesson = next(item for item in ordered if self._lesson_choice(item) == self.level.get()
                          and item.title == self.exercise.get())
            self.academy = AcademyProgress(ordered, lesson)
            self._present_activity()
            return
        exercise = next(item for item in EXERCISES if item.title == self.exercise.get())
        self.session = LearningSession(exercise)
        self._clear()
        self._append(exercise.prompt)
        self.status.configure(text="Session in memory only.")
        self._sync()
        self.entry.focus_set()

    def _present_activity(self):
        self.voice_review = False
        self._repeat_only = False
        self.repeat_target = ""
        self._voice_state("Standby", "Voice optional")
        progress = self.academy
        self.level.set(self._lesson_choice(progress.lesson))
        self._exercises()
        self.exercise.set(progress.lesson.title)
        self.session = LearningSession(progress.exercise())
        item = BY_SKILL.get(self.session.exercise.skill)
        self.interview = InterviewPractice(item, self.difficulty.get()) if item else None
        self.response = None
        self._clear()
        if self.interview:
            self._append(f"面接練習 · {progress.lesson.title} · {self.interview.difficulty}\n"
                         f"{progress.lesson.objective}")
            self._append(f"面接官\n{progress.activity.question}")
            self.status.configure(text="Offline interview. Answers stay in this session.")
            self._sync()
            self.entry.focus_set()
            return
        catalog = self.workplace_catalog if progress.lesson.track in ("business", "keigo") else self.catalog
        self._append(f"Catalog {catalog.version} · {progress.lesson.title}\n{progress.lesson.objective}")
        self._append(f"{progress.activity.kind.title()}\n{progress.activity.question}")
        if catalog is self.workplace_catalog:
            status = "Type a reply using fictional details. The roleplay runs locally."
        else:
            status = ("Type a reply. Qwen can continue the roleplay." if progress.activity.kind == "conversation"
                      else "Type an answer from the prompt.")
        self.status.configure(text=status)
        self._sync()
        self.entry.focus_set()

    def advance(self):
        if self.academy and self.voice_job is None and self.session.pending is None and self.academy.advance():
            self._present_activity()

    def _assess_catalog(self, text, explanation):
        try:
            correct = self.academy.assess(text)
        except ValueError as error:
            self.status.configure(text=str(error))
            return
        self.session.previous = text
        self._append(f"You\n{text}")
        activity = self.academy.activity
        self._append(f"Catalog answer\n{activity.answers[0]}\n{activity.explanations[explanation]}")
        if correct or self._voice_answer:
            self.entry.delete(0, "end")
        if correct:
            self.status.configure(text="Lesson complete." if self.academy.lesson_complete else "Correct. Activity complete.")
        else:
            self.status.configure(text="That answer did not match the catalog key. Edit your answer and retry.")
        self._sync()
        sentence = activity.example or activity.answers[0]
        self._append(f"Model sentence\n{sentence}")
        self._after_feedback(sentence, (activity.explanations[explanation],), explanation)

    def send(self, _event=None, *, detail=False):
        if (self.session is None or self.session.pending is not None or self.voice_job is not None
                or (self.interview and self.interview.complete and not (self.voice_review and self._repeat_only))):
            return "break"
        text = self.entry.get()
        if self.voice_review and self._repeat_only:
            self.repeat_correction()
            return "break"
        explanation = next(code for code, label in LANGUAGES.items() if label == self.explanation.get())
        if self.academy and self.academy.activity.kind != "conversation":
            if not text.strip() or len(text) > MAX_INPUT:
                self.status.configure(text=f"Enter between 1 and {MAX_INPUT} characters.")
                return "break"
            self._begin_feedback()
            self._assess_catalog(text, explanation)
            return "break"
        try:
            turn = self.session.begin(text, self.mode.get(), explanation, detail=detail)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return "break"
        reviewed = self.voice_review
        self._begin_feedback()
        if self.interview:
            self.receive(turn, interview_feedback(self.interview, turn), None)
            return "break"
        workplace = workplace_feedback(turn)
        if workplace is not None:
            self.receive(turn, workplace, None)
            return "break"
        if self.dashboard.controller.submit_learning(turn):
            self.response = None
            self.status.configure(text="Waiting for local feedback…")
        else:
            self.session.cancel()
            self.voice_review = reviewed
            self._feedback_started = None
            self._voice_state("Standby", "Feedback worker is busy")
            self.status.configure(text="Dashboard is busy. Try again when it is ready.")
        self._sync()
        return "break"

    def receive(self, turn, feedback, error):
        if self.session is None or not self.session.finish(turn, feedback):
            return
        if isinstance(feedback, InterviewFeedback):
            self._receive_interview(turn, feedback)
            self._speak_result(turn, feedback)
            return
        self.entry.configure(state="normal")
        if feedback is None:
            detail = error or "Local feedback is unavailable."
            self.status.configure(text=f"{detail} Draft kept.")
            self._append(detail)
            known = authored_feedback(turn)
            if known is None:
                self._hint(turn.explanation)
            else:
                self._issues(known.issues)
                self._append(f"Model sentence\n{known.model_sentence}")
            self._feedback_timing()
            self._voice_state("Standby", "Draft kept for retry")
        else:
            self.response = (turn, feedback)
            self.entry.delete(0, "end")
            workplace = turn.workplace()
            source = "Workplace roleplay\n" if workplace is not None else "Local AI conversation\n" if self.academy else ""
            self._append(f"You\n{turn.text}\n\n{source}{feedback.reply}")
            self._issues(feedback.issues[:2] if turn.mode == "Strict" and workplace is None else feedback.issues,
                         required_register=workplace is not None)
            if feedback.model_sentence:
                self._append(f"Model sentence\n{feedback.model_sentence}")
            if workplace is not None and not feedback.issues:
                self._append(WORKPLACE_COVERAGE[turn.explanation])
            if feedback.next_prompt:
                self._append(feedback.next_prompt)
            if self.academy:
                self.academy.assess_conversation(turn)
                if self.academy.lesson_complete:
                    status = "Lesson complete."
                elif self.academy.activity_complete:
                    status = "Conversation objective met."
                elif workplace is not None:
                    status = "Reply to the follow-up to continue."
                elif turn.scheduling() is not None:
                    status = "Propose a different time when you can meet."
                else:
                    status = "Acknowledge a benefit, then propose an alternative and explain why."
                if self.academy.can_advance:
                    status += f" Continue or select {self.academy.next_label.lower()}."
                self.status.configure(text=f"{status} {feedback.notice}".strip())
            else:
                self.status.configure(text=feedback.notice or "Try a revision, answer the follow-up, or skip feedback.")
        self._sync()
        self.entry.focus_set()
        if feedback is not None:
            self._speak_result(turn, feedback)

    def _receive_interview(self, turn, feedback):
        self.response = (turn, feedback)
        self.entry.delete(0, "end")
        self._append(f"You\n{turn.text}")
        self._show_interview_coaching(feedback)
        self._append("面接官\n" + "\n".join(filter(None, (feedback.reply, feedback.next_prompt))))
        self.interview.record(feedback.covered, feedback.next_index)
        if self.interview.complete:
            self.academy.mark_complete()
            status = "Round finished. Review the feedback or restart the round."
            if self.academy.can_advance:
                status += " Select Next lesson for another category."
        else:
            status = "Answer the interviewer’s follow-up."
        self.status.configure(text=status)
        self._sync()
        if not self.interview.complete:
            self.entry.focus_set()

    def _show_interview_coaching(self, feedback):
        self._issues(feedback.issues, required_register=True)
        if feedback.model_sentence:
            self._append(f"Improved answer\n{feedback.model_sentence}")
        self._append(feedback.coaching)

    def _issues(self, issues, *, required_register=False):
        for item in issues:
            optional = item.category == "style" or (item.category == "register" and not required_register)
            label = f"Optional {item.category}" if optional else item.category.title()
            self._append(f"{label}\n{item.original} → {item.alternative}\n{item.reason}")

    def _hint(self, explanation):
        exercise = self.session.exercise
        label = "Catalog example" if self.academy else "Exercise example"
        self._append(f"{label}\n{exercise.example}\n{exercise.tip[tuple(LANGUAGES).index(explanation)]}")

    def retry_turn(self):
        if self.interview:
            self._present_activity()
            return
        self.entry.delete(0, "end")
        self.voice_review = False
        self.entry.insert(0, self.session.previous)
        self._sync()
        self.entry.focus_set()

    def more_feedback(self):
        turn, feedback = self.response
        language = next(code for code, label in LANGUAGES.items() if label == self.explanation.get())
        if self.interview:
            self._show_interview_coaching(interview_feedback(
                self.interview, turn, review_language=language, previous=feedback,
            ))
            self.response = None
            self._sync()
            return
        review = workplace_feedback(turn, review_language=language)
        if review is not None:
            if review.issues:
                self._issues(review.issues, required_register=True)
                if review.model_sentence:
                    self._append(f"Model sentence\n{review.model_sentence}")
            else:
                self._hint(language)
            self.response = None
            self._sync()
        elif turn.mode == "Strict":
            if feedback.issues[2:]:
                self._issues(feedback.issues[2:])
            else:
                self.status.configure(text="All feedback is shown.")
            self.response = None
            self._sync()
        elif not self.entry.get():
            self.retry_turn()
            self.send(detail=True)
        else:
            self.status.configure(text="Finish or clear your draft before requesting more feedback.")

    def skip_feedback(self):
        if self.interview:
            index = tuple(LANGUAGES.values()).index(self.explanation.get())
            self._append(self.interview.interview.outline(index))
            return
        if self.academy:
            activity = self.academy.activity
            explanation = next(code for code, label in LANGUAGES.items() if label == self.explanation.get())
            self._append(f"Catalog example\n{activity.example}\n{activity.explanations[explanation]}")
            self.entry.focus_set()
            return
        self.response = None
        self.entry.delete(0, "end")
        self._append(self.session.exercise.prompt)
        self.status.configure(text="Feedback skipped. Continue with the exercise.")
        self._sync()
        self.entry.focus_set()

    def cancel(self):
        if self.voice_job is not None:
            if self.voice_job.speech and self.dashboard.stop_speaking():
                return
            self.voice_job.stop.set()
            self.auto_listen = False
            return
        if self.session:
            self.session.cancel()
            self._voice_state("Standby", "Feedback stopped")
            self.status.configure(text="Feedback stopped. Your draft is still in the entry.")
            self._sync()

    def end_session(self):
        if self.session:
            self.session.cancel()
        self.session = self.response = None
        self.academy = None
        self.interview = None
        self._end_voice()
        self._clear()
        self.status.configure(text="Session ended.")
        self._sync()

    def close(self, _event=None):
        if self.session:
            self.session.cancel()
        self._end_voice()
        self.dashboard.learning = None
        self.window.destroy()
        return "break"
