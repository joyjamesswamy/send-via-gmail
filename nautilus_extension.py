"""Adds a top-level "Send via Gmail" entry to Nautilus (GNOME Files). Needs python3-nautilus."""

import os
import subprocess
from urllib.parse import unquote, urlparse

import gi

try:
    gi.require_version("Nautilus", "4.0")
except ValueError:
    gi.require_version("Nautilus", "3.0")
from gi.repository import GObject, Nautilus

LAUNCHER = os.path.expanduser("~/.local/bin/send-via-gmail")


class SendViaGmail(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, *args):
        files = args[-1]  # Nautilus 3.x passes (window, files); 4.x passes (files)
        paths = []
        for f in files:
            if f.get_uri_scheme() != "file":
                return []
            paths.append(unquote(urlparse(f.get_uri()).path))
        if not paths:
            return []

        item = Nautilus.MenuItem(
            name="SendViaGmail::send",
            label="Send via Gmail",
            tip="Send the selected file(s) with Gmail",
        )
        item.connect("activate", lambda _m: subprocess.Popen([LAUNCHER, *paths]))
        return [item]
