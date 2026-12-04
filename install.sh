#!/usr/bin/env bash
# Installs "Send via Gmail" for the current user and hooks it into any file managers found.
set -euo pipefail

APP=send-via-gmail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$SHARE/$APP"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/$APP"
BIN="$HOME/.local/bin"
LAUNCHER="$BIN/$APP"

if ! python3 -c "import tkinter" 2>/dev/null; then
  echo "Tkinter is missing. Install it first:"
  echo "  Debian/Ubuntu: sudo apt install python3-tk python3-venv"
  echo "  Fedora:        sudo dnf install python3-tkinter"
  echo "  Arch:          sudo pacman -S tk"
  exit 1
fi

echo "==> Installing app to $APP_DIR"
mkdir -p "$APP_DIR" "$BIN" "$CONF_DIR"
cp "$SRC/send_via_gmail.py" "$APP_DIR/"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q google-api-python-client google-auth-oauthlib

cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
exec "$APP_DIR/venv/bin/python" "$APP_DIR/send_via_gmail.py" "\$@"
EOF
chmod +x "$LAUNCHER"

echo "==> Registering file manager integrations"

# Nautilus (GNOME Files): top-level entry if nautilus-python exists, else Scripts submenu
if command -v nautilus >/dev/null; then
  if compgen -G "/usr/lib*/nautilus/extensions-*/libnautilus-python.so" >/dev/null \
     || compgen -G "/usr/lib/*/nautilus/extensions-*/libnautilus-python.so" >/dev/null; then
    mkdir -p "$SHARE/nautilus-python/extensions"
    cp "$SRC/nautilus_extension.py" "$SHARE/nautilus-python/extensions/send_via_gmail.py"
    echo "  - Nautilus: extension installed (run 'nautilus -q' to reload)"
  else
    mkdir -p "$SHARE/nautilus/scripts"
    printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$LAUNCHER" > "$SHARE/nautilus/scripts/Send via Gmail"
    chmod +x "$SHARE/nautilus/scripts/Send via Gmail"
    echo "  - Nautilus: added under right-click > Scripts (install python3-nautilus for a top-level entry)"
  fi
fi

# Nemo (Linux Mint Cinnamon)
if command -v nemo >/dev/null; then
  mkdir -p "$SHARE/nemo/actions"
  cat > "$SHARE/nemo/actions/send_via_gmail.nemo_action" <<EOF
[Nemo Action]
Name=Send via Gmail
Comment=Send the selected file(s) with Gmail
Exec="$LAUNCHER" %F
Icon-Name=mail-send
Selection=notnone
Extensions=any;
Quote=double
EOF
  echo "  - Nemo: action installed (run 'nemo -q' to reload)"
fi

# Dolphin (KDE)
if command -v dolphin >/dev/null; then
  mkdir -p "$SHARE/kio/servicemenus"
  cat > "$SHARE/kio/servicemenus/send_via_gmail.desktop" <<EOF
[Desktop Entry]
Type=Service
ServiceTypes=KonqPopupMenu/Plugin
MimeType=all/allfiles;
Actions=sendViaGmail
X-KDE-Priority=TopLevel

[Desktop Action sendViaGmail]
Name=Send via Gmail
Icon=mail-send
Exec="$LAUNCHER" %F
EOF
  chmod +x "$SHARE/kio/servicemenus/send_via_gmail.desktop"
  echo "  - Dolphin: service menu installed"
fi

# Caja (MATE): scripts menu
if command -v caja >/dev/null; then
  CAJA_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/caja/scripts"
  mkdir -p "$CAJA_DIR"
  printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$LAUNCHER" > "$CAJA_DIR/Send via Gmail"
  chmod +x "$CAJA_DIR/Send via Gmail"
  echo "  - Caja: added under right-click > Scripts"
fi

# Thunar (XFCE) keeps custom actions in a single XML file: configured manually
if command -v thunar >/dev/null; then
  echo "  - Thunar: add a Custom Action manually (see README.md)"
fi

echo
if [ -f "$CONF_DIR/credentials.json" ]; then
  echo "Done. credentials.json found; you'll sign in to Google on first use."
else
  echo "Done. Next: save your Google OAuth file as $CONF_DIR/credentials.json (README.md, step 1)."
fi
