import os
import json
import math
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import ttk, messagebox
from fetch_attandance import fetch_all_attendance

# --- Light palette, modelled on Apple's system colors ---
BG = "#f5f5f7"            # Window background
SIDEBAR = "#ececf0"       # Sidebar
CARD = "#ffffff"          # Cards
FIELD = "#f2f2f4"         # Inputs, tracks
BORDER = "#e0e0e5"        # Hairlines

TEXT = "#1d1d1f"          # Primary text
MUTED = "#6e6e73"         # Secondary text
BLUE = "#007aff"          # Accent
BLUE_DOWN = "#0062cc"     # Accent hover
GREEN = "#248a3d"         # Safe (>= 75%)
RED = "#d70015"           # Shortage (< 75%)
GREEN_BAR = "#34c759"
RED_BAR = "#ff453a"

TARGET = 75.0


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """Draw a rounded rectangle on a Tk canvas."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y1 + r, x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2,
           x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
           x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class PillButton(tk.Canvas):
    """Rounded button. Drawn by hand because macOS ignores tk.Button colors."""

    def __init__(self, master, text, command, font, fill=BLUE, hover=BLUE_DOWN,
                 fg="#ffffff", width=120, height=36):
        super().__init__(master, width=width, height=height, bg=master["bg"],
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.text, self.command, self.font = text, command, font
        self.fill, self.hover, self.fg = fill, hover, fg
        self.enabled, self.inside = True, False
        self.bind("<Configure>", lambda _: self.draw())
        self.bind("<Enter>", lambda _: self._set_inside(True))
        self.bind("<Leave>", lambda _: self._set_inside(False))
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.bind("<FocusIn>", lambda _: self.draw())
        self.bind("<FocusOut>", lambda _: self.draw())

    def _set_inside(self, value):
        self.inside = value
        self.draw()

    def _click(self, _):
        if self.enabled:
            self.command()

    def set(self, text=None, enabled=None):
        if text is not None:
            self.text = text
        if enabled is not None:
            self.enabled = enabled
        self.draw()

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(self["width"])
        h = self.winfo_height() if self.winfo_height() > 1 else int(self["height"])
        fill = self.hover if self.inside and self.enabled else self.fill
        outline = BLUE_DOWN if self.focus_get() is self else fill
        round_rect(self, 1, 1, w - 1, h - 1, 10, fill=fill, outline=outline)
        self.create_text(w / 2, h / 2, text=self.text, font=self.font,
                         fill=self.fg if self.enabled else MUTED)


class Segmented(tk.Canvas):
    """iOS / macOS style segmented control."""

    def __init__(self, master, options, command, font, width=300, height=32):
        super().__init__(master, width=width, height=height, bg=master["bg"],
                         highlightthickness=0, cursor="hand2")
        self.options, self.command, self.font = options, command, font
        self.value = options[0][0]
        self.bind("<Configure>", lambda _: self.draw())
        self.bind("<Button-1>", self._click)

    def _click(self, event):
        i = int(event.x / (self.winfo_width() / len(self.options)))
        self.value = self.options[max(0, min(i, len(self.options) - 1))][0]
        self.draw()
        self.command(self.value)

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(self["width"])
        h = int(self["height"])
        round_rect(self, 0, 0, w, h, 9, fill="#e3e3e8", outline="")
        seg = w / len(self.options)
        for i, (key, label) in enumerate(self.options):
            if key == self.value:
                round_rect(self, i * seg + 2, 2, (i + 1) * seg - 2, h - 2, 8,
                           fill=CARD, outline="#d1d1d6")
            self.create_text((i + 0.5) * seg, h / 2, text=label, font=self.font,
                             fill=TEXT if key == self.value else MUTED)


class AmizoneDashboard:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Amizone Attendance")
        self.root.geometry("1180x760")
        self.root.minsize(1000, 720)
        self.root.configure(bg=BG)

        self.courses = []
        self.filtered_courses = []
        self.selected_course = None  # None = Overview
        self.current_user = ""
        self.filter_mode = "ALL"     # ALL | SHORTAGE | SAFE
        self.dashboard_open = False

        self.configure_fonts()
        self.configure_ttk_styles()
        self.show_login_screen()

    # =========================================================================
    # STYLE
    # =========================================================================
    def configure_fonts(self):
        installed = set(tkfont.families(self.root))
        preferred = ["SF Pro Text", "SF Pro Display", ".AppleSystemUIFont",
                     "Segoe UI", "Inter", "Helvetica Neue", "Helvetica"]
        self.family = next((f for f in preferred if f in installed),
                           tkfont.nametofont("TkDefaultFont").actual("family"))

    def font(self, size, bold=False):
        return (self.family, size, "bold" if bold else "normal")

    def configure_ttk_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Apple.Treeview", background=CARD, fieldbackground=CARD,
                        foreground=TEXT, rowheight=34, font=self.font(10),
                        borderwidth=0)
        style.layout("Apple.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Apple.Treeview.Heading", background=CARD, foreground=MUTED,
                        font=self.font(9, True), relief="flat", padding=8)
        style.map("Apple.Treeview.Heading", background=[("active", FIELD)])
        style.map("Apple.Treeview", background=[("selected", "#dcebff")],
                  foreground=[("selected", TEXT)])
        style.configure("Apple.Vertical.TScrollbar", background="#c7c7cc",
                        troughcolor=CARD, bordercolor=CARD, arrowcolor=MUTED,
                        lightcolor="#c7c7cc", darkcolor="#c7c7cc")

    def card(self, master, **kw):
        return tk.Frame(master, bg=CARD, highlightbackground=BORDER,
                        highlightcolor=BORDER, highlightthickness=1, **kw)

    def label(self, master, text="", size=10, bold=False, color=TEXT, **kw):
        return tk.Label(master, text=text, bg=master["bg"], fg=color,
                        font=self.font(size, bold), **kw)

    def entry(self, master, **kw):
        box = tk.Frame(master, bg=CARD, highlightthickness=1,
                       highlightbackground="#d1d1d6", highlightcolor=BLUE)
        ent = tk.Entry(box, bg=CARD, fg=TEXT, insertbackground=TEXT, relief=tk.FLAT,
                       font=self.font(11), highlightthickness=0, bd=0, **kw)
        ent.pack(fill=tk.X, padx=10, ipady=7)
        ent.bind("<FocusIn>", lambda _: box.config(highlightbackground=BLUE))
        ent.bind("<FocusOut>", lambda _: box.config(highlightbackground="#d1d1d6"))
        return box, ent

    def clear_window(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    # =========================================================================
    # 1. LOGIN SCREEN
    # =========================================================================
    def show_login_screen(self):
        self.dashboard_open = False
        self.clear_window()

        wrapper = tk.Frame(self.root, bg=BG)
        wrapper.pack(fill=tk.BOTH, expand=True)
        card = self.card(wrapper, padx=44, pady=40)
        card.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

        self.label(card, "Amizone Attendance", 21, True).pack(pady=(0, 4))
        self.label(card, "Sign in with your portal credentials", 10,
                   color=MUTED).pack(pady=(0, 26))

        self.label(card, "Student ID", 10, anchor="w").pack(fill=tk.X)
        box, self.user_entry = self.entry(card, width=30)
        box.pack(fill=tk.X, pady=(5, 14))

        if os.path.exists("session_cookies.json"):
            try:
                with open("session_cookies.json", "r") as f:
                    self.user_entry.insert(0, json.load(f).get("user_id", ""))
            except Exception:
                pass

        self.label(card, "Password", 10, anchor="w").pack(fill=tk.X)
        box, self.pass_entry = self.entry(card, width=30, show="•")
        box.pack(fill=tk.X, pady=(5, 22))
        self.pass_entry.bind("<Return>", lambda _: self.handle_login())

        self.login_btn = PillButton(card, "Sign In", self.handle_login,
                                    self.font(11, True), height=40)
        self.login_btn.pack(fill=tk.X)

        if os.path.exists("attendance_output.json"):
            PillButton(card, "Open Saved Snapshot", self.load_cached_and_open,
                       self.font(10), fill=FIELD, hover=BORDER, fg=BLUE
                       ).pack(fill=tk.X, pady=(10, 0))

        self.status_lbl = self.label(card, "", 10, color=MUTED, wraplength=300)
        self.status_lbl.pack(pady=(14, 0))

    def load_cached_and_open(self):
        try:
            with open("attendance_output.json", "r") as f:
                self.courses = json.load(f)
            if self.courses:
                self.current_user = ""
                self.build_dashboard()
        except Exception as e:
            messagebox.showerror("Error", f"Could not load cached JSON:\n{e}")

    def handle_login(self):
        if not self.login_btn.enabled:
            return
        username = self.user_entry.get().strip()
        password = self.pass_entry.get().strip()
        if not username or not password:
            messagebox.showwarning("Missing Credentials",
                                   "Please enter both your Amizone ID and password.")
            return

        self.current_user = username
        self.login_btn.set("Signing In…", enabled=False)
        self.status_lbl.config(text="Fetching your courses. This takes a few seconds.")
        threading.Thread(target=self._worker_extract,
                         args=(username, password, False), daemon=True).start()

    def _worker_extract(self, username, password, is_refresh):
        try:
            data = fetch_all_attendance(include_date_logs=True, username=username,
                                        password=password, force_login=False)
            self.root.after(0, self._on_extract_done, data, is_refresh)
        except Exception as e:
            self.root.after(0, self._on_extract_fail, str(e), is_refresh)

    def _on_extract_done(self, data, is_refresh):
        # Ignore a refresh that finishes after the user has logged out
        if is_refresh and not self.dashboard_open:
            return
        if not data:
            self._on_extract_fail("No courses returned. Verify your credentials.", is_refresh)
            return
        self.courses = data
        if is_refresh:
            self.refresh_btn.set("Refresh", enabled=True)
            if self.selected_course:
                code = self.selected_course["course_code"]
                self.selected_course = next(
                    (c for c in data if c["course_code"] == code), None)
            self.apply_subject_filter()
            self.update_kpi_cards()
            self.render_active_view()
        else:
            self.build_dashboard()

    def _on_extract_fail(self, err, is_refresh):
        if is_refresh:
            if not self.dashboard_open:
                return
            self.refresh_btn.set("Refresh", enabled=True)
        else:
            self.login_btn.set("Sign In", enabled=True)
            self.status_lbl.config(text="")
        messagebox.showerror("Sync Failed", f"Could not fetch attendance:\n\n{err}")

    # =========================================================================
    # 2. WATERLINE LAYOUT
    # =========================================================================
    def build_dashboard(self):
        self.clear_window()
        self.dashboard_open = True
        self.selected_course = None
        self.filter_mode = "ALL"
        self.phase = 0.0
        self.hit_boxes = []

        page = tk.Frame(self.root, bg=BG, padx=26, pady=16)
        page.pack(fill=tk.BOTH, expand=True)

        # Toolbar: search, filter, actions
        bar = tk.Frame(page, bg=BG)
        bar.pack(fill=tk.X)
        self.label(bar, "Waterline", 15, True).pack(side=tk.LEFT)
        user_tag = f"ID {self.current_user}" if self.current_user else "Offline snapshot"
        self.label(bar, user_tag, 9, color=MUTED).pack(side=tk.LEFT, padx=10)
        PillButton(bar, "Log Out", self.show_login_screen, self.font(10),
                   fill="#e6e6ea", hover="#d1d1d6", fg=RED, width=90, height=32
                   ).pack(side=tk.RIGHT)
        self.refresh_btn = PillButton(bar, "Refresh", self.trigger_live_refresh,
                                      self.font(10), width=96, height=32)
        self.refresh_btn.pack(side=tk.RIGHT, padx=8)
        self.segment = Segmented(
            bar, [("ALL", "All"), ("SHORTAGE", "Below 75%"), ("SAFE", "Safe")],
            self.set_filter_mode, self.font(9), width=240)
        self.segment.pack(side=tk.RIGHT, padx=8)
        self.search_var = tk.StringVar()
        box, _ = self.entry(bar, textvariable=self.search_var, width=18)
        box.pack(side=tk.RIGHT)
        self.label(bar, "Search", 9, color=MUTED).pack(side=tk.RIGHT, padx=6)

        # Headline
        self.page_title = self.label(page, "", 24, True, anchor="w", width=1)
        self.page_title.pack(fill=tk.X, pady=(16, 0))
        self.insight_lbl = self.label(page, "", 11, color=MUTED, anchor="w")
        self.insight_lbl.pack(fill=tk.X, pady=(2, 10))

        # Tanks
        holder = self.card(page)
        holder.pack(fill=tk.X)
        self.tanks = tk.Canvas(holder, bg=CARD, height=270, highlightthickness=0,
                               cursor="hand2")
        self.tanks.pack(fill=tk.X, padx=6, pady=6)
        self.tanks.bind("<Button-1>", self.on_tank_click)
        self.tanks.bind("<Configure>", lambda _: self.draw_tanks())

        self.tabs = Segmented(
            page, [("map", "Class Map"), ("logs", "Daily Log"), ("sim", "Planner")],
            self.show_tab, self.font(10), width=330)
        self.tabs.pack(pady=10)

        content = tk.Frame(page, bg=BG)
        content.pack(fill=tk.BOTH, expand=True)
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)
        self.pages = {k: self.card(content, height=100) for k in ("map", "logs", "sim")}
        for p in self.pages.values():
            p.grid(row=0, column=0, sticky="nsew")
            p.pack_propagate(False)

        self.setup_map_tab()
        self.setup_logs_tab()
        self.setup_simulator_tab()

        self.search_var.trace_add("write", lambda *_: self.draw_tanks())
        self.render_active_view()
        self.show_tab("map")
        self.animate(self.tanks)

    def show_tab(self, key):
        self.tabs.value = key
        self.tabs.draw()
        self.pages[key].tkraise()

    def totals(self):
        att = sum(c["attended"] for c in self.courses)
        tot = sum(c["total"] for c in self.courses)
        return att, tot, (att / tot * 100) if tot else 0.0

    # =========================================================================
    # 3. THE TANKS
    # =========================================================================
    def set_filter_mode(self, mode):
        self.filter_mode = mode
        self.draw_tanks()

    def matches(self, c):
        query = self.search_var.get().strip().lower()
        if self.filter_mode == "SHORTAGE" and c["percentage"] >= TARGET:
            return False
        if self.filter_mode == "SAFE" and c["percentage"] < TARGET:
            return False
        return (query in c["course_code"].lower()
                or query in c["course_name"].lower())

    def animate(self, canvas):
        # Stops by itself once this canvas is destroyed (logout)
        if not canvas.winfo_exists():
            return
        self.phase += 0.12
        self.draw_tanks()
        canvas.after(70, self.animate, canvas)

    def draw_tanks(self):
        cv = self.tanks
        cv.delete("all")
        self.hit_boxes = []
        shown = [c for c in self.courses if self.matches(c)]
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 50:
            return
        if not shown:
            cv.create_text(w / 2, h / 2, text="No matching subjects",
                           fill=MUTED, font=self.font(11))
            return

        top, bottom = 30, h - 46
        slot = min((w - 70) / len(shown), 150)
        left = (w - 50 - slot * len(shown)) / 2
        tank_w = max(slot - 18, 14)
        small = slot < 80

        for i, c in enumerate(shown):
            x1 = left + i * slot + (slot - tank_w) / 2
            x2 = x1 + tank_w
            pct = max(0, min(c["percentage"], 100))
            safe = c["percentage"] >= TARGET
            selected = self.selected_course is c
            water = "#5ac8fa" if safe else "#ff6b61"
            deep = "#007aff" if safe else "#d70015"
            round_rect(cv, x1, top, x2, bottom, 14, fill=FIELD, outline="")

            level = bottom - (bottom - top) * pct / 100
            if pct > 0:
                amp = 3 if 3 < pct < 97 else 0
                points = []
                steps = 14
                for s in range(steps + 1):
                    x = x1 + tank_w * s / steps
                    points += [x, level + amp * math.sin(self.phase + s * 0.55 + i)]
                points += [x2, bottom - 8, x2 - 3, bottom - 3, x2 - 8, bottom,
                           x1 + 8, bottom, x1 + 3, bottom - 3, x1, bottom - 8]
                cv.create_polygon(points, fill=deep if selected else water, outline="")

            if selected:
                round_rect(cv, x1 - 4, top - 4, x2 + 4, bottom + 4, 17,
                           fill="", outline=TEXT, width=2)
            cv.create_text((x1 + x2) / 2, top - 15, text=f"{c['percentage']:.1f}%",
                           fill=GREEN if safe else RED,
                           font=self.font(7 if small else 12, True))
            cv.create_text((x1 + x2) / 2, bottom + 17, text=c["course_code"],
                           fill=TEXT, font=self.font(7 if small else 10, True))
            note = (f"skip {c['can_skip']}" if safe
                    else f"need {c['classes_needed']}")
            cv.create_text((x1 + x2) / 2, bottom + 34, text=note, fill=MUTED,
                           font=self.font(7 if small else 9))
            self.hit_boxes.append((x1 - 6, x2 + 6, c))

        line = bottom - (bottom - top) * TARGET / 100
        cv.create_line(10, line, w - 44, line, fill=TEXT, dash=(5, 4), width=1)
        cv.create_text(w - 22, line, text="75%", fill=TEXT, font=self.font(9, True))

    def on_tank_click(self, event):
        hit = next((c for x1, x2, c in self.hit_boxes if x1 <= event.x <= x2), None)
        # Clicking the selected tank again, or empty space, returns to the overview
        self.selected_course = None if hit is self.selected_course else hit
        self.render_active_view()

    def trigger_live_refresh(self):
        if not self.current_user and not os.path.exists("session_cookies.json"):
            messagebox.showinfo("Login Required", "Log in first to sync live data.")
            return
        self.refresh_btn.set("Syncing…", enabled=False)
        threading.Thread(target=self._worker_extract,
                         args=(self.current_user or None, None, True),
                         daemon=True).start()

    # The refresh handler calls these two
    def apply_subject_filter(self):
        self.draw_tanks()

    def update_kpi_cards(self):
        self.render_header()

    # =========================================================================
    # 4. SELECTION & RENDERING
    # =========================================================================
    def render_active_view(self):
        self.render_header()
        self.draw_tanks()
        self.draw_map()
        self.render_logs()
        self.render_simulator()

    def render_header(self):
        c = self.selected_course
        if c is None:
            att, tot, pct = self.totals()
            gap = pct - TARGET
            low = sum(1 for s in self.courses if s["percentage"] < TARGET)
            side = "above" if gap >= 0 else "below"
            self.page_title.config(
                text=f"You're {abs(gap):.1f} points {side} the line",
                fg=GREEN if gap >= 0 else RED)
            self.insight_lbl.config(
                text=f"{pct:.1f}% overall  ·  {att} of {tot} classes  ·  "
                     f"{low} of {len(self.courses)} subjects below 75%  ·  "
                     "click a tank to look closer")
            return
        safe = c["percentage"] >= TARGET
        text = (f"{c['course_code']}: you can skip {c['can_skip']} more" if safe
                else f"{c['course_code']}: attend the next {c['classes_needed']} in a row")
        self.page_title.config(text=text, fg=GREEN if safe else RED)
        self.insight_lbl.config(
            text=f"{c['course_name']}  ·  {c['percentage']}%  ·  "
                 f"{c['attended']} of {c['total']} classes  ·  "
                 "click the tank again for the overview")

    # --- CLASS MAP: one square per class ---
    def setup_map_tab(self):
        page = self.pages["map"]
        self.map_cv = tk.Canvas(page, bg=CARD, highlightthickness=0,
                                yscrollincrement=20)
        scroll = ttk.Scrollbar(page, orient=tk.VERTICAL, command=self.map_cv.yview,
                               style="Apple.Vertical.TScrollbar")
        self.map_cv.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.map_cv.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.map_cv.bind("<Configure>", lambda _: self.draw_map())
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.map_cv.bind(seq, self.on_map_scroll)

    def on_map_scroll(self, event):
        if self.map_cv.yview() != (0.0, 1.0):
            up = event.num == 4 or event.delta > 0
            self.map_cv.yview_scroll(-1 if up else 1, "units")

    def draw_map(self):
        cv = self.map_cv
        cv.delete("all")
        w = max(cv.winfo_width(), 400)
        targets = self.courses if self.selected_course is None else [self.selected_course]
        size, gap, left = 14, 4, 92
        y = 8
        cv.create_text(12, y + 4, anchor="w", fill=MUTED, font=self.font(9),
                       text="Every class, oldest first.  Green = present, red = absent.")
        y += 22
        for c in targets:
            cv.create_text(12, y + size / 2, text=c["course_code"], anchor="w",
                           fill=TEXT, font=self.font(9, True))
            logs = list(c.get("date_logs", []))
            dates = [self.parse_date(l.get("date")) for l in logs]
            if logs and all(dates):
                logs = [l for _, l in sorted(zip(dates, logs), key=lambda t: t[0])]
            marks = []
            for log in logs:
                marks += [GREEN_BAR] * log.get("present", 0)
                marks += [RED_BAR] * log.get("absent", 0)
            x = left
            for color in marks:
                if x + size > w - 10:
                    x, y = left, y + size + gap
                round_rect(cv, x, y, x + size, y + size, 4, fill=color, outline="")
                x += size + gap
            if not marks:
                cv.create_text(left, y + size / 2, text="No date-wise logs",
                               anchor="w", fill=MUTED, font=self.font(9))
            y += size + 10
        cv.configure(scrollregion=(0, 0, w, max(y, cv.winfo_height())))
        cv.yview_moveto(0)

    @staticmethod
    def parse_date(text):
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d %b %Y",
                    "%d-%b-%Y", "%d %B %Y"):
            try:
                return datetime.strptime(str(text).strip(), fmt)
            except ValueError:
                pass
        return None

    # --- DAILY LOG ---
    def setup_logs_tab(self):
        page = self.pages["logs"]
        cols = [("code", "Course", 100), ("date", "Date", 120), ("day", "Day", 110),
                ("timings", "Timings", 170), ("status", "Status", 130)]
        self.tree = ttk.Treeview(page, columns=[c[0] for c in cols],
                                 show="headings", style="Apple.Treeview")
        for key, title, width in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="center")
        self.tree.tag_configure("present", foreground=GREEN)
        self.tree.tag_configure("absent", foreground=RED)
        self.tree.tag_configure("mixed", foreground="#a05a00")
        self.tree.tag_configure("stripe", background="#fafafb")

        scrollbar = ttk.Scrollbar(page, orient=tk.VERTICAL, command=self.tree.yview,
                                  style="Apple.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, pady=8, padx=(0, 4))
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=8)

    def render_logs(self):
        self.tree.delete(*self.tree.get_children())
        targets = self.courses if self.selected_course is None else [self.selected_course]
        row = 0
        for c in targets:
            for log in reversed(c.get("date_logs", [])):
                p, a = log.get("present", 0), log.get("absent", 0)
                if p and a:
                    status, tag = f"{p} present, {a} absent", "mixed"
                elif p:
                    status, tag = f"Present ({p})", "present"
                else:
                    status, tag = f"Absent ({a})", "absent"
                tags = (tag, "stripe") if row % 2 else (tag,)
                self.tree.insert("", tk.END, tags=tags, values=(
                    c["course_code"], log.get("date", ""), log.get("day", ""),
                    log.get("timings", ""), status))
                row += 1

    # --- PLANNER ---
    def setup_simulator_tab(self):
        box = tk.Frame(self.pages["sim"], bg=CARD, padx=24, pady=8)
        box.pack(fill=tk.BOTH, expand=True)

        self.sim_subject_lbl = self.label(box, "", 14, True, anchor="w", width=1)
        self.sim_subject_lbl.pack(fill=tk.X)
        self.sim_classes_var = tk.IntVar(value=3)
        self.sim_count_lbl = self.label(box, "", 11, True, anchor="w")
        self.sim_count_lbl.pack(fill=tk.X)
        self.slider = tk.Canvas(box, height=34, bg=CARD, highlightthickness=0,
                                cursor="hand2", takefocus=1)
        self.slider.pack(fill=tk.X, pady=0)
        self.slider.bind("<Configure>", lambda _: self.draw_slider())
        self.slider.bind("<Button-1>", self.on_slide)
        self.slider.bind("<B1-Motion>", self.on_slide)
        self.slider.bind("<Left>", lambda _: self.set_classes(self.sim_classes_var.get() - 1))
        self.slider.bind("<Right>", lambda _: self.set_classes(self.sim_classes_var.get() + 1))

        row = tk.Frame(box, bg=CARD)
        row.pack(fill=tk.X)
        self.sim_cards = {}
        for i, (key, title) in enumerate([("attend", "If you attend all"),
                                          ("skip", "If you skip all")]):
            row.columnconfigure(i, weight=1, uniform="sim")
            tile = tk.Frame(row, bg=BG, padx=16, pady=4)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0, 8) if i == 0 else (8, 0))
            self.label(tile, title, 10, color=MUTED).pack(anchor="w")
            value = self.label(tile, "--", 18, True)
            value.pack(anchor="w", pady=0)
            sub = self.label(tile, "", 10, color=MUTED)
            sub.pack(anchor="w")
            self.sim_cards[key] = (value, sub)

    def set_classes(self, n):
        self.sim_classes_var.set(max(1, min(20, n)))
        self.draw_slider()
        self.render_simulator()

    def on_slide(self, event):
        self.slider.focus_set()
        span = max(self.slider.winfo_width() - 24, 1)
        self.set_classes(round(1 + 19 * (event.x - 12) / span))

    def draw_slider(self):
        s = self.slider
        s.delete("all")
        w = max(s.winfo_width(), 100)
        x = 12 + (w - 24) * (self.sim_classes_var.get() - 1) / 19
        round_rect(s, 12, 15, w - 12, 19, 2, fill="#e3e3e8", outline="")
        s.create_rectangle(12, 15, x, 19, fill=BLUE, outline="")
        s.create_oval(x - 11, 6, x + 11, 28, fill=CARD, outline="#c7c7cc")

    def render_simulator(self):
        n = self.sim_classes_var.get()
        c = self.selected_course
        if c is None:
            att, tot, _ = self.totals()
            title = "Overall projection"
        else:
            att, tot = c["attended"], c["total"]
            title = f"{c['course_code']}  ·  {c['course_name']}"
        self.sim_subject_lbl.config(text=title)
        self.sim_count_lbl.config(text=f"Upcoming classes: {n}")

        for key, present in (("attend", att + n), ("skip", att)):
            pct = present / (tot + n) * 100
            value, sub = self.sim_cards[key]
            value.config(text=f"{pct:.1f}%", fg=GREEN if pct >= TARGET else RED)
            sub.config(text=f"{present} of {tot + n} classes")


if __name__ == "__main__":
    root = tk.Tk()
    app = AmizoneDashboard(root)
    root.mainloop()