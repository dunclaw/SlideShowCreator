"""Windows setup worker. Only disposable child processes load the Resolve SDK."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import urllib.request
import uuid

from scripts import setup_probe
from scripts.install_resolve_launcher import replace_file


HERE = Path(__file__).resolve().parent
MODEL = "face_detection_yunet_2023mar.onnx"
MODEL_URL = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
    "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/" + MODEL
)
MODEL_SIZE = 232589
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
CONNECTION_HELP = (
    "Could not reach Resolve. Start Resolve, enable Preferences > System > General > "
    "External scripting using = Local, then retry."
)
UI_HELP = "Resolve's window controls are unavailable. Check that your edition supports UI Manager."
PYTHON_HELP = (
    "No compatible Python could open Resolve. Check that Resolve is installed and running. "
    "Install or repair 64-bit Python 3.14 with Tcl/Tk selected, then reopen Setup.js."
)
PIP = ("-m", "pip", "--isolated", "--require-virtualenv", "--disable-pip-version-check",
       "--no-input", "--no-cache-dir")
INSTALL = (*PIP, "install", "--only-binary=:all:", "--no-deps", "--retries", "2")


class SetupError(Exception):
    """A problem with a user-facing recovery step."""


def ensure_model(home, detail):
    path = home / "models" / MODEL
    if path.is_file() and path.stat().st_size == MODEL_SIZE:
        if hashlib.sha256(path.read_bytes()).hexdigest() == MODEL_SHA256:
            detail("The existing face detector passed verification.")
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    data = bytearray()
    with urllib.request.urlopen(MODEL_URL, timeout=30) as response:
        while len(data) <= MODEL_SIZE:
            block = response.read(min(32768, MODEL_SIZE + 1 - len(data)))
            if not block:
                break
            data.extend(block)
            detail(f"Downloaded {len(data):,} of {MODEL_SIZE:,} bytes")
    if len(data) != MODEL_SIZE or hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise SetupError(
            "The face detector download failed verification. Retry or uncheck the face detector."
        )
    replace_file(path, data)


def prepare_slot(home, destination, log):
    """Build at the final path (Python environments must not be relocated)."""
    active = None
    config = destination / "SlideShowCreator.json"
    if config.is_file():
        try:
            active = Path(json.loads(config.read_text(encoding="utf-8"))["python"])
        except (ValueError, KeyError, TypeError):
            print("Repairing invalid launcher configuration.", file=log)
    first = home / "runtime-a"
    slot = home / "runtime-b" if active == first / "engine" / "Scripts" / "python.exe" else first
    marker = slot / ".slideshow-setup"
    runtime = slot / "engine"
    if not slot.exists():
        slot.mkdir()
        marker.touch()
    # Keep the ownership marker outside cleanup so even an interrupted repair can retry.
    if not marker.is_file() or runtime.resolve() != home.resolve() / slot.name / "engine":
        raise SetupError(f"Setup cannot safely reuse {slot}. Move that folder aside and retry.")
    if runtime.exists():
        print(f"Replacing previously prepared or incomplete runtime: {runtime}", file=log)
        shutil.rmtree(runtime)
    return runtime


def child_options():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "PIP_"))}
    env["PIP_CONFIG_FILE"] = os.devnull
    return dict(
        env=env, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


class Setup:
    def __init__(self, home, destination, log, progress):
        self.home = home
        self.destination = destination
        self.log = log
        self.progress = progress

    def phase(self, step, title, recovery):
        self.step = step
        self.title = title
        self.recovery = recovery
        print(f"\n{step}: {title}", file=self.log, flush=True)
        self.detail("")

    def detail(self, message):
        self.progress(self.step, self.title, message)

    def command(self, python, *args, timeout=90, stream=False):
        cmd = [str(python), "-I", "-B", "-u", "-X", "utf8", *map(str, args)]
        print(cmd, file=self.log, flush=True)
        if not stream:
            subprocess.run(cmd, check=True, stdout=self.log, timeout=timeout, **child_options())
            return
        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, encoding="utf-8", errors="replace", **child_options()
        ) as process:
            timer = threading.Timer(timeout, process.kill)
            timer.start()
            try:
                self.download_progress(process.stdout)
            finally:
                timer.cancel()
            if process.wait():
                raise subprocess.CalledProcessError(process.returncode, cmd)

    def download_progress(self, lines):
        package = ""
        for line in lines:
            self.log.write(line)
            match = re.match(r"\s*Downloading ([\w.]+)-", line)
            if match:
                package = match[1].replace("_", " ")
                self.detail("Downloading " + package)
            elif match := re.match(r"Progress (\d+) of (\d+)", line):
                current, total = map(int, match.groups())
                if total:
                    self.detail(f"{package}: {current / total:.0%}")
            elif line.startswith("Installing collected packages"):
                self.detail("Unpacking the downloaded tools...")

    def choose_python(self, candidates):
        failures = set()
        for index, python in enumerate(candidates, 1):
            self.detail(f"Trying Python installation {index} of {len(candidates)}")
            try:
                self.command(python, HERE / "setup_probe.py", "candidate", timeout=20)
                return python
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"Probe failed: {exc}", file=self.log)
                if isinstance(exc, subprocess.CalledProcessError):
                    failures.add(exc.returncode)
        if setup_probe.NO_UI in failures:
            raise SetupError(UI_HELP)
        if setup_probe.NO_CONNECTION in failures:
            raise SetupError(CONNECTION_HELP)
        raise SetupError(PYTHON_HELP)

    def install(self, candidates, model):
        self.phase(1, "Finding a Python that can talk to Resolve", PYTHON_HELP)
        python = self.choose_python(candidates)
        if model:
            self.phase(2, "Checking or downloading the face detector (227 KB)",
                       "Could not get the face detector. Check your connection or uncheck it and retry.")
            ensure_model(self.home, self.detail)
        else:
            self.phase(2, "Skipping the optional face detector", "")

        self.phase(3, "Preparing a private copy of Python",
                   "Could not prepare Python. Close SlideShowCreator, check free space and retry.")
        slot = prepare_slot(self.home, self.destination, self.log)
        self.command(python, "-m", "venv", slot, timeout=180)
        engine = slot / "Scripts" / "python.exe"

        self.phase(4, "Downloading photo and music tools (hundreds of MB)",
                   "Could not install the tools. Check internet access and disk space, then retry.")
        self.detail("Preparing the download...")
        self.command(engine, *INSTALL, "pip==25.3", timeout=180)
        self.command(engine, *INSTALL, "--progress-bar", "raw", "-r",
                     HERE / "requirements-windows.txt", stream=True, timeout=1800)

        self.phase(5, "Installing SlideShowCreator and checking the tools",
                   "The installation is incomplete. Extract a fresh copy of the ZIP and retry.")
        shutil.copytree(
            HERE.parent / "src" / "slideshow", slot / "Lib" / "site-packages" / "slideshow",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        self.command(engine, *PIP, "check")
        self.detail("Checking photo and music support...")
        self.command(engine, "-c", "import cv2, librosa, numba, scipy, smartcrop, soundfile, PIL")
        self.detail("Connecting from the installed copy...")
        self.recovery = CONNECTION_HELP
        self.command(engine, HERE / "setup_probe.py", "installed", timeout=20)

        self.phase(6, "Adding SlideShowCreator to the Resolve Scripts menu",
                   "Cannot install the menu item. Check access to your Resolve Scripts folder and retry.")
        self.command(engine, HERE / "install_resolve_launcher.py", "--scripts-dir", self.destination)
        return engine

    def verify(self, engine):
        name = "SlideShowCreator check " + uuid.uuid4().hex[:12]
        self.phase(1, "Creating, checking and removing one empty timeline",
                   f"Could not confirm the test. Inspect '{name}' in the scratch project before retrying.")
        try:
            self.command(engine, HERE / "setup_probe.py", "scratch", name, timeout=45)
        except subprocess.CalledProcessError as exc:
            if exc.returncode == setup_probe.UNSAFE_PROJECT:
                raise SetupError(
                    f"No changes made. Open a new, empty project named '{setup_probe.SCRATCH_PROJECT}' "
                    "with no media, bins or timelines, then retry the check."
                ) from exc
            raise
