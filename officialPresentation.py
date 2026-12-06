"""Native Tk presentation shared by the chooser and Official workspace."""
import tkinter as tk
from tkinter import ttk

COLORS = {
    "canvas": "#F6F8FC", "surface": "#FFFFFF", "ink": "#202124",
    "muted": "#5F6368", "line": "#DADCE0", "blue": "#1A73E8",
    "blue_light": "#E8F0FE", "green": "#188038", "green_light": "#E6F4EA",
    "yellow": "#F9AB00", "yellow_light": "#FEF7E0", "red": "#D93025",
}

def configure_styles(window, ttk_module=ttk):
    window.option_add(f"*{window.winfo_name()}*Font", ("Segoe UI", 10))
    s = ttk_module.Style(window)
    try: s.theme_use("clam")
    except tk.TclError: pass
    s.configure("TFrame", background=COLORS["canvas"])
    s.configure("Surface.TFrame", background=COLORS["surface"])
    s.configure("TLabel", background=COLORS["canvas"], foreground=COLORS["ink"], font=("Segoe UI", 10))
    s.configure("Muted.TLabel", foreground=COLORS["muted"])
    s.configure("Title.TLabel", font=("Segoe UI Semibold", 24), foreground=COLORS["ink"])
    s.configure("OfficialTitle.TLabel", font=("Segoe UI Semibold", 28), foreground=COLORS["ink"])
    s.configure("Subtitle.TLabel", font=("Segoe UI", 11), foreground=COLORS["muted"])
    s.configure("CardTitle.TLabel", font=("Segoe UI Semibold", 12), background=COLORS["surface"])
    s.configure("Metric.TLabel", font=("Segoe UI Semibold", 25), background=COLORS["surface"])
    s.configure("Field.TLabel", font=("Segoe UI Semibold", 10), background=COLORS["surface"])
    s.configure("TEntry", padding=(11, 10), fieldbackground=COLORS["surface"], foreground=COLORS["ink"])
    s.configure("TCombobox", padding=(10, 9), fieldbackground=COLORS["surface"])
    s.configure("TButton", padding=(13, 9), font=("Segoe UI Semibold", 10))
    s.configure("Primary.TButton", background=COLORS["blue"], foreground="#FFFFFF", borderwidth=0)
    s.map("Primary.TButton", background=[("active", "#1765CC"), ("disabled", "#AECBFA")], foreground=[("disabled", "#FFFFFF")])
    s.configure("Secondary.TButton", background=COLORS["surface"], foreground=COLORS["blue"], bordercolor=COLORS["line"])
    s.map("Secondary.TButton", background=[("active", COLORS["blue_light"])])
    s.configure("Nav.TButton", anchor="w", padding=(15, 11), background=COLORS["canvas"], foreground="#3C4043", borderwidth=0, font=("Segoe UI", 10))
    s.map("Nav.TButton", background=[("active", "#E8EAED")], foreground=[("active", COLORS["ink"])])
    s.configure("NavActive.TButton", anchor="w", padding=(15, 11), background=COLORS["blue_light"], foreground=COLORS["blue"], borderwidth=0, font=("Segoe UI Semibold", 10))
    s.configure("Treeview", rowheight=42, background=COLORS["surface"], fieldbackground=COLORS["surface"], foreground=COLORS["ink"], borderwidth=0)
    s.configure("Treeview.Heading", font=("Segoe UI Semibold", 9), background="#F8F9FA", foreground=COLORS["muted"], relief="flat", padding=10)
    s.map("Treeview", background=[("selected", COLORS["blue_light"])], foreground=[("selected", COLORS["ink"])])

def message_editor(parent, content, readonly=False):
    frame = ttk.Frame(parent, style="Surface.TFrame")
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    editor = tk.Text(
        frame, height=10, width=1, wrap="word", padx=12, pady=10,
        font=("Segoe UI", 10), bg=COLORS["surface"],
        fg=COLORS["ink"], insertbackground=COLORS["ink"], relief="flat",
        borderwidth=0, highlightthickness=1, highlightbackground=COLORS["line"],
        highlightcolor=COLORS["blue"], undo=not readonly,
    )
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=editor.yview)
    editor.configure(yscrollcommand=scrollbar.set)
    editor.grid(row=0, column=0, sticky="nsew")
    scrollbar.grid(row=0, column=1, sticky="ns")
    editor.insert("1.0", content)
    if readonly:
        editor.configure(state="disabled")
    return frame, editor

