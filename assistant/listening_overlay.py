"""Click-through, per-pixel-transparent Windows listening border."""

from __future__ import annotations

import colorsys
import ctypes
import math
import threading
import time
import uuid
from ctypes import wintypes

from PIL import Image, ImageDraw


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", wintypes.BYTE), ("BlendFlags", wintypes.BYTE),
                ("SourceConstantAlpha", wintypes.BYTE), ("AlphaFormat", wintypes.BYTE)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DEVMODEW(ctypes.Structure):
    # Layout of DEVMODEW through its current display dimensions. The union
    # after dmPosition is represented by its same-sized DWORD fields.
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD), ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT), ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT), ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT), ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
    ]


class ListeningOverlay:
    """Draws an animated border without creating an opaque full-screen window."""

    def __init__(self) -> None:
        self._visible = threading.Event()
        self._shutdown = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="listening-border", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3)

    def show(self) -> None:
        self._visible.set()

    def hide(self) -> None:
        self._visible.clear()

    def close(self) -> None:
        self._shutdown.set()
        self._thread.join(timeout=1.5)

    @staticmethod
    def _border_points(width: int, height: int, inset: int = 12, radius: int = 44) -> list[tuple[float, float]]:
        radius = max(12, min(radius, (min(width, height) - inset * 2) // 3))
        points: list[tuple[float, float]] = []

        def line(start: tuple[float, float], end: tuple[float, float], count: int) -> None:
            for step in range(count):
                ratio = step / count
                points.append((start[0] + (end[0] - start[0]) * ratio,
                               start[1] + (end[1] - start[1]) * ratio))

        def arc(cx: float, cy: float, start: float, stop: float, steps: int = 16) -> None:
            for step in range(steps):
                angle = math.radians(start + (stop - start) * step / steps)
                points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))

        left, top, right, bottom = inset, inset, width - inset, height - inset
        line((left + radius, top), (right - radius, top), max(10, width // 48))
        arc(right - radius, top + radius, 270, 360)
        line((right, top + radius), (right, bottom - radius), max(10, height // 42))
        arc(right - radius, bottom - radius, 0, 90)
        line((right - radius, bottom), (left + radius, bottom), max(10, width // 48))
        arc(left + radius, bottom - radius, 90, 180)
        line((left, bottom - radius), (left, top + radius), max(10, height // 42))
        arc(left + radius, top + radius, 180, 270)
        return points

    @staticmethod
    def _color(position: float, phase: float, brightness: float) -> tuple[int, int, int, int]:
        red, green, blue = colorsys.hsv_to_rgb((position + phase) % 1.0, 0.76, brightness)
        return int(red * 255), int(green * 255), int(blue * 255), 255

    @staticmethod
    def _draw_frame(width: int, height: int, points: list[tuple[float, float]], phase: float) -> bytes:
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for index, point in enumerate(points):
            following = points[(index + 1) % len(points)]
            color = ListeningOverlay._color(index / len(points), phase, 0.42)
            draw.line((point, following), fill=color, width=13)
            color = ListeningOverlay._color(index / len(points), phase, 0.78)
            draw.line((point, following), fill=color, width=6)
            color = ListeningOverlay._color(index / len(points), phase, 1.0)
            draw.line((point, following), fill=color, width=2)
        # Layered windows expect BGRA pixels. The border is fully opaque per
        # pixel; SourceConstantAlpha supplies a gentle overall glow.
        return image.tobytes("raw", "BGRA")

    @staticmethod
    def _pump_messages(user32: ctypes.WinDLL) -> None:
        msg = wintypes.MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _run(self) -> None:
        try:
            self._run_windows_overlay()
        except Exception:
            # The assistant remains usable if Windows cannot create the overlay.
            pass
        finally:
            self._visible.clear()
            self._ready.set()

    def _run_windows_overlay(self) -> None:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32

        # GetSystemMetrics is DPI-virtualized for an unaware thread. That made
        # the overlay smaller than the physical display on scaled monitors.
        # Make this thread per-monitor aware before reading the virtual-screen
        # bounds so the border lands at the actual display corners.
        try:
            set_thread_dpi_context = user32.SetThreadDpiAwarenessContext
            set_thread_dpi_context.argtypes = [ctypes.c_void_p]
            set_thread_dpi_context.restype = ctypes.c_void_p
            context = set_thread_dpi_context(ctypes.c_void_p(-4))
            if not context:
                context = set_thread_dpi_context(ctypes.c_void_p(-3))
            if not context:
                user32.SetProcessDPIAware()
        except AttributeError:
            user32.SetProcessDPIAware()

        # LPARAM and LRESULT are pointer-sized signed values on both 32-bit
        # and 64-bit Windows. Use those types consistently when forwarding
        # messages; an untyped DefWindowProcW call can overflow on 64-bit LPARAM.
        LRESULT = ctypes.c_ssize_t
        WPARAM = ctypes.c_size_t
        LPARAM = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, wintypes.UINT, WPARAM, LPARAM)

        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, wintypes.UINT, WPARAM, LPARAM]
        user32.DefWindowProcW.restype = LRESULT

        def window_proc(hwnd: int, message: int, wparam: int, lparam: int) -> int:
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        callback = WNDPROC(window_proc)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT),
                        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                        ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                        ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", ctypes.c_void_p)]

        class_name = f"JarvisListeningOverlay_{uuid.uuid4().hex}"
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        instance = kernel32.GetModuleHandleW(None)
        window_class = WNDCLASSEXW()
        window_class.cbSize = ctypes.sizeof(WNDCLASSEXW)
        window_class.lpfnWndProc = callback
        window_class.hInstance = instance
        window_class.lpszClassName = class_name
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.WORD
        atom = user32.RegisterClassExW(ctypes.byref(window_class))
        if not atom:
            return

        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        # Use the active primary display mode (physical pixels). System metrics
        # can remain DPI-virtualized on some Windows setups, even after setting
        # the overlay thread's awareness context.
        display = DEVMODEW()
        display.dmSize = ctypes.sizeof(DEVMODEW)
        user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                                ctypes.POINTER(DEVMODEW)]
        user32.EnumDisplaySettingsW.restype = wintypes.BOOL
        if user32.EnumDisplaySettingsW(None, 0xFFFFFFFF, ctypes.byref(display)):
            left, top = display.dmPosition.x, display.dmPosition.y
            width, height = display.dmPelsWidth, display.dmPelsHeight
        else:
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        width, height = max(width, 480), max(height, 320)

        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                           wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        ex_style = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
        hwnd = user32.CreateWindowExW(ex_style, class_name, "", 0x80000000,
                                      left, top, width, height, None, None, instance, None)
        if not hwnd:
            user32.UnregisterClassW(class_name, instance)
            return

        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]

        screen_dc = user32.GetDC(None)
        memory_dc = gdi32.CreateCompatibleDC(screen_dc)
        bitmap_info = BITMAPINFO()
        bitmap_info.bmiHeader = BITMAPINFOHEADER(
            ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0,
            width * height * 4, 0, 0, 0, 0,
        )
        pixel_pointer = ctypes.c_void_p()
        gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.POINTER(BITMAPINFO),
                                           wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                           ctypes.c_void_p, wintypes.DWORD]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        bitmap = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bitmap_info), 0,
                                         ctypes.byref(pixel_pointer), None, 0)
        old_bitmap = gdi32.SelectObject(memory_dc, bitmap)

        user32.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
                                               ctypes.c_void_p, ctypes.POINTER(POINT),
                                               wintypes.DWORD, ctypes.POINTER(BLENDFUNCTION),
                                               wintypes.DWORD]
        user32.UpdateLayeredWindow.restype = wintypes.BOOL
        destination = POINT(left, top)
        source = POINT(0, 0)
        dimensions = SIZE(width, height)
        blend = BLENDFUNCTION(0, 0, 225, 1)
        points = self._border_points(width, height)
        shown = False
        phase = 0.0
        self._ready.set()

        try:
            while not self._shutdown.is_set():
                self._pump_messages(user32)
                visible = self._visible.is_set()
                if visible:
                    pixels = self._draw_frame(width, height, points, phase)
                    ctypes.memmove(pixel_pointer, pixels, len(pixels))
                    user32.UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(destination),
                                               ctypes.byref(dimensions), memory_dc, ctypes.byref(source),
                                               0, ctypes.byref(blend), 2)
                    if not shown:
                        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
                        user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), left, top, width, height,
                                            0x0010 | 0x0040)
                        shown = True
                    phase = (phase + 0.006) % 1.0
                    time.sleep(0.075)
                else:
                    if shown:
                        user32.ShowWindow(hwnd, 0)  # SW_HIDE
                        shown = False
                    time.sleep(0.08)
        finally:
            user32.DestroyWindow(hwnd)
            gdi32.SelectObject(memory_dc, old_bitmap)
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory_dc)
            user32.ReleaseDC(None, screen_dc)
            user32.UnregisterClassW(class_name, instance)
