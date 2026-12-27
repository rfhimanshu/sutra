"""Clean, compact, always-on-top floating Photoshop companion UI for Sutra (Tkinter)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from sutra.capture import WindowInfo
from sutra.controller import SutraController
from sutra.overlay import HighlightOverlay


BG = "#0F172A"
CARD = "#1E293B"
CHAT_BG = "#0B1120"
ACCENT = "#FF6B00"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"
GOOD = "#22C55E"
WARN = "#F59E0B"
BAD = "#EF4444"
BLUE = "#3B82F6"

STATE_BADGES = {
    "idle": ("IDLE", "#334155"),
    "connecting": ("◌ CONNECTING", BLUE),
    "reconnecting": ("◌ RECONNECTING", WARN),
    "listening": ("● LISTENING", GOOD),
    "thinking": ("◌ THINKING", BLUE),
    "speaking": ("▶ SPEAKING", ACCENT),
    "muted": ("❚❚ MUTED", "#64748B"),
    "paused": ("❚❚ PAUSED", WARN),
    "error": ("! ERROR", BAD),
}


class SutraApp:
    """Compact sidecar companion that stays out of Photoshop's way."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Sutra")
        self.root.configure(bg=BG)
        self.always_on_top = tk.BooleanVar(value=True)
        self.root.attributes("-topmost", True)

        self._drawer_open = False
        self._mini_mode = False
        self._last_state: dict = {}
        self._interim_mark: str | None = None
        self.windows: list[WindowInfo] = []

        self.overlay = HighlightOverlay(root)
        self.controller = SutraController(
            on_chat=lambda role, text, interim: self.root.after(0, self._append_chat, role, text, interim),
            on_debug=lambda msg: self.root.after(0, self._append_debug, msg),
            on_state=lambda state: self.root.after(0, self._render_state, state),
            on_voice_state=lambda vstate: self.root.after(0, self._render_voice_state, vstate),
            on_mic_level=lambda lvl: self.root.after(0, self._render_mic_level, lvl),
            on_highlight=lambda win, x, y, w, h, lbl: self.root.after(0, self._show_highlight, win, x, y, w, h, lbl),
        )

        self._place_sidebar()
        self._build_styles()
        self._build_full_ui()
        self._build_mini_ui()
        self._bind_shortcuts()

        self._refresh_windows()
        self._render_state(self.controller.snapshot())
        self._append_chat(
            "sutra",
            "Click Start Tutoring to watch Photoshop automatically — I'll greet you aloud and guide Step 1.",
            False,
        )
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _place_sidebar(self) -> None:
        sw = self.root.winfo_screenwidth()
        w, h = 390, 580
        x = max(20, sw - w - 24)
        self.root.geometry(f"{w}x{h}+{x}+70")

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 9))
        style.configure("Card.TFrame", background=CARD)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("Accent.TButton", background=ACCENT, foreground="white", font=("Segoe UI", 9, "bold"), padding=(10, 6))
        style.map("Accent.TButton", background=[("active", "#EA580C")])
        style.configure("Danger.TButton", background=BAD, foreground="white", font=("Segoe UI", 9, "bold"), padding=(10, 6))
        style.configure("TProgressbar", troughcolor="#334155", background=GOOD, thickness=6)

    def _build_full_ui(self) -> None:
        self.full_frame = tk.Frame(self.root, bg=BG)
        self.full_frame.pack(fill="both", expand=True)

        # --- Top Bar: Brand, State Pill, Language, Pin, Collapse ---
        top = tk.Frame(self.full_frame, bg=BG, padx=12, pady=10)
        top.pack(fill="x")

        tk.Label(top, text="Sutra", bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(side="left")
        self.state_pill = tk.Label(top, text="IDLE", bg="#334155", fg=TEXT, padx=9, pady=2, font=("Segoe UI", 8, "bold"))
        self.state_pill.pack(side="left", padx=8)

        tk.Button(top, text="—", bg=CARD, fg=TEXT, relief="flat", width=3, command=self._toggle_mini).pack(side="right", padx=(4, 0))
        tk.Button(top, text="HI", bg=CARD, fg=TEXT, relief="flat", width=3, command=lambda: self.controller.set_language("hi")).pack(side="right", padx=2)
        tk.Button(top, text="EN", bg=CARD, fg=TEXT, relief="flat", width=3, command=lambda: self.controller.set_language("en")).pack(side="right", padx=2)
        tk.Checkbutton(
            top, text="Pin", variable=self.always_on_top, bg=BG, fg=MUTED, selectcolor=CARD,
            activebackground=BG, activeforeground=TEXT,
            command=lambda: self.root.attributes("-topmost", self.always_on_top.get()),
        ).pack(side="right", padx=4)

        # --- Active Step Card (1 glance) ---
        step_card = tk.Frame(self.full_frame, bg=CARD, padx=12, pady=10)
        step_card.pack(fill="x", padx=12, pady=(0, 8))

        step_head = tk.Frame(step_card, bg=CARD)
        step_head.pack(fill="x")
        self.step_title_lbl = tk.Label(step_head, text="Step 1 of 3", bg=CARD, fg=ACCENT, font=("Segoe UI", 9, "bold"))
        self.step_title_lbl.pack(side="left")
        self.dots_lbl = tk.Label(step_head, text="● ○ ○", bg=CARD, fg=GOOD, font=("Segoe UI", 10))
        self.dots_lbl.pack(side="right")

        self.step_text_lbl = tk.Label(
            step_card, text="", bg=CARD, fg=TEXT, wraplength=340, justify="left", anchor="w", font=("Segoe UI", 9)
        )
        self.step_text_lbl.pack(fill="x", pady=(4, 8))

        step_btns = tk.Frame(step_card, bg=CARD)
        step_btns.pack(fill="x")
        ttk.Button(step_btns, text="Show Me", command=self.controller.show_current_hint).pack(side="left", padx=(0, 6))
        ttk.Button(step_btns, text="Repeat", command=self.controller.repeat_step).pack(side="left")
        self.mastery_mini = tk.Label(step_btns, text="Mastery 0%", bg=CARD, fg=MUTED, font=("Segoe UI", 8))
        self.mastery_mini.pack(side="right")

        # --- Clean Live Captions (NO technical logs!) ---
        chat_wrap = tk.Frame(self.full_frame, bg=CHAT_BG, padx=2, pady=2)
        chat_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        self.chat_box = tk.Text(
            chat_wrap, bg=CHAT_BG, fg=TEXT, wrap="word", borderwidth=0, padx=10, pady=8,
            font=("Segoe UI", 9), state="disabled", spacing3=6,
        )
        self.chat_box.tag_configure("you_lbl", foreground="#60A5FA", font=("Segoe UI", 8, "bold"))
        self.chat_box.tag_configure("sutra_lbl", foreground="#FB923C", font=("Segoe UI", 8, "bold"))
        self.chat_box.tag_configure("interim", foreground=MUTED, font=("Segoe UI", 9, "italic"))
        self.chat_box.pack(fill="both", expand=True)

        # Quick text input row
        input_row = tk.Frame(self.full_frame, bg=BG, padx=12)
        input_row.pack(fill="x", pady=(0, 8))
        self.input_var = tk.StringVar()
        self.entry = ttk.Entry(input_row, textvariable=self.input_var)
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.entry.bind("<Return>", lambda _e: self._send_text())
        ttk.Button(input_row, text="Send", command=self._send_text).pack(side="right")

        # --- Voice Control Dock ---
        dock = tk.Frame(self.full_frame, bg=CARD, padx=12, pady=10)
        dock.pack(fill="x", padx=12, pady=(0, 8))

        # Mic level bar
        meter_row = tk.Frame(dock, bg=CARD)
        meter_row.pack(fill="x", pady=(0, 6))
        tk.Label(meter_row, text="Mic", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=(0, 6))
        self.mic_bar = ttk.Progressbar(meter_row, maximum=100)
        self.mic_bar.pack(side="left", fill="x", expand=True)

        # Main action buttons
        btn_row = tk.Frame(dock, bg=CARD)
        btn_row.pack(fill="x", pady=(0, 6))
        self.start_stop_btn = ttk.Button(btn_row, text="Start Tutoring", style="Accent.TButton", command=self._toggle_session)
        self.start_stop_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.mute_btn = ttk.Button(btn_row, text="Mute", command=self._toggle_mute)
        self.mute_btn.pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Stop Talking", command=self.controller.interrupt_tutor).pack(side="left")

        # Compact speaker/PTT toggles
        opts_row = tk.Frame(dock, bg=CARD)
        opts_row.pack(fill="x")
        self.ptt_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            opts_row, text="Hold Space to talk", variable=self.ptt_var,
            bg=CARD, fg=MUTED, selectcolor=BG, activebackground=CARD, activeforeground=TEXT,
            command=lambda: self.controller.set_push_to_talk(self.ptt_var.get()),
        ).pack(side="left")
        self.echo_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            opts_row, text="Speaker guard", variable=self.echo_var,
            bg=CARD, fg=MUTED, selectcolor=BG, activebackground=CARD, activeforeground=TEXT,
            command=lambda: self.controller.set_echo_guard(self.echo_var.get()),
        ).pack(side="right")

        # --- Collapsible Details / Demo / Debug Drawer ---
        self.drawer_btn = tk.Button(
            self.full_frame, text="▸ Details / Demo / Debug", bg=BG, fg=MUTED,
            relief="flat", anchor="w", padx=12, command=self._toggle_drawer,
        )
        self.drawer_btn.pack(fill="x", pady=(0, 4))

        self.drawer = tk.Frame(self.full_frame, bg=CARD, padx=12, pady=10)
        # Window override
        tk.Label(self.drawer, text="Window Override", bg=CARD, fg=TEXT, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        wrow = tk.Frame(self.drawer, bg=CARD)
        wrow.pack(fill="x", pady=(2, 6))
        self.win_combo = ttk.Combobox(wrow, state="readonly")
        self.win_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(wrow, text="Refresh", command=self._refresh_windows).pack(side="right")

        self.metrics_lbl = tk.Label(self.drawer, text="Frames: 0 sent / 0 skipped", bg=CARD, fg=MUTED, font=("Segoe UI", 8))
        self.metrics_lbl.pack(anchor="w", pady=(0, 6))

        # Demo actions tucked cleanly inside drawer
        tk.Label(self.drawer, text="Offline Demo Actions", bg=CARD, fg=TEXT, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        sim_grid = tk.Frame(self.drawer, bg=CARD)
        sim_grid.pack(fill="x", pady=(2, 6))
        for i, (lbl, act, conf) in enumerate([
            ("Clone Stamp (Mistake)", "selected Clone Stamp tool", 0.94),
            ("Uncertain (0.52)", "Healing Brush", 0.52),
            ("Healing Brush ✓", "selected Healing Brush", 0.95),
            ("Brush Size 30% ✓", "brush size appropriate, hardness 30", 0.92),
            ("Blemish Reduced ✓", "applied healing, blemish reduced naturally", 0.93),
        ]):
            ttk.Button(sim_grid, text=lbl, command=lambda a=act, c=conf: self.controller.simulate_action(a, c)).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2
            )
        sim_grid.columnconfigure(0, weight=1)
        sim_grid.columnconfigure(1, weight=1)

        tk.Label(self.drawer, text="Diagnostics", bg=CARD, fg=TEXT, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.debug_box = tk.Text(self.drawer, bg=CHAT_BG, fg=MUTED, height=5, wrap="word", borderwidth=0, font=("Consolas", 8), state="disabled")
        self.debug_box.pack(fill="x", pady=(2, 6))

        ttk.Button(self.drawer, text="Delete Local Learning Data", command=self._confirm_reset).pack(anchor="w")

    def _build_mini_ui(self) -> None:
        self.mini_frame = tk.Frame(self.root, bg=CARD, padx=10, pady=8)
        self.mini_pill = tk.Label(self.mini_frame, text="IDLE", bg="#334155", fg=TEXT, padx=8, pady=2, font=("Segoe UI", 8, "bold"))
        self.mini_pill.pack(side="left", padx=(0, 6))
        ttk.Button(self.mini_frame, text="Mute", command=self._toggle_mute).pack(side="left", padx=2)
        ttk.Button(self.mini_frame, text="Stop", command=self.controller.interrupt_tutor).pack(side="left", padx=2)
        ttk.Button(self.mini_frame, text="▢", width=3, command=self._toggle_mini).pack(side="right")

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Escape>", lambda _e: self.controller.interrupt_tutor())

        def _space_down(event):
            if self.ptt_var.get() and event.widget is not self.entry:
                self.controller.set_ptt_held(True)

        def _space_up(event):
            if self.ptt_var.get() and event.widget is not self.entry:
                self.controller.set_ptt_held(False)

        self.root.bind("<KeyPress-space>", _space_down)
        self.root.bind("<KeyRelease-space>", _space_up)

    def _toggle_mini(self) -> None:
        self._mini_mode = not self._mini_mode
        if self._mini_mode:
            self.full_frame.pack_forget()
            self.mini_frame.pack(fill="both", expand=True)
            self.root.geometry("300x48")
        else:
            self.mini_frame.pack_forget()
            self.full_frame.pack(fill="both", expand=True)
            h = 800 if self._drawer_open else 580
            self.root.geometry(f"390x{h}")

    def _toggle_drawer(self) -> None:
        self._drawer_open = not self._drawer_open
        if self._drawer_open:
            self.drawer.pack(fill="x", padx=12, pady=(0, 10))
            self.drawer_btn.configure(text="▾ Details / Demo / Debug")
            self.root.geometry("390x820")
        else:
            self.drawer.pack_forget()
            self.drawer_btn.configure(text="▸ Details / Demo / Debug")
            self.root.geometry("390x580")

    def _refresh_windows(self) -> None:
        self.windows = self.controller.list_target_windows(only_photoshop=False)
        labels = [f"{w.title[:40]}" for w in self.windows]
        self.win_combo["values"] = labels
        ps_idx = next((i for i, w in enumerate(self.windows) if "photoshop" in w.title.lower()), None)
        if ps_idx is not None:
            self.win_combo.current(ps_idx)
        elif labels:
            self.win_combo.current(0)

    def _toggle_session(self) -> None:
        if self.controller.snapshot()["capturing"]:
            self.controller.stop_session()
            return
        # 1-click Photoshop auto-detect (or selected override if user opened drawer)
        ok, _ = self.controller.auto_start_photoshop()
        if not ok and self._drawer_open and self.windows:
            idx = max(0, self.win_combo.current())
            self.controller.authorize_window(self.windows[idx])
            self.controller.start_session(use_live_api=True)

    def _toggle_mute(self) -> None:
        self.controller.set_muted(not self.controller.muted)

    def _send_text(self) -> None:
        text = self.input_var.get()
        self.input_var.set("")
        self.controller.send_user_text(text)

    def _confirm_reset(self) -> None:
        if messagebox.askyesno("Privacy Reset", "Delete all recorded local observations, mistakes, mastery, and sessions?"):
            self.overlay.hide()
            self.controller.reset_learner_data()

    def _show_highlight(self, win, x: float, y: float, w: float, h: float, label: str) -> None:
        if win is not None:
            self.overlay.show(win, x, y, w, h, label=label)

    def _append_chat(self, role: str, text: str, interim: bool) -> None:
        self.chat_box.configure(state="normal")
        if self._interim_mark is not None:
            self.chat_box.delete(self._interim_mark, "end-1c")
            self._interim_mark = None
        if interim:
            self._interim_mark = self.chat_box.index("end-1c")
            self.chat_box.insert("end", f"You: {text}", "interim")
        else:
            tag = "you_lbl" if role == "you" else "sutra_lbl"
            label = "You" if role == "you" else "Sutra"
            self.chat_box.insert("end", f"{label}\n", tag)
            self.chat_box.insert("end", f"{text.strip()}\n")
        self.chat_box.see("end")
        self.chat_box.configure(state="disabled")

    def _append_debug(self, msg: str) -> None:
        self.debug_box.configure(state="normal")
        self.debug_box.insert("end", msg + "\n")
        self.debug_box.see("end")
        self.debug_box.configure(state="disabled")

    def _render_mic_level(self, level: float) -> None:
        self.mic_bar["value"] = int(max(0.0, min(1.0, level)) * 100)

    def _render_voice_state(self, vstate: str) -> None:
        label, color = STATE_BADGES.get(vstate, (vstate.upper(), "#334155"))
        self.state_pill.configure(text=label, bg=color)
        self.mini_pill.configure(text=label, bg=color)

    def _render_state(self, state: dict) -> None:
        self._last_state = state
        lesson = state["lesson"]
        learner = state["learner"]
        capturing = state["capturing"]

        self.start_stop_btn.configure(
            text="End Session" if capturing else "Start Tutoring",
            style="Danger.TButton" if capturing else "Accent.TButton",
        )
        self.mute_btn.configure(text="Unmute" if state["muted"] else "Mute")
        self._render_voice_state(state["voice_state"])

        total = lesson["total_steps"]
        idx = lesson["step_index"]
        dots = " ".join("●" if i <= idx else "○" for i in range(total))
        self.dots_lbl.configure(text=dots)
        step = lesson["current_step"]
        if step is None:
            self.step_title_lbl.configure(text="Lesson complete!")
            self.step_text_lbl.configure(text=self.controller.agent.last_guidance)
        else:
            self.step_title_lbl.configure(text=f"Step {idx + 1} of {total} • {step['skill_id']}")
            self.step_text_lbl.configure(text=step["instruction"])

        skills = learner["skills"]
        avg = (sum(float(s["mastery"]) for s in skills) / len(skills)) if skills else 0.0
        self.mastery_mini.configure(text=f"Mastery {int(avg * 100)}%")
        key_flag = "live" if state["has_live_key"] else "offline"
        self.metrics_lbl.configure(text=f"Frames: {state['frames_sent']} sent / {state['frames_skipped']} skipped • API: {key_flag}")

    def _on_close(self) -> None:
        self.overlay.hide()
        self.controller.shutdown()
        self.root.destroy()


def run_app() -> None:
    root = tk.Tk()
    SutraApp(root)
    root.mainloop()
