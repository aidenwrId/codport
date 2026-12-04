"""
Mod Stacker: run several Plutonium mods at once (codport/mods/stacker.py).

Tick the mods, order them (the higher one wins when two change the same thing), press Stack. The stack is a
new mod of its own (default `zm_stack`): pick it in the game's Mods menu. The original mods are never
changed. To turn a mod off, untick it and Stack again; Remove Stack sends the stack to the Recycle Bin.

    python tools/mods/mod_stacker.py                     the window
    python tools/mods/mod_stacker.py --stack a b [--name zm_stack] [--mode zm|mp]
    python tools/mods/mod_stacker.py --remove [--name zm_stack]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from codport.mods.stacker import MARKER, plutonium_mods, stack  # noqa: E402

STORAGE = Path(os.environ.get("LOCALAPPDATA", "")) / "Plutonium" / "storage" / "t6"


def _toolchain():
    from codport.core.toolchain import Toolchain

    return Toolchain.discover()


def _recycle(path: Path) -> None:
    command = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
               f"DeleteDirectory('{path}', 'OnlyErrorDialogs', 'SendToRecycleBin')")
    subprocess.run(["powershell", "-NoProfile", "-Command", command], check=True)


def remove_stack(name: str) -> str:
    target = STORAGE / "mods" / name
    if not target.is_dir():
        return f"no stack named {name}"
    if not (target / MARKER).is_file():
        return f"{name} was not made by the stacker; left alone"
    _recycle(target)
    return f"{name} moved to the Recycle Bin"


def report(result) -> list[str]:
    lines = []
    if result.ok:
        lines.append(f"Stacked into {result.output} ({result.assets} fastfile assets, {result.loose_files} files).")
        lines.append(f"In game: Mods -> {result.output.name}.")
    lines += result.messages
    if result.conflicts:
        lines.append(f"{len(result.conflicts)} clash(es), the higher mod in the list kept:")
        lines += ["  " + c for c in result.conflicts]
    return lines


def cli(args) -> int:
    if args.remove:
        print(remove_stack(args.name))
        return 0
    mods = [STORAGE / "mods" / m for m in args.stack]
    missing = [m.name for m in mods if not m.is_dir()]
    if missing:
        print("not found in Plutonium's mods folder: " + ", ".join(missing))
        return 1
    result = stack(mods, STORAGE / "mods" / args.name, _toolchain(), args.mode)
    print("\n".join(report(result)))
    return 0 if result.ok else 1


def gui() -> int:
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Mod Stacker (Plutonium BO2)")
    root.geometry("560x560")

    top = ttk.Frame(root, padding=10)
    top.pack(fill="both", expand=True)
    ttk.Label(top, text="Tick the mods to run together. Higher in the list wins a clash.").pack(anchor="w")

    body = ttk.Frame(top)
    body.pack(fill="both", expand=True, pady=6)
    listbox = tk.Listbox(body, selectmode="browse", activestyle="none", height=12)
    listbox.pack(side="left", fill="both", expand=True)
    side = ttk.Frame(body)
    side.pack(side="left", fill="y", padx=6)

    name_var = tk.StringVar(value="zm_stack")
    mode_var = tk.StringVar(value="zm")
    entries: list[list] = []          # [name, ticked]

    def load() -> None:
        entries.clear()
        previous: list[str] = []
        marker = STORAGE / "mods" / name_var.get() / MARKER
        if marker.is_file():
            try:
                previous = json.loads(marker.read_text(encoding="utf-8")).get("mods", [])
            except ValueError:
                previous = []
        available = [p.name for p in plutonium_mods(STORAGE) if not (p / MARKER).is_file()]
        for name in previous:
            if name in available:
                entries.append([name, True])
        for name in available:
            if name not in previous:
                entries.append([name, False])
        draw()

    def draw(select: int | None = None) -> None:
        listbox.delete(0, "end")
        for name, ticked in entries:
            listbox.insert("end", f"[{'x' if ticked else ' '}]  {name}")
        if select is not None and entries:
            listbox.selection_set(select)

    def current() -> int | None:
        sel = listbox.curselection()
        return sel[0] if sel else None

    def toggle(_event=None) -> None:
        i = current()
        if i is not None:
            entries[i][1] = not entries[i][1]
            draw(i)

    def move(step: int) -> None:
        i = current()
        if i is None or not 0 <= i + step < len(entries):
            return
        entries[i], entries[i + step] = entries[i + step], entries[i]
        draw(i + step)

    listbox.bind("<Double-Button-1>", toggle)
    listbox.bind("<space>", toggle)
    ttk.Button(side, text="Tick / untick", command=toggle).pack(fill="x")
    ttk.Button(side, text="Move up", command=lambda: move(-1)).pack(fill="x", pady=(6, 0))
    ttk.Button(side, text="Move down", command=lambda: move(1)).pack(fill="x")
    ttk.Button(side, text="Refresh", command=load).pack(fill="x", pady=(6, 0))

    row = ttk.Frame(top)
    row.pack(fill="x")
    ttk.Label(row, text="Stack name:").pack(side="left")
    ttk.Entry(row, textvariable=name_var, width=18).pack(side="left", padx=4)
    ttk.Label(row, text="Mode:").pack(side="left", padx=(10, 0))
    ttk.Combobox(row, textvariable=mode_var, values=("zm", "mp"), width=4, state="readonly").pack(side="left", padx=4)

    log = tk.Text(top, height=10, wrap="word")
    log.pack(fill="both", expand=True, pady=6)

    def say(lines) -> None:
        log.delete("1.0", "end")
        log.insert("end", "\n".join(lines))

    buttons = ttk.Frame(top)
    buttons.pack(fill="x")

    def do_stack() -> None:
        chosen = [STORAGE / "mods" / n for n, ticked in entries if ticked]
        name = name_var.get().strip()
        if not name:
            say(["Give the stack a name."])
            return
        say([f"Stacking {len(chosen)} mods into {name}... (this takes a minute)"])
        stack_button.state(["disabled"])

        def work() -> None:
            try:
                result = stack(chosen, STORAGE / "mods" / name, _toolchain(), mode_var.get())
                lines = report(result)
            except Exception as exc:  # the window stays up and says what went wrong
                lines = [f"failed: {exc}"]
            root.after(0, lambda: (say(lines), stack_button.state(["!disabled"]), load()))

        threading.Thread(target=work, daemon=True).start()

    def do_remove() -> None:
        say([remove_stack(name_var.get().strip())])
        load()

    stack_button = ttk.Button(buttons, text="Stack", command=do_stack)
    stack_button.pack(side="left")
    ttk.Button(buttons, text="Remove stack", command=do_remove).pack(side="left", padx=6)
    ttk.Button(buttons, text="Open mods folder",
               command=lambda: os.startfile(STORAGE / "mods")).pack(side="left")

    load()
    say(["Double-click a mod (or Space) to tick it. Your original mods are never changed.",
         "Turn a mod off: untick it and Stack again. Then pick the stack in the game's Mods menu."])
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stack", nargs="+", metavar="MOD", help="mods to stack, highest priority first")
    parser.add_argument("--remove", action="store_true", help="send the stack to the Recycle Bin")
    parser.add_argument("--name", default="zm_stack", help="the stack's mod folder name")
    parser.add_argument("--mode", default="zm", choices=("zm", "mp"))
    args = parser.parse_args()
    if args.stack or args.remove:
        return cli(args)
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
