"""
The Tools page: codport's standalone jobs, beside the map pipeline.

* Mod Stacker        run several Plutonium mods as one (codport.mods.stacker)
* Cel Shade mod      build and install the Borderlands-style filter mod (codport.mods.celshade)
* Engine limits      check a built project against Black Ops II's hard limits (codport.validate.engine_limits)
* Lobby settings     put the MAP SETTINGS button into Plutonium's zombies lobby (codport.bo2.lobby_options)

Every job runs on a worker thread and reports into the page's log; none starts the game, and none writes into
a mod folder it did not make.
"""

from __future__ import annotations

import json
import os
import traceback
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def plutonium_t6() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "Plutonium" / "storage" / "t6"


class _Job(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__()
        self.work = work

    def run(self) -> None:
        try:
            self.finished.emit(self.work())
        except Exception:  # shown in the page's log, never lost
            self.failed.emit(traceback.format_exc())


class ToolsPage(QWidget):
    """Built by MainWindow with its page helpers (Page, panel, dim) and its toolchain getter."""

    def __init__(self, page_cls, panel, dim, toolchain: Callable[[], Any]) -> None:
        super().__init__()
        self._toolchain = toolchain
        self._threads: list[tuple[QThread, _Job]] = []
        self.page = page_cls("Tools", "Standalone jobs: stack mods, build the cel shade mod, check a build "
                                      "against Black Ops II's limits, set up the lobby's MAP SETTINGS.")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page)

        # Mod stacker.
        frame, box = panel("Mod Stacker")
        box.addWidget(dim("Tick the mods to run together; the higher one wins when two change the same thing. "
                          "The stack is a new mod (pick it in the game's Mods menu); the originals never change."))
        row = QHBoxLayout()
        self.mod_list = QListWidget()
        self.mod_list.setMaximumHeight(170)
        row.addWidget(self.mod_list, 1)
        side = QVBoxLayout()
        for label, slot in (("Move up", lambda: self._move(-1)), ("Move down", lambda: self._move(1)),
                            ("Refresh", self.refresh_mods)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            side.addWidget(b)
        side.addStretch(1)
        row.addLayout(side)
        box.addLayout(row)
        row = QHBoxLayout()
        self.stack_name = QLineEdit("zm_stack")
        self.stack_mode = QComboBox()
        self.stack_mode.addItems(["zm", "mp"])
        stack = QPushButton("Stack")
        stack.clicked.connect(self._stack)
        remove = QPushButton("Remove stack")
        remove.clicked.connect(self._remove_stack)
        opened = QPushButton("Open mods folder")
        opened.clicked.connect(lambda: os.startfile(plutonium_t6() / "mods"))
        for w in (dim("Name:"), self.stack_name, dim("Mode:"), self.stack_mode, stack, remove, opened):
            row.addWidget(w)
        box.addLayout(row)
        self.page.add(frame)

        # Cel shade, engine limits, lobby.
        frame, box = panel("Mods and checks")
        row = QHBoxLayout()
        cel = QPushButton("Build + install Cel Shade mod")
        cel.clicked.connect(self._celshade)
        lobby = QPushButton("Install lobby MAP SETTINGS")
        lobby.clicked.connect(self._lobby)
        limits = QPushButton("Check a project against engine limits…")
        limits.clicked.connect(self._limits)
        for w in (cel, lobby, limits):
            row.addWidget(w)
        row.addStretch(1)
        box.addLayout(row)
        self.page.add(frame)

        self.log = QPlainTextEdit()
        self.log.setObjectName("Mono")
        self.log.setReadOnly(True)
        self.page.add(self.log, 1)
        self.refresh_mods()

    # ---- helpers ---------------------------------------------------------

    def say(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _run(self, title: str, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        self.say(f"— {title}…")
        thread, job = QThread(), _Job(work)
        job.moveToThread(thread)
        thread.started.connect(job.run)
        job.finished.connect(done)
        job.failed.connect(lambda tb: self.say("failed:\n" + tb))
        for signal in (job.finished, job.failed):
            signal.connect(thread.quit)
        thread.finished.connect(lambda: self._threads.remove((thread, job)) if (thread, job) in self._threads else None)
        self._threads.append((thread, job))
        thread.start()

    # ---- mod stacker -----------------------------------------------------

    def refresh_mods(self) -> None:
        from codport.mods.stacker import MARKER, plutonium_mods

        previous: list[str] = []
        marker = plutonium_t6() / "mods" / self.stack_name.text().strip() / MARKER
        if marker.is_file():
            try:
                previous = json.loads(marker.read_text(encoding="utf-8")).get("mods", [])
            except ValueError:
                previous = []
        available = [p.name for p in plutonium_mods(plutonium_t6()) if not (p / MARKER).is_file()]
        self.mod_list.clear()
        for name in [n for n in previous if n in available] + [n for n in available if n not in previous]:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if name in previous else Qt.Unchecked)
            self.mod_list.addItem(item)

    def _move(self, step: int) -> None:
        row = self.mod_list.currentRow()
        if row < 0 or not 0 <= row + step < self.mod_list.count():
            return
        item = self.mod_list.takeItem(row)
        self.mod_list.insertItem(row + step, item)
        self.mod_list.setCurrentRow(row + step)

    def _stack(self) -> None:
        from codport.mods.stacker import stack

        chosen = [plutonium_t6() / "mods" / self.mod_list.item(i).text() for i in range(self.mod_list.count())
                  if self.mod_list.item(i).checkState() == Qt.Checked]
        name, mode = self.stack_name.text().strip(), self.stack_mode.currentText()
        if not name:
            self.say("Give the stack a name.")
            return

        def done(result) -> None:
            if result.ok:
                self.say(f"Stacked into {result.output} ({result.assets} fastfile assets, {result.loose_files} files). "
                         f"In game: Mods -> {name}.")
            self.say("\n".join(result.messages + [f"  clash: {c}" for c in result.conflicts]))
            self.refresh_mods()

        self._run(f"Stacking {len(chosen)} mods into {name}",
                  lambda: stack(chosen, plutonium_t6() / "mods" / name, self._toolchain(), mode), done)

    def _remove_stack(self) -> None:
        import subprocess

        from codport.mods.stacker import MARKER

        target = plutonium_t6() / "mods" / self.stack_name.text().strip()
        if not (target / MARKER).is_file():
            self.say(f"{target.name} is not a stack made here; left alone.")
            return
        command = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                   f"DeleteDirectory('{target}', 'OnlyErrorDialogs', 'SendToRecycleBin')")
        subprocess.run(["powershell", "-NoProfile", "-Command", command], check=False)
        self.say(f"{target.name} moved to the Recycle Bin.")
        self.refresh_mods()

    # ---- mods and checks -------------------------------------------------

    def _celshade(self) -> None:
        from codport.mods.celshade import build_and_install

        # In process: in the frozen executable sys.executable is codport.exe, not Python.
        self._run("Building the Cel Shade mod", lambda: build_and_install(self._toolchain()), self.say)

    def _lobby(self) -> None:
        from codport.bo2.lobby_options import apply_lobby_options

        self.say("Lobby MAP SETTINGS: " + apply_lobby_options(plutonium_t6()))

    def _limits(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select a codport project folder")
        if not folder:
            return

        def work():
            from codport.core.workspace import Workspace
            from codport.formats.worldpkg import WorldPackage
            from codport.validate.engine_limits import audit_engine_limits

            ws = Workspace.open(Path(folder))
            zone = ws.config.effective_zone_name()
            zone_text = (ws.zone_source / f"{zone}.zone").read_text(encoding="utf-8", errors="replace")
            ents = next(Path(ws.zone_raw).rglob("*.d3dbsp.ents"), None)
            packages = WorldPackage.discover(ws.root / "extracted")
            placed = set(packages[0].model_names()) if packages else set()
            scripts = ws.root / "scripts_src"
            return audit_engine_limits(zone_text, Path(ws.zone_raw),
                                       ents.read_text(errors="replace") if ents else "",
                                       scripts if scripts.is_dir() else None, placed)

        def done(report) -> None:
            if not report["blocking"] and not report["warnings"]:
                self.say("Within every checked limit.")
            for line in report["blocking"]:
                self.say("BLOCKING  " + line)
            for line in report["warnings"]:
                self.say("warning   " + line)

        self._run(f"Checking {folder} against Black Ops II's limits", work, done)
