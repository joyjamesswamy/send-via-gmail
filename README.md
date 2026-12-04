# 📬 Send via Gmail

> A Linux desktop utility that adds a **"Send via Gmail"** option to your file manager's right-click menu — pick a file, pick a sender account, type a recipient (with Gmail-style autocomplete), hit Send. No browser, no manual upload.

---

## 🧠 Why this exists

Sending a file over Gmail from a Linux desktop normally means: open browser → open Gmail → click Compose → click the paperclip → browse to the file → wait for upload → type the recipient → send. This collapses that into: **right-click → type name → Send**.

---

## ✨ Features

- 🖱️ **Right-click integration** — works from Nautilus (GNOME Files), Nemo, Dolphin, and Caja
- 📎 **Automatic attachment** — select a file (or several, or a folder — folders get zipped automatically)
- 👥 **Multi-account support** — authorize more than one Gmail address, pick which one to send *from* via a dropdown
- 🔐 **Chrome-based sign-in** — the Google consent screen opens inside Chrome, so it reuses whichever Google accounts are already logged in there
- 🔎 **Autocomplete on the "To" field** — styled like Gmail's own compose window: colored initial-letter avatars, bold names, gray email underneath, arrow-key navigation
- 🧑‍🤝‍🧑 **Pulls from two contact sources** — your saved Google Contacts *and* Gmail's auto-collected "Other contacts" (people you've emailed but never explicitly saved — this is most of what Gmail's own autocomplete shows)
- 🔔 **Desktop notifications** — success or error, via `notify-send`
- 🔒 **Minimal permissions** — only `gmail.send` (can't read your mail), `contacts.readonly`, `contacts.other.readonly`, and `userinfo.email`

---

## 🏗️ How it's built

| Piece | Role |
|---|---|
| `send_via_gmail.py` | The whole app: Tkinter popup, OAuth flow, Gmail API send, People API contacts, desktop notifications |
| `install.sh` | Sets up a private virtualenv, a launcher script, and registers right-click entries for whichever file manager is installed |
| `nautilus_extension.py` | Gives GNOME Files a top-level menu entry (needs `python3-nautilus`) instead of the fallback Scripts submenu |
| `README.md` | This file |
| `.gitignore` | Keeps `credentials.json`, saved account tokens, and `__pycache__` out of version control |

**Account storage:** each authorized Gmail address gets its own token file under `~/.config/send-via-gmail/accounts/`, chmod'd `600`. A matching `*_contacts.json` cache holds that account's contacts so they don't need to be re-fetched on every send.

---

## 🚀 Setup

### 1. Create a Google Cloud project
Go to [console.cloud.google.com](https://console.cloud.google.com), create a project.

### 2. Enable the APIs
**APIs & Services → Library** → enable:
- **Gmail API**
- **People API** (powers the contacts autocomplete)

### 3. Configure the OAuth consent screen
**APIs & Services → OAuth consent screen** (shows up as "Google Auth Platform" in the newer Console UI) → **External** → fill in app name and your email → add your own Gmail address as a test user.

### 4. Create the OAuth client
**Clients → Create OAuth client** → Application type: **Desktop app** → Create. Download the resulting JSON.

> ⚠️ **Gotcha I hit:** the downloaded file is named something like `client_secret_XXXX.apps.googleusercontent.com.json`. When moving it, make sure the *destination* path ends in the filename `credentials.json` — running `mkdir -p` on a path that already looks like a filename, or a typo in the `mv` destination, can silently create `credentials.json` as a **directory** instead of a file. If that happens, you'll see `IsADirectoryError: [Errno 21] Is a directory` when the app tries to read it. Fix: find the real file (`ls -la ~/.config/send-via-gmail/credentials.json/`), move it out, `rmdir` the stray folder, then move the file to the correct flat path.

### 5. Move it into place
```bash
mkdir -p ~/.config/send-via-gmail
mv ~/Downloads/client_secret_*.json ~/.config/send-via-gmail/credentials.json
file ~/.config/send-via-gmail/credentials.json   # should say "JSON data", not "directory"
```

### 6. Install
```bash
sudo apt install python3-tk python3-venv libnotify-bin
sudo apt install python3-nautilus   # optional — top-level GNOME Files entry instead of Scripts submenu
chmod +x install.sh
./install.sh
```

### 7. Restart your file manager
```bash
nautilus -q   # or: nemo -q
```

---

## 🖱️ Using it

1. Right-click a file → **Send via Gmail**
2. **From:** pick an authorized account, or **+ Add Google account…** to sign in with a new one (opens in Chrome)
3. **To:** start typing a name or email — a dropdown appears with matches from your Google Contacts and Gmail's auto-collected correspondents. Arrow keys + Enter, or click, to pick one
4. **Send**. A desktop notification confirms success or shows the error.

---

<details>
<summary>🛠️ <strong>The debugging journey (click to expand)</strong> — every error hit while getting this running, and the actual fix</summary>

### 1. `credentials.json` was a directory, not a file
**Symptom:** `IsADirectoryError: [Errno 21] Is a directory: '/home/joyjames/.config/send-via-gmail/credentials.json'`
**Cause:** an earlier `mv`/`mkdir` sequence created `credentials.json` as a folder with the real file nested one level inside it.
**Fix:**
```bash
mv ~/.config/send-via-gmail/credentials.json/client_secret_*.json /tmp/creds.json
rmdir ~/.config/send-via-gmail/credentials.json
mv /tmp/creds.json ~/.config/send-via-gmail/credentials.json
```

### 2. `Gmail API error (403): Request had insufficient authentication scopes`
**Cause:** the app was calling `users().getProfile()` to find the signed-in email address, but the `gmail.send` scope alone doesn't authorize reading profile info.
**Fix:** switched to resolving the email via a dedicated `userinfo.email` scope instead of a Gmail-specific call.

### 3. `Gmail API error (403): The caller does not have permission to request "people/me". Request requires one of the following scopes: [profile]`
**Cause:** first attempt at the above fix used the **People API**'s `people().get()` to read the account's own email, assuming `contacts.readonly` would cover it — it doesn't; reading your *own* profile needs the `profile` scope specifically, separate from reading *other people's* contacts.
**Fix:** switched again, this time to the standard OAuth2 `userinfo` endpoint (`build("oauth2", "v2", ...).userinfo().get()`), which only needs `userinfo.email` — the normal, minimal way apps identify "who just signed in."

### 4. `Warning: Scope has changed from "...userinfo.email ...gmail.send ...contacts.readonly" to "...userinfo.email ...gmail.send openid ...contacts.readonly"`
**Cause:** Google automatically appends the `openid` scope whenever `userinfo.email` is requested. The `oauthlib` library (underneath `google-auth-oauthlib`) treats *any* scope difference — even ones Google added on its own — as a hard error by default.
**Fix:** one env var before running the OAuth flow:
```python
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
```

### 5. Autocomplete showed nothing
**Cause:** contacts were only being pulled from `people().connections().list()` — i.e. explicitly *saved* Google Contacts. But most of what Gmail's own compose autocomplete suggests (plain addresses with no name attached) comes from **"Other contacts"** — people you've emailed but never saved — which is a separate People API endpoint (`otherContacts().list()`) requiring its own scope, `contacts.other.readonly`.
**Fix:** added the scope, merged both endpoints' results into one contact list.

### 6. Scope changes meant repeated re-authorization
Every time a new scope was added (contacts → userinfo.email → contacts.other.readonly), previously authorized accounts had to be removed and re-added, since a saved token only carries the permissions it was originally granted:
```bash
rm -rf ~/.config/send-via-gmail/accounts
```
Then **+ Add Google account…** again from the popup.

### 7. Downloaded file version confusion
Each time the app's source file was updated in chat and re-downloaded, the browser saved it as `send_via_gmail (1).py`, `(2).py`, `(3).py`... alongside the stale original, rather than overwriting it. The fix each time was identifying the *actual* newest file before copying it into the real install location:
```bash
ls -la ~/Downloads/files/ | grep gmail   # compare sizes/timestamps
cp "~/Downloads/files/send_via_gmail (N).py" ~/.local/share/send-via-gmail/send_via_gmail.py
```
**Lesson for next time:** keep one canonical project folder (e.g. `~/send-via-gmail/`) that gets overwritten in place, rather than relying on browser downloads with auto-incremented filenames.

</details>

---

## 📂 Project structure

```
send-via-gmail/
├── send_via_gmail.py       # the app
├── install.sh              # installer / file-manager registration
├── nautilus_extension.py   # GNOME Files top-level menu entry
├── README.md
└── .gitignore
```

---

## 🔐 Security & privacy notes

- Requests only the scopes it needs: `gmail.send` (send-only, can't read your inbox), `contacts.readonly` + `contacts.other.readonly` (for autocomplete), `userinfo.email` (to know who signed in)
- Tokens and contact caches live under `~/.config/send-via-gmail/`, each file `chmod 600` (owner-read/write only)
- Nothing is sent anywhere except directly to Google's APIs — there's no third-party server in the loop
- `credentials.json` and the `accounts/` folder are git-ignored so they never end up committed

---

## 🧩 Known limitations

- Gmail's 25 MB attachment cap applies — larger sends fail with a clear error notification
- While your Google OAuth consent screen is in "Testing" mode, sign-in tokens expire every 7 days; set it to "In production" (one click in Cloud Console) for personal long-term use
- Thunar (XFCE) needs a manual custom-action setup — no auto-install path for it yet

## 🗺️ Possible future additions

- CC/BCC fields
- A message body / subject line editor instead of the fixed default text
- Drag-and-drop file support directly onto the popup
- Thunar auto-install

---

## 📜 License

MIT — use it, fork it, change it.
