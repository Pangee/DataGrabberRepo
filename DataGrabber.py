#!/usr/bin/env python3
# Starts the app. disableDownload and the operator instructions are in switches.py.
# Counties are in grabber/counties.py.

import os
import sys

# Homebrew Tk 9 prints deprecation noise on newer macOS (Tahoe included).
os.environ.setdefault("TK_SILENCE_DEPRECATION", "1")

import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import webbrowser
import time
import re
import ctypes
import shutil
import threading
import json
import sqlite3
import ssl
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus, urlencode

from switches import disableDownload

import grabber.net as net
import grabber.counties as counties
import grabber.runtime as runtime
import grabber.arcgis as arcgis
import grabber.storage as storage
import grabber.download as download
import grabber.match as match
import grabber.interface as interface
import grabber.search as search
import grabber.display as display
import grabber.services as services
import grabber.window as window
from grabber.load import install

install(globals(), (
    net, counties, runtime, arcgis, storage,
    download, match, interface, search, display, services, window,
))


if __name__ == "__main__":
    build_gui()
    root.mainloop()
