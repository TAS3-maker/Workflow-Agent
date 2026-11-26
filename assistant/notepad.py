"""Insert spoken text at the active caret in Windows Notepad."""

import ctypes
import re

import win32con
import win32gui
from pywinauto import win32functions, win32structures


_TYPE = re.compile(
    r"^(?:please\s+)?(?:start\s+typing|type|write\s+(?:the\s+)?text|right,\s*text)\s+(.+)$", re.I
)
_DESTINATION = re.compile(r"\s+(?:in(?:to)?|on)\s+(?:the\s+)?note\s*pad[.!?]?$", re.I)


def _focused_editor(window: int) -> int:
    info = win32structures.GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    if not win32functions.GetGUIThreadInfo(0, ctypes.byref(info)):
        return 0
    editor = info.hwndFocus
    if not editor or info.hwndActive != window or not win32gui.IsChild(window, editor):
        return 0
    kind = win32gui.GetClassName(editor).lower()
    style = win32gui.GetWindowLong(editor, win32con.GWL_STYLE)
    if (kind != "edit" and not kind.startswith("richedit")) or not style & win32con.ES_MULTILINE:
        return 0
    if style & win32con.ES_READONLY or not win32gui.IsWindowEnabled(editor):
        return 0
    return editor


def _selection(editor: int) -> tuple[int, int]:
    start, end = ctypes.c_uint32(), ctypes.c_uint32()
    win32gui.SendMessageTimeout(editor, win32con.EM_GETSEL, ctypes.addressof(start),
                                ctypes.addressof(end), win32con.SMTO_ABORTIFHUNG, 2000)
    return start.value, end.value


def type_in_notepad(command: str, history: list[dict[str, str]]) -> str | None:
    match = _TYPE.fullmatch(command.strip())
    if not match:
        return None
    text = match[1].strip()
    destination = _DESTINATION.search(text)
    last_app_event = next(
        (entry["content"].lower() for entry in reversed(history)
         if entry.get("role") == "assistant"
         and entry.get("content", "").lower().startswith(("opening ", "closing "))), ""
    )
    in_notepad_context = last_app_event == "opening notepad."
    # Whisper sometimes transcribes the destination as "on not bad".
    if not destination and in_notepad_context:
        destination = re.search(r"\s+on not bad[.!?]?$", text, re.I)
    if destination:
        text = text[:destination.start()].rstrip()
    if re.search(r"\s+(?:in|into|on|then)\s+", text, re.I):
        # A different destination or another requested action needs the planner.
        return None

    window = win32gui.GetForegroundWindow()
    if not window or win32gui.GetClassName(window).lower() != "notepad":
        if destination or in_notepad_context:
            return "Bring Notepad to the front, click in the document, and repeat the text."
        return None
    editor = _focused_editor(window)
    if not editor:
        return "Click where you want to type in the Notepad document, then repeat the text."
    start, _ = _selection(editor)
    if win32gui.GetForegroundWindow() != window or _focused_editor(window) != editor:
        return "The cursor moved to another control. Click in the document and try again."
    # EM_REPLACESEL inserts literal Unicode at the selection and supports Undo.
    # Address the actual editor HWND so a focus change cannot redirect the text.
    win32gui.SendMessageTimeout(editor, win32con.EM_REPLACESEL, 1, text,
                                win32con.SMTO_ABORTIFHUNG, 2000)
    expected = start + len(text.encode("utf-16-le")) // 2
    if _selection(editor) != (expected, expected):
        return "I sent the text to Notepad but couldn't verify the insertion. Check the document."
    return "Typed the text in Notepad."
