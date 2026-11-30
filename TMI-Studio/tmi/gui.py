"""Desktop window. Chat and rendering use different job lanes, so one does not wait on the other."""

from __future__ import annotations

import os
import json
import queue
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

from tmi.agents import create_agent
from tmi.config import KEY_NAMES, write_env_file
from tmi.paths import project_root
from tmi.pipeline import episode_paths
from tmi.redact import mask
from tmi.studio import Studio

BG = "#121714"
SIDE = "#1a211c"
CARD = "#202923"
SELECTED = "#32452a"
MINT = "#a0f21d"
GOLD = "#e7ba67"
TEXT = "#f2f6f0"
MUTED = "#aab8aa"
DANGER = "#e46a60"
ENTRY = "#2b372e"
LINE = "#3b4a3d"

PALETTES = {
    "dark": ("#121714", "#1a211c", "#202923", "#32452a", "#a0f21d", "#e7ba67", "#f2f6f0", "#aab8aa", "#e46a60", "#2b372e", "#3b4a3d"),
    "light": ("#f6f7f3", "#ffffff", "#ffffff", "#eaf8d6", "#80c90b", "#c99a45", "#121715", "#65716b", "#c6483e", "#f0f3ed", "#dce4d8"),
}


def _use_palette(theme: str) -> None:
    global BG, SIDE, CARD, SELECTED, MINT, GOLD, TEXT, MUTED, DANGER, ENTRY, LINE
    BG, SIDE, CARD, SELECTED, MINT, GOLD, TEXT, MUTED, DANGER, ENTRY, LINE = PALETTES[theme]


def dashboard_snapshot(studio: Studio) -> dict:
    """Read operational state for the desktop dashboard; never invent KPI values."""
    from tmi.util import read_json

    root = studio.settings.data_dir / "episodes"
    projects = []
    if root.is_dir():
        for folder in root.iterdir():
            if not folder.is_dir() or not (folder / "episode.json").is_file():
                continue
            record = read_json(folder / "episode.json", default={}) or {}
            stages = record.get("stages") or {}
            last_stage = next(reversed(stages), "Idea")
            projects.append({
                "id": record.get("id", folder.name),
                "topic": record.get("topic", folder.name),
                "stage": last_stage,
                "status": (stages.get(last_stage) or {}).get("status", "new"),
                "ready": bool(record.get("publish_ready")),
                "archived": bool(record.get("archived")),
                "modified": (folder / "episode.json").stat().st_mtime,
            })
    projects.sort(key=lambda item: item["modified"], reverse=True)
    jobs = studio.db.jobs(1000)
    approvals = studio.db.approvals()
    running = sum(item["status"] in ("queued", "running") for item in jobs)
    failed = sum(item["status"] in ("error", "interrupted") for item in jobs)
    return {
        "projects": projects,
        "jobs": jobs,
        "approvals": approvals,
        "agents": studio.db.agents(),
        "project_count": len(projects),
        "active_count": sum(not item["ready"] and not item["archived"] for item in projects),
        "ready_count": sum(item["ready"] for item in projects),
        "running_count": running,
        "failed_count": failed,
        "pending_count": sum(item["status"] == "pending" for item in approvals),
        "spent_inr": studio.db.spent_usd() * studio.settings.inr_per_usd,
    }

PAGES = ("dashboard", "chat", "agents", "episodes", "inputs", "sources", "editor", "jobs", "assets", "qc", "approvals", "costs", "diagnostics", "logs", "settings")
PAGE_TITLES = {
    "dashboard": "Dashboard",
    "chat": "Agent chat",
    "agents": "Agents",
    "episodes": "Episode board",
    "inputs": "Inputs & outputs",
    "sources": "Source review",
    "editor": "Scene editor",
    "approvals": "Approvals",
    "jobs": "Background jobs",
    "assets": "Asset review",
    "qc": "Quality control",
    "costs": "Costs",
    "diagnostics": "Local tools",
    "logs": "Logs",
    "settings": "Manage connections",
}


class App:
    def __init__(self, studio: Studio):
        self.studio = studio
        self._preferences_path = studio.settings.data_dir / "ui_preferences.json"
        try:
            preferences = json.loads(self._preferences_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            preferences = {}
        self.theme = preferences.get("theme") if preferences.get("theme") in PALETTES else "dark"
        self.sidebar_collapsed = bool(preferences.get("sidebar_collapsed", False))
        self._selected_project = str(preferences.get("selected_project") or "")
        _use_palette(self.theme)
        self.images: list = []
        self._provider_results: queue.Queue = queue.Queue()
        self._input_results: queue.Queue = queue.Queue()
        self._diagnostic_results: queue.Queue = queue.Queue()
        self._diagnostic_busy = False
        self._input_cancel = threading.Event()
        self._input_busy = False
        self._project_results: queue.Queue = queue.Queue()
        self.connection_results: dict[str, str] = {}
        self._checks_in_flight: set[str] = set()
        self.root = tk.Tk()
        self.root.title("Trend Mintt Studio")
        screen_width, screen_height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        window_width = min(1360, max(980, screen_width - 40))
        window_height = min(840, max(620, screen_height - 80))
        self.root.geometry(f"{window_width}x{window_height}+{max(0, (screen_width-window_width)//2)}+{max(0, (screen_height-window_height)//2)}")
        self.root.configure(bg=BG)
        icon = project_root() / "brand" / "trend_mintt_icon.ico"
        if icon.is_file():
            self.root.iconbitmap(default=str(icon))
        self.root.minsize(980, 620)
        self.status = tk.StringVar()
        self.page = tk.StringVar(value="chat")
        self._build()
        self.show("chat")
        self.poll()

    def _build(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=ENTRY, background=SIDE, foreground=TEXT, bordercolor=LINE, arrowcolor=TEXT, padding=5)
        style.map("TCombobox", fieldbackground=[("readonly", ENTRY)], foreground=[("readonly", TEXT)])
        style.configure("Treeview", background=SIDE, fieldbackground=SIDE, foreground=TEXT, rowheight=31, borderwidth=0, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", background=ENTRY, foreground=MUTED, relief="flat", font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", TEXT)])
        topbar = tk.Frame(self.root, bg=SIDE, height=56, highlightbackground=LINE, highlightthickness=1)
        topbar.pack(fill="x", side="top")
        tk.Button(topbar, text="☰", command=self._toggle_sidebar, bg=SIDE, fg=TEXT,
                  activebackground=SELECTED, relief="flat", font=("Segoe UI", 16),
                  cursor="hand2", width=3).pack(side="left", padx=(10, 2), pady=6)
        tk.Label(topbar, text="TMi  STUDIO", bg=SIDE, fg=MINT,
                 font=("Segoe UI", 12, "bold")).pack(side="left", padx=(4, 18))
        tk.Label(topbar, text="PROJECT", bg=SIDE, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.project_selector = ttk.Combobox(topbar, state="readonly", width=26)
        self.project_selector.pack(side="left", padx=(8, 14))
        self.project_selector.bind("<<ComboboxSelected>>", lambda _event: self._open_project(self.project_selector.get()))
        self._refresh_project_selector()
        tk.Button(topbar, text="⌕  Search / commands", command=self._open_command_palette,
                  bg=ENTRY, fg=MUTED, relief="flat", padx=12, pady=6,
                  cursor="hand2").pack(side="left", padx=4)
        self.top_jobs = tk.StringVar(value="Jobs 0")
        tk.Button(topbar, textvariable=self.top_jobs, command=lambda: self.show("jobs"),
                  bg=SIDE, fg=TEXT, relief="flat", padx=10, pady=6,
                  cursor="hand2").pack(side="right", padx=10)
        tk.Button(topbar, text="Light mode" if self.theme == "dark" else "Dark mode",
                  command=self._toggle_theme, bg=SIDE, fg=MUTED, relief="flat",
                  padx=10, cursor="hand2").pack(side="right", padx=4)
        tk.Button(topbar, text="+ New project", command=self._new_project_from_shell,
                  bg=MINT, fg="#10200c", relief="flat", padx=10, pady=6,
                  cursor="hand2").pack(side="right", padx=4)
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        side = tk.Frame(shell, bg=SIDE, width=62 if self.sidebar_collapsed else 212)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.sidebar = side
        brand = tk.Frame(side, bg=SIDE)
        brand.pack(fill="x", padx=12, pady=(12, 10))
        logo = project_root() / "brand" / ("TMi_logo_white_transparent.png" if self.theme == "dark" else "trend_mintt_sidebar.png")
        if logo.is_file():
            mark = Image.open(logo).convert("RGBA")
            mark.thumbnail((38, 38) if self.sidebar_collapsed else (170, 90))
            self.brand_image = ImageTk.PhotoImage(mark)
            self.brand_mark = tk.Label(brand, image=self.brand_image, bg=SIDE)
            self.brand_mark.pack(side="left")
        else:
            self.brand_mark = tk.Label(brand, text="TMi", bg=SIDE, fg=MINT, font=("Segoe UI", 19, "bold"))
            self.brand_mark.pack(side="left")
        self.nav_buttons = {}
        self.nav_group_labels = []
        groups = (("WORKSPACE", ("dashboard", "chat", "episodes", "agents")), ("PRODUCTION", ("inputs", "sources", "editor", "jobs", "assets", "qc", "approvals")), ("MANAGE", ("costs", "diagnostics", "logs", "settings")))
        for group, pages in groups:
            heading = tk.Label(side, text=group, bg=SIDE, fg=MUTED, font=("Segoe UI", 8, "bold"))
            heading.pack(anchor="w", padx=18, pady=(9, 3))
            self.nav_group_labels.append(heading)
            if self.sidebar_collapsed:
                heading.pack_forget()
            for name in pages:
                button = tk.Button(
                    side, text=PAGE_TITLES[name][:2].upper() if self.sidebar_collapsed else PAGE_TITLES[name], command=lambda n=name: self.show(n),
                    bg=SIDE, fg=TEXT, activebackground=CARD, activeforeground=MINT,
                    relief="flat", anchor="center" if self.sidebar_collapsed else "w", padx=12, pady=5,
                    font=("Segoe UI", 9), cursor="hand2", borderwidth=0,
                )
                button.pack(fill="x", padx=7, pady=1)
                self.nav_buttons[name] = button
        self.sidebar_tagline = tk.Label(side, text="STORIES BEYOND THE ORDINARY", bg=SIDE, fg=MUTED, font=("Segoe UI", 7, "bold"))
        self.sidebar_tagline.pack(side="bottom", anchor="w", padx=16, pady=9)
        if self.sidebar_collapsed:
            self.sidebar_tagline.pack_forget()
        self.body = tk.Frame(shell, bg=BG)
        self.body.pack(side="left", fill="both", expand=True)
        bar = tk.Frame(self.root, bg=SIDE, height=34)
        bar.pack(fill="x")
        tk.Label(bar, textvariable=self.status, bg=SIDE, fg=MUTED, font=("Segoe UI", 9), anchor="w").pack(fill="x", padx=16, pady=6)
        self.root.bind("<Control-k>", self._open_command_palette)
        self.root.bind("<Control-n>", self._new_project_from_shell)

    def _save_preferences(self) -> None:
        self._preferences_path.parent.mkdir(parents=True, exist_ok=True)
        self._preferences_path.write_text(json.dumps({
            "theme": self.theme,
            "sidebar_collapsed": self.sidebar_collapsed,
            "selected_project": self._selected_project,
        }, indent=2), encoding="utf-8")

    def _rebuild_shell(self) -> None:
        current = self.page.get()
        for child in self.root.winfo_children():
            child.destroy()
        self.images.clear()
        self.root.configure(bg=BG)
        self._build()
        self.show(current)

    def _toggle_theme(self) -> None:
        self.theme = "light" if self.theme == "dark" else "dark"
        _use_palette(self.theme)
        self._save_preferences()
        self._rebuild_shell()

    def _toggle_sidebar(self) -> None:
        self.sidebar_collapsed = not self.sidebar_collapsed
        self._save_preferences()
        self._rebuild_shell()

    def _refresh_project_selector(self) -> None:
        projects = self._episode_ids()
        if not hasattr(self, "project_selector"):
            return
        self.project_selector.configure(values=projects)
        if self._selected_project in projects:
            self.project_selector.set(self._selected_project)
        elif projects:
            self._selected_project = projects[0]
            self.project_selector.set(projects[0])
        else:
            self._selected_project = ""
            self.project_selector.set("No project yet")

    def _open_project(self, episode_id: str) -> None:
        if episode_id not in self._episode_ids():
            return
        self._selected_project = episode_id
        self._save_preferences()
        self.show("episodes")
        from tmi.util import read_json
        record = read_json(episode_paths(self.studio.settings.data_dir, episode_id)["episode"], default={}) or {}
        self.ep_id.delete(0, "end")
        self.ep_id.insert(0, episode_id)
        self.topic.delete(0, "end")
        self.topic.insert(0, record.get("topic", ""))

    def _new_project_from_shell(self, _event=None) -> None:
        self.show("episodes")
        self.ep_id.delete(0, "end")
        self.topic.delete(0, "end")
        self.topic.focus_set()

    def _open_command_palette(self, _event=None) -> None:
        popup = tk.Toplevel(self.root)
        popup.title("Search and commands")
        popup.configure(bg=CARD)
        popup.geometry("540x420")
        popup.transient(self.root)
        popup.grab_set()
        query = tk.StringVar()
        field = tk.Entry(popup, textvariable=query, bg=ENTRY, fg=TEXT,
                         insertbackground=TEXT, relief="flat", font=("Segoe UI", 12))
        field.pack(fill="x", padx=16, pady=(16, 10), ipady=9)
        results = tk.Listbox(popup, bg=CARD, fg=TEXT, selectbackground=SELECTED,
                             selectforeground=TEXT, relief="flat", highlightthickness=0,
                             font=("Segoe UI", 10), activestyle="none")
        results.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        actions = [(f"Open {PAGE_TITLES[name]}", lambda n=name: self.show(n)) for name in PAGES]
        actions.append(("Create project", self._new_project_from_shell))
        actions.extend((f"Open project: {name}", lambda n=name: self._open_project(n)) for name in self._episode_ids())
        visible = []

        def refresh(*_args):
            visible[:] = [item for item in actions if query.get().casefold() in item[0].casefold()]
            results.delete(0, "end")
            for label, _action in visible:
                results.insert("end", label)
            if visible:
                results.selection_set(0)

        def activate(_event=None):
            selected = results.curselection()
            if selected and selected[0] < len(visible):
                action = visible[selected[0]][1]
                popup.destroy()
                action()

        query.trace_add("write", refresh)
        field.bind("<Return>", activate)
        results.bind("<Return>", activate)
        results.bind("<Double-Button-1>", activate)
        popup.bind("<Escape>", lambda _event: popup.destroy())
        refresh()
        field.focus_set()

    def poll(self) -> None:
        while True:
            try:
                result = self._diagnostic_results.get_nowait()
            except queue.Empty:
                break
            self._diagnostic_busy = False
            if self.page.get() == "diagnostics" and hasattr(self, "diagnostic_status"):
                self.diagnostic_status.set(result.get("status", "unknown"))
                self._set_io_detail(self.diagnostic_detail, result)
                self._refresh_diagnostic_history()
        while True:
            try:
                event, message = self._input_results.get_nowait()
            except queue.Empty:
                break
            if event == "done":
                self._input_busy = False
            if self.page.get() == "inputs":
                self.io_status.set(message)
                self._refresh_input_workspace()
        while True:
            try:
                operation, success, message = self._project_results.get_nowait()
            except queue.Empty:
                break
            if success:
                self._refresh_project_selector()
                if self.page.get() == "episodes":
                    self.show("episodes")
                    self.ep_msg.set(message)
                else:
                    messagebox.showinfo(operation, message, parent=self.root)
            else:
                messagebox.showerror(operation, message, parent=self.root)
        while True:
            try:
                status, message, provider, result, offer_model = self._provider_results.get_nowait()
            except queue.Empty:
                break
            status.set(message[:90])
            self.connection_results[provider] = message[:90]
            self._checks_in_flight.discard(provider)
            if self.page.get() == "settings":
                self._render_connection_catalog()
            if offer_model and result.get("connected") and result.get("available_models"):
                self._offer_model_choice(provider, result["available_models"])
        jobs = self.studio.db.jobs(20)
        running = sum(1 for job in jobs if job["status"] in ("queued", "running"))
        if hasattr(self, "top_jobs"):
            self.top_jobs.set(f"Jobs {running}")
        if hasattr(self, "project_selector"):
            projects = self._episode_ids()
            if tuple(projects) != tuple(self.project_selector.cget("values")):
                self._refresh_project_selector()
        spent = self.studio.db.spent_usd()
        mode = self.studio.settings.provider_mode
        self.status.set(
            f"Mode {mode}  ·  budget ₹{self.studio.settings.budget_inr:.0f}  ·  "
            f"recorded spend ₹{spent * self.studio.settings.inr_per_usd:.2f}  ·  jobs in flight {running}  ·  "
            "Paid calls stay closed until you grant them."
        )
        if self.page.get() == "dashboard":
            snapshot = dashboard_snapshot(self.studio)
            signature = (
                tuple((item["id"], item["modified"]) for item in snapshot["projects"]),
                tuple((item["id"], item["status"], item["updated_at"]) for item in snapshot["jobs"][:20]),
                tuple((item["id"], item["status"], item["updated_at"]) for item in snapshot["approvals"][:20]),
                snapshot["spent_inr"],
            )
            if signature != getattr(self, "_dashboard_signature", None):
                self.show("dashboard")
        if self.page.get() == "inputs" and hasattr(self, "task_tree"):
            from tmi.universal_tasks import task_snapshot

            project_id = self._io_project_id()
            signature = tuple((item["id"], item["status"], item.get("updated_at"))
                              for item in task_snapshot(self.studio, project_id)) if project_id else ()
            if signature != getattr(self, "_input_task_signature", None):
                self._input_task_signature = signature
                self._refresh_input_workspace()
        if self.page.get() == "chat" and hasattr(self, "transcript") and self.transcript.winfo_exists():
            self._refresh_chat_job_status()
            self._refresh_chat_episode_context()
            self._refresh_chat_research_approval()
            self._refresh_chat_script_approval()
            self._refresh_chat_voice_approval()
            agent_id = self.chat_agent.get()
            try:
                from tmi.chat_edit import current_attachment

                media = current_attachment(self.studio, agent_id)
                media_signature = (agent_id, media.get("project_id") if media else None,
                                   media.get("active_video") if media else None,
                                   len(media.get("versions", [])) if media else 0)
                if media_signature != getattr(self, "_chat_media_signature", None):
                    self._refresh_chat_media()
            except ImportError:
                pass
            messages = self.studio.db.messages(agent_id)
            signature = (agent_id, len(messages), messages[-1]["content"] if messages else "")
            if signature != getattr(self, "_chat_signature", None):
                self._fill_transcript(agent_id, messages)
                self._refresh_chat_conversations()
                self._chat_signature = signature
        self.root.after(500, self.poll)

    def show(self, name: str) -> None:
        self.page.set(name)
        for key, button in self.nav_buttons.items():
            button.configure(bg=SELECTED if key == name else SIDE, fg=TEXT)
        for child in self.body.winfo_children():
            child.destroy()
        self.images.clear()
        frame = tk.Frame(self.body, bg=BG)
        frame.pack(fill="both", expand=True, padx=26, pady=22)
        header = tk.Frame(frame, bg=BG)
        header.pack(fill="x")
        tk.Label(header, text=PAGE_TITLES[name], bg=BG, fg=TEXT, font=("Segoe UI", 23, "bold")).pack(side="left")
        tk.Label(
            header,
            text="Mock mode does not call paid APIs." if self.studio.settings.provider_mode == "mock" else "Live mode still needs an approval and budget room.",
            bg=BG,
            fg=GOLD,
            font=("DejaVu Sans", 10),
        ).pack(side="right")
        body = tk.Frame(frame, bg=BG)
        body.pack(fill="both", expand=True, pady=(14, 0))
        getattr(self, f"_page_{name}")(body)

    def _page_dashboard(self, parent) -> None:
        state = dashboard_snapshot(self.studio)
        self._dashboard_signature = (
            tuple((item["id"], item["modified"]) for item in state["projects"]),
            tuple((item["id"], item["status"], item["updated_at"]) for item in state["jobs"][:20]),
            tuple((item["id"], item["status"], item["updated_at"]) for item in state["approvals"][:20]),
            state["spent_inr"],
        )
        parent = self._scrollable(parent)
        lead = tk.Frame(parent, bg=BG)
        lead.pack(fill="x", pady=(0, 16))
        tk.Label(lead, text="Production workspace", bg=BG, fg=TEXT,
                 font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(lead, text="Projects, approvals and jobs below reflect saved local state.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w", pady=(2, 10))
        actions = tk.Frame(lead, bg=BG)
        actions.pack(anchor="w")
        for title, action in (("+ New project", self._new_project_from_shell),
                              ("Open AI Studio", lambda: self.show("chat")),
                              ("View jobs", lambda: self.show("jobs"))):
            tk.Button(actions, text=title, command=action, bg=MINT if title.startswith("+") else CARD,
                      fg="#10200c" if title.startswith("+") else TEXT, relief="flat",
                      padx=12, pady=7, cursor="hand2").pack(side="left", padx=(0, 8))
        metrics = tk.Frame(parent, bg=BG)
        metrics.pack(fill="x", pady=(0, 18))
        values = (("Projects", state["project_count"], "episodes"),
                  ("Active", state["active_count"], "episodes in progress"),
                  ("Ready", state["ready_count"], "marked ready"),
                  ("Jobs in flight", state["running_count"], "queued or running"),
                  ("Approvals waiting", state["pending_count"], "decisions needed"),
                  ("Recorded spend", f"₹{state['spent_inr']:.2f}", "all recorded spend"))
        for index, (title, value, caption) in enumerate(values):
            card = self._card(metrics)
            card.grid(row=index // 2, column=index % 2, sticky="nsew", padx=4, pady=4)
            tk.Label(card, text=title.upper(), bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(11, 2))
            tk.Label(card, text=str(value), bg=CARD, fg=MINT if index in (3, 4) else TEXT,
                     font=("Segoe UI", 19, "bold")).pack(anchor="w", padx=14)
            tk.Label(card, text=caption, bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w", padx=14, pady=(0, 11))
        for column in range(2):
            metrics.grid_columnconfigure(column, weight=1, uniform="metrics")
        panes = tk.Frame(parent, bg=BG)
        panes.pack(fill="both", expand=True)
        projects = self._card(panes)
        projects.pack(fill="x", pady=(0, 10))
        tk.Label(projects, text="RECENT PROJECTS", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(14, 10))
        if not state["projects"]:
            tk.Label(projects, text="No project yet. Create one to begin research.", bg=CARD,
                     fg=TEXT, wraplength=360, justify="left").pack(anchor="w", padx=14, pady=8)
        for project in state["projects"][:7]:
            row = tk.Frame(projects, bg=CARD)
            row.pack(fill="x", padx=14, pady=5)
            tk.Label(row, text=f"{project['topic']}\n{project['id']} · {project['stage']}: {project['status']}",
                     bg=CARD, fg=TEXT, anchor="w", justify="left", wraplength=300,
                     font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True)
            tk.Button(row, text="Open", command=lambda p=project["id"]: self._open_project(p),
                      bg=SELECTED, fg=TEXT, relief="flat").pack(side="right", padx=(8, 0))
        operations = self._card(panes)
        operations.pack(fill="x")
        tk.Label(operations, text="PRODUCTION ACTIVITY", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(14, 10))
        for label, rows, empty in (("Jobs", state["jobs"][:5], "No jobs yet"),
                                   ("Approvals", state["approvals"][:4], "No decisions yet")):
            tk.Label(operations, text=label, bg=CARD, fg=TEXT,
                     font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=14, pady=(5, 3))
            if not rows:
                tk.Label(operations, text=empty, bg=CARD, fg=MUTED).pack(anchor="w", padx=14, pady=(0, 8))
            for item in rows:
                detail = item.get("kind") or item.get("operation") or item.get("stage") or "Work"
                tk.Label(operations, text=f"{detail} · {item['status']}", bg=CARD,
                         fg=DANGER if item["status"] in ("error", "interrupted") else GOLD if item["status"] == "pending" else TEXT,
                         anchor="w", font=("Segoe UI", 9)).pack(fill="x", padx=14, pady=2)
        if state["failed_count"]:
            tk.Button(operations, text=f"Review {state['failed_count']} failed or interrupted jobs",
                      command=lambda: self.show("jobs"), bg=DANGER, fg="#1b1514",
                      relief="flat", padx=10, pady=7).pack(anchor="w", padx=14, pady=12)

    def _card(self, parent) -> tk.Frame:
        card = tk.Frame(parent, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        return card

    def _scrollable(self, parent) -> tk.Frame:
        canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        return inner

    def _page_chat(self, parent) -> None:
        agents = self.studio.db.agents()
        if not agents:
            tk.Label(parent, text="No agents yet. Create one on the Agents page.", bg=BG, fg=MUTED, font=("DejaVu Sans", 12)).pack(anchor="w")
            return
        rail_card = self._card(parent)
        rail_card.pack(side="right", fill="y", padx=(12, 0))
        rail_card.configure(width=230)
        rail_card.pack_propagate(False)
        rail_canvas = tk.Canvas(rail_card, bg=CARD, highlightthickness=0)
        rail_scroll = ttk.Scrollbar(rail_card, orient="vertical", command=rail_canvas.yview)
        rail_canvas.configure(yscrollcommand=rail_scroll.set)
        rail_scroll.pack(side="right", fill="y")
        rail_canvas.pack(side="left", fill="both", expand=True)
        rail = tk.Frame(rail_canvas, bg=CARD)
        rail_window = rail_canvas.create_window((0, 0), window=rail, anchor="nw")
        rail.bind("<Configure>", lambda _event: rail_canvas.configure(scrollregion=rail_canvas.bbox("all")))
        rail_canvas.bind("<Configure>", lambda event: rail_canvas.itemconfigure(rail_window, width=event.width))
        rail_canvas.bind("<MouseWheel>", lambda event: rail_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units"))
        tk.Label(rail, text="CURRENT SESSION", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(18, 8))
        tk.Label(rail, text="Your agents", bg=CARD, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=16)
        tk.Label(rail, text=f"{len(agents)} available", bg=CARD, fg=MINT, font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(2, 20))
        tk.Label(rail, text="CONVERSATIONS", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(0, 6))
        self.chat_conversation_query = tk.StringVar()
        self.chat_conversation_query.trace_add("write", lambda *_args: self._refresh_chat_conversations())
        tk.Entry(rail, textvariable=self.chat_conversation_query, bg=ENTRY, fg=TEXT,
                 insertbackground=TEXT, relief="flat", width=23,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(0, 5), ipady=3)
        self.chat_conversation_picker = ttk.Combobox(rail, state="readonly", width=23)
        self.chat_conversation_picker.pack(anchor="w", padx=16, pady=(0, 5))
        self.chat_conversation_picker.bind("<<ComboboxSelected>>", lambda _event: self._select_chat_conversation())
        conversation_actions = tk.Frame(rail, bg=CARD)
        conversation_actions.pack(anchor="w", padx=16, pady=(0, 10))
        for label, action in (("New", self._new_chat_conversation),
                              ("Rename", self._rename_chat_conversation),
                              ("Delete", self._delete_chat_conversation)):
            tk.Button(conversation_actions, text=label, command=action,
                      bg=SELECTED if label == "New" else CARD, fg=TEXT,
                      relief="flat", cursor="hand2", font=("Segoe UI", 8),
                      padx=4).pack(side="left", padx=(0, 3))
        self.chat_episode_context = tk.StringVar(value="No episode project selected")
        tk.Label(rail, textvariable=self.chat_episode_context, bg=CARD, fg=MUTED,
                 wraplength=190, justify="left", font=("Segoe UI", 8)).pack(anchor="w", padx=16, pady=(0, 10))
        tk.Label(rail, text="QUICK COMMANDS", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(0, 8))
        tk.Label(rail, text="/help  ·  /jobs  ·  /status", bg=CARD, fg=MINT,
                 font=("Consolas", 9, "bold")).pack(anchor="w", padx=16)
        tk.Label(rail, text="ACTIVE VIDEO", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(15, 6))
        self.chat_project_picker = ttk.Combobox(rail, state="readonly", width=23)
        self.chat_project_picker.pack(anchor="w", padx=16, pady=(0, 6))
        self.chat_project_picker.bind("<<ComboboxSelected>>", lambda _event: self._select_chat_project())
        self.chat_media_status = tk.StringVar(value="No video attached")
        tk.Label(rail, textvariable=self.chat_media_status, bg=CARD, fg=TEXT, justify="left", wraplength=190,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(0, 8))
        self.chat_attach_button = tk.Button(rail, text="Attach video", command=self._attach_chat_video,
                                            bg=SELECTED, fg=TEXT, relief="flat", cursor="hand2")
        self.chat_attach_button.pack(anchor="w", padx=16, pady=3)
        tk.Button(rail, text="Open latest output", command=self._play_chat_video,
                  bg=CARD, fg=TEXT, relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=3)
        tk.Button(rail, text="Attach subtitle file", command=self._attach_chat_subtitles,
                  bg=CARD, fg=TEXT, relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=3)
        tk.Button(rail, text="Attach logo PNG", command=self._attach_chat_logo,
                  bg=CARD, fg=TEXT, relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=3)
        tk.Button(rail, text="Attach second clip", command=self._attach_chat_second_clip,
                  bg=CARD, fg=TEXT, relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=3)
        tk.Button(rail, text="Attach image, audio or document", command=self._attach_chat_file,
                  bg=CARD, fg=TEXT, relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=3)
        self.chat_file_status = tk.StringVar(value="No extra files attached")
        tk.Label(rail, textvariable=self.chat_file_status, bg=CARD, fg=MUTED,
                 justify="left", wraplength=190, font=("Segoe UI", 8)).pack(anchor="w", padx=16, pady=(3, 0))
        tk.Label(rail, text="CURRENT WORK", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(20, 6))
        self.chat_job_status = tk.StringVar(value="No active work")
        tk.Label(rail, textvariable=self.chat_job_status, bg=CARD, fg=TEXT,
                 justify="left", wraplength=190, font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        self.chat_cancel_button = tk.Button(rail, text="Stop work", command=self._cancel_chat_job,
                                            bg=CARD, fg=TEXT, relief="flat", cursor="hand2", state="disabled")
        self.chat_cancel_button.pack(anchor="w", padx=16, pady=(6, 2))
        self.chat_retry_button = tk.Button(rail, text="Retry safe work", command=self._retry_chat_job,
                                           bg=CARD, fg=TEXT, relief="flat", cursor="hand2", state="disabled")
        self.chat_retry_button.pack(anchor="w", padx=16, pady=2)
        tk.Label(rail, text="Generation runs in the background.\nThis chat remains available.", bg=CARD, fg=MUTED, justify="left", wraplength=190, font=("Segoe UI", 9)).pack(side="bottom", anchor="w", padx=16, pady=18)
        main = tk.Frame(parent, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        top = self._card(main)
        top.pack(fill="x", pady=(0, 12))
        tk.Label(top, text="ACTIVE AGENT", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(16, 10), pady=12)
        selected = self.studio.active_agent() or agents[0]
        self.chat_agent = tk.StringVar(value=selected["id"])
        labels = [f"{item['name']}  ({item['provider']})" for item in agents]
        self._agent_by_label = {labels[i]: agents[i]["id"] for i in range(len(agents))}
        pick = ttk.Combobox(top, values=labels, state="readonly", width=30)
        pick.set(next((label for label, agent_id in self._agent_by_label.items() if agent_id == selected["id"]), labels[0]))
        pick.pack(side="left", padx=8)
        pick.bind("<<ComboboxSelected>>", lambda _e: self._select_agent(pick.get()))
        self._refresh_chat_conversations()
        self._refresh_chat_episode_context()
        self._refresh_chat_media()
        self._refresh_chat_files()
        chat_card = self._card(main)
        chat_card.pack(fill="both", expand=True)
        composer = tk.Frame(chat_card, bg=CARD)
        composer.pack(side="bottom", fill="x", padx=14, pady=14)
        transcript = tk.Text(chat_card, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", wrap="word", font=("Noto Sans Telugu", 12), padx=20, pady=18, spacing1=6, spacing3=8)
        transcript.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 0))
        self.transcript = transcript
        self._fill_transcript(selected["id"])
        row = tk.Frame(composer, bg=CARD)
        row.pack(side="top", fill="x")
        self.chat_entry = tk.Entry(row, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Noto Sans Telugu", 12))
        self.chat_entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.chat_entry.bind("<Return>", lambda _event: (self._send_chat(), "break")[1])
        tk.Button(row, text="Send  →", command=self._send_chat, bg=MINT, fg="#10200c", relief="flat", padx=18, pady=8, font=("Segoe UI", 10, "bold"), cursor="hand2").pack(side="left", padx=(8, 0))
        live = tk.Frame(composer, bg=CARD)
        live.pack(side="top", fill="x", pady=(9, 0))
        self.chat_spend_msg = tk.StringVar(value="Live chat shows the estimated cost before sending. Local editing commands are free.")
        tk.Label(composer, textvariable=self.chat_spend_msg, bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="top", anchor="w", pady=(5, 0))
        approval_row = tk.Frame(composer, bg=CARD)
        self.chat_research_approval_row = approval_row
        approval_row.pack(side="top", fill="x", pady=(6, 0))
        self.chat_research_approval_text = tk.StringVar(value="")
        tk.Label(approval_row, textvariable=self.chat_research_approval_text,
                 bg=CARD, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")
        self.chat_research_approve_button = tk.Button(
            approval_row, text="Approve & search", command=self._approve_chat_research,
            bg=MINT, fg="#10200c", relief="flat", state="disabled")
        self.chat_research_approve_button.pack(side="left", padx=(10, 4))
        self.chat_research_deny_button = tk.Button(
            approval_row, text="Decline", command=self._deny_chat_research,
            bg=ENTRY, fg=TEXT, relief="flat", state="disabled")
        self.chat_research_deny_button.pack(side="left")
        script_row = tk.Frame(composer, bg=CARD)
        self.chat_script_approval_row = script_row
        script_row.pack(side="top", fill="x", pady=(4, 0))
        self.chat_script_approval_text = tk.StringVar(value="")
        tk.Label(script_row, textvariable=self.chat_script_approval_text,
                 bg=CARD, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")
        self.chat_script_approve_button = tk.Button(
            script_row, text="Approve & draft", command=self._approve_chat_script,
            bg=MINT, fg="#10200c", relief="flat", state="disabled")
        self.chat_script_approve_button.pack(side="left", padx=(10, 4))
        self.chat_script_deny_button = tk.Button(
            script_row, text="Decline", command=self._deny_chat_script,
            bg=ENTRY, fg=TEXT, relief="flat", state="disabled")
        self.chat_script_deny_button.pack(side="left")
        voice_row = tk.Frame(composer, bg=CARD)
        self.chat_voice_approval_row = voice_row
        voice_row.pack(side="top", fill="x", pady=(4, 0))
        self.chat_voice_approval_text = tk.StringVar(value="")
        tk.Label(voice_row, textvariable=self.chat_voice_approval_text,
                 bg=CARD, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")
        self.chat_voice_approve_button = tk.Button(
            voice_row, text="Approve & narrate", command=self._approve_chat_voice,
            bg=MINT, fg="#10200c", relief="flat", state="disabled")
        self.chat_voice_approve_button.pack(side="left", padx=(10, 4))
        self.chat_voice_deny_button = tk.Button(
            voice_row, text="Decline", command=self._deny_chat_voice,
            bg=ENTRY, fg=TEXT, relief="flat", state="disabled")
        self.chat_voice_deny_button.pack(side="left")
        self._refresh_chat_job_status()
        self._refresh_chat_research_approval()
        self._refresh_chat_script_approval()
        self._refresh_chat_voice_approval()

    def _select_agent(self, label: str) -> None:
        self.chat_agent.set(self._agent_by_label[label])
        self.studio.select_agent(self.chat_agent.get())
        self._refresh_chat_conversations()
        self._refresh_chat_episode_context()
        self._fill_transcript(self.chat_agent.get())
        self._refresh_chat_media()
        self._refresh_chat_files()

    def _refresh_chat_conversations(self) -> None:
        agent_id = self.chat_agent.get()
        current = self.studio.db.active_conversation_id(agent_id)
        query = self.chat_conversation_query.get() if hasattr(self, "chat_conversation_query") else ""
        items = self.studio.db.search_conversations(agent_id, query)
        labels = [f"{item['title'][:17]} · {item['id']}" for item in items]
        self._conversation_by_label = {label: item["id"] for label, item in zip(labels, items)}
        self.chat_conversation_picker.configure(values=labels)
        self.chat_conversation_picker.set(next((label for label, value in self._conversation_by_label.items()
                                                if value == current), ""))

    def _rename_chat_conversation(self) -> None:
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        current = next((row for row in self.studio.db.conversations(agent_id)
                        if row["id"] == conversation_id), None)
        if not current:
            return
        title = simpledialog.askstring("Rename conversation", "Conversation name", 
                                       initialvalue=current["title"], parent=self.root)
        if title is None:
            return
        try:
            self.studio.db.rename_conversation(agent_id, conversation_id, title)
            self.chat_conversation_query.set("")
            self._refresh_chat_conversations()
        except ValueError as exc:
            messagebox.showerror("Rename conversation", str(exc), parent=self.root)

    def _delete_chat_conversation(self) -> None:
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        if not messagebox.askyesno("Delete conversation",
                                   "Delete this conversation and its messages? This cannot be undone.\nAttached source files remain on disk.",
                                   parent=self.root):
            return
        try:
            self.studio.db.delete_conversation(agent_id, conversation_id)
        except ValueError as exc:
            messagebox.showerror("Delete conversation", str(exc), parent=self.root)
            return
        self.chat_conversation_query.set("")
        self._refresh_chat_conversations()
        self._refresh_chat_episode_context()
        self._chat_signature = None
        self._fill_transcript(agent_id)

    def _refresh_chat_episode_context(self) -> None:
        if not hasattr(self, "chat_episode_context"):
            return
        project_id = self.studio.db.conversation_project(self.chat_agent.get())
        self.chat_episode_context.set(f"Episode project: {project_id}" if project_id else "No episode project selected")

    def _select_chat_conversation(self) -> None:
        selected = self._conversation_by_label.get(self.chat_conversation_picker.get())
        if not selected:
            return
        self.studio.db.select_conversation(self.chat_agent.get(), selected)
        self._refresh_chat_episode_context()
        self._chat_signature = None
        self._fill_transcript(self.chat_agent.get())
        self._refresh_chat_media()
        self._refresh_chat_files()
        self._refresh_chat_job_status()

    def _new_chat_conversation(self) -> None:
        self.studio.db.create_conversation(self.chat_agent.get())
        self._refresh_chat_conversations()
        self._refresh_chat_episode_context()
        self._chat_signature = None
        self._fill_transcript(self.chat_agent.get())
        self._refresh_chat_media()
        self._refresh_chat_files()

    def _refresh_chat_files(self) -> None:
        from tmi.chat_files import list_chat_files

        files = list_chat_files(self.studio, self.chat_agent.get())
        self.chat_file_status.set(
            f"{len(files)} local file(s) · latest: {files[-1]['original_name'][:25]}" if files
            else "No extra files attached"
        )

    def _refresh_chat_media(self) -> None:
        try:
            from tmi.chat_edit import current_attachment, list_edit_projects
        except ImportError:
            self.chat_media_path = None
            self.chat_media_status.set("Video editing component is unavailable.")
            self.chat_attach_button.configure(state="disabled")
            return

        agent_id = self.chat_agent.get()
        projects = list_edit_projects(self.studio, agent_id)
        labels = [f"{project['original_name'][:14]} · {project['project_id']}" for project in projects]
        self._chat_project_by_label = {label: project["project_id"] for label, project in zip(labels, projects)}
        self.chat_project_picker.configure(values=labels)
        item = current_attachment(self.studio, agent_id)
        selected = next((label for label, project_id in self._chat_project_by_label.items()
                         if item and project_id == item["project_id"]), "")
        self.chat_project_picker.set(selected)
        path = item.get("active_video") if item else ""
        self.chat_media_path = Path(path) if path else None
        self.chat_media_latest = Path(item["versions"][-1]["output"]) if item and item.get("versions") else self.chat_media_path
        self._chat_media_signature = (agent_id, item.get("project_id") if item else None,
                                      item.get("active_video") if item else None,
                                      len(item.get("versions", [])) if item else 0)
        if self.chat_media_path:
            latest = self.chat_media_latest.name if self.chat_media_latest else self.chat_media_path.name
            self.chat_media_status.set(
                f"{item.get('original_name', self.chat_media_path.name)}\n"
                f"Project {item['project_id']} · {len(item.get('versions', []))} edits\n"
                f"Latest: {latest}"
            )
        else:
            self.chat_media_status.set("No video attached")

    def _select_chat_project(self) -> None:
        from tmi.chat_edit import select_edit_project

        project_id = self._chat_project_by_label.get(self.chat_project_picker.get())
        if not project_id:
            return
        try:
            select_edit_project(self.studio, self.chat_agent.get(), project_id)
            self._refresh_chat_media()
        except Exception as exc:
            self.chat_media_status.set(self.studio.log(str(exc)))

    def _attach_chat_video(self) -> None:
        selected = filedialog.askopenfilename(parent=self.root, title="Choose a video to edit",
                                             filetypes=[("Video files", "*.mp4 *.mov *.mkv *.webm")])
        if not selected:
            return
        if not messagebox.askyesno("Confirm video rights", "Confirm you own or have permission to edit this video?",
                                   parent=self.root):
            return
        try:
            from tmi.chat_edit import attach_video
        except ImportError:
            self.chat_media_status.set("Video editing component is unavailable.")
            return

        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        responses: queue.Queue = queue.Queue()
        self.chat_attach_button.configure(state="disabled")
        self.chat_media_status.set("Importing and checking video…")

        def worker() -> None:
            try:
                with self.studio.db.message_scope(conversation_id):
                    responses.put((attach_video(self.studio, agent_id, Path(selected)), None))
            except Exception as exc:
                responses.put((None, str(exc)))

        def consume() -> None:
            try:
                _result, error = responses.get_nowait()
            except queue.Empty:
                self.root.after(200, consume)
                return
            if self.page.get() == "chat" and self.chat_attach_button.winfo_exists():
                self.chat_attach_button.configure(state="normal")
                if error:
                    self.chat_media_status.set(self.studio.log(error))
                else:
                    self._refresh_chat_media()

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(200, consume)

    def _play_chat_video(self) -> None:
        path = getattr(self, "chat_media_latest", None)
        if not path or not path.is_file():
            self.chat_media_status.set("Attach a video first.")
            return
        self._open_chat_output(path)

    def _attach_chat_subtitles(self) -> None:
        selected = filedialog.askopenfilename(parent=self.root, title="Choose reviewed subtitles",
                                             filetypes=[("SubRip subtitles", "*.srt")])
        if not selected:
            return
        from tmi.chat_edit import attach_edit_asset

        try:
            result = attach_edit_asset(self.studio, self.chat_agent.get(), Path(selected), kind="subtitles")
        except Exception as exc:
            self.chat_media_status.set(self.studio.log(str(exc)))
            return
        self.chat_media_status.set(f"Subtitle file attached: {Path(result['path']).name}")

    def _attach_chat_logo(self) -> None:
        selected = filedialog.askopenfilename(parent=self.root, title="Choose your logo",
                                             filetypes=[("PNG logo", "*.png")])
        if not selected:
            return
        from tmi.chat_edit import attach_edit_asset

        try:
            result = attach_edit_asset(self.studio, self.chat_agent.get(), Path(selected), kind="logo")
        except Exception as exc:
            self.chat_media_status.set(self.studio.log(str(exc)))
            return
        self.chat_media_status.set(f"Logo attached: {Path(result['path']).name}")

    def _attach_chat_second_clip(self) -> None:
        selected = filedialog.askopenfilename(parent=self.root, title="Choose a clip to combine",
                                             filetypes=[("Video files", "*.mp4 *.mov *.mkv *.webm")])
        if not selected:
            return
        if not messagebox.askyesno("Confirm video rights", "Confirm you own or have permission to edit this clip?",
                                   parent=self.root):
            return
        from tmi.chat_edit import attach_edit_asset
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        responses: queue.Queue = queue.Queue()
        self.chat_media_status.set("Importing second clip…")

        def worker() -> None:
            try:
                with self.studio.db.message_scope(conversation_id):
                    responses.put((attach_edit_asset(self.studio, agent_id, Path(selected), kind="clip"), None))
            except Exception as exc:
                responses.put((None, str(exc)))

        def consume() -> None:
            try:
                result, error = responses.get_nowait()
            except queue.Empty:
                self.root.after(200, consume)
                return
            if self.page.get() != "chat" or self.studio.db.active_conversation_id(agent_id) != conversation_id:
                return
            self.chat_media_status.set(self.studio.log(error) if error else
                                       f"Second clip attached: {Path(result['path']).name}")

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(200, consume)

    def _attach_chat_file(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.root, title="Attach a local file to this conversation",
            filetypes=[("Supported files", "*.png *.jpg *.jpeg *.webp *.wav *.mp3 *.m4a *.flac *.txt *.md *.pdf"),
                       ("All files", "*.*")],
        )
        if not selected:
            return
        from tmi.chat_files import attach_chat_file

        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        responses: queue.Queue = queue.Queue()
        self.chat_file_status.set("Importing file locally…")

        def worker() -> None:
            try:
                with self.studio.db.message_scope(conversation_id):
                    responses.put((attach_chat_file(self.studio, agent_id, Path(selected)), None))
            except Exception as exc:
                responses.put((None, str(exc)))

        def consume() -> None:
            try:
                item, error = responses.get_nowait()
            except queue.Empty:
                self.root.after(200, consume)
                return
            if self.page.get() != "chat" or not self.chat_file_status:
                return
            if error:
                self.chat_file_status.set(self.studio.log(error))
            elif self.studio.db.active_conversation_id(agent_id) == conversation_id:
                self._refresh_chat_files()
                self.chat_file_status.set(f"Attached locally: {item['original_name']}")

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(200, consume)

    def _refresh_chat_job_status(self) -> None:
        if not hasattr(self, "chat_job_status") or not hasattr(self, "chat_agent"):
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        rows = [job for job in self.studio.db.jobs(100)
                if isinstance(job.get("payload"), dict) and job["payload"].get("agent_id") == agent_id
                and job["payload"].get("conversation_id") == conversation_id]
        active = next((job for job in rows if job["status"] in ("running", "queued")), None)
        job = active or (rows[0] if rows else None)
        self.chat_current_job_id = job["id"] if job else ""
        if not job:
            self.chat_job_status.set("No work yet")
        else:
            done = job.get("progress_done") or 0
            total = job.get("progress_total") or 0
            progress = f" · {done}/{total}" if total else ""
            message = job.get("progress_message") or job.get("error") or ""
            self.chat_job_status.set(f"{job['kind']} · {job['status']}{progress}\n{message}".strip())
        self.chat_cancel_button.configure(state="normal" if job and job["status"] in ("queued", "running") else "disabled")
        self.chat_retry_button.configure(state="normal" if job and job["status"] in ("error", "interrupted", "cancelled") else "disabled")

    def _refresh_chat_research_approval(self) -> None:
        if not hasattr(self, "chat_research_approval_text"):
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        project_id = self.studio.db.conversation_project(agent_id)
        pending = next((row for row in self.studio.db.approvals(status="pending")
                        if row["kind"] == "spend" and row["operation"] == "search"
                        and row["episode_id"] == project_id
                        and f"conversation:{conversation_id}" in (row.get("note") or "")), None)
        self.chat_research_approval_id = pending["id"] if pending else ""
        if pending:
            estimate_inr = float(pending["amount_usd"] or 0) * self.studio.settings.inr_per_usd
            self.chat_research_approval_text.set(
                f"Research for {project_id}: {pending['provider']} · up to ₹{estimate_inr:.2f}")
        else:
            self.chat_research_approval_text.set("")
        state = "normal" if pending else "disabled"
        self.chat_research_approve_button.configure(state=state)
        self.chat_research_deny_button.configure(state=state)
        if pending and not self.chat_research_approval_row.winfo_manager():
            self.chat_research_approval_row.pack(side="top", fill="x", pady=(6, 0))
        elif not pending:
            self.chat_research_approval_row.pack_forget()

    def _approve_chat_research(self) -> None:
        approval_id = getattr(self, "chat_research_approval_id", "")
        row = self.studio.db.get_approval(approval_id) if approval_id else None
        if not row or row["status"] != "pending":
            self._refresh_chat_research_approval()
            return
        if self.studio.settings.provider_mode != "live" or not self.studio.settings.allow_live_run:
            self.chat_spend_msg.set("Enable live mode and Allow live run in Manage connections first.")
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        if (row["episode_id"] != self.studio.db.conversation_project(agent_id)
                or f"conversation:{conversation_id}" not in (row.get("note") or "")):
            self.chat_spend_msg.set("This research approval belongs to another conversation.")
            return
        amount = float(row["amount_usd"] or 0)
        remaining = self.studio.settings.budget_usd - self.studio.db.spent_usd()
        if amount > remaining:
            self.chat_spend_msg.set("Research would exceed the remaining budget.")
            return
        from tmi.pipeline import load_episode

        try:
            topic = load_episode(self.studio, row["episode_id"])["topic"]
            if not messagebox.askyesno(
                "Approve one paid research search",
                f"Provider: {row['provider']}\nOperation: one source search\n"
                f"Project: {row['episode_id']}\nEstimated and maximum approved amount: "
                f"₹{amount * self.studio.settings.inr_per_usd:.2f} (${amount:.4f})\n"
                f"Remaining budget: ₹{remaining * self.studio.settings.inr_per_usd:.2f}\n\n"
                "Search results will be unverified leads until you review them. Approve and start?",
                parent=self.root,
            ):
                return
            self.studio.gate.grant(approval_id)
            job_id = self.studio.enqueue_live_research(
                row["episode_id"], topic=topic, provider=row["provider"],
                approval_id=approval_id, agent_id=agent_id,
            )
            self.chat_spend_msg.set(f"Research job {job_id} queued. Source review is required before scripting.")
        except Exception as exc:
            self.chat_spend_msg.set(self.studio.log(str(exc)))
        self._refresh_chat_research_approval()

    def _deny_chat_research(self) -> None:
        approval_id = getattr(self, "chat_research_approval_id", "")
        if approval_id:
            self.studio.gate.deny(approval_id)
            self.chat_spend_msg.set("Research request declined. No search was sent.")
        self._refresh_chat_research_approval()

    def _refresh_chat_script_approval(self) -> None:
        if not hasattr(self, "chat_script_approval_text"):
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        project_id = self.studio.db.conversation_project(agent_id)
        pending = next((row for row in self.studio.db.approvals(status="pending")
                        if row["kind"] == "spend" and row["operation"] == "script"
                        and row["episode_id"] == project_id
                        and f"conversation:{conversation_id}" in (row.get("note") or "")), None)
        self.chat_script_approval_id = pending["id"] if pending else ""
        if pending:
            amount_inr = float(pending["amount_usd"] or 0) * self.studio.settings.inr_per_usd
            self.chat_script_approval_text.set(
                f"Script draft for {project_id}: {pending['provider']} · up to ₹{amount_inr:.2f}")
        else:
            self.chat_script_approval_text.set("")
        state = "normal" if pending else "disabled"
        self.chat_script_approve_button.configure(state=state)
        self.chat_script_deny_button.configure(state=state)
        if pending and not self.chat_script_approval_row.winfo_manager():
            self.chat_script_approval_row.pack(side="top", fill="x", pady=(4, 0))
        elif not pending:
            self.chat_script_approval_row.pack_forget()

    def _approve_chat_script(self) -> None:
        approval_id = getattr(self, "chat_script_approval_id", "")
        row = self.studio.db.get_approval(approval_id) if approval_id else None
        if not row or row["status"] != "pending":
            self._refresh_chat_script_approval()
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        if (row["episode_id"] != self.studio.db.conversation_project(agent_id)
                or f"conversation:{conversation_id}" not in (row.get("note") or "")):
            self.chat_spend_msg.set("This script approval belongs to another conversation.")
            return
        amount = float(row["amount_usd"] or 0)
        remaining = self.studio.settings.budget_usd - self.studio.db.spent_usd()
        if self.studio.settings.provider_mode != "live" or amount > remaining:
            self.chat_spend_msg.set("Enable live mode and ensure the script estimate fits the remaining budget.")
            return
        model_key = "openai_chat" if row["provider"] == "openai" else "gemini_chat"
        model = self.studio.settings.models[model_key]
        try:
            if not messagebox.askyesno(
                "Approve one paid script draft",
                f"Provider: {row['provider']}\nOperation: one source-bound Telugu script draft\n"
                f"Model: {model}\nProject: {row['episode_id']}\n"
                f"Estimated and maximum approved amount: ₹{amount * self.studio.settings.inr_per_usd:.2f} "
                f"(${amount:.4f})\nRemaining budget: ₹{remaining * self.studio.settings.inr_per_usd:.2f}\n\n"
                "The draft will still need source and editorial review. Approve and start?",
                parent=self.root,
            ):
                return
            self.studio.gate.grant(approval_id)
            job_id = self.studio.enqueue_script_draft(
                row["episode_id"], provider=row["provider"], approval_id=approval_id,
                agent_id=agent_id,
            )
            self.chat_spend_msg.set(f"Script draft job {job_id} queued. Review is required before voice.")
        except Exception as exc:
            self.chat_spend_msg.set(self.studio.log(str(exc)))
        self._refresh_chat_script_approval()

    def _deny_chat_script(self) -> None:
        approval_id = getattr(self, "chat_script_approval_id", "")
        if approval_id:
            self.studio.gate.deny(approval_id)
            self.chat_spend_msg.set("Script draft request declined. No model draft was sent.")
        self._refresh_chat_script_approval()

    def _refresh_chat_voice_approval(self) -> None:
        if not hasattr(self, "chat_voice_approval_text"):
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        project_id = self.studio.db.conversation_project(agent_id)
        pending = next((row for row in self.studio.db.approvals(status="pending")
                        if row["kind"] == "spend" and row["operation"] == "tts"
                        and row["provider"] == "elevenlabs" and row["episode_id"] == project_id
                        and f"conversation:{conversation_id}" in (row.get("note") or "")), None)
        self.chat_voice_approval_id = pending["id"] if pending else ""
        if pending:
            amount_inr = float(pending["amount_usd"] or 0) * self.studio.settings.inr_per_usd
            self.chat_voice_approval_text.set(
                f"Bharadwaj narration for {project_id} · up to ₹{amount_inr:.2f}")
        else:
            self.chat_voice_approval_text.set("")
        state = "normal" if pending else "disabled"
        self.chat_voice_approve_button.configure(state=state)
        self.chat_voice_deny_button.configure(state=state)
        if pending and not self.chat_voice_approval_row.winfo_manager():
            self.chat_voice_approval_row.pack(side="top", fill="x", pady=(4, 0))
        elif not pending:
            self.chat_voice_approval_row.pack_forget()

    def _approve_chat_voice(self) -> None:
        approval_id = getattr(self, "chat_voice_approval_id", "")
        row = self.studio.db.get_approval(approval_id) if approval_id else None
        if not row or row["status"] != "pending":
            self._refresh_chat_voice_approval()
            return
        agent_id = self.chat_agent.get()
        conversation_id = self.studio.db.active_conversation_id(agent_id)
        if (row["episode_id"] != self.studio.db.conversation_project(agent_id)
                or f"conversation:{conversation_id}" not in (row.get("note") or "")):
            self.chat_spend_msg.set("This narration approval belongs to another conversation.")
            return
        amount = float(row["amount_usd"] or 0)
        remaining = self.studio.settings.budget_usd - self.studio.db.spent_usd()
        if self.studio.settings.provider_mode != "live" or amount > remaining:
            self.chat_spend_msg.set("Enable live mode and ensure narration fits the remaining budget.")
            return
        try:
            if not messagebox.askyesno(
                "Approve one paid narration draft",
                f"Provider: ElevenLabs\nOperation: one narration draft\n"
                f"Voice: Bharadwaj (RoLT1qx7XJRXxWSIG5hS)\nModel: eleven_v4\n"
                f"Project: {row['episode_id']}\nEstimated and maximum approved amount: "
                f"₹{amount * self.studio.settings.inr_per_usd:.2f} (${amount:.4f})\n"
                f"Remaining budget: ₹{remaining * self.studio.settings.inr_per_usd:.2f}\n\n"
                "This is a local cost ceiling, not your provider's invoice. "
                "The audio still needs review. Approve and start?",
                parent=self.root,
            ):
                return
            self.studio.gate.grant(approval_id)
            job_id = self.studio.enqueue_voice_draft(row["episode_id"], approval_id=approval_id,
                                                       agent_id=agent_id)
            self.chat_spend_msg.set(f"Narration job {job_id} queued. Review audio before rendering.")
        except Exception as exc:
            self.chat_spend_msg.set(self.studio.log(str(exc)))
        self._refresh_chat_voice_approval()

    def _deny_chat_voice(self) -> None:
        approval_id = getattr(self, "chat_voice_approval_id", "")
        if approval_id:
            self.studio.gate.deny(approval_id)
            self.chat_spend_msg.set("Narration request declined. No ElevenLabs call was sent.")
        self._refresh_chat_voice_approval()

    def _cancel_chat_job(self) -> None:
        job_id = getattr(self, "chat_current_job_id", "")
        if not job_id:
            return
        try:
            self.studio.jobs.cancel(job_id)
            self._refresh_chat_job_status()
        except Exception as exc:
            self.chat_job_status.set(self.studio.log(str(exc)))

    def _retry_chat_job(self) -> None:
        job_id = getattr(self, "chat_current_job_id", "")
        if not job_id:
            return
        try:
            new_id = self.studio.jobs.retry(job_id)
            self.chat_job_status.set(f"Retry queued: {new_id}")
        except Exception as exc:
            self.chat_job_status.set(self.studio.log(str(exc)))

    def _open_chat_output(self, path: Path) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(path))
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            self.chat_media_status.set(self.studio.log(str(exc)))

    def _fill_transcript(self, agent_id: str, messages=None) -> None:
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if messages is None:
            messages = self.studio.db.messages(agent_id)
        if not messages:
            self.transcript.insert("end", "No messages yet. Ask a question, or queue a film with /produce.\n")
        for index, item in enumerate(messages):
            who = "You" if item["role"] == "user" else "Agent"
            flag = "  · mock" if item["mock"] else ""
            self.transcript.insert("end", f"{who}{flag}\n")
            content_start = self.transcript.index("end-1c")
            content = item["content"]
            self.transcript.insert("end", content + "\n\n")
            marker = "Video edit complete: "
            if item["role"] == "assistant" and content.startswith(marker) and " · QC" in content:
                output = content[len(marker):content.index(" · QC")]
                path = Path(output)
                if path.is_file() and path.resolve().is_relative_to(self.studio.settings.data_dir.resolve()):
                    tag = f"output_link_{index}"
                    self.transcript.tag_add(tag, f"{content_start}+{len(marker)}c",
                                            f"{content_start}+{len(marker) + len(output)}c")
                    self.transcript.tag_config(tag, foreground=MINT, underline=True)
                    self.transcript.tag_bind(tag, "<Button-1>", lambda _event, p=path: self._open_chat_output(p))
                    self.transcript.tag_bind(tag, "<Enter>", lambda _event: self.transcript.configure(cursor="hand2"))
                    self.transcript.tag_bind(tag, "<Leave>", lambda _event: self.transcript.configure(cursor=""))
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _send_chat(self) -> None:
        text = self.chat_entry.get().strip()
        if not text:
            return
        from tmi.chat_edit import parse_edit_intent

        local_action = text.startswith("/") or parse_edit_intent(text) is not None
        approval_id = ""
        agent = self.studio.db.get_agent(self.chat_agent.get())
        if not agent:
            self.chat_spend_msg.set("Select an agent before sending.")
            return
        if self.studio.settings.provider_mode == "live" and not local_action:
            key_name = "OPENAI_API_KEY" if agent["provider"] == "openai" else "GEMINI_API_KEY"
            if not self.studio.settings.key_set(key_name):
                self.chat_spend_msg.set(f"Add {key_name} in Manage connections before live chat.")
                return
            from tmi.catalog import openai_estimate_usd, rough_tokens

            if agent["provider"] == "openai":
                history = [row["content"] for row in self.studio.db.messages(agent["id"], 24)
                           if row["role"] in ("user", "assistant") and not row["mock"]]
                prompt = agent["system_prompt"] + (agent.get("memory") or "") + "\n".join(history[-12:]) + text
                amount = max(0.15, openai_estimate_usd(rough_tokens(prompt), 400) * 3)
            else:
                amount = max(0.15, float(self.studio.settings.estimates.get("gemini_chat") or 0.05) * 3)
            amount = round(amount, 4)
            if self.studio.db.spent_usd() + amount > self.studio.settings.budget_usd:
                self.chat_spend_msg.set("This chat estimate exceeds the remaining budget. Increase the budget in Manage connections if intended.")
                return
            inr = amount * self.studio.settings.inr_per_usd
            if not messagebox.askyesno(
                "Send live chat",
                f"Send this request to {agent['provider']} ({agent['model']})?\n\n"
                "The assistant may make up to two model turns to use local tools.\n"
                f"Provisional authorization cap for this request: ₹{inr:.2f} (${amount:.4f}).\n"
                f"Remaining episode budget: ₹{(self.studio.settings.budget_usd - self.studio.db.spent_usd()) * self.studio.settings.inr_per_usd:.2f}.\n"
                "The provider may charge for this call. No content generation starts until you choose Yes.",
                parent=self.root,
            ):
                self.chat_spend_msg.set("Live message was not sent.")
                return
            row = self.studio.gate.request_spend(
                provider=agent["provider"], operation="chat", amount_usd=amount,
                note=f"One live chat message with {agent['name']} ({agent['model']}); provisional authorization cap",
            )
            self.studio.gate.grant(row["id"])
            approval_id = row["id"]
        try:
            job_id = self.studio.enqueue_chat(agent["id"], text, live_approval=approval_id)
        except Exception as exc:
            self.chat_spend_msg.set(self.studio.log(str(exc)))
            return
        self.chat_entry.delete(0, "end")
        if approval_id:
            detail = "Live response is on its way."
        elif local_action:
            detail = "Local action queued."
        else:
            detail = "Mock response queued."
        self.chat_spend_msg.set(f"Queued {job_id}. {detail}")
        self._chat_signature = None

    def _page_agents(self, parent) -> None:
        parent = self._scrollable(parent)
        left = self._card(parent)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))
        tk.Label(left, text="Desk agents", bg=CARD, fg=TEXT, font=("DejaVu Sans", 13, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        box = tk.Text(left, bg=CARD, fg=TEXT, relief="flat", font=("DejaVu Sans", 11), height=18)
        box.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        agents = self.studio.db.agents()
        self.agent_edit_id = tk.StringVar(value="")
        labels = [f"{item['name']}  ({item['id']})" for item in agents]
        self._edit_agent_by_label = {labels[i]: agents[i] for i in range(len(agents))}
        chooser = ttk.Combobox(left, values=labels, state="readonly")
        chooser.pack(fill="x", padx=16, pady=(0, 8))
        chooser.bind("<<ComboboxSelected>>", lambda _event: self._load_agent_for_edit(chooser.get()))
        if not agents:
            box.insert("end", "No agents yet.\n")
        for agent in agents:
            box.insert("end", f"{agent['name']}\n{agent['provider']} · {agent['model']}\nContext: {agent['context_label']}\n\n")
        box.configure(state="disabled")
        form = self._card(parent)
        form.pack(side="left", fill="both", expand=True)
        tk.Label(form, text="New agent", bg=CARD, fg=TEXT, font=("DejaVu Sans", 13, "bold")).pack(anchor="w", padx=16, pady=(14, 8))
        self.agent_name = self._labeled_entry(form, "Name")
        self.agent_provider = tk.StringVar(value="openai")
        row = tk.Frame(form, bg=CARD)
        row.pack(fill="x", padx=16, pady=4)
        tk.Radiobutton(row, text="OpenAI", variable=self.agent_provider, value="openai", bg=CARD, fg=TEXT, selectcolor=ENTRY, activebackground=CARD).pack(side="left")
        tk.Radiobutton(row, text="Gemini", variable=self.agent_provider, value="gemini", bg=CARD, fg=TEXT, selectcolor=ENTRY, activebackground=CARD).pack(side="left")
        self.agent_model = self._labeled_entry(form, "Model id")
        self.agent_context = self._labeled_entry(form, "Context label")
        self.agent_memory = self._labeled_entry(form, "Memory / standing context")
        self.agent_tools = self._labeled_entry(form, "Allowed tools (comma separated)")
        self.agent_tools.insert(0, "status,jobs,estimate,produce")
        tk.Label(form, text="System prompt", bg=CARD, fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w", padx=16, pady=(8, 2))
        self.agent_prompt = tk.Text(form, height=6, bg=ENTRY, fg=TEXT, relief="flat", font=("DejaVu Sans", 11))
        self.agent_prompt.pack(fill="x", padx=16)
        self.agent_prompt.insert("end", "Answer in Telugu when the owner writes in Telugu. Do not invent sources.")
        self.agent_msg = tk.StringVar()
        tk.Label(form, textvariable=self.agent_msg, bg=CARD, fg=GOLD, font=("DejaVu Sans", 9)).pack(anchor="w", padx=16, pady=6)
        tk.Button(form, text="Create agent", command=self._create_agent, bg=MINT, fg="#062117", relief="flat", padx=12, pady=8).pack(anchor="w", padx=16, pady=(4, 16))
        actions = tk.Frame(form, bg=CARD)
        actions.pack(anchor="w", padx=16, pady=(0, 14))
        tk.Button(actions, text="Save selected", command=self._update_agent, bg=GOLD, fg="#2a2108", relief="flat", padx=12, pady=8).pack(side="left")
        tk.Button(actions, text="Delete selected", command=self._delete_agent, bg=DANGER, fg="white", relief="flat", padx=12, pady=8).pack(side="left", padx=8)

    def _load_agent_for_edit(self, label: str) -> None:
        agent = self._edit_agent_by_label[label]
        self.agent_edit_id.set(agent["id"])
        for widget, value in ((self.agent_name, agent["name"]), (self.agent_model, agent["model"]), (self.agent_context, agent["context_label"])):
            widget.delete(0, "end")
            widget.insert(0, value)
        self.agent_provider.set(agent["provider"])
        self.agent_prompt.delete("1.0", "end")
        self.agent_prompt.insert("end", agent["system_prompt"])
        self.agent_memory.delete(0, "end")
        self.agent_memory.insert(0, agent.get("memory") or "")
        self.agent_tools.delete(0, "end")
        self.agent_tools.insert(0, agent.get("enabled_tools") or "")

    def _update_agent(self) -> None:
        from tmi.agents import update_agent
        agent_id = self.agent_edit_id.get()
        if not agent_id:
            self.agent_msg.set("Select an agent on the left first.")
            return
        try:
            update_agent(self.studio.db, agent_id, name=self.agent_name.get(), provider=self.agent_provider.get(), model=self.agent_model.get(), context_label=self.agent_context.get(), system_prompt=self.agent_prompt.get("1.0", "end"), memory=self.agent_memory.get(), enabled_tools=self.agent_tools.get())
        except Exception as exc:
            self.agent_msg.set(str(exc))
            return
        self.show("agents")

    def _delete_agent(self) -> None:
        from tkinter import messagebox
        from tmi.agents import delete_agent
        agent_id = self.agent_edit_id.get()
        if not agent_id:
            self.agent_msg.set("Select an agent on the left first.")
            return
        if messagebox.askyesno("Delete agent", "Delete this agent and its conversation history?", parent=self.root):
            delete_agent(self.studio.db, agent_id)
            self.show("agents")

    def _create_agent(self) -> None:
        try:
            create_agent(
                self.studio.db,
                name=self.agent_name.get(),
                provider=self.agent_provider.get(),
                model=self.agent_model.get(),
                context_label=self.agent_context.get() or "custom",
                system_prompt=self.agent_prompt.get("1.0", "end"),
                memory=self.agent_memory.get(),
                enabled_tools=self.agent_tools.get(),
            )
        except Exception as exc:
            self.agent_msg.set(str(exc))
            return
        self.agent_msg.set("Agent saved.")
        self.show("agents")

    def _labeled_entry(self, parent, label: str) -> tk.Entry:
        tk.Label(parent, text=label, bg=CARD, fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w", padx=16, pady=(6, 2))
        entry = tk.Entry(parent, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", font=("DejaVu Sans", 11))
        entry.pack(fill="x", padx=16, ipady=6)
        return entry

    def _page_episodes(self, parent) -> None:
        parent = self._scrollable(parent)
        form = self._card(parent)
        form.pack(fill="x")
        inner = tk.Frame(form, bg=CARD)
        inner.pack(fill="x", padx=12, pady=12)
        tk.Label(inner, text="Topic", bg=CARD, fg=MUTED).pack(side="left")
        self.topic = tk.Entry(inner, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", width=42, font=("DejaVu Sans", 11))
        self.topic.pack(side="left", padx=8, ipady=4)
        self.topic.insert(0, "Jagannath Temple, Puri")
        tk.Label(inner, text="Id", bg=CARD, fg=MUTED).pack(side="left")
        self.ep_id = tk.Entry(inner, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", width=24, font=("DejaVu Sans", 11))
        self.ep_id.pack(side="left", padx=8, ipady=4)
        self.ep_id.insert(0, "jagannath-temple")
        tk.Button(inner, text="Queue mock run", command=self._queue_episode, bg=MINT, fg="#062117", relief="flat", padx=10, pady=6).pack(side="left", padx=6)
        tk.Button(inner, text="Approve visuals", command=self._approve_from_board, bg=GOLD, fg="#2a2108", relief="flat", padx=10, pady=6).pack(side="left")
        project_actions = tk.Frame(form, bg=CARD)
        project_actions.pack(fill="x", padx=12, pady=(0, 10))
        tk.Button(project_actions, text="Create project", command=self._create_project, bg=SELECTED, fg=TEXT,
                  relief="flat", padx=10, pady=6).pack(side="left")
        tk.Label(project_actions, text="Creates a local project without a mock render or API call.", bg=CARD, fg=MUTED).pack(side="left", padx=12)
        research = tk.Frame(form, bg=CARD)
        research.pack(fill="x", padx=12, pady=(0, 12))
        tk.Label(research, text="Live research", bg=CARD, fg=MUTED).pack(side="left")
        self.research_provider = ttk.Combobox(research, values=("tavily", "serper"), state="readonly", width=12)
        self.research_provider.set("tavily" if self.studio.settings.key_set("TAVILY_API_KEY") else "serper")
        self.research_provider.pack(side="left", padx=8)
        tk.Button(research, text="Request search approval", command=self._request_research, bg=SELECTED, fg=TEXT, relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        grants = [row["id"] for row in self.studio.db.approvals(status="granted")
                  if row["kind"] == "spend" and row["operation"] == "search"
                  and row["episode_id"] == self.ep_id.get().strip()
                  and row["provider"] == self.research_provider.get()]
        self.research_approval = ttk.Combobox(research, values=grants, state="readonly", width=24)
        if grants:
            self.research_approval.set(grants[0])
        self.research_approval.pack(side="left", padx=8)
        self.research_approval.configure(postcommand=self._refresh_research_approvals)
        tk.Button(research, text="Run approved search", command=self._run_research, bg=MINT, fg="#062117", relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        script = tk.Frame(form, bg=CARD)
        script.pack(fill="x", padx=12, pady=(0, 12))
        tk.Label(script, text="Reviewed script", bg=CARD, fg=MUTED).pack(side="left")
        tk.Button(script, text="Review sources", command=self._open_source_review, bg=SELECTED, fg=TEXT, relief="flat", padx=8, pady=5).pack(side="left", padx=6)
        self.script_provider = ttk.Combobox(script, values=("openai", "gemini"), state="readonly", width=10)
        self.script_provider.set("openai" if self.studio.settings.key_set("OPENAI_API_KEY") else "gemini")
        self.script_provider.pack(side="left", padx=6)
        tk.Button(script, text="Request draft cost", command=self._request_script_draft, bg=SELECTED, fg=TEXT, relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        self.script_approval = ttk.Combobox(script, state="readonly", width=22)
        self.script_approval.pack(side="left", padx=6)
        self.script_approval.configure(postcommand=self._refresh_script_approvals)
        self._refresh_script_approvals()
        tk.Button(script, text="Draft after approval", command=self._run_script_draft, bg=MINT, fg="#062117", relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        voice = tk.Frame(form, bg=CARD)
        voice.pack(fill="x", padx=12, pady=(0, 12))
        tk.Label(voice, text="Bharadwaj voice", bg=CARD, fg=MUTED).pack(side="left")
        tk.Button(voice, text="Review script", command=self._review_voice_script, bg=SELECTED, fg=TEXT,
                  relief="flat", padx=8, pady=5).pack(side="left", padx=6)
        tk.Button(voice, text="Request voice cost", command=self._request_voice_draft, bg=SELECTED, fg=TEXT,
                  relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        self.voice_approval = ttk.Combobox(voice, state="readonly", width=22)
        self.voice_approval.pack(side="left", padx=6)
        self.voice_approval.configure(postcommand=self._refresh_voice_approvals)
        self._refresh_voice_approvals()
        tk.Button(voice, text="Narrate after approval", command=self._run_voice_draft, bg=MINT, fg="#062117",
                  relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        self.ep_msg = tk.StringVar(value="A queued run stops at the contact sheet until you approve the visuals.")
        tk.Label(parent, textvariable=self.ep_msg, bg=BG, fg=MUTED, font=("DejaVu Sans", 10)).pack(anchor="w", pady=8)
        episodes = self._episode_ids()
        if not episodes:
            tk.Label(parent, text="No episode yet. Queue one from the topic above.", bg=BG, fg=TEXT, font=("DejaVu Sans", 13)).pack(anchor="w", pady=12)
            return
        for episode_id in episodes:
            self._episode_card(parent, episode_id)

    def _episode_ids(self) -> list[str]:
        root = self.studio.settings.data_dir / "episodes"
        if not root.is_dir():
            return []
        return sorted(path.name for path in root.iterdir() if (path / "episode.json").is_file())

    def _page_inputs(self, parent) -> None:
        """Local input and output register; unsupported work is never shown as passed."""
        parent = self._scrollable(parent)
        tk.Label(parent, text="Import → inspect → validate → process → verify output",
                 bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(0, 4))
        tk.Label(parent, text="Imported originals remain untouched. Only registered and validated artifacts appear below.",
                 bg=BG, fg=MUTED, wraplength=900, justify="left").pack(anchor="w", pady=(0, 13))
        controls = self._card(parent)
        controls.pack(fill="x", pady=(0, 11))
        line = tk.Frame(controls, bg=CARD)
        line.pack(fill="x", padx=12, pady=11)
        tk.Label(line, text="PROJECT", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        projects = self._episode_ids()
        self.io_project = ttk.Combobox(line, state="readonly", width=24,
                                       values=["All inputs", *projects])
        self.io_project.set(self._selected_project if self._selected_project in projects else "All inputs")
        self.io_project.pack(side="left", padx=(8, 18))
        self.io_project.bind("<<ComboboxSelected>>", lambda _event: self._refresh_input_workspace())
        tk.Button(line, text="+ Import files", command=self._import_input_files,
                  bg=MINT, fg="#10200c", relief="flat", padx=12, pady=6).pack(side="left", padx=(0, 8))
        tk.Button(line, text="Cancel remaining", command=self._cancel_input_import,
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=6).pack(side="left", padx=(0, 8))
        tk.Button(line, text="Refresh", command=self._refresh_input_workspace,
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=6).pack(side="left")
        self.io_status = tk.StringVar(value="Select a project or import local files. No paid provider call is made.")
        tk.Label(controls, textvariable=self.io_status, bg=CARD, fg=GOLD,
                 wraplength=840, justify="left").pack(anchor="w", padx=12, pady=(0, 10))

        inputs = self._card(parent)
        inputs.pack(fill="x", pady=(0, 11))
        tk.Label(inputs, text="INPUTS  ·  imported files and actual validation status", bg=CARD,
                 fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 8))
        columns = ("name", "type", "size", "status", "validation")
        self.input_tree = ttk.Treeview(inputs, columns=columns, show="headings", height=7)
        for name, width in zip(columns, (310, 125, 95, 135, 140)):
            self.input_tree.heading(name, text=name.title())
            self.input_tree.column(name, width=width, anchor="w")
        self.input_tree.pack(fill="x", padx=12)
        self.input_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_input_detail())
        actions = tk.Frame(inputs, bg=CARD)
        actions.pack(anchor="w", padx=12, pady=8)
        tk.Button(actions, text="Validate / full decode", command=self._inspect_selected_input,
                  bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=(0, 8))
        tk.Button(actions, text="Open imported copy", command=lambda: self._open_registered_file("input"),
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left")
        self.input_detail = tk.Text(inputs, height=7, bg=ENTRY, fg=TEXT, insertbackground=TEXT,
                                    relief="flat", wrap="word", font=("Consolas", 9))
        self.input_detail.pack(fill="x", padx=12, pady=(0, 12))
        self.input_detail.insert("1.0", "Select an input to see checks and metadata.")
        self.input_detail.configure(state="disabled")

        tasks = self._card(parent)
        tasks.pack(fill="x", pady=(0, 11))
        tk.Label(tasks, text="VALIDATION TASKS  ·  local inspection with persisted audit trail",
                 bg=CARD, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 8))
        task_actions = tk.Frame(tasks, bg=CARD)
        task_actions.pack(anchor="w", padx=12, pady=(0, 8))
        self.inspection_request = tk.StringVar(value="Inspect selected files")
        tk.Entry(task_actions, textvariable=self.inspection_request, width=37, bg=ENTRY, fg=TEXT,
                 insertbackground=TEXT, relief="flat").pack(side="left", padx=(0, 8), ipady=6)
        tk.Button(task_actions, text="Preview plan", command=self._preview_input_inspection,
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=(0, 8))
        tk.Button(task_actions, text="Run supported task", command=self._queue_input_inspection,
                  bg=MINT, fg="#10200c", relief="flat", padx=10, pady=5).pack(side="left", padx=(0, 8))
        tk.Button(task_actions, text="View task details", command=self._show_task_detail,
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left")
        self.task_tree = ttk.Treeview(tasks, columns=("id", "request", "state", "updated"),
                                      show="headings", height=5)
        for name, width in (("id", 110), ("request", 420), ("state", 180), ("updated", 180)):
            self.task_tree.heading(name, text=name.title())
            self.task_tree.column(name, width=width, anchor="w")
        self.task_tree.pack(fill="x", padx=12, pady=(0, 8))
        self.task_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_task_detail())
        self.task_detail = tk.Text(tasks, height=5, bg=ENTRY, fg=TEXT, insertbackground=TEXT,
                                   relief="flat", wrap="word", font=("Consolas", 9))
        self.task_detail.pack(fill="x", padx=12, pady=(0, 12))
        self.task_detail.insert("1.0", "Select a task to inspect its plan, validation, and event history.")
        self.task_detail.configure(state="disabled")

        outputs = self._card(parent)
        outputs.pack(fill="x", pady=(0, 11))
        tk.Label(outputs, text="OUTPUTS  ·  recorded artifacts only", bg=CARD,
                 fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 8))
        out_columns = ("name", "kind", "version", "validation", "qc", "approval")
        self.output_tree = ttk.Treeview(outputs, columns=out_columns, show="headings", height=6)
        for name, width in zip(out_columns, (300, 105, 70, 110, 110, 110)):
            self.output_tree.heading(name, text=name.title())
            self.output_tree.column(name, width=width, anchor="w")
        self.output_tree.pack(fill="x", padx=12)
        self.output_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_output_detail())
        tk.Button(outputs, text="Open artifact", command=lambda: self._open_registered_file("output"),
                  bg=ENTRY, fg=TEXT, relief="flat", padx=10, pady=5).pack(anchor="w", padx=12, pady=8)
        self.output_detail = tk.Text(outputs, height=5, bg=ENTRY, fg=TEXT, insertbackground=TEXT,
                                     relief="flat", wrap="word", font=("Consolas", 9))
        self.output_detail.pack(fill="x", padx=12, pady=(0, 12))
        self.output_detail.insert("1.0", "No artifact is complete until its output contract and QC pass.")
        self.output_detail.configure(state="disabled")

        tk.Label(parent, text="PDF extraction, Office formats, browser capture, microphone input and cloud imports are unavailable in this build unless a validated adapter is installed.",
                 bg=BG, fg=MUTED, wraplength=900, justify="left").pack(anchor="w", pady=(2, 10))
        self._refresh_input_workspace()

    def _io_project_id(self) -> str | None:
        selected = self.io_project.get() if hasattr(self, "io_project") else ""
        return selected if selected in self._episode_ids() else None

    def _refresh_input_workspace(self) -> None:
        if self.page.get() != "inputs" or not hasattr(self, "input_tree"):
            return
        from tmi.input_manager import list_inputs
        from tmi.output_manager import list_outputs
        from tmi.universal_tasks import task_snapshot

        project_id = self._io_project_id()
        self.input_records = {str(item["id"]): item for item in list_inputs(self.studio, project_id)}
        self.output_records = {str(item["output_id"]): item for item in list_outputs(self.studio, project_id)} if project_id else {}
        self.task_records = {str(item["id"]): item for item in task_snapshot(self.studio, project_id)} if project_id else {}
        selected_inputs = self.input_tree.selection()
        selected_task = self.task_tree.selection()
        self.input_tree.delete(*self.input_tree.get_children())
        for item in self.input_records.values():
            validation = item.get("validation") or {}
            status = validation.get("status", "SKIPPED") if isinstance(validation, dict) else "SKIPPED"
            self.input_tree.insert("", "end", iid=item["id"], values=(
                item.get("original_name", ""), item.get("detected_type", "unknown"),
                f"{int(item.get('size_bytes', 0)) / 1048576:.2f} MB",
                item.get("processing_status", "unknown"), status,
            ))
        self.input_tree.selection_set([value for value in selected_inputs if self.input_tree.exists(value)])
        self.output_tree.delete(*self.output_tree.get_children())
        for item in self.output_records.values():
            self.output_tree.insert("", "end", iid=item["output_id"], values=(
                item.get("logical_name", item.get("filename", "")), item.get("kind", ""),
                item.get("version", ""), item.get("validation_status", "SKIPPED"),
                item.get("qc_status", "PENDING"), item.get("approval_status", "PENDING"),
            ))
        self.task_tree.delete(*self.task_tree.get_children())
        for item in self.task_records.values():
            spec = item.get("spec") or {}
            self.task_tree.insert("", "end", iid=item["id"], values=(
                item["id"], spec.get("user_request", ""), item["status"], item.get("updated_at", "")))
        existing = [value for value in selected_task if self.task_tree.exists(value)]
        self.task_tree.selection_set(existing)
        if existing:
            self._show_task_detail()

    def _queue_input_inspection(self) -> None:
        project_id = self._io_project_id()
        selected = list(self.input_tree.selection())
        from tmi.task_orchestrator import submit_instruction

        try:
            result = submit_instruction(self.studio, self.inspection_request.get(),
                                        project_id=project_id, input_ids=selected)
        except Exception as exc:
            self.io_status.set(f"Could not queue inspection: {exc}")
            return
        if result["status"] != "QUEUED":
            self.io_status.set(f"{result['status']}: {result['reason']}")
            self._set_io_detail(self.task_detail, result)
            return
        self.io_status.set(f"Inspection task {result['task_id']} queued as background job {result['job_id']}.")
        self._refresh_input_workspace()
        if self.task_tree.exists(result["task_id"]):
            self.task_tree.selection_set(result["task_id"])
            self._show_task_detail()

    def _preview_input_inspection(self) -> None:
        from tmi.task_orchestrator import plan_instruction

        try:
            plan = plan_instruction(self.studio, self.inspection_request.get(),
                                    project_id=self._io_project_id(),
                                    input_ids=list(self.input_tree.selection()))
        except ValueError as exc:
            self.io_status.set(str(exc))
            return
        self.io_status.set(f"{plan['status']}: {plan['reason']}")
        self._set_io_detail(self.task_detail, plan)

    def _show_task_detail(self) -> None:
        selected = self.task_tree.selection()
        if not selected:
            return
        task_id = selected[0]
        task = self.studio.db.universal_task(task_id)
        if not task:
            return
        task["events"] = self.studio.db.universal_task_events(task_id)
        if task.get("latest_validation_id"):
            task["latest_validation"] = self.studio.db.universal_validation(task["latest_validation_id"])
        self._set_io_detail(self.task_detail, task)

    def _set_io_detail(self, widget: tk.Text, record: dict) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", json.dumps(record, ensure_ascii=False, indent=2, default=str))
        widget.configure(state="disabled")

    def _show_input_detail(self) -> None:
        selected = self.input_tree.selection()
        if selected:
            self._set_io_detail(self.input_detail, self.input_records.get(selected[0], {}))

    def _show_output_detail(self) -> None:
        selected = self.output_tree.selection()
        if selected:
            self._set_io_detail(self.output_detail, self.output_records.get(selected[0], {}))

    def _import_input_files(self) -> None:
        if self._input_busy:
            self.io_status.set("An import is already running. Wait or cancel remaining files.")
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Import local files")
        if not paths:
            return
        project_id = self._io_project_id()
        self._input_cancel.clear()
        self._input_busy = True
        self.io_status.set(f"Importing {len(paths)} file(s); each will be inspected before it appears as valid.")

        def worker() -> None:
            from tmi.input_manager import import_input
            imported = failed = 0
            for index, path in enumerate(paths, 1):
                if self._input_cancel.is_set():
                    break
                try:
                    record = import_input(self.studio, Path(path), project_id=project_id)
                except Exception as exc:
                    failed += 1
                    self._input_results.put(("progress", f"{index}/{len(paths)}: {Path(path).name} failed: {exc}"))
                else:
                    imported += 1
                    self._input_results.put(("progress", f"{index}/{len(paths)}: {record['original_name']} imported; validation {record.get('validation', {}).get('status', 'SKIPPED')}."))
            stopped = self._input_cancel.is_set()
            self._input_results.put(("done", f"Imported {imported}, failed {failed}, "
                                      f"{'remaining cancelled' if stopped else 'batch complete'}."))

        threading.Thread(target=worker, daemon=True, name="tmi-input-import").start()

    def _cancel_input_import(self) -> None:
        if self._input_busy:
            self._input_cancel.set()
            self.io_status.set("Cancelling remaining files after the current copy finishes.")

    def _inspect_selected_input(self) -> None:
        selected = self.input_tree.selection()
        if not selected:
            self.io_status.set("Select an imported input first.")
            return
        if self._input_busy:
            self.io_status.set("Wait for the current input operation to finish.")
            return
        input_id = selected[0]
        project_id = self._io_project_id()
        self._input_busy = True
        self.io_status.set("Validating the selected file. Media full decode may take several minutes.")

        def worker() -> None:
            from tmi.input_manager import inspect_input
            try:
                record = inspect_input(self.studio, input_id, project_id=project_id, full_decode=True)
            except Exception as exc:
                message = f"Inspection failed: {exc}"
            else:
                message = f"{record['original_name']}: {record.get('validation', {}).get('status', 'SKIPPED')}"
            self._input_results.put(("done", message))

        threading.Thread(target=worker, daemon=True, name="tmi-input-validation").start()

    def _open_registered_file(self, kind: str) -> None:
        tree = self.input_tree if kind == "input" else self.output_tree
        records = self.input_records if kind == "input" else self.output_records
        selected = tree.selection()
        if not selected:
            self.io_status.set("Select a file first.")
            return
        path = Path(records[selected[0]].get("path", "")).resolve()
        if not path.is_file() or not path.is_relative_to(self.studio.settings.data_dir.resolve()):
            self.io_status.set("The registered file is missing or outside the local profile.")
            return
        try:
            if os.name == "nt":
                os.startfile(str(path))
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            self.io_status.set(f"Could not open file: {exc}")

    def _page_sources(self, parent) -> None:
        """Review retrieved leads and record evidence without editing JSON by hand."""
        from pipeline.core.models import EvidenceLabel
        from tmi.util import now, read_json, write_json

        parent = self._scrollable(parent)
        episodes = self._episode_ids()
        if not episodes:
            tk.Label(parent, text="Create a project and run research first.", bg=BG, fg=MUTED).pack(anchor="w")
            return
        toolbar = self._card(parent)
        toolbar.pack(fill="x")
        tk.Label(toolbar, text="Episode", bg=CARD, fg=MUTED).pack(side="left", padx=14, pady=12)
        chosen = tk.StringVar(value=getattr(self, "_source_episode", episodes[0]))
        if chosen.get() not in episodes:
            chosen.set(episodes[0])
        picker = ttk.Combobox(toolbar, textvariable=chosen, values=episodes, state="readonly", width=32)
        picker.pack(side="left", padx=8)
        picker.bind("<<ComboboxSelected>>", lambda _event: (setattr(self, "_source_episode", chosen.get()), self.show("sources")))
        self.source_msg = tk.StringVar(value="Open each source, record a passage, then add labeled claims and approve the review.")
        tk.Label(parent, textvariable=self.source_msg, bg=BG, fg=MUTED, wraplength=900, justify="left").pack(anchor="w", pady=10)
        root = episode_paths(self.studio.settings.data_dir, chosen.get())["root"]
        path = root / "owner_input.json"
        owner = read_json(path, default=None)

        def create_template() -> None:
            from tmi.live_script import prepare_source_review_template

            try:
                prepare_source_review_template(self.studio, chosen.get())
                self._source_episode = chosen.get()
                self.show("sources")
            except Exception as exc:
                self.source_msg.set(self.studio.log(str(exc)))

        tk.Button(toolbar, text="Import search leads", command=create_template, bg=SELECTED, fg=TEXT, relief="flat", padx=10).pack(side="left", padx=8)
        def start_manual() -> None:
            if path.exists():
                self.source_msg.set("Source review already exists for this episode.")
                return
            write_json(path, {"title": chosen.get(), "sources": [], "claims": [],
                              "script_sections": [], "scenes": [], "licence_ids": [], "discovered_count": 0})
            self._source_episode = chosen.get()
            self.show("sources")
        tk.Button(toolbar, text="Start manual review", command=start_manual, bg=SELECTED, fg=TEXT, relief="flat", padx=10).pack(side="left", padx=8)
        if owner is None:
            tk.Label(parent, text="No reviewed source file yet. Run live research, then import its leads here.", bg=BG, fg=TEXT).pack(anchor="w", pady=8)
            return

        source_card = self._card(parent)
        source_card.pack(fill="x", pady=7)
        tk.Label(source_card, text="Sources", bg=CARD, fg=TEXT, font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 4))
        tk.Label(source_card, text="A search snippet is a lead. Read the original page and paste a relevant passage.", bg=CARD, fg=MUTED).pack(anchor="w", padx=14)
        source_rows = []

        def source_editor(item: dict) -> None:
            frame = tk.Frame(source_card, bg=CARD, highlightbackground=LINE, highlightthickness=1)
            frame.pack(fill="x", padx=14, pady=7)
            fields = {key: tk.StringVar(value=str(item.get(key) or "")) for key in ("source_id", "title", "organisation", "url", "source_type")}
            for key, label in (("source_id", "Source ID"), ("title", "Title"), ("organisation", "Organisation"), ("url", "Source URL")):
                line = tk.Frame(frame, bg=CARD)
                line.pack(fill="x", padx=10, pady=2)
                tk.Label(line, text=label, bg=CARD, fg=MUTED, width=16, anchor="w").pack(side="left")
                tk.Entry(line, textvariable=fields[key], bg=ENTRY, fg=TEXT, relief="flat", width=86).pack(side="left", fill="x", expand=True, ipady=3)
            def open_source() -> None:
                import webbrowser

                url = fields["url"].get().strip()
                if url.startswith(("https://", "http://")):
                    webbrowser.open(url)
                else:
                    self.source_msg.set("Enter an HTTP(S) source URL before opening it.")
            tk.Button(frame, text="Open original source", command=open_source, bg=SELECTED, fg=TEXT, relief="flat").pack(anchor="w", padx=10, pady=3)
            tk.Label(frame, text="Exact passage from source", bg=CARD, fg=MUTED).pack(anchor="w", padx=10)
            passage = tk.Text(frame, bg=ENTRY, fg=TEXT, height=3, relief="flat", wrap="word")
            passage.pack(fill="x", padx=10, pady=(2, 4))
            passage.insert("1.0", item.get("passage") or "")
            tk.Label(frame, text="Limitations / context", bg=CARD, fg=MUTED).pack(anchor="w", padx=10)
            limitations = tk.Text(frame, bg=ENTRY, fg=TEXT, height=2, relief="flat", wrap="word")
            limitations.pack(fill="x", padx=10, pady=(2, 4))
            limitations.insert("1.0", item.get("limitations") or "")
            flags = tk.Frame(frame, bg=CARD)
            flags.pack(anchor="w", padx=10, pady=(2, 8))
            retrieved = tk.BooleanVar(value=bool(item.get("retrieved")))
            reviewed = tk.BooleanVar(value=bool(item.get("reviewed")))
            verified = tk.BooleanVar(value=bool(item.get("verified")))
            for label, var in (("Original opened", retrieved), ("Passage reviewed", reviewed), ("Source independently verified", verified)):
                tk.Checkbutton(flags, text=label, variable=var, bg=CARD, fg=TEXT, activebackground=CARD,
                               selectcolor=ENTRY).pack(side="left", padx=(0, 18))
            source_rows.append((fields, passage, limitations, retrieved, reviewed, verified, item))

        for item in owner.get("sources") or []:
            source_editor(item)
        tk.Button(source_card, text="Add source", command=lambda: source_editor({"source_id": f"source-{len(source_rows)+1:03d}", "source_type": "web"}),
                  bg=SELECTED, fg=TEXT, relief="flat", padx=10).pack(anchor="w", padx=14, pady=(2, 12))

        claim_card = self._card(parent)
        claim_card.pack(fill="x", pady=7)
        tk.Label(claim_card, text="Evidence claims", bg=CARD, fg=TEXT, font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 4))
        tk.Label(claim_card, text="Use source IDs above. Label each claim; never invent dialogue or quotations.", bg=CARD, fg=MUTED).pack(anchor="w", padx=14)
        claim_rows = []

        def claim_editor(item: dict) -> None:
            frame = tk.Frame(claim_card, bg=CARD, highlightbackground=LINE, highlightthickness=1)
            frame.pack(fill="x", padx=14, pady=7)
            fields = {key: tk.StringVar(value=str(item.get(key) or "")) for key in ("claim_id", "text", "limitations")}
            label = tk.StringVar(value=item.get("label") or EvidenceLabel.UNCONFIRMED_CLAIM.value)
            source_ids = tk.StringVar(value=", ".join(item.get("source_ids") or []))
            for key, title in (("claim_id", "Claim ID"), ("text", "Claim text"), ("limitations", "Limitations")):
                line = tk.Frame(frame, bg=CARD)
                line.pack(fill="x", padx=10, pady=2)
                tk.Label(line, text=title, bg=CARD, fg=MUTED, width=16, anchor="w").pack(side="left")
                tk.Entry(line, textvariable=fields[key], bg=ENTRY, fg=TEXT, relief="flat", width=86).pack(side="left", fill="x", expand=True, ipady=3)
            controls = tk.Frame(frame, bg=CARD)
            controls.pack(fill="x", padx=10, pady=(2, 8))
            tk.Label(controls, text="Evidence label", bg=CARD, fg=MUTED).pack(side="left")
            ttk.Combobox(controls, textvariable=label, values=[entry.value for entry in EvidenceLabel], state="readonly", width=24).pack(side="left", padx=6)
            tk.Label(controls, text="Source IDs", bg=CARD, fg=MUTED).pack(side="left", padx=(12, 0))
            tk.Entry(controls, textvariable=source_ids, bg=ENTRY, fg=TEXT, relief="flat", width=26).pack(side="left", padx=6, ipady=3)
            resolved = tk.BooleanVar(value=bool(item.get("resolved")))
            tk.Checkbutton(controls, text="Evidence reviewed", variable=resolved, bg=CARD, fg=TEXT,
                           activebackground=CARD, selectcolor=ENTRY).pack(side="left", padx=10)
            claim_rows.append((fields, label, source_ids, resolved))

        for item in owner.get("claims") or []:
            claim_editor(item)
        tk.Button(claim_card, text="Add claim", command=lambda: claim_editor({"claim_id": f"claim-{len(claim_rows)+1:03d}"}),
                  bg=SELECTED, fg=TEXT, relief="flat", padx=10).pack(anchor="w", padx=14, pady=(2, 12))

        def save_review() -> bool:
            try:
                updated = dict(owner)
                updated["sources"] = [{
                    "source_id": fields["source_id"].get().strip(), "title": fields["title"].get().strip(),
                    "organisation": fields["organisation"].get().strip(), "url": fields["url"].get().strip(),
                    "accessed_at": original.get("accessed_at") or now(),
                    "source_type": fields["source_type"].get().strip() or "web",
                    "passage": passage.get("1.0", "end").strip(), "limitations": limits.get("1.0", "end").strip(),
                    "retrieved": retrieved.get(), "reviewed": reviewed.get(), "verified": verified.get(),
                } for fields, passage, limits, retrieved, reviewed, verified, original in source_rows]
                updated["claims"] = [{
                    "claim_id": fields["claim_id"].get().strip(), "text": fields["text"].get().strip(),
                    "label": label.get(), "source_ids": [part.strip() for part in sources.get().split(",") if part.strip()],
                    "limitations": fields["limitations"].get().strip(), "resolved": resolved.get(),
                } for fields, label, sources, resolved in claim_rows]
                previous = read_json(path, default={}) or {}
                if previous != updated:
                    approval = self.studio.gate.content_granted(chosen.get(), "research")
                    if approval:
                        self.studio.db.set_approval_status(approval["id"], "pending")
                write_json(path, updated)
                self.source_msg.set(f"Saved {len(updated['sources'])} sources and {len(updated['claims'])} claims. Review approval is required before paid scripting.")
                return True
            except Exception as exc:
                self.source_msg.set(self.studio.log(str(exc)))
                return False

        def approve_review() -> None:
            from tmi.live_script import grant_source_review, validate_source_review

            if not save_review():
                return
            try:
                result = validate_source_review(self.studio, chosen.get())
                if not messagebox.askyesno("Approve research", f"Confirm you opened and reviewed {result['source_count']} sources and {result['claim_count']} claims?", parent=self.root):
                    return
                grant_source_review(self.studio, chosen.get())
                self.source_msg.set("Research review approved. You can request a paid script draft on the Episode board.")
            except Exception as exc:
                self.source_msg.set(self.studio.log(str(exc)))

        actions = tk.Frame(parent, bg=BG)
        actions.pack(fill="x", pady=8)
        tk.Button(actions, text="Save source review", command=save_review, bg=SELECTED, fg=TEXT, relief="flat", padx=12, pady=8).pack(side="left")
        tk.Button(actions, text="Approve reviewed research", command=approve_review, bg=MINT, fg="#062117", relief="flat", padx=12, pady=8).pack(side="left", padx=8)

    def _page_editor(self, parent) -> None:
        from tmi.timeline import TimelineClip, TimelineProject
        from tmi.util import read_json

        episodes = self._episode_ids()
        if not episodes:
            tk.Label(parent, text="Create an episode before opening its timeline.", bg=BG, fg=MUTED).pack(anchor="w")
            return
        header = self._card(parent)
        header.pack(fill="x", pady=(0, 12))
        tk.Label(header, text="Episode", bg=CARD, fg=TEXT).pack(side="left", padx=14, pady=12)
        picker = ttk.Combobox(header, values=episodes, state="readonly", width=34)
        picker.pack(side="left", padx=8)
        picker.set(episodes[0])
        self.editor_message = tk.StringVar(value="Choose an episode with imported media. Edits save as a draft for review.")
        tk.Label(parent, textvariable=self.editor_message, bg=BG, fg=MUTED).pack(anchor="w", pady=(0, 10))
        canvas_card = self._card(parent)
        canvas_card.pack(fill="both", expand=True)
        tk.Label(canvas_card, text="CANVAS PREVIEW  ·  16:9", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        preview = tk.Canvas(canvas_card, bg="#111715", highlightthickness=0, height=280)
        preview.pack(fill="x", padx=14)
        preview.create_text(420, 140, text="Select a clip in the timeline", fill="#e9f2e8", font=("Segoe UI", 18))
        tk.Label(canvas_card, text="TIMELINE", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(16, 6))
        timeline = tk.Canvas(canvas_card, bg=ENTRY, height=118, highlightthickness=0)
        timeline.pack(fill="x", padx=14)
        controls = tk.Frame(canvas_card, bg=CARD)
        controls.pack(fill="x", padx=14, pady=14)
        tk.Label(controls, text="Duration (s)", bg=CARD, fg=MUTED).pack(side="left")
        duration = tk.Entry(controls, bg=ENTRY, fg=TEXT, width=8, relief="flat")
        duration.pack(side="left", padx=8)
        state = {"project": None, "index": 0, "root": None}

        def redraw() -> None:
            project = state["project"]
            timeline.delete("all")
            if not project:
                return
            width = max(640, timeline.winfo_width())
            scale = (width - 24) / max(project.duration_s, 1)
            x = 12
            for index, clip in enumerate(project.clips):
                end = x + max(38, clip.duration_s * scale)
                color = MINT if index == state["index"] else "#cbd8c5"
                timeline.create_rectangle(x, 18, end - 3, 96, fill=color, outline=LINE, tags=(f"clip{index}",))
                timeline.create_text(x + 8, 36, text=clip.scene_id, anchor="w", fill=TEXT, font=("Segoe UI", 9, "bold"), tags=(f"clip{index}",))
                timeline.create_text(x + 8, 72, text=f"{clip.duration_s:.1f}s", anchor="w", fill=TEXT, tags=(f"clip{index}",))
                x = end
            timeline.configure(scrollregion=(0, 0, x + 10, 118))
            clip = project.clips[state["index"]]
            duration.delete(0, "end")
            duration.insert(0, str(clip.duration_s))
            preview.delete("all")
            preview.create_rectangle(0, 0, max(1000, preview.winfo_width()), 280, fill="#111715", outline="")
            try:
                picture = Image.open(state["root"] / clip.asset).convert("RGB")
                picture.thumbnail((480, 250))
                frame = ImageTk.PhotoImage(picture)
                self.images.append(frame)
                preview.create_image(max(510, preview.winfo_width() - picture.width - 20), 15, image=frame, anchor="nw")
            except Exception:
                pass
            preview.create_text(20, 24, text=clip.scene_id, anchor="nw", fill=MINT, font=("Segoe UI", 14, "bold"))
            preview.create_text(20, 68, text=Path(clip.asset).name, anchor="nw", fill="white", font=("Segoe UI", 16))
            preview.create_text(20, 105, text=f"{clip.asset_type}  ·  source {clip.source_id}  ·  licence {clip.licence_id}", anchor="nw", fill="#b2c3b7", font=("Segoe UI", 10))

        def load() -> None:
            root = episode_paths(self.studio.settings.data_dir, picker.get())["root"]
            draft = root / "timeline_draft.json"
            try:
                if draft.is_file():
                    project = TimelineProject.load(draft, root)
                else:
                    manifest = read_json(root / "production_manifest.json", default={}) or {}
                    scene_doc = read_json(root / "scenes.json", default={}) or {}
                    durations = {item.get("scene_id", item.get("id")): item.get("duration_s", 6) for item in scene_doc.get("scenes", [])}
                    clips = [TimelineClip(scene_id=row["scene_id"], asset=row["image"], duration_s=float(row.get("duration_s") or durations.get(row["scene_id"], 6)), source_id=row["source_id"], licence_id=row["licence_id"], asset_type=row["asset_type"]) for row in manifest.get("shots", [])]
                    if not clips:
                        raise ValueError("Import media and create production_manifest.json before editing.")
                    project = TimelineProject(picker.get(), "16:9", clips)
                    project.validate(root)
                state.update(project=project, root=root, index=0)
                self.editor_message.set(f"{len(project.clips)} clips · revision {project.revision} · draft only")
                redraw()
            except Exception as exc:
                self.editor_message.set(str(exc))

        def select(event) -> None:
            tags = timeline.gettags("current")
            for tag in tags:
                if tag.startswith("clip"):
                    state["index"] = int(tag[4:])
                    redraw()
                    break

        def move(offset: int) -> None:
            project = state["project"]
            if not project:
                return
            index = state["index"]
            target = index + offset
            if 0 <= target < len(project.clips):
                project.move_clip(project.clips[index].scene_id, target)
                state["index"] = target
                redraw()

        def save() -> None:
            project = state["project"]
            if not project:
                return
            try:
                project.trim_clip(project.clips[state["index"]].scene_id, float(duration.get()))
                project.save(state["root"] / "timeline_draft.json", state["root"])
                self.editor_message.set(f"Saved revision {project.revision} for review. Approved render inputs were not changed.")
                redraw()
            except Exception as exc:
                self.editor_message.set(str(exc))

        def apply_draft() -> None:
            if not state["project"]:
                self.editor_message.set("Open and save a timeline draft first.")
                return
            if not messagebox.askyesno(
                "Apply timeline edits",
                "Apply the saved draft to render inputs? Scene, asset, voice and render approvals must be reviewed again.",
                parent=self.root,
            ):
                return
            try:
                from tmi.timeline import apply_timeline_draft

                result = apply_timeline_draft(self.studio, picker.get())
                self.editor_message.set(
                    f"Applied revision {result['revision']} to render inputs. Review the changed content approvals before rendering."
                )
            except Exception as exc:
                self.editor_message.set(self.studio.log(str(exc)))

        timeline.bind("<Button-1>", select)
        picker.bind("<<ComboboxSelected>>", lambda _event: load())
        tk.Button(header, text="Open timeline", command=load, bg=MINT, fg=TEXT, relief="flat").pack(side="left", padx=8)
        for label, action in (("← Move", lambda: move(-1)), ("Move →", lambda: move(1)), ("Save draft", save), ("Apply to render inputs", apply_draft)):
            tk.Button(controls, text=label, command=action, bg=SELECTED, fg=TEXT, relief="flat", padx=10).pack(side="left", padx=5)
        load()

    def _episode_card(self, parent, episode_id: str) -> None:
        from tmi.util import read_json

        record = read_json(episode_paths(self.studio.settings.data_dir, episode_id)["episode"]) or {}
        card = self._card(parent)
        card.pack(fill="x", pady=6)
        title = f"{record.get('topic', episode_id)}   ·   {'Archived' if record.get('archived') else 'Active'}   ·   publish_ready {record.get('publish_ready')}"
        tk.Label(card, text=title, bg=CARD, fg=TEXT, font=("DejaVu Sans", 12, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x", padx=14, pady=(0, 7))
        for label, action in (("Open", lambda i=episode_id: self._open_project(i)),
                              ("Duplicate", lambda i=episode_id: self._duplicate_project(i)),
                              ("Restore" if record.get("archived") else "Archive",
                               lambda i=episode_id, a=not bool(record.get("archived")): self._archive_project(i, a)),
                              ("Export ZIP", lambda i=episode_id: self._export_project(i))):
            tk.Button(actions, text=label, command=action, bg=SELECTED, fg=TEXT,
                      relief="flat", padx=8, pady=4).pack(side="left", padx=(0, 5))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        stages = record.get("stages") or {}
        order = ["research", "script", "scenes", "voice", "visuals", "approval", "music", "render", "shorts", "thumbnails", "metadata", "package", "qc"]
        if not stages:
            tk.Label(row, text="No stages recorded yet.", bg=CARD, fg=MUTED).pack(side="left")
            return
        for name in order:
            info = stages.get(name)
            if not info:
                continue
            status = info.get("status", "")
            color = MINT if status == "done" else GOLD if status in ("pending", "running") else DANGER
            pill = tk.Label(row, text=f"{name}\n{status}", bg=color, fg="#102117", font=("DejaVu Sans", 8, "bold"), padx=8, pady=4)
            pill.pack(side="left", padx=3)

    def _duplicate_project(self, episode_id: str) -> None:
        from tmi.project_management import duplicate_episode

        new_id = simpledialog.askstring("Duplicate project", "New project ID", parent=self.root)
        if not new_id:
            return
        self.ep_msg.set(f"Duplicating {episode_id} in the background…")
        def run() -> None:
            try:
                result = duplicate_episode(self.studio, episode_id, new_id)
                self._project_results.put(("Duplicate project", True,
                    f"Duplicated project as {result['episode_id']}. Review its sources and assets before production."))
            except Exception as exc:
                self._project_results.put(("Duplicate project", False, str(exc)))
        threading.Thread(target=run, daemon=True).start()

    def _archive_project(self, episode_id: str, archived: bool) -> None:
        from tmi.project_management import set_episode_archived

        verb = "archive" if archived else "restore"
        if archived and not messagebox.askyesno("Archive project", f"Archive {episode_id}? Its files will remain available.", parent=self.root):
            return
        try:
            set_episode_archived(self.studio, episode_id, archived)
            self.show("episodes")
            self.ep_msg.set(f"Project {episode_id} {verb}d.")
        except Exception as exc:
            messagebox.showerror(f"Cannot {verb} project", str(exc), parent=self.root)

    def _export_project(self, episode_id: str) -> None:
        from tmi.project_management import export_episode

        destination = filedialog.asksaveasfilename(parent=self.root,
                                                    initialfile=f"{episode_id}.zip",
                                                    defaultextension=".zip",
                                                    filetypes=[("ZIP archive", "*.zip")])
        if not destination:
            return
        self.ep_msg.set(f"Exporting {episode_id} in the background…")
        def run() -> None:
            try:
                result = export_episode(self.studio, episode_id, Path(destination))
                self._project_results.put(("Export project", True, f"Exported {result['path']}."))
            except Exception as exc:
                self._project_results.put(("Export project", False, str(exc)))
        threading.Thread(target=run, daemon=True).start()

    def _queue_episode(self) -> None:
        episode_id = self.ep_id.get().strip() or "jagannath-temple"
        topic = self.topic.get().strip() or "Jagannath Temple, Puri"
        job_id = self.studio.enqueue_episode(episode_id, topic=topic, approve_visuals=False, mode="mock")
        self.ep_msg.set(f"Queued {job_id}. Chat stays available while this runs.")
        self.root.after(800, lambda: self.show("episodes"))

    def _create_project(self) -> None:
        from tmi.errors import NotFound
        from tmi.pipeline import create_episode, load_episode

        episode_id, topic = self.ep_id.get().strip(), self.topic.get().strip()
        if not episode_id or not topic:
            self.ep_msg.set("Enter an episode ID and topic first.")
            return
        try:
            try:
                record = load_episode(self.studio, episode_id)
            except NotFound:
                create_episode(self.studio, episode_id, topic)
                self.ep_msg.set(f"Created project {episode_id}. Run research or open Source review next.")
            else:
                self.ep_msg.set(f"Project {record['id']} already exists for {record['topic']}.")
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _open_source_review(self) -> None:
        self._source_episode = self.ep_id.get().strip()
        self.show("sources")

    def _request_research(self) -> None:
        from tmi.pipeline import create_episode, load_episode

        episode_id, topic = self.ep_id.get().strip(), self.topic.get().strip()
        provider = self.research_provider.get()
        if not episode_id or not topic:
            self.ep_msg.set("Enter an episode ID and topic first.")
            return
        key = "TAVILY_API_KEY" if provider == "tavily" else "SERPER_API_KEY"
        if not self.studio.settings.key_set(key):
            self.ep_msg.set(f"Add {key} in Manage connections first.")
            return
        try:
            from tmi.errors import NotFound
            try:
                existing = load_episode(self.studio, episode_id)
            except NotFound:
                create_episode(self.studio, episode_id, topic)
            else:
                if existing["topic"] != topic:
                    raise ValueError("This episode ID already belongs to another topic.")
            amount = self.studio.settings.estimates[provider]
            row = self.studio.gate.request_spend(
                provider=provider, operation="search", amount_usd=amount,
                episode_id=episode_id,
                note="One source search; every result needs source review before scripting.",
            )
            self.ep_msg.set(f"Approval {row['id']} requested for one {provider} search (estimated ${amount:.2f}). Open Approvals to grant it.")
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _run_research(self) -> None:
        try:
            job_id = self.studio.enqueue_live_research(
                self.ep_id.get().strip(), topic=self.topic.get().strip(),
                provider=self.research_provider.get(), approval_id=self.research_approval.get().strip(),
            )
            self.ep_msg.set(f"Research job {job_id} queued. Results will need source review; no script or render starts automatically.")
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _refresh_research_approvals(self) -> None:
        grants = [row["id"] for row in self.studio.db.approvals(status="granted")
                  if row["kind"] == "spend" and row["operation"] == "search"
                  and row["episode_id"] == self.ep_id.get().strip()
                  and row["provider"] == self.research_provider.get()]
        self.research_approval.configure(values=grants)
        if self.research_approval.get() not in grants:
            self.research_approval.set(grants[0] if grants else "")

    def _refresh_script_approvals(self) -> None:
        grants = [row["id"] for row in self.studio.db.approvals(status="granted")
                  if row["kind"] == "spend" and row["operation"] == "script"
                  and row["episode_id"] == self.ep_id.get().strip()
                  and row["provider"] == self.script_provider.get()]
        self.script_approval.configure(values=grants)
        if self.script_approval.get() not in grants:
            self.script_approval.set(grants[0] if grants else "")

    def _request_script_draft(self) -> None:
        from tmi.live_script import request_script_draft

        try:
            result = request_script_draft(self.studio, self.ep_id.get().strip(), provider=self.script_provider.get())
            self.ep_msg.set(
                f"Draft cost estimate ${result['estimate_usd']:.2f} for one capped {result['model']} call. "
                f"Approval {result['approval_id']} is pending in Approvals. No request was sent."
            )
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _run_script_draft(self) -> None:
        try:
            job_id = self.studio.enqueue_script_draft(
                self.ep_id.get().strip(), provider=self.script_provider.get(),
                approval_id=self.script_approval.get().strip(),
            )
            self.ep_msg.set(f"Script draft job {job_id} queued. It will stop for editorial review; no narration or render starts.")
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _refresh_voice_approvals(self) -> None:
        grants = [row["id"] for row in self.studio.db.approvals(status="granted")
                  if row["kind"] == "spend" and row["operation"] == "tts"
                  and row["episode_id"] == self.ep_id.get().strip()
                  and row["provider"] == "elevenlabs"]
        self.voice_approval.configure(values=grants)
        if self.voice_approval.get() not in grants:
            self.voice_approval.set(grants[0] if grants else "")

    def _review_voice_script(self) -> None:
        from tmi.live_voice import approve_script_for_voice, promote_reviewed_script_draft

        episode_id = self.ep_id.get().strip()
        root = episode_paths(self.studio.settings.data_dir, episode_id)["root"]
        draft = root / "drafts" / "script" / "script_telugu.txt"
        existing = root / "script_telugu.txt"
        path = draft if draft.is_file() else existing
        if not path.is_file():
            self.ep_msg.set("No Telugu script draft is available for review yet.")
            return
        dialog = tk.Toplevel(self.root)
        dialog.title(f"Review spoken script · {episode_id}")
        dialog.geometry("820x650")
        dialog.configure(bg=CARD)
        dialog.transient(self.root)
        tk.Label(dialog, text="Read the entire Telugu script before approving narration.", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(14, 8))
        preview = tk.Text(dialog, bg=ENTRY, fg=TEXT, relief="flat", wrap="word", font=("Noto Sans Telugu", 12))
        preview.pack(fill="both", expand=True, padx=16, pady=8)
        preview.insert("1.0", path.read_text(encoding="utf-8"))
        preview.configure(state="disabled")

        def approve() -> None:
            try:
                result = (promote_reviewed_script_draft(self.studio, episode_id)
                          if path == draft else approve_script_for_voice(self.studio, episode_id))
                dialog.destroy()
                self.ep_msg.set(f"Reviewed script approved for Bharadwaj voice ({result['characters']} characters).")
            except Exception as exc:
                self.ep_msg.set(self.studio.log(str(exc)))

        tk.Button(dialog, text="I reviewed this script · approve for voice", command=approve,
                  bg=MINT, fg="#062117", relief="flat", padx=12, pady=8).pack(anchor="e", padx=16, pady=(0, 14))

    def _request_voice_draft(self) -> None:
        from tmi.live_voice import request_voice_draft

        try:
            result = request_voice_draft(self.studio, self.ep_id.get().strip())
            self.ep_msg.set(
                f"Voice authorization cap ${result['estimate_usd']:.2f} for {result['characters']} characters "
                f"(not a vendor quote). Approval {result['approval_id']} is pending; no API call was sent."
            )
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _run_voice_draft(self) -> None:
        try:
            job_id = self.studio.enqueue_voice_draft(
                self.ep_id.get().strip(), approval_id=self.voice_approval.get().strip())
            self.ep_msg.set(f"Voice job {job_id} queued. Audio and aligned subtitles will need review before rendering.")
        except Exception as exc:
            self.ep_msg.set(self.studio.log(str(exc)))

    def _approve_from_board(self) -> None:
        episode_id = self.ep_id.get().strip()
        row = self.studio.gate.grant_content(episode_id, "visuals", "Granted from the episode board.")
        job_id = self.studio.enqueue_episode(
            episode_id,
            topic=self.topic.get().strip() or "Jagannath Temple, Puri",
            approve_visuals=False,
            mode="mock",
        )
        self.ep_msg.set(f"Granted {row['id']} and queued the continue job {job_id}.")

    def _page_approvals(self, parent) -> None:
        parent = self._scrollable(parent)
        rows = self.studio.db.approvals()
        card = self._card(parent)
        card.pack(fill="x")
        tk.Label(card, text="Spend and content decisions", bg=CARD, fg=TEXT, font=("DejaVu Sans", 13, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        if not rows:
            tk.Label(card, text="Nothing is waiting. A mock run does not ask for money.", bg=CARD, fg=MUTED, font=("DejaVu Sans", 11)).pack(anchor="w", padx=14, pady=(0, 12))
        for row in rows[:8]:
            line = tk.Frame(card, bg=CARD)
            line.pack(fill="x", padx=14, pady=3)
            text = f"{row['status']}  {row['kind']}  {row['provider'] or row['stage'] or ''}  ${float(row['amount_usd'] or 0):.2f}"
            tk.Label(line, text=text, bg=CARD, fg=TEXT, font=("DejaVu Sans", 10)).pack(side="left")
            if row["status"] == "pending":
                tk.Button(line, text="Grant", command=lambda i=row["id"]: self._grant(i), bg=MINT, fg="#062117", relief="flat").pack(side="right")
                tk.Button(line, text="Deny", command=lambda i=row["id"]: self._deny(i), bg=DANGER, fg="white", relief="flat").pack(side="right", padx=6)
        tk.Label(card, text="Grant does not call an API by itself.", bg=CARD, fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w", padx=14, pady=(4, 12))
        self._show_contact(parent)

    def _grant(self, approval_id: str) -> None:
        self.studio.gate.grant(approval_id)
        self.show("approvals")

    def _deny(self, approval_id: str) -> None:
        self.studio.gate.deny(approval_id)
        self.show("approvals")

    def _show_contact(self, parent) -> None:
        sheet = None
        for episode_id in self._episode_ids():
            path = episode_paths(self.studio.settings.data_dir, episode_id)["contact"]
            if path.is_file():
                sheet = path
                break
        card = self._card(parent)
        card.pack(fill="both", expand=True, pady=12)
        tk.Label(card, text="Contact sheet", bg=CARD, fg=TEXT, font=("DejaVu Sans", 13, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        if not sheet:
            tk.Label(card, text="No contact sheet yet. Queue a mock run and this page will show the stills.", bg=CARD, fg=MUTED, font=("DejaVu Sans", 11)).pack(anchor="w", padx=14, pady=8)
            return
        image = Image.open(sheet)
        image.thumbnail((980, 420))
        photo = ImageTk.PhotoImage(image)
        self.images.append(photo)
        tk.Label(card, image=photo, bg=CARD).pack(anchor="w", padx=14, pady=(0, 12))

    def _page_costs(self, parent) -> None:
        rows = self.studio.db.ledger()
        card = self._card(parent)
        card.pack(fill="both", expand=True)
        spent = self.studio.db.spent_usd()
        tk.Label(
            card,
            text=(f"Recorded ₹{spent * self.studio.settings.inr_per_usd:.2f} "
                  f"of ₹{self.studio.settings.budget_inr:.2f}"),
            bg=CARD,
            fg=TEXT,
            font=("DejaVu Sans", 14, "bold"),
        ).pack(anchor="w", padx=14, pady=(12, 6))
        if not rows:
            tk.Label(card, text="No spend recorded. Mock lines appear after a run and they are $0.", bg=CARD, fg=MUTED, font=("DejaVu Sans", 11)).pack(anchor="w", padx=14)
            return
        columns = ("when", "provider", "operation", "usd", "mock", "note")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=16)
        for col, width in zip(columns, (180, 100, 110, 70, 60, 420)):
            tree.heading(col, text=col)
            tree.column(col, width=width, anchor="w")
        for row in rows:
            tree.insert(
                "",
                "end",
                values=(
                    row["ts"],
                    row["provider"],
                    row["operation"],
                    f"{float(row['actual_usd'] or 0):.4f}",
                    "yes" if row["mock"] else "no",
                    row["note"],
                ),
            )
        tree.pack(fill="both", expand=True, padx=12, pady=12)

    def _page_jobs(self, parent) -> None:
        card = self._card(parent)
        card.pack(fill="both", expand=True)
        rows = self.studio.db.jobs(100)
        columns = ("id", "lane", "kind", "status", "created", "error")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=22)
        for col, width in zip(columns, (210, 80, 110, 100, 180, 420)):
            tree.heading(col, text=col)
            tree.column(col, width=width, anchor="w")
        for row in rows:
            tree.insert("", "end", values=(row["id"], row["lane"], row["kind"], row["status"], row["created_at"], row["error"] or ""))
        tree.pack(fill="both", expand=True, padx=12, pady=12)

    def _page_assets(self, parent) -> None:
        from tmi.manifest_builder import ManifestBuilder
        from pipeline.scenes.stage import VISUAL_CLASSES

        parent = self._scrollable(parent)
        episodes = self._episode_ids()
        if not episodes:
            tk.Label(parent, text="Create an episode and review its scene plan before importing media.", bg=BG, fg=MUTED).pack(anchor="w")
            return
        state = {"builder": None}
        info = tk.StringVar(value="Select an episode with an owner-reviewed scene plan.")

        def line(card, label, *, width=54):
            row = tk.Frame(card, bg=CARD)
            row.pack(fill="x", padx=16, pady=3)
            tk.Label(row, text=label, bg=CARD, fg=MUTED, width=22, anchor="w").pack(side="left")
            field = tk.Entry(row, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", width=width)
            field.pack(side="left", padx=8, ipady=4)
            return field, row

        def browse(entry, *, audio=False):
            types = [("Audio", "*.wav *.mp3 *.m4a *.flac *.aac *.ogg")] if audio else [("Images", "*.png *.jpg *.jpeg *.webp *.tif *.tiff")]
            selected = filedialog.askopenfilename(parent=self.root, filetypes=types + [("All files", "*.*")])
            if selected:
                entry.delete(0, "end")
                entry.insert(0, selected)

        def cues_from_file():
            selected = filedialog.askopenfilename(parent=self.root, filetypes=[("JSON cues", "*.json")])
            if not selected:
                return None
            data = json.loads(Path(selected).read_text(encoding="utf-8"))
            cues = data.get("cues") if isinstance(data, dict) else data
            if not isinstance(cues, list):
                raise ValueError("Subtitle JSON must be a list of start_s/end_s/text cues")
            return cues

        def act(action):
            try:
                builder = state["builder"]
                if builder is None:
                    raise ValueError("Select an episode with reviewed scenes first")
                result = action(builder)
                summary = builder.status()
                info.set(f"Scenes mapped {summary['mapped_scenes']}/{summary['scene_count']} · Shorts {summary['short_count']}/{summary.get('required_short_count', len(builder.manifest['shorts']))} · Ready for review: {summary['ready_for_review']}")
                return result
            except Exception as exc:
                info.set(self.studio.log(str(exc)))
                return None

        head = self._card(parent)
        head.pack(fill="x", pady=(0, 10))
        row = tk.Frame(head, bg=CARD)
        row.pack(fill="x", padx=16, pady=12)
        tk.Label(row, text="Episode", bg=CARD, fg=MUTED).pack(side="left")
        episode_picker = ttk.Combobox(row, values=episodes, state="readonly", width=34)
        episode_picker.pack(side="left", padx=10)
        tk.Label(head, textvariable=info, bg=CARD, fg=MUTED, wraplength=900, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        stills = self._card(parent)
        stills.pack(fill="x", pady=7)
        tk.Label(stills, text="Scene stills", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 7))
        scene_row = tk.Frame(stills, bg=CARD)
        scene_row.pack(fill="x", padx=16, pady=3)
        tk.Label(scene_row, text="Scene", bg=CARD, fg=MUTED, width=22, anchor="w").pack(side="left")
        scene_picker = ttk.Combobox(scene_row, values=(), state="readonly", width=28)
        scene_picker.pack(side="left", padx=8)
        image_entry, image_row = line(stills, "Image")
        tk.Button(image_row, text="Browse", command=lambda: browse(image_entry), bg=SELECTED, fg=TEXT, relief="flat").pack(side="left")
        source_row = tk.Frame(stills, bg=CARD)
        source_row.pack(fill="x", padx=16, pady=3)
        tk.Label(source_row, text="Source ID", bg=CARD, fg=MUTED, width=22, anchor="w").pack(side="left")
        source_picker = ttk.Combobox(source_row, values=(), state="readonly", width=26)
        source_picker.pack(side="left", padx=8)
        licence_row = tk.Frame(stills, bg=CARD)
        licence_row.pack(fill="x", padx=16, pady=3)
        tk.Label(licence_row, text="Licence ID", bg=CARD, fg=MUTED, width=22, anchor="w").pack(side="left")
        licence_picker = ttk.Combobox(licence_row, values=(), state="readonly", width=26)
        licence_picker.pack(side="left", padx=8)
        licence_text, _ = line(stills, "Licence terms")
        tk.Button(stills, text="Import scene image", command=lambda: act(lambda b: b.set_shot(scene_picker.get(), Path(image_entry.get()), source_picker.get(), licence_picker.get(), licence_text.get())), bg=MINT, fg="#062117", relief="flat", padx=10, pady=7).pack(anchor="w", padx=16, pady=(5, 14))

        commons = self._card(parent)
        commons.pack(fill="x", pady=7)
        tk.Label(commons, text="Wikimedia Commons candidates", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 4))
        tk.Label(commons, text="Search is free. Open the file page and verify the licence, attribution, and image before importing.",
                 bg=CARD, fg=MUTED, wraplength=900, justify="left").pack(anchor="w", padx=16)
        commons_row = tk.Frame(commons, bg=CARD)
        commons_row.pack(fill="x", padx=16, pady=7)
        tk.Label(commons_row, text="Search this scene", bg=CARD, fg=MUTED).pack(side="left")
        commons_query = tk.Entry(commons_row, bg=ENTRY, fg=TEXT, relief="flat", width=48)
        commons_query.pack(side="left", padx=8, ipady=4)
        candidate_picker = ttk.Combobox(commons_row, values=(), state="readonly", width=22)
        candidate_detail = tk.StringVar(value="No Commons candidates for this scene yet.")
        tk.Label(commons, textvariable=candidate_detail, bg=CARD, fg=MUTED,
                 wraplength=900, justify="left").pack(anchor="w", padx=16, pady=4)

        def current_candidate():
            from tmi.util import read_json

            root = episode_paths(self.studio.settings.data_dir, episode_picker.get())["root"]
            rows = ((read_json(root / "commons_candidates.json", default={}) or {})
                    .get(scene_picker.get()) or {}).get("candidates") or []
            return next((item for item in rows if item.get("candidate_id") == candidate_picker.get()), None)

        def show_candidate(_event=None):
            item = current_candidate()
            if not item:
                candidate_detail.set("No Commons candidate selected.")
                return
            candidate_detail.set(
                f"{item['title']} · {item['licence'] or 'licence missing'} · "
                f"artist: {item['artist'] or 'unknown'}\n{item['file_page']}\n"
                "Machine-readable metadata can be incomplete. Read the original file page."
            )

        def refresh_commons():
            from tmi.util import read_json

            root = episode_paths(self.studio.settings.data_dir, episode_picker.get())["root"]
            rows = ((read_json(root / "commons_candidates.json", default={}) or {})
                    .get(scene_picker.get()) or {}).get("candidates") or []
            ids = [item["candidate_id"] for item in rows]
            candidate_picker.configure(values=ids)
            candidate_picker.set(ids[0] if ids else "")
            show_candidate()

        def run_commons_task(task, completed):
            responses: queue.Queue = queue.Queue()

            def worker():
                try:
                    responses.put((task(), None))
                except Exception as exc:
                    responses.put((None, str(exc)))

            def consume():
                if not commons.winfo_exists():
                    return
                try:
                    result, error = responses.get_nowait()
                except queue.Empty:
                    self.root.after(200, consume)
                    return
                if error:
                    info.set(self.studio.log(error))
                else:
                    completed(result)

            threading.Thread(target=worker, daemon=True).start()
            self.root.after(200, consume)

        def search_commons():
            from tmi.commons_assets import discover_commons

            episode_id, scene_id, query = episode_picker.get(), scene_picker.get(), commons_query.get().strip()
            if not query or not scene_id:
                info.set("Select a scene and enter a Commons search query.")
                return
            info.set("Searching Wikimedia Commons…")
            run_commons_task(
                lambda: discover_commons(self.studio, episode_id, scene_id=scene_id, query=query),
                lambda result: (refresh_commons(), info.set(f"Found {result['candidate_count']} unreviewed candidates for {scene_id}.")),
            )

        tk.Button(commons_row, text="Find candidates", command=search_commons,
                  bg=SELECTED, fg=TEXT, relief="flat", padx=8, pady=5).pack(side="left", padx=4)
        tk.Label(commons_row, text="Candidate", bg=CARD, fg=MUTED).pack(side="left", padx=(14, 0))
        candidate_picker.pack(side="left", padx=8)
        candidate_picker.bind("<<ComboboxSelected>>", show_candidate)
        confirmation = tk.Frame(commons, bg=CARD)
        confirmation.pack(fill="x", padx=16, pady=4)
        page_reviewed = tk.BooleanVar(value=False)
        watermark_checked = tk.BooleanVar(value=False)
        tk.Checkbutton(confirmation, text="I reviewed the original file page and licence", variable=page_reviewed,
                       bg=CARD, fg=TEXT, selectcolor=ENTRY, activebackground=CARD).pack(side="left")
        tk.Checkbutton(confirmation, text="I checked the image for a watermark or stamped text", variable=watermark_checked,
                       bg=CARD, fg=TEXT, selectcolor=ENTRY, activebackground=CARD).pack(side="left", padx=12)
        commons_actions = tk.Frame(commons, bg=CARD)
        commons_actions.pack(fill="x", padx=16, pady=(2, 14))

        def open_file_page():
            import webbrowser

            item = current_candidate()
            if item:
                webbrowser.open(item["file_page"])

        def import_commons():
            from tmi.commons_assets import import_commons_candidate

            item = current_candidate()
            if not item:
                info.set("Select a Commons candidate first.")
                return
            episode_id, scene_id = episode_picker.get(), scene_picker.get()
            candidate_id = item["candidate_id"]
            source_id, licence_id, terms = source_picker.get(), licence_picker.get(), licence_text.get()
            reviewed, watermark = page_reviewed.get(), watermark_checked.get()
            info.set("Downloading the selected Commons image…")
            run_commons_task(
                lambda: import_commons_candidate(
                    self.studio, episode_id, scene_id=scene_id, candidate_id=candidate_id,
                    source_id=source_id, licence_id=licence_id, licence_text=terms,
                    file_page_reviewed=reviewed, watermark_checked=watermark),
                lambda result: (choose_episode(), info.set(
                    f"Imported {result['candidate_id']} for {scene_id}. Credits saved to source_list.md.")),
            )

        tk.Button(commons_actions, text="Open file page", command=open_file_page,
                  bg=SELECTED, fg=TEXT, relief="flat", padx=8, pady=5).pack(side="left")
        tk.Button(commons_actions, text="Import reviewed image", command=import_commons,
                  bg=MINT, fg="#062117", relief="flat", padx=8, pady=5).pack(side="left", padx=8)

        voice = self._card(parent)
        voice.pack(fill="x", pady=7)
        tk.Label(voice, text="Main narration and aligned subtitles", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 7))
        audio_entry, audio_row = line(voice, "Narration audio")
        tk.Button(audio_row, text="Browse", command=lambda: browse(audio_entry, audio=True), bg=SELECTED, fg=TEXT, relief="flat").pack(side="left")
        audio_source, _ = line(voice, "Narration source")
        audio_licence, _ = line(voice, "Narration rights")
        tk.Button(voice, text="Import narration", command=lambda: act(lambda b: b.set_narration(Path(audio_entry.get()), audio_source.get(), audio_licence.get())), bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(anchor="w", padx=16, pady=5)
        aligned = tk.BooleanVar(value=False)
        tk.Checkbutton(voice, text="I confirm subtitle timestamps came from provider alignment", variable=aligned, bg=CARD, fg=TEXT, selectcolor=CARD, activebackground=CARD).pack(anchor="w", padx=16, pady=4)
        def import_main_cues():
            try:
                cues = cues_from_file()
                if cues is not None:
                    act(lambda b: b.set_subtitles(cues, provider_alignment_confirmed=aligned.get()))
            except Exception as exc:
                info.set(self.studio.log(str(exc)))
        tk.Button(voice, text="Import subtitle JSON", command=import_main_cues, bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(anchor="w", padx=16, pady=(2, 14))

        shorts = self._card(parent)
        shorts.pack(fill="x", pady=7)
        short_heading = tk.StringVar(value="Standalone Shorts")
        tk.Label(shorts, textvariable=short_heading, bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 7))
        short_title, _ = line(shorts, "Story beat title")
        short_start, _ = line(shorts, "Start in film (seconds)", width=12)
        short_duration, _ = line(shorts, "Duration (30–60 s)", width=12)
        context = tk.BooleanVar(value=False)
        tk.Checkbutton(shorts, text="I reviewed this beat in its story context", variable=context, bg=CARD, fg=TEXT, selectcolor=CARD, activebackground=CARD).pack(anchor="w", padx=16)
        short_row = tk.Frame(shorts, bg=CARD)
        short_row.pack(fill="x", padx=16, pady=(4, 12))
        short_picker = ttk.Combobox(short_row, values=(), state="readonly", width=10)
        def add_short():
            result = act(lambda b: b.add_short(title=short_title.get(), start_s=float(short_start.get()), duration_s=float(short_duration.get()), context_checked=context.get()))
            if result is not None:
                short_picker.configure(values=[str(i + 1) for i in range(len(state["builder"].manifest["shorts"]))])
                short_picker.set(str(result + 1))
        tk.Button(short_row, text="Add Short", command=add_short, bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(side="left", padx=(0, 12))
        tk.Label(short_row, text="Selected Short", bg=CARD, fg=MUTED).pack(side="left")
        short_picker.pack(side="left", padx=8)
        short_image, short_image_row = line(shorts, "Short shot image")
        tk.Button(short_image_row, text="Browse", command=lambda: browse(short_image), bg=SELECTED, fg=TEXT, relief="flat").pack(side="left")
        short_shot_duration, _ = line(shorts, "Shot duration (s)", width=12)
        short_class_row = tk.Frame(shorts, bg=CARD)
        short_class_row.pack(fill="x", padx=16, pady=3)
        tk.Label(short_class_row, text="Visual class", bg=CARD, fg=MUTED, width=22, anchor="w").pack(side="left")
        short_class = ttk.Combobox(short_class_row, values=sorted(VISUAL_CLASSES), state="readonly", width=30)
        short_class.set("PUBLIC_DOMAIN_ASSET")
        short_class.pack(side="left", padx=8)
        def selected_short():
            if not short_picker.get():
                raise ValueError("Add or select a Short first")
            return int(short_picker.get()) - 1
        tk.Button(shorts, text="Import Short shot", command=lambda: act(lambda b: b.add_short_shot(selected_short(), Path(short_image.get()), duration_s=float(short_shot_duration.get()), source_id=source_picker.get(), licence_id=licence_picker.get(), licence=licence_text.get(), asset_type=short_class.get())), bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(anchor="w", padx=16, pady=5)
        short_audio, short_audio_row = line(shorts, "Short narration")
        tk.Button(short_audio_row, text="Browse", command=lambda: browse(short_audio, audio=True), bg=SELECTED, fg=TEXT, relief="flat").pack(side="left")
        short_audio_source, _ = line(shorts, "Short voice source")
        short_audio_licence, _ = line(shorts, "Short voice rights")
        tk.Button(shorts, text="Import Short narration", command=lambda: act(lambda b: b.set_short_narration(selected_short(), Path(short_audio.get()), short_audio_source.get(), short_audio_licence.get())), bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(anchor="w", padx=16, pady=5)
        def import_short_cues():
            try:
                cues = cues_from_file()
                if cues is not None:
                    act(lambda b: b.set_short_subtitles(selected_short(), cues, provider_alignment_confirmed=aligned.get()))
            except Exception as exc:
                info.set(self.studio.log(str(exc)))
        tk.Button(shorts, text="Import Short subtitle JSON", command=import_short_cues, bg=SELECTED, fg=TEXT, relief="flat", padx=10, pady=6).pack(anchor="w", padx=16, pady=(5, 14))

        def choose_episode(_event=None):
            root = episode_paths(self.studio.settings.data_dir, episode_picker.get())["root"]
            try:
                builder = ManifestBuilder(root)
            except Exception as exc:
                state["builder"] = None
                info.set(str(exc))
                return
            state["builder"] = builder
            scene_picker.configure(values=list(builder.scene_by_id))
            if builder.scene_by_id:
                scene_picker.set(next(iter(builder.scene_by_id)))
            source_picker.configure(values=sorted(builder.source_ids))
            if builder.source_ids:
                source_picker.set(sorted(builder.source_ids)[0])
            licence_picker.configure(values=sorted(builder.licence_ids))
            if builder.licence_ids:
                licence_picker.set(sorted(builder.licence_ids)[0])
            short_picker.configure(values=[str(i + 1) for i in range(len(builder.manifest["shorts"]))])
            if builder.manifest["shorts"]:
                short_picker.set("1")
            summary = builder.status()
            required = summary.get("required_short_count", len(builder.manifest["shorts"]))
            short_heading.set(f"Standalone Shorts ({required} required)")
            info.set(f"Scenes mapped {summary['mapped_scenes']}/{summary['scene_count']} · Shorts {summary['short_count']}/{required} · Ready for review: {summary['ready_for_review']}")
            refresh_commons()
        episode_picker.bind("<<ComboboxSelected>>", choose_episode)
        scene_picker.bind("<<ComboboxSelected>>", lambda _event: refresh_commons())
        episode_picker.set(episodes[0])
        choose_episode()

    def _page_qc(self, parent) -> None:
        parent = self._scrollable(parent)
        from tmi.util import read_json

        episodes = self._episode_ids()
        if not episodes:
            tk.Label(parent, text="No QC reports yet.", bg=BG, fg=MUTED).pack(anchor="w")
            return
        for episode_id in episodes:
            report = read_json(episode_paths(self.studio.settings.data_dir, episode_id)["qc_json"], default={}) or {}
            card = self._card(parent)
            card.pack(fill="x", pady=6)
            score = report.get("score", report.get("passed", 0))
            total = report.get("total", 100)
            tk.Label(card, text=f"{episode_id}  ·  QC {score}/{total}  ·  publish_ready {report.get('publish_ready', False)}", bg=CARD, fg=TEXT, font=("DejaVu Sans", 12, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
            failures = [item for item in report.get("checks", []) if not item.get("passed")]
            detail = "All recorded checks passed." if not failures else "\n".join(f"{x.get('id')}: {x.get('detail')}" for x in failures[:8])
            tk.Label(card, text=detail, bg=CARD, fg=MUTED, justify="left", wraplength=940).pack(anchor="w", padx=14, pady=(0, 12))

    def _page_diagnostics(self, parent) -> None:
        """Run only explicitly registered, read-only local tool checks."""
        from tmi.local_commands import available_diagnostics

        parent = self._scrollable(parent)
        intro = self._card(parent)
        intro.pack(fill="x", pady=(0, 10))
        tk.Label(intro, text="Installed tool diagnostics", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=14, pady=(12, 4))
        tk.Label(intro, text="These fixed commands report real local tool versions. Arbitrary shell commands are unavailable.",
                 bg=CARD, fg=MUTED, wraplength=840, justify="left").pack(anchor="w", padx=14, pady=(0, 10))
        row = tk.Frame(intro, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        catalog = available_diagnostics(self.studio)
        self.diagnostic_catalog = {str(item["command_id"]): item for item in catalog if item["available"]}
        self.diagnostic_picker = ttk.Combobox(row, state="readonly", width=28,
                                              values=list(self.diagnostic_catalog))
        if self.diagnostic_catalog:
            self.diagnostic_picker.set(next(iter(self.diagnostic_catalog)))
        self.diagnostic_picker.pack(side="left", padx=(0, 8))
        tk.Button(row, text="Run check", command=self._run_diagnostic,
                  bg=MINT, fg="#10200c", relief="flat", padx=12, pady=6).pack(side="left")
        self.diagnostic_status = tk.StringVar(value="Select a local check to see its actual result.")
        tk.Label(intro, textvariable=self.diagnostic_status, bg=CARD, fg=GOLD,
                 wraplength=850, justify="left").pack(anchor="w", padx=14, pady=(0, 10))

        detail_card = self._card(parent)
        detail_card.pack(fill="x", pady=(0, 10))
        tk.Label(detail_card, text="LATEST RESULT", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=14, pady=(12, 7))
        self.diagnostic_detail = tk.Text(detail_card, height=11, bg=ENTRY, fg=TEXT,
                                          relief="flat", wrap="word", font=("Consolas", 9))
        self.diagnostic_detail.pack(fill="x", padx=14, pady=(0, 12))
        self.diagnostic_detail.insert("1.0", "No check run in this session.")
        self.diagnostic_detail.configure(state="disabled")

        history = self._card(parent)
        history.pack(fill="x")
        tk.Label(history, text="RECORDED EXECUTIONS", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=14, pady=(12, 7))
        self.diagnostic_tree = ttk.Treeview(history, columns=("command", "status", "verified", "finished"),
                                             show="headings", height=8)
        for name, width in (("command", 220), ("status", 150), ("verified", 100), ("finished", 220)):
            self.diagnostic_tree.heading(name, text=name.title())
            self.diagnostic_tree.column(name, width=width, anchor="w")
        self.diagnostic_tree.pack(fill="x", padx=14, pady=(0, 12))
        self.diagnostic_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_diagnostic_history())
        self._refresh_diagnostic_history()

    def _run_diagnostic(self) -> None:
        if self._diagnostic_busy:
            self.diagnostic_status.set("A local check is already running.")
            return
        command_id = self.diagnostic_picker.get()
        if command_id not in self.diagnostic_catalog:
            self.diagnostic_status.set("Select an available check first.")
            return
        self._diagnostic_busy = True
        self.diagnostic_status.set(f"Running {command_id} locally…")
        project_id = self._selected_project if self._selected_project in self._episode_ids() else None

        def worker() -> None:
            from tmi.local_commands import run_diagnostic

            try:
                result = run_diagnostic(self.studio, command_id, project_id=project_id)
            except Exception as exc:
                result = {"command_id": command_id, "status": "FAILED", "verified": False,
                          "error": str(exc)}
            self._diagnostic_results.put(result)

        threading.Thread(target=worker, daemon=True, name="tmi-local-diagnostic").start()

    def _refresh_diagnostic_history(self) -> None:
        from tmi.local_commands import list_command_executions

        project_id = self._selected_project if self._selected_project in self._episode_ids() else None
        self.diagnostic_records = {str(item["id"]): item for item in
                                   list_command_executions(self.studio, project_id=project_id, limit=50)}
        self.diagnostic_tree.delete(*self.diagnostic_tree.get_children())
        for item in self.diagnostic_records.values():
            self.diagnostic_tree.insert("", "end", iid=str(item["id"]), values=(
                item.get("command_id", ""), item.get("status", ""), item.get("verified", False),
                item.get("finished_at", "")))

    def _show_diagnostic_history(self) -> None:
        selected = self.diagnostic_tree.selection()
        if selected:
            self._set_io_detail(self.diagnostic_detail, self.diagnostic_records.get(selected[0], {}))

    def _page_logs(self, parent) -> None:
        box = tk.Text(parent, bg=ENTRY, fg=TEXT, relief="flat", wrap="none", font=("Consolas", 9), padx=10, pady=10)
        box.pack(fill="both", expand=True)
        log_dir = self.studio.settings.data_dir / "logs"
        files = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if log_dir.is_dir() else []
        if not files:
            box.insert("end", "No log files yet. Job status and errors are also available on the Background jobs page.\n")
        else:
            text = files[0].read_text(encoding="utf-8", errors="replace")[-50000:]
            box.insert("end", self.studio.log(text))
        box.configure(state="disabled")

    def _page_settings(self, parent) -> None:
        parent = self._scrollable(parent)
        card = self._card(parent)
        card.pack(fill="x")
        tk.Label(card, text="Connect your own accounts", bg=CARD, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(card, text=f"Keys are stored locally in {self.studio.settings.env_file}. Connection checks do not generate content.", bg=CARD, fg=MUTED, font=("Segoe UI", 9), wraplength=870, justify="left").pack(anchor="w", padx=18, pady=(0, 12))
        setup = self._card(parent)
        setup.pack(fill="x", pady=(8, 0))
        tk.Label(setup, text="Setup readiness", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=18, pady=(12, 4))
        self.setup_summary = tk.StringVar()
        tk.Label(setup, textvariable=self.setup_summary, bg=CARD, fg=MUTED, justify="left", wraplength=850, font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(0, 10))
        self._refresh_readiness()
        self.setting_vars = {}
        self.provider_status_vars = {}
        providers = (
            ("OpenAI / ChatGPT", "openai", ("OPENAI_API_KEY",), ("TMI_OPENAI_MODEL",)),
            ("Google Gemini", "gemini", ("GEMINI_API_KEY",), ("TMI_GEMINI_MODEL",)),
            ("Anthropic / xAI / OpenRouter (Auto chat, spend-gated)", "llm_router",
             ("ANTHROPIC_API_KEY", "XAI_API_KEY", "OPENROUTER_API_KEY"), ()),
            ("ElevenLabs narration", "elevenlabs", ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"), ("TMI_ELEVEN_MODEL",)),
            ("Research search", "search", ("TAVILY_API_KEY", "SERPER_API_KEY"), ()),
            ("Images and video", "media", ("IMAGE_API_KEY", "VIDEO_API_KEY", "KLING_API_KEY", "RUNWAY_API_KEY"), ()),
        )
        configured = set()
        for title, provider, keys, models in providers:
            box = self._card(parent)
            box.pack(fill="x", pady=7)
            head = tk.Frame(box, bg=CARD)
            head.pack(fill="x", padx=18, pady=(12, 6))
            tk.Label(head, text=title, bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left")
            saved = any(self.studio.settings.key(key) for key in keys)
            pending = "Saved · test to verify" if provider in ("openai", "gemini", "elevenlabs") else "Key saved · check unavailable"
            status = tk.StringVar(value=self.connection_results.get(provider, pending if saved else "Not connected"))
            self.provider_status_vars[provider] = status
            tk.Label(head, textvariable=status, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="right", padx=8)
            if provider in ("openai", "gemini", "elevenlabs"):
                tk.Button(head, text="Connect and choose model", command=lambda p=provider, v=status: self._connect_provider(p, v), bg=SELECTED, fg=TEXT, relief="flat", cursor="hand2", padx=10).pack(side="right")
                if saved:
                    tk.Button(head, text="Remove", command=lambda p=provider: self._remove_provider(p), bg=CARD, fg=DANGER, relief="flat", cursor="hand2", padx=8).pack(side="right", padx=6)
            for key in keys:
                configured.add(key)
                current = self.studio.settings.key(key)
                secret = key != "ELEVENLABS_VOICE_ID"
                var = tk.StringVar(value=mask(current) if secret and current else current)
                self.setting_vars[key] = var
                self._settings_row(box, key, var, secret=secret, original=current)
            for key in models:
                value = self.studio.settings.models.get({"TMI_OPENAI_MODEL":"openai_chat", "TMI_GEMINI_MODEL":"gemini_chat", "TMI_ELEVEN_MODEL":"eleven_tts"}[key], "")
                var = tk.StringVar(value=value)
                self.setting_vars[key] = var
                model_row = tk.Frame(box, bg=CARD)
                model_row.pack(anchor="w", padx=18, pady=(2, 4))
                tk.Label(model_row, text="Selected model: ", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
                tk.Label(model_row, textvariable=var, bg=CARD, fg=TEXT, font=("Segoe UI", 9, "bold")).pack(side="left")
                tk.Label(model_row, text="  · change after connection test", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
            tk.Frame(box, bg=CARD, height=8).pack()
        oauth = self._card(parent)
        oauth.pack(fill="x", pady=7)
        tk.Label(oauth, text="YouTube private upload", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=18, pady=(12, 6))
        for name in KEY_NAMES:
            if name in configured:
                continue
            current = self.studio.settings.key(name)
            var = tk.StringVar(value=mask(current) if current else "")
            self.setting_vars[name] = var
            self._settings_row(oauth, name, var, secret=True, original=current)
        mode = tk.StringVar(value=self.studio.settings.provider_mode)
        self.setting_vars["TMI_PROVIDER_MODE"] = mode
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=14, pady=4)
        tk.Label(row, text="Provider mode", bg=CARD, fg=TEXT, width=28, anchor="w").pack(side="left")
        ttk.Combobox(row, textvariable=mode, values=("mock", "live"), state="readonly", width=20).pack(side="left")
        budget = tk.StringVar(value=str(self.studio.settings.budget_inr))
        self.setting_vars["TMI_BUDGET_INR"] = budget
        self._settings_row(card, "Episode budget INR", budget, secret=False)
        allow = tk.StringVar(value="1" if self.studio.settings.allow_live_run else "0")
        self.setting_vars["TMI_ALLOW_LIVE_RUN"] = allow
        self._settings_row(card, "Allow live run (1 or 0)", allow, secret=False)
        self.settings_msg = tk.StringVar()
        tk.Label(card, textvariable=self.settings_msg, bg=CARD, fg=GOLD).pack(anchor="w", padx=14, pady=6)
        actions = tk.Frame(card, bg=CARD)
        actions.pack(anchor="w", padx=14, pady=(0, 14))
        tk.Button(actions, text="Save .env", command=self._save_settings, bg=MINT, fg="#062117", relief="flat", padx=12, pady=8).pack(side="left")
        tk.Button(actions, text="Open local profile", command=self._open_profile_folder, bg=SELECTED, fg=TEXT, relief="flat", padx=12, pady=8).pack(side="left", padx=8)
        catalog = self._card(parent)
        catalog.pack(fill="x", pady=(12, 5))
        tk.Label(catalog, text="Integration catalog", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(14, 3))
        tk.Label(catalog, text="A saved key is not a verified connection. Unsupported adapters cannot be used in this build.",
                 bg=CARD, fg=MUTED, wraplength=860, justify="left").pack(anchor="w", padx=18, pady=(0, 8))
        catalog_filters = tk.Frame(catalog, bg=CARD)
        catalog_filters.pack(fill="x", padx=18, pady=(0, 8))
        self.integration_search = tk.StringVar()
        search_field = tk.Entry(catalog_filters, textvariable=self.integration_search,
                                bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", width=32)
        search_field.pack(side="left", ipady=4)
        self.integration_category = tk.StringVar(value="All categories")
        categories = ("All categories", "AI", "Audio", "Research", "Video", "Storage", "Publishing")
        picker = ttk.Combobox(catalog_filters, textvariable=self.integration_category,
                              values=categories, state="readonly", width=18)
        picker.pack(side="left", padx=10)
        self.integration_rows = tk.Frame(catalog, bg=CARD)
        self.integration_rows.pack(fill="x", padx=18, pady=(0, 16))
        self.integration_search.trace_add("write", lambda *_args: self._render_connection_catalog())
        picker.bind("<<ComboboxSelected>>", lambda _event: self._render_connection_catalog())
        self._render_connection_catalog()

    def _render_connection_catalog(self) -> None:
        from tmi.integrations import list_integrations

        if not hasattr(self, "integration_rows") or not self.integration_rows.winfo_exists():
            return
        for child in self.integration_rows.winfo_children():
            child.destroy()
        category = self.integration_category.get()
        rows = list_integrations(self.studio.settings, self.studio.db,
                                 category="" if category == "All categories" else category,
                                 search=self.integration_search.get())
        if not rows:
            tk.Label(self.integration_rows, text="No matching integrations.",
                     bg=CARD, fg=MUTED).pack(anchor="w", pady=8)
        for item in rows:
            row = tk.Frame(self.integration_rows, bg=CARD, highlightbackground=LINE,
                           highlightthickness=1)
            row.pack(fill="x", pady=3)
            details = tk.Frame(row, bg=CARD)
            details.pack(side="left", fill="x", expand=True, padx=10, pady=7)
            tk.Label(details, text=f"{item['name']}  ·  {item['category']}", bg=CARD,
                     fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
            tk.Label(details, text=f"{', '.join(item['capabilities'])}  ·  {item['detail']}",
                     bg=CARD, fg=MUTED, wraplength=530, justify="left",
                     font=("Segoe UI", 8)).pack(anchor="w")
            status = tk.StringVar(value=item["status"].replace("_", " "))
            tk.Label(row, textvariable=status, bg=CARD,
                     fg=MINT if item["connected"] else GOLD if item["configured"] else MUTED,
                     font=("Segoe UI", 9)).pack(side="right", padx=10)
            if item["supported"] and item["testable"]:
                tk.Button(row, text="Connect / test", command=lambda p=item["provider_id"], v=status: self._connect_provider(p, v),
                          bg=SELECTED, fg=TEXT, relief="flat", padx=8).pack(side="right", padx=6)

    def _open_profile_folder(self) -> None:
        folder = self.studio.settings.data_dir.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(folder))
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            self.settings_msg.set(self.studio.log(str(exc)))

    def _connect_provider(self, provider: str, status: tk.StringVar) -> None:
        if not self._save_settings(check_connections=False):
            return
        from tmi.provider_diagnostics import PROVIDER_KEYS
        if not self.studio.settings.key_set(PROVIDER_KEYS[provider]):
            status.set("Enter a key, then connect")
            return
        self._check_provider(provider, status, offer_model=True)

    def _refresh_readiness(self) -> None:
        from tmi.readiness import readiness
        report = readiness(self.studio.settings)
        checks = report["checks"]
        local = "ready" if report["local_publish_render_ready"] else "missing tools or assets"
        chat = "saved" if checks["chat_key_configured"] else "missing"
        voice = "saved" if checks["voice_key_configured"] else "missing"
        self.setup_summary.set(
            f"Local render: {local}  ·  Chat key: {chat}  ·  Voice key: {voice}\n"
            "Automatic live episode: unavailable. Saved keys need a connection test before use."
        )

    def _remove_provider(self, provider: str) -> None:
        from tmi.provider_diagnostics import PROVIDER_KEYS
        if not messagebox.askyesno("Remove connection", f"Remove the saved {provider} API key from this app?", parent=self.root):
            return
        key = PROVIDER_KEYS[provider]
        self.setting_vars[key].set("")
        if provider == "elevenlabs":
            self.setting_vars["ELEVENLABS_VOICE_ID"].set("")
        self._save_settings(check_connections=False)
        self.connection_results[provider] = "Not connected"
        self.provider_status_vars[provider].set("Not connected")

    def _check_provider(self, provider: str, status: tk.StringVar, *, offer_model: bool = False) -> None:
        if provider in self._checks_in_flight:
            return
        self._checks_in_flight.add(provider)
        status.set("Checking…")
        settings = self.studio.settings
        def check() -> None:
            from tmi.integrations import test_integration
            try:
                result = test_integration(settings, self.studio.db, self.studio.transport, provider)
                message = result.get("detail") or result.get("status") or "Checked"
            except Exception as exc:
                result = {}
                message = self.studio.log(str(exc))
            self._provider_results.put((status, message, provider, result, offer_model))
        threading.Thread(target=check, daemon=True).start()

    def _offer_model_choice(self, provider: str, models: list[str]) -> None:
        names = {"openai": "TMI_OPENAI_MODEL", "gemini": "TMI_GEMINI_MODEL", "elevenlabs": "TMI_ELEVEN_MODEL"}
        key = names[provider]
        filtered = [item for item in models if item.startswith({"openai": ("gpt-", "o"), "gemini": ("gemini-",), "elevenlabs": ("eleven_",)}[provider])]
        choices = filtered or models
        dialog = tk.Toplevel(self.root)
        dialog.title(f"Select {provider} model")
        dialog.configure(bg=CARD)
        dialog.geometry("540x220")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text=f"Connection successful. Select a {provider} model:", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=18, pady=(18, 8))
        selected = tk.StringVar(value=self.setting_vars[key].get())
        picker = ttk.Combobox(dialog, textvariable=selected, values=choices, state="readonly", width=58)
        picker.pack(fill="x", padx=18)
        if selected.get() not in choices:
            picker.current(0)
        apply_active = tk.BooleanVar(value=True)
        active = self.studio.active_agent()
        if provider in ("openai", "gemini") and active["provider"] == provider:
            tk.Checkbutton(dialog, text=f"Use for active agent: {active['name']}", variable=apply_active, bg=CARD, fg=TEXT, selectcolor=ENTRY).pack(anchor="w", padx=18, pady=(8, 0))
        else:
            apply_active.set(False)
        def save_choice() -> None:
            self.setting_vars[key].set(selected.get())
            write_env_file(self.studio.settings.env_file or project_root() / ".env", {key: selected.get()})
            from tmi.config import load_settings
            self.studio.settings = load_settings(project_root(), data_path=self.studio.settings.data_dir)
            self.studio.gate.settings = self.studio.settings
            if apply_active.get():
                self.studio.db.update_agent(active["id"], {"model": selected.get()})
            dialog.destroy()
            self.settings_msg.set(f"{provider} model selected and saved.")
        tk.Button(dialog, text="Use this model", command=save_choice, bg=MINT, fg=TEXT, relief="flat", padx=12, pady=7).pack(anchor="e", padx=18, pady=14)

    def _settings_row(self, parent, label, variable, *, secret: bool, original: str = "") -> None:
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", padx=14, pady=2)
        tk.Label(row, text=label, bg=CARD, fg=TEXT, width=28, anchor="w", font=("DejaVu Sans", 9)).pack(side="left")
        entry = tk.Entry(row, textvariable=variable, bg=ENTRY, fg=TEXT, insertbackground=TEXT, relief="flat", show="•" if secret else "", width=48)
        entry.pack(side="left", ipady=3)
        if secret:
            entry._original = original  # type: ignore[attr-defined]

    def _save_settings(self, check_connections: bool = True) -> bool:
        path = self.studio.settings.env_file or project_root() / ".env"
        updates = {}
        for key, var in self.setting_vars.items():
            value = var.get().strip()
            if key in KEY_NAMES:
                current = self.studio.settings.key(key)
                if value == mask(current) or value == "":
                    if value == "" and current:
                        updates[key] = ""
                    else:
                        updates[key] = current
                    continue
            updates[key] = value
        if path.is_file():
            from tmi.config import parse_env_text

            existing = parse_env_text(path.read_text(encoding="utf-8"))
        else:
            existing = {}
        existing.update(updates)
        try:
            from tmi.config import save_settings_values

            save_settings_values(path, existing, self.studio.settings.vault)
        except (OSError, ValueError) as exc:
            self.settings_msg.set(f"Could not save settings: {exc}")
            return False
        from tmi.config import load_settings
        self.studio.settings = load_settings(project_root(), data_path=self.studio.settings.data_dir)
        self.studio.gate.settings = self.studio.settings
        self.studio.jobs.secrets = self.studio.settings.secret_values()
        if hasattr(self, "setup_summary"):
            self._refresh_readiness()
        self.connection_results.clear()
        self.settings_msg.set("Saved locally. Checking configured connections…" if check_connections else "Saved locally. Testing selected provider…")
        if not check_connections:
            return True
        for provider, key in (("openai", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY"), ("elevenlabs", "ELEVENLABS_API_KEY")):
            status = self.provider_status_vars.get(provider)
            if status:
                if self.studio.settings.key_set(key):
                    self._check_provider(provider, status, offer_model=False)
                else:
                    status.set("Add key to connect")
        return True

    def capture(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        agent = self.studio.db.agents()[0]
        self.studio.chat_now(agent["id"], "జగన్నాథ ఆలయం గురించి ముసాయిదా సిద్ధంగా ఉందా?")
        self.studio.chat_now(agent["id"], "/produce jagannath-temple")
        self.studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.05, note="Sample request. Not sent.")
        self.root.update_idletasks()
        for name in PAGES:
            self.show(name)
            self.root.update()
            self.root.update_idletasks()
            time.sleep(0.35)
            self.root.update()
            dest = directory / f"{name}.png"
            self._grab(dest)
        self.root.destroy()

    def _grab(self, dest: Path) -> None:
        self.root.update()
        x = self.root.winfo_rootx()
        y = self.root.winfo_rooty()
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        if dest.exists():
            dest.unlink()
        cmd = ["scrot", "-a", f"{x},{y},{width},{height}", os.fspath(dest)]
        completed = subprocess.run(cmd, capture_output=True)
        if completed.returncode != 0 or not dest.is_file():
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "x11grab",
                    "-video_size",
                    f"{width}x{height}",
                    "-i",
                    f"{os.environ.get('DISPLAY', ':1')}+{x},{y}",
                    "-frames:v",
                    "1",
                    os.fspath(dest),
                ],
                capture_output=True,
            )


def launch(screenshot_dir: str | None = None) -> None:
    studio = Studio.open(start_workers=screenshot_dir is None)
    app = App(studio)
    if screenshot_dir:
        app.capture(Path(screenshot_dir))
        studio.close()
        return
    try:
        app.root.mainloop()
    finally:
        studio.close()
