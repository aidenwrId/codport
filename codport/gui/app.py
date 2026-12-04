"""
The desktop interface.

A dark, page-based window over the same pipeline the CLI drives. Nothing here
reimplements conversion logic -- the GUI selects a source, runs the pipeline on
a worker thread, and renders findings and reports.

The conversion runs off the UI thread because a real map takes minutes, and a
frozen window during a five-minute link is indistinguishable from a crash.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from codport.core.toolchain import Toolchain, settings_path
from codport.core.workspace import (
    Profile,
    ProjectConfig,
    Workspace,
    default_project_root,
)
from codport.gui import theme
from codport.version import APP_NAME, __version__

PAGES = [
    "Dashboard",
    "Source Analysis",
    "Asset Browser",
    "Dependencies",
    "Conversion",
    "Materials",
    "Scripts",
    "World",
    "Validation",
    "Build Output",
    "Error Log",
    "Comparison",
    "Tools",
    "Settings",
]


# ---------------------------------------------------------------------------
# worker
# ---------------------------------------------------------------------------


class PipelineWorker(QObject):
    """Runs the pipeline on a background thread."""

    stage_changed = Signal(str, str)
    progressed = Signal(int, int, str)
    messaged = Signal(str, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path, workspace: Workspace, toolchain: Toolchain,
                 build: bool) -> None:
        super().__init__()
        self.source = source
        self.workspace = workspace
        self.toolchain = toolchain
        self.build = build

    # The pipeline calls these; they marshal onto the UI thread via signals.
    def stage(self, name: str, detail: str = "") -> None:
        self.stage_changed.emit(name, detail)

    def progress(self, done: int, total: int, detail: str = "") -> None:
        self.progressed.emit(done, total, detail)

    def message(self, text: str, level: str = "info") -> None:
        self.messaged.emit(text, level)

    def run(self) -> None:
        try:
            from codport.convert.pipeline import Pipeline
            from codport.core.errors import Severity

            pipeline = Pipeline(self.workspace, self.toolchain, self)
            pipeline.analyse(self.source)

            if not pipeline.result.findings.by_severity(Severity.FATAL):
                pipeline.load_database()
                pipeline.convert()
                if self.build:
                    pipeline.repair_loop()

            result = pipeline.finish()
            result.context = pipeline.context
            self.finished.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())


# ---------------------------------------------------------------------------
# small widgets
# ---------------------------------------------------------------------------


def panel(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(9)
    if title:
        label = QLabel(title)
        label.setObjectName("PanelTitle")
        layout.addWidget(label)
    return frame, layout


def dim(text: str, name: str = "Dim") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def table(headers: list[str]) -> QTableWidget:
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setAlternatingRowColors(True)
    widget.verticalHeader().setVisible(False)
    widget.setEditTriggers(QTableWidget.NoEditTriggers)
    widget.setSelectionBehavior(QTableWidget.SelectRows)
    widget.horizontalHeader().setStretchLastSection(True)
    widget.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    return widget


def fill(widget: QTableWidget, rows: list[list[Any]], colors: dict[int, str] | None = None) -> None:
    widget.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            if colors and r in colors and c == 0:
                item.setForeground(QColor(colors[r]))
            widget.setItem(r, c, item)


class Page(QWidget):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(26, 22, 26, 22)
        self.outer.setSpacing(14)

        heading = QLabel(title)
        heading.setObjectName("PageTitle")
        self.outer.addWidget(heading)
        if subtitle:
            self.outer.addWidget(dim(subtitle, "PageSubtitle"))

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.outer.addWidget(widget, stretch)


# ---------------------------------------------------------------------------
# main window
# ---------------------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1340, 880)

        self.toolchain = Toolchain.load(settings_path())
        self.workspace: Workspace | None = None
        self.result: Any = None
        self.thread: QThread | None = None
        self.worker: PipelineWorker | None = None

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.stack = QStackedWidget()
        layout.addWidget(self._sidebar())
        layout.addWidget(self.stack, 1)

        self.pages: dict[str, Page] = {}
        self._build_pages()
        self.nav.setCurrentRow(0)
        self._refresh_toolchain()

    # ---- chrome ----------------------------------------------------------

    def _sidebar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("Sidebar")
        bar.setFixedWidth(216)
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        title = QLabel("COD → BO2")
        title.setObjectName("SidebarTitle")
        layout.addWidget(title)
        layout.addWidget(dim("Universal Map Porting Tool", "SidebarSubtitle"))

        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        for name in PAGES:
            self.nav.addItem(QListWidgetItem(name))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        layout.addWidget(self.nav, 1)

        self.tool_status = dim("", "Faint")
        self.tool_status.setContentsMargins(16, 8, 16, 14)
        layout.addWidget(self.tool_status)
        return bar

    def _build_pages(self) -> None:
        for name in PAGES:
            builder = getattr(self, "_page_" + name.lower().replace(" ", "_"), None)
            page = builder() if builder else Page(name, "Not implemented.")
            self.pages[name] = page
            self.stack.addWidget(page)

    # ---- dashboard -------------------------------------------------------

    def _page_dashboard(self) -> Page:
        page = Page(
            "Dashboard",
            "Select a source map and convert it to Black Ops II. Nothing is "
            "written to your game files.",
        )

        frame, layout = panel("Source")
        row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(
            "A .ff fastfile, a zone folder, or an extracted asset dump"
        )
        row.addWidget(self.source_edit, 1)

        browse_file = QPushButton("File…")
        browse_file.clicked.connect(self._browse_file)
        row.addWidget(browse_file)
        browse_dir = QPushButton("Folder…")
        browse_dir.clicked.connect(self._browse_folder)
        row.addWidget(browse_dir)
        layout.addLayout(row)

        self.detect_label = dim("No source selected.")
        layout.addWidget(self.detect_label)

        options = QHBoxLayout()
        options.addWidget(dim("Profile:"))
        self.profile_box = QComboBox()
        for profile in Profile:
            self.profile_box.addItem(profile.label, profile)
        self.profile_box.setCurrentIndex(0)
        options.addWidget(self.profile_box)

        options.addSpacing(16)
        options.addWidget(dim("Project:"))
        self.project_edit = QLineEdit()
        self.project_edit.setPlaceholderText(r"auto (Documents\codport\<map>_bo2)")
        options.addWidget(self.project_edit, 1)

        self.build_check = QCheckBox("Build fastfile")
        self.build_check.setChecked(True)
        options.addWidget(self.build_check)
        layout.addLayout(options)

        actions = QHBoxLayout()
        self.analyse_button = QPushButton("Analyse only")
        self.analyse_button.clicked.connect(lambda: self._start(build=False))
        actions.addWidget(self.analyse_button)

        self.convert_button = QPushButton("Convert to Black Ops II")
        self.convert_button.setObjectName("Primary")
        self.convert_button.clicked.connect(lambda: self._start(build=True))
        actions.addWidget(self.convert_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        self.stage_label = dim("Idle.", "Faint")
        layout.addWidget(self.stage_label)
        page.add(frame)

        self.fidelity_frame, self.fidelity_layout = panel("Port fidelity")
        self.fidelity_body = dim(
            "Run a conversion to see how much of the map came across."
        )
        self.fidelity_layout.addWidget(self.fidelity_body)
        self.fidelity_table = table(["Dimension", "Score", "Grade", "Notes"])
        self.fidelity_table.setMaximumHeight(300)
        self.fidelity_layout.addWidget(self.fidelity_table)
        page.add(self.fidelity_frame, 1)
        return page

    # ---- other pages -----------------------------------------------------

    def _page_source_analysis(self) -> Page:
        page = Page("Source Analysis", "What the detector concluded and why.")
        self.analysis_text = QPlainTextEdit()
        self.analysis_text.setObjectName("Mono")
        self.analysis_text.setReadOnly(True)
        page.add(self.analysis_text, 1)
        return page

    def _page_asset_browser(self) -> Page:
        page = Page("Asset Browser", "Everything recovered from the source map.")
        search_row = QHBoxLayout()
        self.asset_search = QLineEdit()
        self.asset_search.setPlaceholderText("Filter by name…")
        self.asset_search.textChanged.connect(self._filter_assets)
        search_row.addWidget(self.asset_search)
        page.outer.addLayout(search_row)

        self.asset_table = table(["Type", "Name", "Detail"])
        self.asset_table.setSortingEnabled(True)
        page.add(self.asset_table, 1)
        return page

    def _page_dependencies(self) -> Page:
        page = Page(
            "Dependencies",
            "The asset graph: what requires what, and what is missing.",
        )
        self.dep_text = QPlainTextEdit()
        self.dep_text.setObjectName("Mono")
        self.dep_text.setReadOnly(True)
        page.add(self.dep_text, 1)
        return page

    def _page_conversion(self) -> Page:
        page = Page("Conversion", "Per-stage results.")
        self.stage_table = table(["Stage", "Result", "Time", "Detail"])
        page.add(self.stage_table, 1)
        return page

    def _page_materials(self) -> Page:
        page = Page(
            "Materials",
            "Each source material, the Black Ops II technique set chosen for it, "
            "and how good that match is.",
        )
        self.material_table = table(
            ["Material", "Source techset", "BO2 techset", "Match", "Notes"]
        )
        self.material_table.setSortingEnabled(True)
        page.add(self.material_table, 1)
        return page

    def _page_scripts(self) -> Page:
        page = Page(
            "Scripts",
            "GSC translation: what was rewritten, what was skipped, and which "
            "calls have no Black Ops II equivalent.",
        )
        self.script_table = table(
            ["Script", "Functions", "Calls", "Unsupported", "Confidence"]
        )
        page.add(self.script_table)
        self.script_text = QPlainTextEdit()
        self.script_text.setObjectName("Mono")
        self.script_text.setReadOnly(True)
        page.add(self.script_text, 1)
        return page

    def _page_world(self) -> Page:
        page = Page("World", "World geometry, collision and lighting.")
        self.world_text = QPlainTextEdit()
        self.world_text.setObjectName("Mono")
        self.world_text.setReadOnly(True)
        page.add(self.world_text, 1)
        return page

    def _page_validation(self) -> Page:
        page = Page("Validation", "Checks run after conversion and after each build.")
        self.validation_table = table(["Severity", "Code", "Summary", "Auto-repair"])
        page.add(self.validation_table, 1)
        return page

    def _page_build_output(self) -> Page:
        page = Page("Build Output", "The linker, verbatim.")
        self.build_text = QPlainTextEdit()
        self.build_text.setObjectName("Mono")
        self.build_text.setReadOnly(True)
        page.add(self.build_text, 1)
        return page

    def _page_error_log(self) -> Page:
        page = Page(
            "Error Log",
            "Every finding, with its cause, its fix, and whether it was repaired.",
        )
        splitter = QSplitter(Qt.Vertical)
        self.error_table = table(["Severity", "Code", "Asset", "Summary"])
        self.error_table.itemSelectionChanged.connect(self._show_finding)
        splitter.addWidget(self.error_table)

        self.error_detail = QPlainTextEdit()
        self.error_detail.setObjectName("Mono")
        self.error_detail.setReadOnly(True)
        splitter.addWidget(self.error_detail)
        splitter.setSizes([480, 260])
        page.add(splitter, 1)
        return page

    def _page_comparison(self) -> Page:
        page = Page("Comparison", "Source map versus converted Black Ops II map.")
        self.diff_text = QPlainTextEdit()
        self.diff_text.setObjectName("Mono")
        self.diff_text.setReadOnly(True)
        page.add(self.diff_text, 1)
        return page

    def _page_tools(self) -> QWidget:
        from codport.gui.tools_page import ToolsPage

        return ToolsPage(Page, panel, dim, lambda: self.toolchain)

    def _page_settings(self) -> Page:
        page = Page(
            "Settings",
            "codport ships no game assets and drives tools you already have.",
        )
        frame, layout = panel("Toolchain")
        self.tool_table = table(["Tool", "Status", "Path"])
        self.tool_table.setMaximumHeight(190)
        layout.addWidget(self.tool_table)

        row = QHBoxLayout()
        detect = QPushButton("Re-detect tools and games")
        detect.clicked.connect(self._redetect)
        row.addWidget(detect)

        pick_oat = QPushButton("Set OpenAssetTools folder…")
        pick_oat.clicked.connect(self._pick_oat)
        row.addWidget(pick_oat)

        rebuild = QPushButton("Rebuild Black Ops II database")
        rebuild.clicked.connect(self._rebuild_db)
        row.addWidget(rebuild)
        row.addStretch(1)
        layout.addLayout(row)
        page.add(frame)

        games_frame, games_layout = panel("Games found")
        self.games_table = table(["Engine", "Game", "Path"])
        games_layout.addWidget(self.games_table)
        page.add(games_frame, 1)
        return page

    # ---- actions ---------------------------------------------------------

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a fastfile", "", "Call of Duty fastfile (*.ff);;All files (*)"
        )
        if path:
            self.source_edit.setText(path)
            self._detect()

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select a zone folder or asset dump")
        if path:
            self.source_edit.setText(path)
            self._detect()

    def _detect(self) -> None:
        from codport.detect.detector import detect
        from codport.plugins import support_tier

        source = self.source_edit.text().strip()
        if not source:
            return
        try:
            result = detect(Path(source))
        except Exception as exc:
            self.detect_label.setText(f"Detection failed: {exc}")
            return

        if not result.engine:
            self.detect_label.setText(
                "Could not identify a Call of Duty game here. "
                + (result.warnings[0] if result.warnings else "")
            )
            return

        tier = support_tier(result.engine)
        self.detect_label.setText(
            f"<b>{result.label}</b> &nbsp; {result.confidence * 100:.0f}% confidence"
            f" &nbsp;·&nbsp; map <b>{result.map_name or 'unknown'}</b>"
            f" &nbsp;·&nbsp; {result.map_type} &nbsp;·&nbsp; support: {tier}"
        )
        self.analysis_text.setPlainText(result.render())

        if result.map_type == "zombies":
            self.profile_box.setCurrentIndex(list(Profile).index(Profile.ZOMBIES))
        elif result.map_type == "multiplayer":
            self.profile_box.setCurrentIndex(list(Profile).index(Profile.MULTIPLAYER))
        elif result.map_type == "campaign" and result.engine == "t6":
            # A Black Ops II campaign level becomes a multiplayer map: spawns planned over its AI path
            # nodes, the standard multiplayer map scripts (codport.bo2.mp_spawns, native_world).
            self.profile_box.setCurrentIndex(list(Profile).index(Profile.MULTIPLAYER))
            self.detect_label.setText(self.detect_label.text()
                                      + " &nbsp;·&nbsp; <b>campaign → multiplayer</b>")

    def _start(self, build: bool) -> None:
        source = self.source_edit.text().strip()
        if not source or not Path(source).exists():
            self.stage_label.setText("Select a source that exists first.")
            return

        from codport.detect.detector import detect

        detection = detect(Path(source))
        project = self.project_edit.text().strip()
        root = (
            Path(project)
            if project
            else default_project_root(detection.map_name or Path(source).stem)
        )

        if Workspace.is_workspace(root):
            self.workspace = Workspace.open(root)
        else:
            config = ProjectConfig(
                name=root.name,
                source_path=source,
                source_game=detection.engine,
                source_game_confidence=detection.confidence,
                source_map=detection.map_name,
                source_map_type=detection.map_type,
                profile=str(self.profile_box.currentData()),
            )
            self.workspace = Workspace.create(root, config)

        self.workspace.config.profile = str(self.profile_box.currentData())
        self.workspace.save()

        self.convert_button.setEnabled(False)
        self.analyse_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.stage_label.setText("Starting…")
        self.build_text.clear()

        self.thread = QThread()
        self.worker = PipelineWorker(
            Path(source), self.workspace, self.toolchain, build and self.build_check.isChecked()
        )
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.stage_changed.connect(self._on_stage)
        self.worker.progressed.connect(self._on_progress)
        self.worker.messaged.connect(self._on_message)
        self.worker.finished.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.thread.start()

    def _on_stage(self, name: str, detail: str) -> None:
        self.stage_label.setText(f"{name}  —  {detail}" if detail else name)
        self.build_text.appendPlainText(f"\n>> {name} {detail}".rstrip())

    def _on_progress(self, done: int, total: int, detail: str) -> None:
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.stage_label.setText(f"{detail}  {done}/{total}")

    def _on_message(self, text: str, level: str) -> None:
        self.build_text.appendPlainText(f"   [{level}] {text}")

    def _on_failed(self, tb: str) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.stage_label.setText("Conversion failed — see Build Output.")
        self.build_text.appendPlainText("\n" + tb)
        self._finish_thread()

    def _on_finished(self, result: Any) -> None:
        self.result = result
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self._render_results(result)
        self._finish_thread()

    def _finish_thread(self) -> None:
        self.convert_button.setEnabled(True)
        self.analyse_button.setEnabled(True)
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(3000)
            self.thread = None

    # ---- rendering -------------------------------------------------------

    def _render_results(self, result: Any) -> None:
        from codport.report.diff import render_diff

        fidelity = result.fidelity or {}
        if fidelity:
            overall = fidelity.get("overall", 0.0)
            self.fidelity_body.setText(
                f"<span style='font-size:26px;font-weight:600;color:"
                f"{theme.grade_color(overall)}'>{fidelity['overall_percent']}</span>"
                f" &nbsp; <span style='color:{theme.TEXT_DIM}'>{fidelity['verdict']}</span>"
            )
            rows, colors = [], {}
            for i, d in enumerate(fidelity.get("dimensions", [])):
                if not d["measured"]:
                    rows.append([d["name"], "n/a", "not present", ""])
                    colors[i] = theme.TEXT_FAINT
                else:
                    rows.append(
                        [d["name"], d["percent"], d["grade"], "; ".join(d["notes"])[:160]]
                    )
                    colors[i] = theme.grade_color(d["score"] or 0.0)
            fill(self.fidelity_table, rows, colors)

        self.stage_label.setText(
            ("Done. " + result.stop_reason) if result.stop_reason else "Done."
        )

        fill(
            self.stage_table,
            [
                [s.name, "ok" if s.ok else "FAILED", f"{s.duration:.1f}s",
                 str(s.detail)[:220]]
                for s in result.stages
            ],
        )

        findings = sorted(result.findings, key=lambda f: (-f.severity, f.code))
        self._findings = findings
        rows, colors = [], {}
        for i, f in enumerate(findings):
            rows.append([f.severity.label, f.code, f.source_asset or "", f.summary[:150]])
            colors[i] = theme.SEVERITY_COLORS.get(f.severity.label, theme.TEXT)
        fill(self.error_table, rows, colors)

        from codport.core.errors import Severity

        vrows, vcolors = [], {}
        for i, f in enumerate([x for x in findings if x.severity >= Severity.WARNING]):
            vrows.append(
                [f.severity.label, f.code, f.summary[:150],
                 "yes" if f.auto_repairable else "no"]
            )
            vcolors[i] = theme.SEVERITY_COLORS.get(f.severity.label, theme.TEXT)
        fill(self.validation_table, vrows, vcolors)

        if result.link:
            self.build_text.appendPlainText("\n" + "=" * 60)
            self.build_text.appendPlainText(result.link.raw_output[-20000:])

        if self.workspace:
            diff = self.workspace.read_report("diff.json")
            if diff:
                self.diff_text.setPlainText(render_diff(diff))

        context = getattr(result, "context", None)
        if context is not None:
            self._render_context(context)

    def _render_context(self, context: Any) -> None:
        package = context.package
        if package is None:
            return

        rows = []
        for name, m in package.models.items():
            rows.append(["model", name, f"{m.vertex_count} verts, {len(m.lods)} LODs"])
        for name, m in package.materials.items():
            rows.append(["material", name, m.source_techset])
        for name, i in package.images.items():
            rows.append(["image", name, f"{i.width}x{i.height} {i.format}"])
        for name, s in package.scripts.items():
            rows.append(["script", name, f"{len(s.functions)} functions"])
        self._all_assets = rows
        fill(self.asset_table, rows[:4000])

        graph = context.graph
        if graph is not None:
            lines = [
                f"{len(graph)} nodes",
                f"kinds: {graph.kinds()}",
                f"missing references: {len(graph.missing())}",
                f"orphans: {len(graph.orphans())}",
                f"cycles: {len(graph.cycles())}",
                f"closure from roots: {len(graph.closure())}",
                "",
                "Missing (first 80):",
            ]
            lines += [f"  {n}" for n in list(graph.missing())[:80]]
            self.dep_text.setPlainText("\n".join(str(x) for x in lines))

        mc = context.scratch.get("material_converter")
        if mc is not None:
            mrows, mcolors = [], {}
            for i, (name, c) in enumerate(sorted(mc.converted.items())):
                source_ts = package.materials[name].source_techset if name in package.materials else ""
                mrows.append(
                    [name, source_ts, c.techset, f"{c.confidence * 100:.0f}%",
                     "; ".join(c.notes)[:110]]
                )
                mcolors[i] = theme.grade_color(c.confidence)
            fill(self.material_table, mrows, mcolors)

        scripts = context.scratch.get("scripts")
        if scripts is not None:
            srows = []
            for name, c in scripts.converted.items():
                t = c.translation
                srows.append(
                    [name, len(t.functions) if t else 0, t.calls_total if t else 0,
                     len(set(t.calls_unsupported)) if t else 0,
                     f"{c.confidence * 100:.0f}%"]
                )
            fill(self.script_table, srows)

            text = []
            if scripts.unsupported_calls:
                text.append("Calls with no Black Ops II equivalent:")
                for call, n in sorted(scripts.unsupported_calls.items()):
                    text.append(f"  {n:4d}x  {call}")
            if scripts.skipped:
                text.append("\nSkipped source scripts:")
                for name, why in scripts.skipped.items():
                    text.append(f"  {name}\n      {why}")
            self.script_text.setPlainText("\n".join(text))

        world = context.scratch.get("world")
        if world is not None:
            lines = [
                f"Strategy:  {world.strategy}",
                f"Collision: {world.collision_strategy}",
                f"Lighting match: {world.lighting_score * 100:.0f}%",
                "",
                "Lighting:",
            ]
            lines += [f"  - {n}" for n in world.lighting_notes]
            lines += ["", "Limitations:"]
            lines += [f"  - {n}" for n in world.limitations]
            lines += ["", "worldspawn keys written:"]
            lines += [f"  {k} = {v}" for k, v in world.worldspawn_keys.items()]
            self.world_text.setPlainText("\n".join(lines))

    def _filter_assets(self, text: str) -> None:
        rows = getattr(self, "_all_assets", [])
        needle = text.strip().lower()
        if needle:
            rows = [r for r in rows if needle in str(r[1]).lower()]
        fill(self.asset_table, rows[:4000])

    def _show_finding(self) -> None:
        rows = self.error_table.selectionModel().selectedRows()
        findings = getattr(self, "_findings", [])
        if not rows or not findings:
            return
        index = rows[0].row()
        if 0 <= index < len(findings):
            self.error_detail.setPlainText(findings[index].render())

    # ---- settings --------------------------------------------------------

    def _refresh_toolchain(self) -> None:
        rows, colors = [], {}
        for i, tool in enumerate(self.toolchain.tools):
            rows.append(
                [tool.label, "found" if tool.available else "missing",
                 str(tool.path) if tool.path else tool.note]
            )
            colors[i] = theme.OK if tool.available else theme.WARN
        fill(self.tool_table, rows, colors)

        fill(
            self.games_table,
            [[e, g.label, str(g.root)] for e, g in sorted(self.toolchain.games.items())],
        )

        missing = self.toolchain.missing_requirements()
        self.tool_status.setText(
            "All required tools found."
            if not missing
            else "Missing: " + ", ".join(missing)
        )

    def _redetect(self) -> None:
        self.toolchain = Toolchain.discover()
        self.toolchain.save(settings_path())
        self._refresh_toolchain()

    def _pick_oat(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select the OpenAssetTools folder")
        if path and self.toolchain.find_oat([path]):
            self.toolchain.save(settings_path())
            self._refresh_toolchain()

    def _rebuild_db(self) -> None:
        from codport.bo2 import db as bo2db_module

        self.tool_status.setText("Rebuilding the Black Ops II database…")
        QApplication.processEvents()
        try:
            database = bo2db_module.load_or_build(
                self.toolchain, Path.cwd() / ".codport_dbwork", force=True
            )
            self.tool_status.setText(
                f"Database: {len(database.techsets)} technique sets, "
                f"{len(database.stock_images)} images"
            )
        except Exception as exc:
            self.tool_status.setText(f"Database rebuild failed: {exc}")


def run_gui() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(theme.STYLESHEET)
    font = QFont("Segoe UI", 9)
    app.setFont(font)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(run_gui())
