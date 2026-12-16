#!/usr/bin/env python3
"""
frappe_install.py - interactive Frappe site setup.

Pick options in the menu, choose Install, review the plan, confirm.
If a step fails you can retry, skip or abort.

Usage:
  ./frappe_install.py                  run it
  ./frappe_install.py --dry-run        print the commands, run nothing
  ./frappe_install.py --git-url        allow adding apps by git URL
  ./frappe_install.py --init-presets   write an example presets file
  ./frappe_install.py --presets FILE   use another presets file

Presets live in ~/.frappe_presets.json . Picking one only ticks the
options for you, you can still change them before installing.

NORMAL mode:  j/k or arrows move, Enter/Space/i act, g/G top/bottom, q quit
INSERT mode:  type, Enter saves, Esc or Ctrl+C cancels the edit,
              Ctrl+U clears to the start, Ctrl+W deletes a word

Stdlib only.
"""
import argparse
import curses
import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from typing import NamedTuple

os.environ.setdefault("ESCDELAY", "25")  # make Esc respond right away

# Set to True to allow "+ Add app" with a git URL (or run with --git-url).
ENABLE_GIT_URL = False

# "default" = no version flag, use whatever ERPNext the server's bench already has.
DEFAULT_VERSION = "default"
ERPNEXT_VERSIONS = [DEFAULT_VERSION, "version-15", "version-16"]
LABEL_W = 28
PRESETS_FILE = os.path.join(os.path.expanduser("~"), ".frappe_presets.json")

# Used when the presets file does not exist. Edit the real file to change them.
EXAMPLE_PRESETS = {
    "presets": {
        "ERPNext only": {
            "erpnext": True,
            "apps": [
                "erpnext",
                "custom_settings",
                "customreports",
                "mobile_dashboard",
                "tunatheme",
                "whitelabel",
                "tuna_auth",
                "cheque_management",
                "nepalidate"
            ]
        },
    }
}

# colors for the exists / not exists labels (set up in run_menu)
GOOD_ATTR = BAD_ATTR = 0


@dataclass
class Config:
    bench_dir: str = os.environ.get("BENCH_DIR", os.path.expanduser("~/frappe-bench"))
    site: str = ""
    db_root_password: str = "tuna"
    admin_password: str = "admin"
    install_erpnext: bool = False
    erpnext_version: str = DEFAULT_VERSION
    selected: set = field(default_factory=set)  # ticked app names
    added: list = field(default_factory=list)   # apps added by hand
    urls: dict = field(default_factory=dict)    # app name -> git url
    production: bool = False
    letsencrypt: bool = False
    git_url: bool = False
    presets: dict = field(default_factory=dict)       # name -> Preset
    preset: str = ""                                   # name of the applied preset
    preset_apps: list = field(default_factory=list)    # apps that came from the preset
    notice: str = ""                                   # shown once when the menu opens


@dataclass
class Preset:
    erpnext: bool = False
    version: str = ""
    apps: list = field(default_factory=list)
    urls: dict = field(default_factory=dict)
    production: object = None
    letsencrypt: object = None


class Row(NamedTuple):
    label: str
    value: str
    kind: str  # text secret bool choice check add head sep action
    key: str


NOT_SELECTABLE = ("sep", "head")


# ---------- looking at the bench ----------

def app_dir(cfg, name):
    return os.path.join(cfg.bench_dir, "apps", name)


def app_present(cfg, name):
    return os.path.isdir(app_dir(cfg, name))


def app_branch(cfg, name):
    """Git branch of an app in the bench, or None if unknown."""
    try:
        with open(os.path.join(app_dir(cfg, name), ".git", "HEAD")) as f:
            head = f.read().strip()
    except OSError:
        return None
    prefix = "ref: refs/heads/"
    return head[len(prefix):] if head.startswith(prefix) else None


def detected_apps(cfg):
    """Apps the bench knows about, minus frappe and erpnext (own rows).

    Uses sites/apps.txt (the bench's own list, in install order) and falls
    back to the apps/ folder if that file is missing.
    """
    try:
        with open(os.path.join(cfg.bench_dir, "sites", "apps.txt")) as f:
            names = [line.strip() for line in f if line.strip()]
    except OSError:
        try:
            names = sorted(os.listdir(os.path.join(cfg.bench_dir, "apps")))
        except OSError:
            return []
    out = []
    for n in names:
        if n not in out and not n.startswith(".") and n not in ("frappe", "erpnext") \
                and app_present(cfg, n):
            out.append(n)
    return out


def app_names(cfg):
    names = detected_apps(cfg)
    for n in cfg.added + cfg.preset_apps:
        if n not in names:
            names.append(n)
    return names


def pinned(cfg):
    """True when a specific ERPNext version was chosen."""
    return cfg.erpnext_version != DEFAULT_VERSION


def erpnext_label(cfg):
    return cfg.erpnext_version if pinned(cfg) else "default branch"


def status(cfg, name):
    """'exists (branch)' or 'not exists' for an app in the bench."""
    if app_present(cfg, name):
        return f"exists ({app_branch(cfg, name) or 'detached'})"
    if name == "erpnext":
        return f"not exists - will fetch ({erpnext_label(cfg)})"
    if cfg.git_url and cfg.urls.get(name):
        return "not exists - will fetch"
    return "not exists"


def parse_app(text):
    """'name' or a git url -> (name, url)."""
    text = text.strip()
    if "://" in text or text.startswith("git@") or text.endswith(".git"):
        name = text.rstrip("/").replace(":", "/").split("/")[-1]
        return name.removesuffix(".git"), text
    return text, ""


# ---------- presets ----------

def parse_presets(data):
    """Turn the JSON data into {name: Preset}. Returns (presets, warnings)."""
    presets, warnings = {}, []
    raw = data.get("presets") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return presets, ['presets file needs a top-level "presets" object']
    for name, item in raw.items():
        if name.startswith("_"):
            continue              # "_note": "..." entries are just comments
        if not isinstance(item, dict):
            warnings.append(f"preset '{name}' skipped (not an object)")
            continue
        p = Preset(erpnext=bool(item.get("erpnext", False)))
        version = item.get("version", "")
        if version and version not in ERPNEXT_VERSIONS:
            warnings.append(f"preset '{name}': unknown version '{version}'")
            version = ""
        p.version = version
        for entry in item.get("apps", []):
            app, url = (entry, "") if isinstance(entry, str) else (
                entry.get("name", ""), entry.get("url", "")) if isinstance(entry, dict) else ("", "")
            app = app.strip()
            if app in ("erpnext", "erp_next"):
                p.erpnext = True      # ERPNext has its own row
            elif app and app not in p.apps:
                p.apps.append(app)
                if url:
                    p.urls[app] = url
        for flag in ("production", "letsencrypt"):
            if isinstance(item.get(flag), bool):
                setattr(p, flag, item[flag])
        presets[name] = p
    return presets, warnings


def load_presets(path):
    """Returns (presets, notice). Never raises."""
    try:
        with open(path) as f:
            text = f.read()
        data = json.loads(text)
    except FileNotFoundError:
        presets, _ = parse_presets(EXAMPLE_PRESETS)
        return presets, f"No presets file at {path}, showing examples (--presets FILE or --init-presets)"
    except json.JSONDecodeError as e:
        hint = " (JSON has no comments)" if "/*" in text or "//" in text else ""
        return {}, f"{os.path.basename(path)} line {e.lineno}: {e.msg}{hint}"
    except OSError as e:
        return {}, f"Could not read {path}: {e.strerror}"
    presets, warnings = parse_presets(data)
    notice = warnings[0] if warnings else ""
    if not presets and not notice:
        notice = "Presets file has no presets"
    return presets, notice


def init_presets(path):
    if os.path.exists(path):
        print(f"{path} already exists, not touching it.")
        return 1
    with open(path, "w") as f:
        json.dump(EXAMPLE_PRESETS, f, indent=2)
        f.write("\n")
    print(f"Wrote {path}. Edit it to add your own presets.")
    return 0


def apply_preset(cfg, name):
    p = cfg.presets[name]
    cfg.preset = name
    cfg.install_erpnext = p.erpnext
    if p.version:
        cfg.erpnext_version = p.version
    cfg.preset_apps = list(p.apps)
    cfg.selected = set(p.apps)
    cfg.urls.update(p.urls)
    if p.production is not None:
        cfg.production = p.production
    if p.letsencrypt is not None:
        cfg.letsencrypt = p.letsencrypt


def cycle(cfg, key, step):
    """Move a choice row forward (+1) or back (-1). Returns a message or ''."""
    if key == "preset":
        options = [""] + list(cfg.presets)
        name = options[(options.index(cfg.preset) + step) % len(options)]
        if name:
            apply_preset(cfg, name)
            return f"Preset applied: {name}"
        # back to a clean slate: untick everything, drop the preset's extra apps
        cfg.preset = ""
        cfg.preset_apps = []
        cfg.selected = set()
        cfg.install_erpnext = False
        return "No preset, all apps in this bench listed, none ticked"
    i = ERPNEXT_VERSIONS.index(cfg.erpnext_version)
    cfg.erpnext_version = ERPNEXT_VERSIONS[(i + step) % len(ERPNEXT_VERSIONS)]
    return ""


def validate(cfg):
    errs = []
    if not os.path.isdir(cfg.bench_dir):
        errs.append(f"Bench directory not found: {cfg.bench_dir}")
    if not cfg.site:
        errs.append("Site name is required")
    if not cfg.db_root_password:
        errs.append("MariaDB root password is required")
    if not cfg.admin_password:
        errs.append("Administrator password is required")
    if cfg.install_erpnext and pinned(cfg):
        frappe = app_branch(cfg, "frappe")
        if frappe and frappe.startswith("version-") and frappe != cfg.erpnext_version:
            errs.append(f"Bench frappe is {frappe}, so ERPNext must be {frappe}")
        erpnext = app_branch(cfg, "erpnext")
        if erpnext and erpnext != cfg.erpnext_version:
            errs.append(f"ERPNext in bench is {erpnext}, not {cfg.erpnext_version}")
    for n in app_names(cfg):
        if n in cfg.selected and not app_present(cfg, n) and not (cfg.git_url and cfg.urls.get(n)):
            errs.append(f"App '{n}' does not exist in the bench, untick it")
    return errs


# ---------- menu rows ----------

def mask(s):
    return "*" * len(s) if s else "(not set)"


def yes_no(flag):
    return "yes" if flag else "no"


def menu_rows(cfg):
    frappe = app_branch(cfg, "frappe")
    erpnext = app_branch(cfg, "erpnext")
    note = f"(frappe: {frappe or '?'}" + (f", erpnext in bench: {erpnext}" if erpnext else "") + ")"
    rows = [
        Row("Bench directory", cfg.bench_dir, "text", "bench_dir"),
        Row("Site name (domain)", cfg.site or "(not set)", "text", "site"),
        Row("MariaDB root password", mask(cfg.db_root_password), "secret", "db_root_password"),
        Row("Administrator password", mask(cfg.admin_password), "secret", "admin_password"),
        Row("", "", "sep", ""),
        Row("Preset", f"< {cfg.preset or '(none)'} >" if cfg.presets else "(no presets found)",
            "choice", "preset"),
        Row("", "", "sep", ""),
        Row(f"[{'x' if cfg.install_erpnext else ' '}] ERPNext", status(cfg, "erpnext"),
            "bool", "install_erpnext"),
        Row("ERPNext version", f"< {cfg.erpnext_version} >  {note}", "choice", "erpnext_version"),
        Row("", "", "sep", ""),
        Row("Apps", "(Space/Enter ticks)", "head", ""),
    ]
    for n in app_names(cfg):
        mark = "x" if n in cfg.selected else " "
        rows.append(Row(f"[{mark}] {n}", status(cfg, n), "check", n))
    if cfg.git_url:
        rows.append(Row("+ Add app", "(name or git URL)", "add", "add_app"))
    rows += [
        Row("", "", "sep", ""),
        Row("Enable production (nginx)", yes_no(cfg.production), "bool", "production"),
        Row("Issue Let's Encrypt cert", yes_no(cfg.letsencrypt), "bool", "letsencrypt"),
        Row("", "", "sep", ""),
        Row("Install", "", "action", "install"),
        Row("Abort", "", "action", "abort"),
    ]
    return rows


# ---------- screen ----------

class State:
    def __init__(self):
        self.sel = 0
        self.top = 0          # first visible row (scrolling)
        self.mode = "NORMAL"
        self.buf = ""
        self.pos = 0
        self.msg = ""


def put(win, y, x, text, attr=0):
    """addstr that never raises (small or resized terminals)."""
    h, w = win.getmaxyx()
    if 0 <= y < h and 0 <= x < w - 1:
        try:
            win.addstr(y, x, text[: w - x - 1], attr)
        except curses.error:
            pass


def value_attr(value):
    if value.startswith("exists"):
        return GOOD_ATTR
    if value.startswith("not exists"):
        return BAD_ATTR
    return 0


def set_cursor(visible):
    try:
        curses.curs_set(1 if visible else 0)
    except curses.error:
        pass


def draw(win, cfg, st):
    rows = menu_rows(cfg)
    h, w = win.getmaxyx()
    body_top, body_h = 2, max(1, h - 4)

    # keep the selected row on screen
    st.top = min(st.top, st.sel)
    if st.sel >= st.top + body_h:
        st.top = st.sel - body_h + 1

    win.erase()
    put(win, 0, 2, "Frappe setup", curses.A_BOLD)
    if cfg.notice:
        put(win, 1, 2, cfg.notice, curses.A_BOLD)
    cursor = None

    for i in range(st.top, min(len(rows), st.top + body_h)):
        row = rows[i]
        y = body_top + i - st.top
        if row.kind == "sep":
            continue
        if row.kind == "head":
            put(win, y, 2, f"{row.label:<{LABEL_W}} {row.value}", curses.A_BOLD | curses.A_UNDERLINE)
        elif st.mode == "INSERT" and i == st.sel:
            shown = "*" * len(st.buf) if row.kind == "secret" else st.buf
            put(win, y, 2, f"{row.label[:LABEL_W]:<{LABEL_W}} {shown}", curses.A_BOLD)
            cursor = (y, 2 + LABEL_W + 1 + st.pos)
        elif i == st.sel:
            put(win, y, 2, f"{row.label[:LABEL_W]:<{LABEL_W}} {row.value}", curses.A_REVERSE)
        else:
            put(win, y, 2, row.label[:LABEL_W])
            put(win, y, 2 + LABEL_W + 1, row.value, value_attr(row.value))

    if st.msg:
        put(win, h - 2, 2, st.msg, curses.A_BOLD)
    if st.mode == "INSERT":
        badge, attr = " INSERT ", curses.A_REVERSE | curses.A_BOLD
        hint = " Enter: save   Esc/Ctrl+C: cancel   Ctrl+U: clear   Ctrl+W: del word"
    else:
        badge, attr = " NORMAL ", curses.A_REVERSE
        hint = " j/k: move   Enter/Space: tick/edit/cycle   q: quit"
    put(win, h - 1, 0, badge, attr)
    put(win, h - 1, len(badge), hint)

    if cursor:
        set_cursor(True)
        try:
            win.move(cursor[0], min(cursor[1], w - 2))
        except curses.error:
            pass
    else:
        set_cursor(False)
    win.refresh()


# ---------- key handling ----------

ESC, CTRL_C, CTRL_A, CTRL_E, CTRL_U, CTRL_W = 27, 3, 1, 5, 21, 23
ENTER = (10, 13, curses.KEY_ENTER)
BACKSPACE = (127, 8, curses.KEY_BACKSPACE)


def save_edit(cfg, st, row):
    """Apply the INSERT buffer to the config."""
    if row.kind == "add":
        name, url = parse_app(st.buf)
        if not name:
            return
        if name in ("frappe", "erpnext"):
            st.msg = f"'{name}' has its own row"
            return
        if name not in app_names(cfg):
            cfg.added.append(name)
        if url:
            cfg.urls[name] = url
        cfg.selected.add(name)
        return

    if row.kind == "secret":
        value = st.buf            # passwords keep their spaces
    else:
        value = st.buf.strip()
    if not value:
        return                    # empty keeps the old value
    if row.key == "bench_dir":
        value = os.path.abspath(os.path.expanduser(value))
    setattr(cfg, row.key, value)


def handle_insert(cfg, st, row, key):
    code = ord(key) if isinstance(key, str) else key

    if code in (ESC, CTRL_C):
        st.mode, st.msg = "NORMAL", "Edit cancelled"
    elif code in ENTER:
        st.msg = ""
        save_edit(cfg, st, row)
        st.mode = "NORMAL"
    elif code in BACKSPACE:
        if st.pos > 0:
            st.buf = st.buf[: st.pos - 1] + st.buf[st.pos:]
            st.pos -= 1
    elif code == curses.KEY_DC:
        st.buf = st.buf[: st.pos] + st.buf[st.pos + 1:]
    elif code == curses.KEY_LEFT:
        st.pos = max(0, st.pos - 1)
    elif code == curses.KEY_RIGHT:
        st.pos = min(len(st.buf), st.pos + 1)
    elif code in (curses.KEY_HOME, CTRL_A):
        st.pos = 0
    elif code in (curses.KEY_END, CTRL_E):
        st.pos = len(st.buf)
    elif code == CTRL_U:
        st.buf, st.pos = st.buf[st.pos:], 0
    elif code == CTRL_W:
        head = st.buf[: st.pos].rstrip()
        head = head[: head.rfind(" ") + 1]
        st.buf, st.pos = head + st.buf[st.pos:], len(head)
    elif isinstance(key, str) and key.isprintable():
        st.buf = st.buf[: st.pos] + key + st.buf[st.pos:]
        st.pos += 1


def move(rows, sel, step):
    sel = (sel + step) % len(rows)
    while rows[sel].kind in NOT_SELECTABLE:
        sel = (sel + step) % len(rows)
    return sel


def handle_normal(cfg, st, rows, key):
    """Returns 'install', 'quit' or None."""
    code = ord(key) if isinstance(key, str) else key
    st.msg = ""

    if code in (ord("q"), CTRL_C):
        return "quit"
    if code in (curses.KEY_UP, ord("k")):
        st.sel = move(rows, st.sel, -1)
    elif code in (curses.KEY_DOWN, ord("j")):
        st.sel = move(rows, st.sel, +1)
    elif code in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l")):
        if rows[st.sel].kind == "choice":
            step = +1 if code in (curses.KEY_RIGHT, ord("l")) else -1
            st.msg = cycle(cfg, rows[st.sel].key, step)
    elif code == ord("g"):
        st.sel = 0
    elif code == ord("G"):
        st.sel = len(rows) - 1
    elif code in ENTER + (ord("i"), ord(" ")):
        row = rows[st.sel]
        if row.kind == "bool":
            setattr(cfg, row.key, not getattr(cfg, row.key))
        elif row.kind == "check":
            cfg.selected ^= {row.key}
        elif row.kind == "choice":
            st.msg = cycle(cfg, row.key, +1)
        elif row.kind in ("text", "add"):
            st.buf = getattr(cfg, row.key) if row.kind == "text" else ""
            st.pos, st.mode = len(st.buf), "INSERT"
        elif row.kind == "secret":
            st.buf, st.pos, st.mode = "", 0, "INSERT"
        elif row.key == "abort":
            return "quit"
        elif row.key == "install":
            errs = validate(cfg)
            if errs:
                st.msg = errs[0]
            else:
                return "install"
    return None


def setup_colors():
    global GOOD_ATTR, BAD_ATTR
    try:
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_GREEN, -1)
            curses.init_pair(2, curses.COLOR_RED, -1)
            GOOD_ATTR, BAD_ATTR = curses.color_pair(1), curses.color_pair(2)
    except curses.error:
        pass  # no colors, the words still say it


def run_menu(win, cfg):
    """True if the user chose Install, False if they aborted."""
    curses.raw()  # Ctrl+C becomes a normal key instead of killing the script
    win.keypad(True)
    setup_colors()
    st = State()

    while True:
        rows = menu_rows(cfg)
        st.sel = min(st.sel, len(rows) - 1)
        draw(win, cfg, st)
        try:
            key = win.get_wch()
        except KeyboardInterrupt:
            key = chr(CTRL_C)
        except curses.error:
            continue
        if key == curses.KEY_RESIZE:
            continue

        if st.mode == "INSERT":
            handle_insert(cfg, st, rows[st.sel], key)
        else:
            result = handle_normal(cfg, st, rows, key)
            if result:
                return result == "install"


# ---------- running the steps ----------

def build_steps(cfg):
    """List of (description, command, command shown to the user)."""
    steps = []

    def add(desc, cmd, shown=None):
        steps.append((desc, cmd, shown or cmd))

    chosen = [n for n in app_names(cfg) if n in cfg.selected]

    if cfg.install_erpnext and not app_present(cfg, "erpnext"):
        flag = ["--branch", cfg.erpnext_version] if pinned(cfg) else []
        add(f"Fetch erpnext ({erpnext_label(cfg)})", ["bench", "get-app", *flag, "erpnext"])
    for n in chosen:
        if cfg.git_url and cfg.urls.get(n) and not app_present(cfg, n):
            add(f"Fetch {n}", ["bench", "get-app", cfg.urls[n]])

    add("Create site",
        ["bench", "new-site", cfg.site,
         "--mariadb-root-password", cfg.db_root_password,
         "--admin-password", cfg.admin_password],
        ["bench", "new-site", cfg.site,
         "--mariadb-root-password", "****", "--admin-password", "****"])

    if cfg.install_erpnext:
        add("Install erpnext", ["bench", "--site", cfg.site, "install-app", "erpnext"])
    for n in chosen:
        add(f"Install {n}", ["bench", "--site", cfg.site, "install-app", n])

    if cfg.production:
        add("Set up nginx", ["sudo", "bench", "setup", "nginx", "--yes"])
        add("Reload nginx", ["sudo", "systemctl", "reload", "nginx"])
    if cfg.letsencrypt:
        add("Issue certificate", ["sudo", "bench", "setup", "lets-encrypt", cfg.site])
    return steps


def ask(prompt):
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return ""


def run_step(desc, cmd, shown, cwd, dry_run):
    """Run one step. Returns False if the user aborts."""
    print(f"==> {desc}\n    $ {shlex.join(shown)}")
    if dry_run:
        return True
    while True:
        try:
            code = subprocess.run(cmd, cwd=cwd).returncode
        except OSError as e:
            print(f"!! {e}")
            code = 127
        if code == 0:
            return True
        print(f"!! Failed (exit {code}): {desc}")
        choice = ""
        while choice not in ("r", "s", "a"):
            choice = ask("[r]etry / [s]kip / [a]bort? ")
            if choice == "" and not sys.stdin.isatty():
                choice = "a"
        if choice == "s":
            return True
        if choice == "a":
            return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print commands, run nothing")
    parser.add_argument("--git-url", action="store_true", help="allow adding apps by git URL")
    parser.add_argument("--presets", default=PRESETS_FILE, help="presets JSON file")
    parser.add_argument("--init-presets", action="store_true", help="write an example presets file")
    args = parser.parse_args()

    if args.init_presets:
        return init_presets(args.presets)

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("This script needs an interactive terminal.")

    cfg = Config(git_url=ENABLE_GIT_URL or args.git_url)
    cfg.presets, cfg.notice = load_presets(args.presets)

    if not curses.wrapper(run_menu, cfg):
        print("Aborted.")
        return 1

    steps = build_steps(cfg)
    print(f"\nPlan (in {cfg.bench_dir}):")
    for i, (desc, _, shown) in enumerate(steps, 1):
        print(f"  {i}. {desc}: {shlex.join(shown)}")
    if ask("\nProceed? [y/N] ") != "y":
        print("Aborted.")
        return 1

    print()
    for desc, cmd, shown in steps:
        if not run_step(desc, cmd, shown, cfg.bench_dir, args.dry_run):
            print("Aborted.")
            return 1
    print("\nDone." + (" (dry run, nothing executed)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)
