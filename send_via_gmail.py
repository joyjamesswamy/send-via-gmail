#!/usr/bin/env python3
"""Send via Gmail: right-click a file, pick a sender account, enter a recipient, send."""

import io
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from email.message import EmailMessage
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import unquote, urlparse

APP = "send-via-gmail"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP
CREDENTIALS_FILE = CONFIG_DIR / "credentials.json"
ACCOUNTS_DIR = CONFIG_DIR / "accounts"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/contacts.other.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]
AVATAR_PALETTE = ["#1a73e8", "#d93025", "#188038", "#e37400",
                  "#9334e6", "#007b83", "#c2185b", "#5f6368"]
MAX_BYTES = 25 * 1024 * 1024  # Gmail attachment limit
EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
ADD_ACCOUNT = "+ Add Google account…"

CHROME_CANDIDATES = ["google-chrome", "google-chrome-stable", "chrome"]


class AppError(Exception):
    """An error whose message is safe to show to the user as-is."""


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------
def notify(title: str, message: str, error: bool = False) -> None:
    try:
        subprocess.run(
            ["notify-send", "-a", "Send via Gmail",
             "-i", "dialog-error" if error else "mail-send", title, message],
            check=True, timeout=5,
        )
    except Exception:
        root = tk.Tk()
        root.withdraw()
        (messagebox.showerror if error else messagebox.showinfo)(title, message)
        root.destroy()


def chrome_path() -> str | None:
    for name in CHROME_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    return None


# --------------------------------------------------------------------------
# Account storage: one token file per authorized Gmail address
# --------------------------------------------------------------------------
def _safe_stem(email: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", email.lower()).strip("_")


def _safe_name(email: str) -> str:
    return _safe_stem(email) + ".json"


def _contacts_path(email: str) -> Path:
    return ACCOUNTS_DIR / (_safe_stem(email) + "_contacts.json")


def _save_account(creds, email: str) -> None:
    ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
    path = ACCOUNTS_DIR / _safe_name(email)
    path.write_text(json.dumps({"email": email, "creds": json.loads(creds.to_json())}))
    os.chmod(path, 0o600)


def _load_account(path: Path):
    """Returns (email, creds) for a stored account, refreshing the token if needed."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    data = json.loads(path.read_text())
    creds = Credentials.from_authorized_user_info(data["creds"], SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())  # raises if the grant was revoked
            _save_account(creds, data["email"])
        else:
            raise AppError(f"{data['email']} needs to sign in again.")
    return data["email"], creds


def list_accounts() -> dict[str, Path]:
    """Known, working accounts: email -> token file path. Broken ones are skipped."""
    if not ACCOUNTS_DIR.exists():
        return {}
    accounts = {}
    for path in sorted(ACCOUNTS_DIR.glob("*.json")):
        try:
            email, _creds = _load_account(path)
            accounts[email] = path
        except Exception:
            continue  # revoked/corrupt: treat as not-yet-authorized, skip silently
    return accounts


def add_account() -> str:
    """Runs the OAuth consent flow in Chrome (if installed) and stores the new account."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CREDENTIALS_FILE.exists():
        raise AppError(f"Missing {CREDENTIALS_FILE}. See README.md, step 1.")

    # Google silently adds the "openid" scope whenever userinfo.email is requested.
    # Without this, oauthlib treats that harmless addition as a hard error.
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"

    chrome = chrome_path()
    if chrome:
        # Tells Python's webbrowser module to prefer Chrome, so the consent screen
        # opens in your Chrome profile and reuses whichever Google accounts are
        # already logged in there (Google's own account-picker lets you choose).
        os.environ["BROWSER"] = chrome

    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")

    # Resolve the signed-in address via the standard userinfo.email scope — this
    # is the normal, minimal-permission way to find out who just signed in.
    from googleapiclient.discovery import build
    userinfo = build("oauth2", "v2", credentials=creds, cache_discovery=False) \
        .userinfo().get().execute()
    email = userinfo.get("email")
    if not email:
        raise AppError("Signed in, but couldn't read the account's email address.")
    _save_account(creds, email)

    try:
        _save_contacts(email, fetch_contacts(creds))
    except Exception:
        pass  # contacts are a nice-to-have; sending still works without them

    return email


# --------------------------------------------------------------------------
# Contacts (for To-field autocomplete, like Gmail compose)
# --------------------------------------------------------------------------
def _merge_person(person: dict, out: dict) -> None:
    names = person.get("names", [])
    name = names[0]["displayName"] if names else ""
    for addr in person.get("emailAddresses", []):
        email = addr.get("value")
        if not email:
            continue
        if email not in out:
            out[email] = {"name": name, "email": email}
        elif name and not out[email]["name"]:
            out[email]["name"] = name


def fetch_contacts(creds) -> list[dict]:
    """Pulls name + email pairs from saved Contacts AND Gmail's auto-collected
    'Other contacts' (people you've emailed but never explicitly saved) — this
    second set is most of what Gmail's own compose autocomplete suggests."""
    from googleapiclient.discovery import build

    service = build("people", "v1", credentials=creds, cache_discovery=False)
    out: dict[str, dict] = {}

    page_token = None
    while True:
        resp = service.people().connections().list(
            resourceName="people/me", personFields="names,emailAddresses",
            pageSize=1000, pageToken=page_token,
        ).execute()
        for person in resp.get("connections", []):
            _merge_person(person, out)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    page_token = None
    while True:
        resp = service.otherContacts().list(
            readMask="names,emailAddresses", pageSize=1000, pageToken=page_token,
        ).execute()
        for person in resp.get("otherContacts", []):
            _merge_person(person, out)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return list(out.values())


def _save_contacts(email: str, contacts: list[dict]) -> None:
    ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
    path = _contacts_path(email)
    path.write_text(json.dumps(contacts))
    os.chmod(path, 0o600)


def load_contacts(email: str) -> list[dict]:
    path = _contacts_path(email)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text())
    except Exception:
        return []


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------
def build_message(sender: str, to: str, files: list[Path]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = files[0].name if len(files) == 1 else f"{len(files)} files"
    msg.set_content(
        "Sent from my Linux desktop with Send via Gmail.\n\n"
        "Attached: " + ", ".join(f.name for f in files)
    )
    for f in files:
        ctype, encoding = mimetypes.guess_type(f.name)
        if ctype is None or encoding:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(f.read_bytes(), maintype=maintype, subtype=subtype, filename=f.name)
    return msg


def send(sender_path: Path, sender_email: str, to: str, paths: list[Path]) -> None:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseUpload

    _email, creds = _load_account(sender_path)

    tmp = Path(tempfile.mkdtemp(prefix=f"{APP}-"))
    try:
        files = []
        for p in paths:
            if p.is_dir():  # folders are zipped automatically
                archive = shutil.make_archive(str(tmp / p.name), "zip", root_dir=p.parent, base_dir=p.name)
                files.append(Path(archive))
            else:
                files.append(p)

        if sum(f.stat().st_size for f in files) > MAX_BYTES:
            raise AppError("Attachments exceed Gmail's 25 MB limit.")

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        msg = build_message(sender_email, to, files)
        media = MediaIoBaseUpload(io.BytesIO(msg.as_bytes()), mimetype="message/rfc822")
        service.users().messages().send(userId="me", media_body=media).execute()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, AppError):
        return str(exc)
    try:
        from googleapiclient.errors import HttpError
        if isinstance(exc, HttpError):
            return f"Gmail API error ({exc.resp.status}): {exc._get_reason()}"
    except ImportError:
        pass
    return f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------
# Popup
# --------------------------------------------------------------------------
class Popup:
    def __init__(self, paths: list[Path]):
        self.paths = paths
        self.results: queue.Queue = queue.Queue()
        self.accounts = list_accounts()  # email -> token path

        self.root = root = tk.Tk()
        root.title("Send via Gmail")
        root.resizable(False, False)

        frame = ttk.Frame(root, padding=16)
        frame.grid()

        label = paths[0].name if len(paths) == 1 else f"{len(paths)} files"
        if len(label) > 45:
            label = label[:42] + "…"
        ttk.Label(frame, text=f"Send \u201c{label}\u201d").grid(row=0, column=0, columnspan=2, sticky="w")

        ttk.Label(frame, text="From:").grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.from_var = tk.StringVar()
        self.from_box = ttk.Combobox(
            frame, textvariable=self.from_var, state="readonly", width=34,
            values=list(self.accounts) + [ADD_ACCOUNT],
        )
        if self.accounts:
            self.from_box.current(0)
        else:
            self.from_var.set(ADD_ACCOUNT)
        self.from_box.grid(row=1, column=1, pady=(10, 0), sticky="w")
        self.from_box.bind("<<ComboboxSelected>>", self.on_from_selected)

        ttk.Label(frame, text="To:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.email = tk.StringVar()
        self.entry = ttk.Entry(frame, textvariable=self.email, width=36)
        self.entry.grid(row=2, column=1, pady=(6, 0), sticky="w")
        self.entry.bind("<KeyRelease>", self.on_to_keyrelease)
        self.entry.bind("<FocusOut>", lambda _e: self.root.after(150, self._hide_suggestions))
        self.entry.bind("<Down>", self._move_active_down)
        self.entry.bind("<Up>", self._move_active_up)
        self.entry.bind("<Return>", self._entry_return)
        self.entry.bind("<Escape>", lambda _e: self._hide_suggestions())

        self.contacts: list[dict] = []
        self.suggest_win = None
        self.suggest_frame = None
        self._rows: list[tuple] = []   # (row_frame, name_label, email_label)
        self._matches: list[dict] = []
        self._active = -1
        if self.accounts:
            self.contacts = load_contacts(list(self.accounts)[0])

        self.status = ttk.Label(frame, text="", foreground="#b00020", wraplength=320)
        self.status.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=root.destroy)
        self.cancel_btn.pack(side="left", padx=(0, 6))
        self.send_btn = ttk.Button(buttons, text="Send", command=self.on_send)
        self.send_btn.pack(side="left")

        root.bind("<Return>", lambda _e: self.on_send())
        root.bind("<Escape>", lambda _e: root.destroy())

        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_width()) // 2
        y = (root.winfo_screenheight() - root.winfo_height()) // 3
        root.geometry(f"+{x}+{y}")
        root.attributes("-topmost", True)
        self.entry.focus_set()

    # -- adding an account -------------------------------------------------
    def on_from_selected(self, _evt=None) -> None:
        selected = self.from_var.get()
        if selected != ADD_ACCOUNT:
            self.contacts = load_contacts(selected)
            return
        self.status.config(text="Opening Google sign-in in Chrome\u2026", foreground="#555555")
        for w in (self.send_btn, self.from_box, self.entry):
            w.state(["disabled"])
        threading.Thread(target=self._add_account_worker, daemon=True).start()
        self.root.after(100, self._poll_add_account)

    def _add_account_worker(self) -> None:
        try:
            email = add_account()
            self.results.put(("account_ok", email))
        except Exception as exc:  # noqa: BLE001
            self.results.put(("account_err", friendly_error(exc)))

    def _poll_add_account(self) -> None:
        try:
            kind, payload = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self._poll_add_account)
            return
        for w in (self.send_btn, self.from_box, self.entry):
            w.state(["!disabled"])
        if kind == "account_ok":
            self.accounts[payload] = ACCOUNTS_DIR / _safe_name(payload)
            self.from_box["values"] = list(self.accounts) + [ADD_ACCOUNT]
            self.from_var.set(payload)
            self.contacts = load_contacts(payload)
            self.status.config(text="")
        else:
            self.from_var.set(next(iter(self.accounts), ADD_ACCOUNT))
            self.status.config(text=payload, foreground="#b00020")

    # -- To-field autocomplete, styled like Gmail compose --------------------
    def on_to_keyrelease(self, event) -> None:
        if event.keysym in ("Up", "Down", "Return", "Escape", "Tab"):
            return
        query = self.email.get().strip().lower()
        if not query or not self.contacts:
            self._hide_suggestions()
            return
        matches = [
            c for c in self.contacts
            if query in c["email"].lower() or query in c.get("name", "").lower()
        ][:8]
        if matches:
            self._show_suggestions(matches)
        else:
            self._hide_suggestions()

    def _show_suggestions(self, matches: list[dict]) -> None:
        if self.suggest_win is None:
            self.suggest_win = tk.Toplevel(self.root)
            self.suggest_win.overrideredirect(True)
            self.suggest_win.attributes("-topmost", True)
            self.suggest_frame = tk.Frame(self.suggest_win, bg="white", bd=1, relief="solid")
            self.suggest_frame.pack(fill="both", expand=True)

        self._matches = matches
        for child in self.suggest_frame.winfo_children():
            child.destroy()
        self._rows = []
        self._active = -1

        for i, c in enumerate(matches):
            row = tk.Frame(self.suggest_frame, bg="white", cursor="hand2")
            row.pack(fill="x")

            color = AVATAR_PALETTE[sum(ord(ch) for ch in c["email"]) % len(AVATAR_PALETTE)]
            letter = (c.get("name") or c["email"])[0].upper()
            avatar = tk.Canvas(row, width=28, height=28, bg="white", highlightthickness=0)
            avatar.create_oval(1, 1, 27, 27, fill=color, outline=color)
            avatar.create_text(14, 14, text=letter, fill="white", font=("Sans", 10, "bold"))
            avatar.pack(side="left", padx=(8, 8), pady=6)

            text_col = tk.Frame(row, bg="white")
            text_col.pack(side="left", fill="both", expand=True, pady=4)
            name_label = tk.Label(
                text_col, text=c.get("name") or c["email"], anchor="w", bg="white",
                font=("Sans", 9, "bold" if c.get("name") else "normal"),
            )
            name_label.pack(fill="x")
            email_label = tk.Label(text_col, text=c["email"], anchor="w",
                                    bg="white", fg="#5f6368", font=("Sans", 8))
            if c.get("name"):
                email_label.pack(fill="x")

            for widget in (row, avatar, text_col, name_label, email_label):
                widget.bind("<Button-1>", lambda _e, idx=i: self._pick(idx))
                widget.bind("<Enter>", lambda _e, idx=i: self._set_active(idx))

            self._rows.append((row, name_label, email_label))

        self.suggest_frame.update_idletasks()
        width = max(self.entry.winfo_width(), 280)
        height = self.suggest_frame.winfo_reqheight()
        x = self.entry.winfo_rootx()
        y = self.entry.winfo_rooty() + self.entry.winfo_height()
        self.suggest_win.geometry(f"{width}x{height}+{x}+{y}")
        self.suggest_win.deiconify()

    def _hide_suggestions(self) -> None:
        if self.suggest_win is not None:
            self.suggest_win.withdraw()
        self._active = -1

    def _set_active(self, idx: int) -> None:
        if 0 <= self._active < len(self._rows):
            frame, name_label, email_label = self._rows[self._active]
            frame.config(bg="white"); name_label.config(bg="white"); email_label.config(bg="white")
        self._active = idx
        if 0 <= idx < len(self._rows):
            frame, name_label, email_label = self._rows[idx]
            frame.config(bg="#e8f0fe"); name_label.config(bg="#e8f0fe"); email_label.config(bg="#e8f0fe")

    def _move_active_down(self, _evt=None) -> str | None:
        if not self._rows or self.suggest_win is None or not self.suggest_win.winfo_viewable():
            return None
        self._set_active(min(self._active + 1, len(self._rows) - 1))
        return "break"

    def _move_active_up(self, _evt=None) -> str | None:
        if not self._rows or self.suggest_win is None or not self.suggest_win.winfo_viewable():
            return None
        self._set_active(max(self._active - 1, 0))
        return "break"

    def _entry_return(self, _evt=None) -> str | None:
        if self._rows and self.suggest_win is not None and self.suggest_win.winfo_viewable() and self._active >= 0:
            self._pick(self._active)
            return "break"
        return None  # let it fall through to the root's <Return> -> Send

    def _pick(self, idx: int) -> None:
        self.email.set(self._matches[idx]["email"])
        self._hide_suggestions()
        self.entry.focus_set()
        self.entry.icursor("end")

    # -- sending -------------------------------------------------------------
    def on_send(self) -> None:
        if str(self.send_btn["state"]) == "disabled":
            return
        sender = self.from_var.get()
        if sender not in self.accounts:
            self.status.config(text="Pick a \u201cFrom\u201d account first.")
            return
        to = self.email.get().strip()
        if not EMAIL_RE.match(to):
            self.status.config(text="Enter a valid recipient email address.")
            return
        self.status.config(text="Sending\u2026", foreground="#555555")
        for w in (self.send_btn, self.cancel_btn, self.entry, self.from_box):
            w.state(["disabled"])
        threading.Thread(target=self.worker, args=(sender, to), daemon=True).start()
        self.root.after(100, self.poll)

    def worker(self, sender: str, to: str) -> None:
        try:
            send(self.accounts[sender], sender, to, self.paths)
            self.results.put(("ok", to))
        except Exception as exc:  # noqa: BLE001
            self.results.put(("err", friendly_error(exc)))

    def poll(self) -> None:
        try:
            kind, payload = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return
        self.root.destroy()
        if kind == "ok":
            notify("Email sent", f"Sent to {payload}")
        else:
            notify("Could not send email", payload, error=True)

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    paths = []
    for arg in sys.argv[1:]:
        if arg.startswith("file://"):
            arg = unquote(urlparse(arg).path)
        p = Path(arg)
        if p.exists():
            paths.append(p.resolve())

    if not paths:
        notify("Send via Gmail", "No file selected.", error=True)
        return 1

    Popup(paths).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
