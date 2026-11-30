"""ApplicationRegistry: generic UIA handling plus optional per-app adapters.

An adapter adds reliable app-specific reads/writes (COM for Office, Shell for Explorer, UIA for the
browser address bar) on top of the generic UIA/OCR/keyboard path. Every adapter *operation* goes
through the ComputerActionEngine (permission + approval + verification) like any other action.
"""
from __future__ import annotations

import re
from typing import Callable


def _com_init() -> None:
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:  # noqa: BLE001
        pass


class Op:
    def __init__(self, fn: Callable, read_only: bool, description: str, params: dict | None = None):
        self.fn, self.read_only, self.description, self.params = fn, read_only, description, params or {}


class Adapter:
    name = "generic"
    label = "App"
    processes: tuple[str, ...] = ()
    uia_quality = "varies"
    notes = "Generic UI Automation: buttons, menus, text fields; OCR + keyboard when the UI is custom-drawn."

    def __init__(self, uia=None):
        self._uia = uia

    def matches(self, ident: dict) -> bool:
        return (ident.get("process") or "").lower() in self.processes

    def describe(self, ident: dict) -> dict:
        return {}

    def ops(self) -> dict[str, Op]:
        return {}

    def info(self) -> dict:
        return {"name": self.name, "label": self.label, "processes": list(self.processes),
                "uia_quality": self.uia_quality, "notes": self.notes,
                "operations": {k: {"read_only": o.read_only, "description": o.description, "params": o.params}
                               for k, o in self.ops().items()}}

    # helpers
    @property
    def uia(self):
        if self._uia is None:
            from tmi.desktop_operator.uia import UIABackend
            self._uia = UIABackend()
        return self._uia

    def _find(self, hwnd: int, control_type: str, name_re: str = "", max_nodes: int = 400):
        from tmi.desktop_operator.uia import walk
        rx = re.compile(name_re, re.I) if name_re else None

        def hit(n):
            return n["type"] == control_type and (rx is None or bool(rx.search(n["name"] or "")))
        nodes, refs, _ = walk(self.uia, self.uia.element_for_hwnd(hwnd), max_nodes=max_nodes, max_depth=12,
                              budget_s=4, stop=hit)
        if nodes and hit(nodes[-1]):
            return refs[nodes[-1]["ref"]], nodes[-1]
        return None, None


class NotepadAdapter(Adapter):
    name, label, processes = "notepad", "Notepad", ("notepad.exe",)
    uia_quality = "good"
    notes = "Win11 Notepad: the editor is a UIA Document with Value/Text patterns; tabs are TabItems."

    def _doc(self, hwnd):
        el, _ = self._find(hwnd, "Document")
        if el is None:
            el, _ = self._find(hwnd, "Edit")
        if el is None:
            raise RuntimeError("Notepad editor not found")
        return el

    def describe(self, ident):
        try:
            text = self.uia.value(self._doc(ident["hwnd"])) or ""
            return {"chars": len(text), "preview": text[:300]}
        except Exception:  # noqa: BLE001
            return {}

    def read_text(self, ident, args):
        text = self.uia.value(self._doc(ident["hwnd"])) or ""
        return {"text": text[:20000], "chars": len(text)}

    def write_text(self, ident, args):
        el = self._doc(ident["hwnd"])
        text = str(args.get("text") or "")
        if args.get("mode") == "append":
            text = (self.uia.value(el) or "") + text
        if not self.uia.set_value(el, text):
            raise RuntimeError("Notepad refused the text (ValuePattern)")
        got = self.uia.value(el) or ""
        return {"written": len(text), "verified": got == text}

    def ops(self):
        return {"read_text": Op(self.read_text, True, "Read the current tab's text"),
                "write_text": Op(self.write_text, False, "Replace (or append to) the current tab's text",
                                 {"text": "string", "mode": "replace|append"})}


class ExplorerAdapter(Adapter):
    name, label, processes = "explorer", "File Explorer", ("explorer.exe",)
    uia_quality = "good"
    notes = "Folder path and selection come from the Shell COM API (reliable); items list via UIA."

    def _window(self, hwnd):
        _com_init()
        import win32com.client
        shell = win32com.client.Dispatch("Shell.Application")
        for w in shell.Windows():
            try:
                if int(w.HWND) == int(hwnd):
                    return w
            except Exception:  # noqa: BLE001
                continue
        return None

    def describe(self, ident):
        w = self._window(ident["hwnd"])
        if w is None:
            return {}
        try:
            folder = w.Document.Folder.Self.Path
        except Exception:  # noqa: BLE001
            folder = ""
        sel = []
        try:
            sel = [it.Name for it in w.Document.SelectedItems()][:50]
        except Exception:  # noqa: BLE001
            pass
        return {"folder": folder, "selected": sel}

    def current_folder(self, ident, args):
        return self.describe(ident)

    def list_items(self, ident, args):
        w = self._window(ident["hwnd"])
        if w is None:
            raise RuntimeError("not a File Explorer folder window")
        items = []
        for i, it in enumerate(w.Document.Folder.Items()):
            if i >= 300:
                break
            items.append({"name": it.Name, "folder": bool(it.IsFolder), "size": int(it.Size or 0)})
        return {"folder": w.Document.Folder.Self.Path, "items": items}

    def navigate(self, ident, args):
        import os
        path = str(args.get("path") or "")
        if not os.path.isdir(path):
            raise RuntimeError("folder does not exist")
        w = self._window(ident["hwnd"])
        if w is None:
            raise RuntimeError("not a File Explorer folder window")
        w.Navigate(path)
        return {"navigated": path}

    def ops(self):
        return {"current_folder": Op(self.current_folder, True, "Folder path + selected items"),
                "list_items": Op(self.list_items, True, "Files in the open folder"),
                "navigate": Op(self.navigate, False, "Open a folder in this window", {"path": "string"})}


class ExcelAdapter(Adapter):
    name, label, processes = "excel", "Microsoft Excel", ("excel.exe",)
    uia_quality = "partial"
    notes = "Cells via COM (pywin32): read sheet, write cells, save. The grid itself is weak in UIA."

    def _app(self):
        _com_init()
        import win32com.client
        return win32com.client.GetActiveObject("Excel.Application")

    @staticmethod
    def _native_window(hwnd: int):
        """Excel's object model for THIS window via its EXCEL7 child (AccessibleObjectFromWindow,
        OBJID_NATIVEOM). Works even before Excel registers in the ROT and picks the right instance."""
        import ctypes

        import pythoncom
        import win32com.client
        import win32gui
        found: list[int] = []
        win32gui.EnumChildWindows(int(hwnd), lambda c, _: found.append(c) if win32gui.GetClassName(c) == "EXCEL7"
                                  else None, None)
        if not found:
            return None

        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]
        iid = GUID(0x00020400, 0, 0, (ctypes.c_ubyte * 8)(0xC0, 0, 0, 0, 0, 0, 0, 0x46))  # IID_IDispatch
        ptr = ctypes.c_void_p()
        ctypes.oledll.oleacc.AccessibleObjectFromWindow(found[0], ctypes.c_long(-16), ctypes.byref(iid), ctypes.byref(ptr))
        if not ptr.value:
            return None
        return win32com.client.Dispatch(pythoncom.ObjectFromAddress(ptr.value, pythoncom.IID_IDispatch))

    def _book(self, ident):
        _com_init()
        try:
            win = self._native_window(ident.get("hwnd") or 0) if ident.get("hwnd") else None
            if win is not None:
                return win.Parent
        except Exception:  # noqa: BLE001 - fall back to the running-object table
            pass
        app = self._app()
        title = (ident.get("title") or "").lower()
        for wb in app.Workbooks:
            name = wb.Name.lower()
            if name in title or name.rsplit(".", 1)[0] in title:
                return wb
        return app.ActiveWorkbook

    def describe(self, ident):
        try:
            wb = self._book(ident)
            ws = wb.ActiveSheet
            return {"workbook": wb.Name, "path": wb.FullName, "sheet": ws.Name,
                    "used_range": ws.UsedRange.Address, "saved": bool(wb.Saved)}
        except Exception:  # noqa: BLE001
            return {}

    def read_sheet(self, ident, args):
        wb = self._book(ident)
        ws = wb.Worksheets(args["sheet"]) if args.get("sheet") else wb.ActiveSheet
        rng = ws.Range(args["range"]) if args.get("range") else ws.UsedRange
        vals = rng.Value
        if not isinstance(vals, tuple):
            vals = ((vals,),)
        rows = [[("" if v is None else v) for v in row[:30]] for row in vals[:200]]
        return {"sheet": ws.Name, "range": rng.Address, "rows": rows}

    def write_cells(self, ident, args):
        cells = args.get("cells") or {}
        if not isinstance(cells, dict) or not cells or len(cells) > 500:
            raise RuntimeError("cells must be {address: value} (1-500)")
        wb = self._book(ident)
        ws = wb.Worksheets(args["sheet"]) if args.get("sheet") else wb.ActiveSheet
        for addr, val in cells.items():
            if not re.fullmatch(r"[A-Za-z]{1,3}[0-9]{1,7}", str(addr)):
                raise RuntimeError(f"bad cell address {addr!r}")
            ws.Range(addr).Value = val
        check = {a: ws.Range(a).Value for a in list(cells)[:20]}
        ok = all(str(check[a]) == str(cells[a]) or check[a] == cells[a] for a in check)
        return {"written": len(cells), "verified": ok}

    def save(self, ident, args):
        wb = self._book(ident)
        wb.Save()
        return {"saved": bool(wb.Saved), "path": wb.FullName}

    def ops(self):
        return {"read_sheet": Op(self.read_sheet, True, "Read the used range (or a range) of a sheet",
                                 {"sheet": "string?", "range": "A1:D20?"}),
                "write_cells": Op(self.write_cells, False, "Write values into cells", {"cells": "{A1: value}"}),
                "save": Op(self.save, False, "Save the workbook (asks first)")}


class BrowserAdapter(Adapter):
    name, label = "browser", "Web browser"
    processes = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")
    uia_quality = "good"
    notes = ("Address bar + tabs via UIA. For real web work prefer the TM Browser (Playwright, DOM-aware); "
             "page content inside Chrome/Edge is exposed to UIA only partly.")

    def describe(self, ident):
        try:
            el, _ = self._find(ident["hwnd"], "Edit", r"address|search bar|url", max_nodes=250)
            return {"url": self.uia.value(el) or ""} if el is not None else {}
        except Exception:  # noqa: BLE001
            return {}

    def read_url(self, ident, args):
        return self.describe(ident)

    def ops(self):
        return {"read_url": Op(self.read_url, True, "Current tab URL from the address bar")}


class CreativeAdapter(Adapter):
    """DJ / audio / creative apps: custom-drawn UIs with little or no UIA."""
    name, label = "creative", "Creative / DJ app"
    processes = ("virtualdj.exe", "virtualdj8.exe", "serato dj pro.exe", "serato dj lite.exe", "rekordbox.exe",
                 "mixxx.exe", "traktor.exe", "djay pro.exe", "fl64.exe", "fl.exe", "ableton live 12 suite.exe",
                 "audacity.exe", "obs64.exe", "resolve.exe", "photoshop.exe")
    uia_quality = "poor"
    notes = ("Custom-drawn UI: UIA sees little more than the window. TMI uses OCR to read on-screen labels "
             "(track names, BPM), the app's keyboard shortcuts to act, and mouse clicks at OCR-located text. "
             "Knobs, faders and waveforms need a vision model to understand and are not dragged blindly.")
    HINTS = {"mixxx.exe": "Default Mixxx keyboard mapping (check Preferences > Controllers/Keyboard): D = play deck 1, "
                          "L = play deck 2.",
             "audacity.exe": "Space = play/stop, Ctrl+A = select all, Ctrl+Shift+E = export."}

    def describe(self, ident):
        hint = self.HINTS.get((ident.get("process") or "").lower(), "Use the app's documented keyboard shortcuts.")
        out = {"mode": "ocr+keyboard", "hint": hint}
        if self.is_dj(ident):
            out["mix_tool"] = ("To 'mix the songs', TMI renders a verified mix with dj_render_mix from the track files "
                               "(free, local) instead of moving faders blind, then can open the result.")
        return out

    @staticmethod
    def is_dj(ident: dict) -> bool:
        p = (ident.get("process") or "").lower()
        return any(k in p for k in ("dj", "serato", "rekordbox", "mixxx", "traktor"))


class ApplicationRegistry:
    def __init__(self, uia=None):
        self.generic = Adapter(uia)
        self.adapters: list[Adapter] = [NotepadAdapter(uia), ExplorerAdapter(uia), ExcelAdapter(uia),
                                        BrowserAdapter(uia), CreativeAdapter(uia)]

    def register(self, adapter: Adapter) -> None:
        self.adapters.insert(0, adapter)

    def adapter_for(self, ident: dict) -> Adapter:
        for a in self.adapters:
            if a.matches(ident):
                return a
        return self.generic

    def name_for(self, ident: dict) -> str:
        a = self.adapter_for(ident)
        if a is not self.generic and a.name not in ("creative", "browser"):
            return a.label
        proc = (ident.get("process") or "App").rsplit(".", 1)[0]
        return {"msedge": "Edge", "chrome": "Chrome", "code": "VS Code"}.get(proc.lower(), proc[:1].upper() + proc[1:])

    def list(self) -> list[dict]:
        return [a.info() for a in self.adapters] + [self.generic.info()]
