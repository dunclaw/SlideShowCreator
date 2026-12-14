"""Windowed entry point started by Setup.js, never by Resolve."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import msvcrt
import os
from pathlib import Path
import queue
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk
import traceback
import webbrowser

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.install_resolve_launcher import scripts_directory  # noqa: E402
from scripts.setup_probe import SCRATCH_PROJECT  # noqa: E402
from scripts.windows_setup import Setup, SetupError  # noqa: E402


PYTHON_DOWNLOAD = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe"


class Wizard:
    def __init__(self, root, candidates):
        self.root = root
        self.candidates = candidates
        self.home = Path(os.environ["LOCALAPPDATA"]) / "SlideShowCreator"
        self.log = self.home / "setup.log"
        self.engine = None
        self.events = queue.Queue()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.task = None
        root.title("SlideShowCreator setup")
        root.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(root, padding=22)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="SlideShowCreator for DaVinci Resolve",
                  font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(panel, wraplength=520, text=(
            "Start Resolve first. Setup checks the connection, downloads photo and music tools "
            "(hundreds of MB), and adds a Scripts menu item for you. Allow several minutes. "
            "Your projects are not changed during installation."
        )).pack(anchor="w", pady=10)
        self.model = tk.BooleanVar(value=True)
        self.option = ttk.Checkbutton(panel, text="Download the optional face detector (227 KB)",
                                      variable=self.model)
        self.option.pack(anchor="w")
        self.bar = ttk.Progressbar(panel, length=520)
        self.bar.pack(fill="x", pady=(18, 6))
        self.status = ttk.Label(panel, wraplength=520, text="Ready to install or repair.")
        self.status.pack(anchor="w")
        self.detail = ttk.Label(panel, wraplength=520)
        self.detail.pack(anchor="w")
        self.clock = ttk.Label(panel)
        self.clock.pack(anchor="w")
        ttk.Label(panel, text=f"Setup log: {self.log}", wraplength=520).pack(anchor="w", pady=10)
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x")
        self.install = ttk.Button(buttons, text="Install or repair", command=self.start)
        self.install.pack(side="left")
        self.verify = ttk.Button(buttons, text="Check test project...", state="disabled",
                                 command=lambda: self.start(verify=True))
        self.verify.pack(side="left", padx=6)
        ttk.Button(buttons, text="Get Python 3.14", command=self.get_python).pack(side="left")
        ttk.Button(buttons, text="Close", command=self.close).pack(side="right")

    def get_python(self):
        if messagebox.askokcancel("Python 3.14 for Windows (64-bit)",
                                  "Keep Tcl/Tk selected. Adding Python to PATH is optional. "
                                  "Reopen Setup.js after installing.\n\nDownload from Python.org?"):
            if not webbrowser.open(PYTHON_DOWNLOAD):
                messagebox.showerror("Could not open your browser", "Open this address:\n" + PYTHON_DOWNLOAD)

    def close(self):
        if self.task:
            messagebox.showinfo("Setup is running", "Wait for the current operation before closing.")
        else:
            self.worker.shutdown()
            self.root.destroy()

    def start(self, verify=False):
        if verify and not messagebox.askokcancel("Optional timeline check", (
            f"First create and open a separate, empty Resolve project named '{SCRATCH_PROJECT}'. "
            "Setup will create and remove one empty timeline there. Leave the project open "
            "and do not edit it during this check.\n\nRun the check now?"
        )):
            return
        self.started = time.monotonic()
        self.bar.configure(value=0, maximum=1 if verify else 6)
        self.status.configure(text="Starting...")
        self.detail.configure(text="")
        for control in (self.install, self.option, self.verify):
            control.configure(state="disabled")
        self.task = self.worker.submit(self.work, verify, self.model.get())
        self.refresh()

    def work(self, verify, model):
        def progress(step, title, detail):
            self.events.put((step, title, detail))

        try:
            self.home.mkdir(parents=True, exist_ok=True)
            with (self.home / "setup.lock").open("a+b") as lock:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise SetupError("Setup is busy. Close any other setup window and retry.") from exc
                with self.log.open("a", encoding="utf-8") as log:
                    print(f"\n--- {datetime.now().isoformat()} ---", file=log)
                    setup = Setup(self.home, scripts_directory(), log, progress)
                    try:
                        if verify:
                            setup.verify(self.engine)
                            message = "Verified! Resolve created the test timeline and removed it."
                        else:
                            self.engine = setup.install(self.candidates, model)
                            message = (
                                "Installed and connected to Resolve. Choose Workspace > Scripts > "
                                "SlideShowCreator. Restart Resolve if it is missing. The optional "
                                "test project check has not run."
                            )
                    except (OSError, subprocess.SubprocessError) as exc:
                        raise SetupError(setup.recovery) from exc
                    finally:
                        if sys.exc_info()[0] is not None:
                            traceback.print_exc(file=log)
                    print(message, file=log)
            return message
        except OSError as exc:
            raise SetupError(
                f"Cannot write to {self.home}. Check access and free space, then retry."
            ) from exc

    def refresh(self):
        self.clock.configure(text=f"Elapsed: {int(time.monotonic() - self.started)} seconds")
        done = self.task.done()
        while not self.events.empty():
            step, title, detail = self.events.get()
            self.bar.configure(value=step - 1)
            self.status.configure(text=f"{step} of {int(self.bar['maximum'])}: {title}")
            self.detail.configure(text=detail)
        if not done:
            self.root.after(100, self.refresh)
            return
        error = self.task.exception()
        if error is None:
            self.status.configure(text=self.task.result())
            self.bar.configure(value=self.bar["maximum"])
        elif isinstance(error, SetupError):
            self.status.configure(text=str(error))
        else:
            self.status.configure(text="Setup stopped unexpectedly. Check the setup log and retry.")
        self.task = None
        self.detail.configure(text="")
        self.install.configure(state="normal")
        self.option.configure(state="normal")
        if self.engine:
            self.verify.configure(state="normal")


if __name__ == "__main__":
    window = tk.Tk()
    candidates = [Path(path) for path in sys.argv[1:]] or [Path(sys.executable).with_name("python.exe")]
    Wizard(window, candidates)
    window.mainloop()
