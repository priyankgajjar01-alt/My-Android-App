from kivy.config import Config
Config.set('kivy', 'exit_on_escape', '0')

import os
import re
import sys
import gc
import json
import shutil
import zipfile
import datetime
import threading
import traceback
import importlib
import importlib.util

from kivy.app import App
from kivy.animation import Animation
from kivy.base import ExceptionHandler, ExceptionManager
from kivy.cache import Cache
from kivy.factory import Factory
from kivy.lang import Builder
from kivy.lang import parser as kv_parser
try:
    from kivy.lang.builder import BuilderBase
except Exception:
    BuilderBase = None
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.switch import Switch
from kivy.uix.textinput import TextInput
from kivy.graphics import Color, RoundedRectangle
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.utils import platform

if platform == 'android':
    from jnius import autoclass
    try:
        from android.runnable import run_on_ui_thread as _run_on_ui_thread
    except Exception:
        _run_on_ui_thread = None

    # ================================================================
    #  GLOBAL ANDROID BACKSPACE FIX (Runner + ALL Imported Sub-Apps)
    # ================================================================
    def _sync_android_ime_buffer(ti):
        if not getattr(ti, 'focus', False):
            return
        try:
            cur_idx = int(ti.cursor_index()) if hasattr(ti, 'cursor_index') else len(ti.text or "")
        except Exception:
            cur_idx = len(ti.text or "")
        target_pos = max(32, cur_idx + 16)
        buf_len = target_pos + 32

        def _ui_sync():
            try:
                SDLActivity = autoclass('org.libsdl.app.SDLActivity')
                te = getattr(SDLActivity, 'mTextEdit', None)
                if te is None:
                    return
                cur_len = te.length()
                cur_sel = te.getSelectionStart()
                if cur_len < target_pos + 8 or cur_sel < 16:
                    JavaString = autoclass('java.lang.String')
                    te.setText(JavaString(" " * buf_len))
                    te.setSelection(target_pos)
            except Exception:
                pass

        if _run_on_ui_thread is not None:
            try:
                _run_on_ui_thread(_ui_sync)()
                return
            except Exception:
                pass
        _ui_sync()

    _orig_ti_init = TextInput.__init__
    _orig_ti_show_kb = TextInput.show_keyboard

    def _patched_ti_init(self, **kwargs):
        kwargs['keyboard_suggestions'] = False
        if kwargs.get('input_type') == 'null':
            kwargs['input_type'] = 'text'
        _orig_ti_init(self, **kwargs)
        self.keyboard_suggestions = False
        if getattr(self, 'input_type', '') == 'null':
            self.input_type = 'text'
        self.bind(
            focus=lambda inst, val: Clock.schedule_once(
                lambda dt: _sync_android_ime_buffer(inst), 0.08
            ) if val else None,
            text=lambda inst, val: _sync_android_ime_buffer(inst) if inst.focus else None,
            cursor=lambda inst, val: _sync_android_ime_buffer(inst) if inst.focus else None,
        )

    def _patched_ti_show_kb(self, *args, **kwargs):
        self.keyboard_suggestions = False
        if getattr(self, 'input_type', '') == 'null':
            self.input_type = 'text'
        res = _orig_ti_show_kb(self, *args, **kwargs)
        Clock.schedule_once(lambda dt: _sync_android_ime_buffer(self), 0.06)
        Clock.schedule_once(lambda dt: _sync_android_ime_buffer(self), 0.18)
        return res

    TextInput.__init__ = _patched_ti_init
    TextInput.show_keyboard = _patched_ti_show_kb

DEFAULT_BG_COLOR = (0.0, 0.0, 0.0, 1.0)
Window.clearcolor = DEFAULT_BG_COLOR

CORE_EXTENSIONS = (
    'setting.py',
    'edit_ui.py',
    'import_backup.py',
    'export_backup.py',
)


# ================================================================
#  EMBEDDED DEFAULTS & MODULAR TEMPLATES (auto-created on launch)
# ================================================================
DEFAULT_SETTINGS = {
    "version": 5,
    "theme": "black",
    "first_run": True,
    "last_profile": None,
    "profiles": {},
}

PERMISSION_MODULE_VERSION = "# PERMISSION_MODULE_VERSION: 3"

PERMISSION_MODULE_CODE = r'''# PERMISSION_MODULE_VERSION: 3
"""
permission.py -- Optional on-demand permissions helper for sub-apps.
"""

from kivy.utils import platform

if platform == 'android':
    from jnius import autoclass
    from android.permissions import (
        request_permissions, check_permission, Permission
    )


INSTALL_PERMISSIONS = [
    'INTERNET',
    'ACCESS_NETWORK_STATE',
    'ACCESS_WIFI_STATE',
    'CHANGE_WIFI_STATE',
    'BLUETOOTH',
    'BLUETOOTH_ADMIN',
    'FOREGROUND_SERVICE',
    'FOREGROUND_SERVICE_DATA_SYNC',
    'FOREGROUND_SERVICE_CONNECTED_DEVICE',
    'WAKE_LOCK',
    'RECEIVE_BOOT_COMPLETED',
    'MANAGE_EXTERNAL_STORAGE',
]

RUNTIME_PERMISSIONS = [
    'ACCESS_FINE_LOCATION',
    'ACCESS_COARSE_LOCATION',
    'CAMERA',
    'RECORD_AUDIO',
    'READ_EXTERNAL_STORAGE',
    'WRITE_EXTERNAL_STORAGE',
    'READ_MEDIA_IMAGES',
    'READ_MEDIA_VIDEO',
    'READ_MEDIA_AUDIO',
    'BODY_SENSORS',
    'POST_NOTIFICATIONS',
    'BLUETOOTH_CONNECT',
    'BLUETOOTH_SCAN',
    'BLUETOOTH_ADVERTISE',
    'NEARBY_WIFI_DEVICES',
]


def _sdk_int():
    if platform != 'android':
        return 0
    try:
        return autoclass('android.os.Build$VERSION').SDK_INT
    except Exception:
        return 33


def _resolve_perm(name):
    try:
        return getattr(Permission, name)
    except AttributeError:
        return f"android.permission.{name}"


def _active_runtime_permissions():
    sdk = _sdk_int()
    active = []
    for name in RUNTIME_PERMISSIONS:
        if name in ('BLUETOOTH_CONNECT', 'BLUETOOTH_SCAN', 'BLUETOOTH_ADVERTISE'):
            if sdk < 31:
                continue
        elif name in ('POST_NOTIFICATIONS', 'NEARBY_WIFI_DEVICES',
                      'READ_MEDIA_IMAGES', 'READ_MEDIA_VIDEO', 'READ_MEDIA_AUDIO'):
            if sdk < 33:
                continue
        elif name == 'READ_EXTERNAL_STORAGE':
            if sdk > 32:
                continue
        elif name == 'WRITE_EXTERNAL_STORAGE':
            if sdk > 29:
                continue
        active.append(name)
    return active


def has_all_files_access():
    if platform != 'android':
        return True
    sdk = _sdk_int()
    if sdk < 30:
        return has('WRITE_EXTERNAL_STORAGE')
    try:
        Environment = autoclass('android.os.Environment')
        return bool(Environment.isExternalStorageManager())
    except Exception:
        return False


def request_all_files_access():
    if platform != 'android':
        return
    sdk = _sdk_int()
    if sdk < 30:
        request_all()
        return
    try:
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        Intent = autoclass('android.content.Intent')
        Settings = autoclass('android.provider.Settings')
        Uri = autoclass('android.net.Uri')

        activity = PythonActivity.mActivity
        pkg_uri = Uri.parse("package:" + activity.getPackageName())
        try:
            intent = Intent(
                Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                pkg_uri
            )
            activity.startActivity(intent)
        except Exception:
            intent = Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)
            activity.startActivity(intent)
    except Exception as e:
        print(f"[permission] open all files access failed: {e}")


def request_all(callback=None):
    if platform != 'android':
        if callback:
            callback([], [])
        return
    perms = [_resolve_perm(name) for name in _active_runtime_permissions()]
    if perms:
        try:
            if callback:
                request_permissions(perms, callback)
            else:
                request_permissions(perms)
        except Exception as e:
            print(f"[permission] request failed: {e}")


def has(perm_name):
    if perm_name == 'MANAGE_EXTERNAL_STORAGE':
        return has_all_files_access()
    if platform != 'android':
        return False
    try:
        return bool(check_permission(_resolve_perm(perm_name)))
    except Exception:
        return False


def check_all():
    if platform != 'android':
        return {}
    result = {'MANAGE_EXTERNAL_STORAGE': has_all_files_access()}
    for name in _active_runtime_permissions():
        try:
            result[name] = bool(check_permission(_resolve_perm(name)))
        except Exception:
            result[name] = None
    return result
'''


# ================================================================
#  UI.py CODE (v8: Pure Black BG + 12C x 32dp + 0.45s Row-by-Row Redraw)
# ================================================================
UI_MODULE_VERSION = "# UI_MODULE_VERSION: 8"

UI_MODULE_CODE = r'''# UI_MODULE_VERSION: 8
"""
UI.py -- Pure Black Background + 12 Columns x 32dp + 0.45s Row-by-Row GPU-Safe Redraw.
"""

import os
import sys
import traceback
import importlib
import importlib.util

from kivy.clock import Clock
from kivy.uix.relativelayout import RelativeLayout
from kivy.uix.label import Label
from kivy.graphics import Color, Line, InstructionGroup
from kivy.core.window import Window
from kivy.metrics import dp


# ================================================================
#  LIVE UI SETTINGS (Edit in Settings -> Edit UI.py)
# ================================================================
BG_COLOR = (0.0, 0.0, 0.0, 1.0)            # Pure Black Background
TITLE_TEXT = "APK"
TITLE_COLOR = (1.0, 1.0, 1.0, 1.0)
ACCENT_COLOR = (0.39, 1.0, 0.85, 1.0)

COLS = 12                                  # 12-column grid
ROW_HEIGHT_DP = 32                         # 32dp per row
PAD_DP = 10                                # Outer margin in dp
GAP_DP = 6                                 # Space between grid cells in dp

ROW_REDRAW_TOTAL_SEC = 0.45                # Badhi rows total 0.45s ma redraw thase
MAX_ROW_GAP_SEC = 0.12                     # Ochi rows hoy to ek row vachhe max gap

SHOW_GRID_ALWAYS = False                   # True = always show grid lines
GRID_LINE_COLOR = (0.39, 1.0, 0.85, 0.22)  # Grid line RGBA color
GRID_LINE_WIDTH = 1.0                      # Grid line thickness

CORE_EXT_NAMES = (
    'setting.py',
    'edit_ui.py',
    'import_backup.py',
    'export_backup.py',
)


def cancel_row_redraw(app):
    """Cancel any pending progressive row draws if screen changes or pauses."""
    for ev in getattr(app, '_row_draw_events', []):
        try:
            ev.cancel()
        except Exception:
            pass
    app._row_draw_events = []


def load_extensions(extensions_dir):
    loaded = []
    if not os.path.isdir(extensions_dir):
        return loaded

    importlib.invalidate_caches()
    for fname in sorted(os.listdir(extensions_dir)):
        if not fname.endswith('.py') or fname.startswith('_'):
            continue
        fpath = os.path.join(extensions_dir, fname)
        short_name = fname[:-3]
        try:
            spec = importlib.util.spec_from_file_location(short_name, fpath)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[short_name] = mod
            spec.loader.exec_module(mod)
            loaded.append((fname, fpath, mod))
        except Exception as e:
            print(f"[UI] Extension '{fname}' failed to load: {e}")
            traceback.print_exc()
    return loaded


def calc_cell_rect(area_width, area_height, row, col, rowspan=1, colspan=1):
    cols = max(1, int(COLS))
    row_h = dp(ROW_HEIGHT_DP)
    pad = dp(PAD_DP)
    gap = dp(GAP_DP)

    col = max(0, min(cols - 1, int(col)))
    colspan = max(1, min(cols - col, int(colspan)))
    row = max(0, int(row))
    rowspan = max(1, int(rowspan))

    usable_w = max(dp(60), area_width - (pad * 2))
    col_w = (usable_w - (cols - 1) * gap) / float(cols)

    w = colspan * col_w + (colspan - 1) * gap
    h = rowspan * row_h + (rowspan - 1) * gap
    x = pad + col * (col_w + gap)
    y = area_height - pad - (row + rowspan) * row_h - (row + rowspan - 1) * gap
    return x, y, w, h


def _update_grid_overlay(overlay_group, width, height, total_rows, show_lines=False):
    overlay_group.clear()
    if not show_lines or width <= 0 or height <= 0:
        return
    cols = max(1, int(COLS))
    line_w = max(0.5, float(GRID_LINE_WIDTH))
    overlay_group.add(Color(*GRID_LINE_COLOR))
    for r in range(total_rows):
        for c in range(cols):
            gx, gy, gw, gh = calc_cell_rect(width, height, r, c, 1, 1)
            overlay_group.add(Line(rectangle=(gx, gy, gw, gh), width=line_w))


def render_home(app):
    cancel_row_redraw(app)
    app.current_screen = 'home'
    try:
        Window.softinput_mode = ''
    except Exception:
        pass

    app._sync_profiles()
    exts = load_extensions(app.extensions_dir)

    for fname, fpath, mod in exts:
        if getattr(mod, 'ENABLED', True) is False:
            continue
        if hasattr(mod, 'on_before_render'):
            try:
                mod.on_before_render(app)
            except Exception as e:
                print(f"[UI] on_before_render '{fname}' error: {e}")

    Window.clearcolor = tuple(BG_COLOR)
    app.root_layout.clear_widgets()

    # Group extension specs by row (widgets build row-by-row -> zero GPU spike)
    rows_map = {}
    has_non_core_item = False

    for fname, fpath, mod in exts:
        if getattr(mod, 'ENABLED', True) is False:
            continue
        if not hasattr(mod, 'build_widget'):
            continue
        if not app.show_hidden and getattr(mod, 'VISIBLE', True) is False:
            continue

        grid = dict(getattr(mod, 'GRID', {}) or {})
        r_num = max(0, int(grid.get('row', 1)))
        rows_map.setdefault(r_num, []).append((fname, mod, grid))
        if fname not in CORE_EXT_NAMES:
            has_non_core_item = True

    grid_canvas = RelativeLayout(size_hint=(1, 1))
    grid_overlay = InstructionGroup()
    grid_canvas.canvas.before.add(grid_overlay)

    title_txt = "EDIT" if app.edit_ui_mode else str(TITLE_TEXT)
    lbl_title = Label(
        text=title_txt,
        font_size='15sp',
        bold=True,
        color=tuple(ACCENT_COLOR) if app.edit_ui_mode else tuple(TITLE_COLOR),
        halign='left',
        valign='middle',
        size_hint=(None, None),
    )
    lbl_title.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    grid_canvas.add_widget(lbl_title)

    empty_lbl = None
    if not has_non_core_item:
        empty_lbl = Label(
            text="No Profiles Installed.\nTap Set -> + Import Profile.",
            halign='center',
            valign='middle',
            size_hint=(None, None),
        )
        empty_lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        grid_canvas.add_widget(empty_lbl)

    placed_items = []

    def _place_widget(widget, grid, bw_total, bh_total):
        cx, cy, cw, ch = calc_cell_rect(
            bw_total,
            bh_total,
            row=grid.get('row', 1),
            col=grid.get('col', 0),
            rowspan=grid.get('rowspan', 2),
            colspan=grid.get('colspan', 6),
        )
        widget.size = (cw, ch)
        widget.pos = (cx, cy)

    def _layout_grid(*a):
        bw_total = grid_canvas.width or Window.width
        bh_total = grid_canvas.height or Window.height
        row_h = dp(ROW_HEIGHT_DP)
        pad = dp(PAD_DP)
        gap = dp(GAP_DP)
        cols = max(1, int(COLS))

        usable_h = max(row_h, bh_total - (pad * 2))
        total_rows = max(8, int((usable_h + gap) // (row_h + gap)))
        show_lines = bool(SHOW_GRID_ALWAYS or app.edit_ui_mode)

        _update_grid_overlay(
            grid_overlay, bw_total, bh_total, total_rows, show_lines=show_lines
        )

        tx, ty, tw, th = calc_cell_rect(
            bw_total, bh_total, row=0, col=0, rowspan=1, colspan=min(2, cols)
        )
        lbl_title.size = (tw, th)
        lbl_title.pos = (tx, ty)

        for widget, grid in placed_items:
            _place_widget(widget, grid, bw_total, bh_total)

        if empty_lbl is not None:
            ex, ey, ew, eh = calc_cell_rect(
                bw_total, bh_total, row=3, col=0, rowspan=3, colspan=cols
            )
            empty_lbl.size = (ew, eh)
            empty_lbl.pos = (ex, ey)

    grid_canvas.bind(size=_layout_grid)
    app.root_layout.add_widget(grid_canvas)

    def _draw_single_row(row_items):
        # Abort safely if user switched screen or app paused mid-draw
        if app.current_screen != 'home' or grid_canvas.parent is None:
            return
        bw_total = grid_canvas.width or Window.width
        bh_total = grid_canvas.height or Window.height

        for fname, mod, grid in row_items:
            try:
                widget = mod.build_widget(app)
                if widget is None:
                    continue
                widget.size_hint = (None, None)
                _place_widget(widget, grid, bw_total, bh_total)
                grid_canvas.add_widget(widget)
                placed_items.append((widget, grid))
            except Exception as e:
                print(f"[UI] Extension '{fname}' build error: {e}")
                traceback.print_exc()

        grid_canvas.canvas.ask_update()

    # Schedule Row 0 -> Row 1 -> Row 2 ... evenly across 0.45s
    sorted_rows = sorted(rows_map.keys())
    num_rows = len(sorted_rows)
    if num_rows > 1:
        step_sec = min(MAX_ROW_GAP_SEC, float(ROW_REDRAW_TOTAL_SEC) / float(num_rows - 1))
    else:
        step_sec = 0.0

    # Base frame: lay out title & grid overlay first
    Clock.schedule_once(lambda dt: _layout_grid(), 0)

    for idx, r_num in enumerate(sorted_rows):
        row_items = rows_map[r_num]
        delay = round(idx * step_sec, 4)
        if delay <= 0.0:
            ev = Clock.schedule_once(lambda dt, items=row_items: _draw_single_row(items), 0)
        else:
            ev = Clock.schedule_once(lambda dt, items=row_items: _draw_single_row(items), delay)
        app._row_draw_events.append(ev)

    for fname, fpath, mod in exts:
        if getattr(mod, 'ENABLED', True) is False:
            continue
        if hasattr(mod, 'on_after_render'):
            try:
                mod.on_after_render(app, grid_canvas)
            except Exception as e:
                print(f"[UI] on_after_render '{fname}' error: {e}")
'''


# ================================================================
#  extensions/import_backup.py (v2: FIXED Row 0, Col 2, 1x2)
#  Restores ONLY profiles/ & user extensions/ (0.45s Safe Delay)
# ================================================================
IMPORT_EXT_VERSION = "# EXT_IMPORT_VERSION: 2"

IMPORT_EXT_CODE = r'''# EXT_IMPORT_VERSION: 2
"""
extensions/import_backup.py -- Fixed Top Bar Import Backup Button (Row 0, Col 2, 1x2).
Restores ONLY profiles/ and user extensions/ from ZIP without touching UI.py or core buttons.
"""

import os
import shutil
import zipfile
import threading
import traceback

from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.metrics import dp
from kivy.utils import platform

ENABLED = True
GRID = {
    "row": 0,
    "col": 2,
    "rowspan": 1,
    "colspan": 2,
}

RESTORE_REQ_CODE = 405
_picking_backup = False
PROTECTED_CORE = (
    'setting.py',
    'edit_ui.py',
    'import_backup.py',
    'export_backup.py',
)


def build_widget(app):
    btn = app.make_button(
        text="Import",
        font_size='12sp',
        bold=True,
        bg_color=(0.82, 0.48, 0.15, 1),
        radius=dp(8),
    )
    btn.bind(on_release=lambda *a: _confirm_restore(app))
    return btn


def _confirm_restore(app):
    app._msg(
        "Import Backup?",
        "Backup .zip select karo.\nKhali Profiles ane Extensions j restore thase (Main UI safe rahese).",
        [
            ("Cancel", None),
            ("Select ZIP", lambda: pick_backup_zip(app)),
        ],
    )


def pick_backup_zip(app):
    global _picking_backup
    if platform != 'android':
        app._msg("Info", "Import backup khali Android par chale chhe.")
        return
    if _picking_backup:
        return
    _picking_backup = True

    from android import activity
    from jnius import autoclass

    Intent = autoclass('android.content.Intent')
    intent = Intent(Intent.ACTION_GET_CONTENT)
    intent.setType("*/*")
    intent.addCategory(Intent.CATEGORY_OPENABLE)

    def on_result(rc, res, data):
        global _picking_backup
        if rc != RESTORE_REQ_CODE:
            return
        activity.unbind(on_activity_result=on_result)
        _picking_backup = False
        if res == -1 and data is not None:
            uri = data.getData()
            if uri is not None:
                # 0.45s delay: runs cleanly AFTER resume redraw begins
                Clock.schedule_once(lambda dt, u=uri: _start_restore(app, u), 0.45)

    activity.bind(on_activity_result=on_result)
    try:
        autoclass('org.kivy.android.PythonActivity').mActivity.startActivityForResult(
            intent, RESTORE_REQ_CODE
        )
    except Exception as e:
        activity.unbind(on_activity_result=on_result)
        _picking_backup = False
        app._msg("Picker Error", str(e))


def _start_restore(app, uri):
    from jnius import autoclass

    content = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
    lbl_status = Label(text="Reading backup ZIP...", halign='center', valign='middle')
    lbl_status.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    bar = ProgressBar(max=100, value=5)
    content.add_widget(lbl_status)
    content.add_widget(bar)

    popup = Popup(
        title="Importing Backup",
        content=content,
        size_hint=(0.9, 0.36),
        auto_dismiss=False,
    )
    popup.open()

    tmp_zip = os.path.join(app.user_data_dir, "tmp_restore_backup.zip")

    def _worker():
        restored_count = 0
        try:
            PA = autoclass('org.kivy.android.PythonActivity')
            resolver = PA.mActivity.getContentResolver()
            istream = resolver.openInputStream(uri)
            if istream is None:
                raise IOError("Selected file open na thai saki.")

            try:
                with open(tmp_zip, 'wb') as f:
                    buf = bytearray(8192)
                    while True:
                        n = istream.read(buf)
                        if n == -1:
                            break
                        f.write(buf[:n])
            finally:
                istream.close()

            Clock.schedule_once(
                lambda dt: (
                    setattr(lbl_status, 'text', "Verifying ZIP..."),
                    setattr(bar, 'value', 15),
                ),
                0,
            )

            with zipfile.ZipFile(tmp_zip, 'r') as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ValueError(f"Corrupt ZIP at: {bad}")

                members = [
                    m for m in zf.infolist()
                    if not m.is_dir() and not m.filename.startswith("__MACOSX/")
                ]
                valid_members = []
                for m in members:
                    norm_rel = os.path.normpath(m.filename).replace("\\", "/")
                    if norm_rel.startswith("..") or os.path.isabs(norm_rel):
                        continue
                    if norm_rel.startswith("profiles/"):
                        valid_members.append((m, norm_rel))
                    elif norm_rel.startswith("extensions/"):
                        fname = os.path.basename(norm_rel)
                        if fname not in PROTECTED_CORE:
                            valid_members.append((m, norm_rel))

                if not valid_members:
                    raise ValueError(
                        "ZIP ma koi profiles/ ke extensions/ files nathi mali."
                    )

                base_abs = os.path.abspath(app.user_data_dir)
                total = max(1, len(valid_members))
                step = max(1, total // 50)

                for i, (member, norm_rel) in enumerate(valid_members):
                    dest_path = os.path.abspath(os.path.join(base_abs, norm_rel))
                    if not dest_path.startswith(base_abs + os.sep):
                        continue
                    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                    with zf.open(member, 'r') as src, open(dest_path, 'wb') as dst:
                        shutil.copyfileobj(src, dst)
                    restored_count += 1

                    if i % step == 0 or i == total - 1:
                        pct = 20 + ((i + 1) / total) * 80
                        Clock.schedule_once(
                            lambda dt, p=pct, n=i + 1: (
                                setattr(bar, 'value', p),
                                setattr(lbl_status, 'text', f"Extracting {n}/{total}..."),
                            ),
                            0,
                        )

            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)

            def _apply_live(dt):
                try:
                    popup.dismiss()
                except Exception:
                    pass
                app._sync_profiles()
                try:
                    for fn in os.listdir(app.extensions_dir):
                        if fn.startswith("card_") and fn.endswith(".py"):
                            app.sync_card_from_extension(fn)
                except Exception:
                    pass
                app.edit_ui_mode = False
                app.show_home()
                app._msg(
                    "Import Complete",
                    f"{restored_count} files (Profiles & Extensions) restore thai gayi chhe!",
                )

            Clock.schedule_once(_apply_live, 0.25)

        except Exception as e:
            traceback.print_exc()
            if os.path.exists(tmp_zip):
                try:
                    os.remove(tmp_zip)
                except Exception:
                    pass

            def _fail(dt, err=str(e)):
                try:
                    popup.dismiss()
                except Exception:
                    pass
                app.show_home()
                app._msg("Import Error", err)

            Clock.schedule_once(_fail, 0.1)

    threading.Thread(target=_worker, daemon=True).start()
'''


# ================================================================
#  extensions/export_backup.py (v1: FIXED Row 0, Col 5, 1x2)
#  Exports ONLY profiles/ & user extensions/ to Download/ (.zip)
# ================================================================
EXPORT_EXT_VERSION = "# EXT_EXPORT_VERSION: 1"

EXPORT_EXT_CODE = r'''# EXT_EXPORT_VERSION: 1
"""
extensions/export_backup.py -- Fixed Top Bar Export Backup Button (Row 0, Col 5, 1x2).
Exports ONLY profiles/ and user extensions/ to Download/ as a .zip (excludes UI.py & core buttons).
"""

import os
import zipfile
import datetime
import threading
import traceback

from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.metrics import dp
from kivy.utils import platform

ENABLED = True
GRID = {
    "row": 0,
    "col": 5,
    "rowspan": 1,
    "colspan": 2,
}

DOWNLOAD_DIR = "/storage/emulated/0/Download"
PROTECTED_CORE = (
    'setting.py',
    'edit_ui.py',
    'import_backup.py',
    'export_backup.py',
)


def build_widget(app):
    btn = app.make_button(
        text="Export",
        font_size='12sp',
        bold=True,
        bg_color=(0.12, 0.58, 0.45, 1),
        radius=dp(8),
    )
    btn.bind(on_release=lambda *a: start_export(app))
    return btn


def _collect_items(app):
    base = os.path.abspath(app.user_data_dir)
    items = []

    for folder_name in ("profiles", "extensions"):
        folder_path = os.path.join(base, folder_name)
        if not os.path.isdir(folder_path):
            continue
        for root_dir, dirs, files in os.walk(folder_path):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for fname in files:
                if fname.endswith(".pyc") or fname.startswith("tmp_"):
                    continue
                if folder_name == "extensions" and fname in PROTECTED_CORE:
                    continue
                full_p = os.path.join(root_dir, fname)
                rel_p = os.path.relpath(full_p, base).replace("\\", "/")
                items.append((full_p, rel_p))

    return items


def start_export(app):
    app.save_settings()
    items = _collect_items(app)
    if not items:
        app._msg("Export", "Backup karva mate koi profiles ke extensions nathi.")
        return

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"APK_Runner_Backup_{ts}.zip"

    if platform == 'android' and os.path.isdir(DOWNLOAD_DIR):
        target_dir = DOWNLOAD_DIR
    else:
        target_dir = app.user_data_dir

    target_zip = os.path.join(target_dir, zip_name)

    content = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
    lbl_status = Label(text="Exporting Profiles & Extensions...", halign='center', valign='middle')
    lbl_status.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    bar = ProgressBar(max=100, value=0)
    content.add_widget(lbl_status)
    content.add_widget(bar)

    popup = Popup(
        title="Exporting Backup",
        content=content,
        size_hint=(0.9, 0.36),
        auto_dismiss=False,
    )
    popup.open()

    def _worker():
        total = max(1, len(items))
        step = max(1, total // 50)
        final_path = target_zip
        used_fallback = False

        try:
            try:
                zf = zipfile.ZipFile(final_path, 'w', compression=zipfile.ZIP_DEFLATED)
            except (PermissionError, OSError):
                final_path = os.path.join(app.user_data_dir, zip_name)
                zf = zipfile.ZipFile(final_path, 'w', compression=zipfile.ZIP_DEFLATED)
                used_fallback = True

            with zf:
                for i, (src_path, arc_name) in enumerate(items):
                    if os.path.isfile(src_path):
                        zf.write(src_path, arc_name)
                    if i % step == 0 or i == total - 1:
                        pct = ((i + 1) / total) * 100
                        Clock.schedule_once(
                            lambda dt, p=pct, n=i + 1: (
                                setattr(bar, 'value', p),
                                setattr(lbl_status, 'text', f"Zipping {n}/{total} files..."),
                            ),
                            0,
                        )

            size_kb = max(1, os.path.getsize(final_path) // 1024)

            def _done(dt):
                try:
                    popup.dismiss()
                except Exception:
                    pass
                if used_fallback:
                    app._msg(
                        "Permission Needed",
                        f"Download folder lock chhe.\nApp folder ma save thayu: {zip_name}\n\n"
                        "Download ma save karva 'All Files Access' allow karo.",
                        [
                            ("Close", None),
                            ("Allow Access", lambda: app.permission.request_all_files_access()),
                        ],
                    )
                else:
                    app._msg(
                        "Export Complete",
                        f"Profiles & Extensions backup Download ma save thayu!\n\n"
                        f"File: {zip_name}\nFiles: {total} | Size: {size_kb} KB",
                    )

            Clock.schedule_once(_done, 0.15)

        except Exception as e:
            traceback.print_exc()

            def _fail(dt, err=str(e)):
                try:
                    popup.dismiss()
                except Exception:
                    pass
                app._msg("Export Error", err)

            Clock.schedule_once(_fail, 0)

    threading.Thread(target=_worker, daemon=True).start()
'''


# ================================================================
#  extensions/setting.py (v7: FIXED Row 0, Col 10, 1x2)
# ================================================================
SETTING_EXT_VERSION = "# EXT_SETTING_VERSION: 7"

SETTING_EXT_CODE = r'''# EXT_SETTING_VERSION: 7
"""
extensions/setting.py -- Fixed Settings button (Row 0, Col 10, 1x2) & Settings screen.
"""

import os
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.textinput import TextInput
from kivy.core.window import Window
from kivy.metrics import dp


ENABLED = True
GRID = {
    "row": 0,
    "col": 10,
    "rowspan": 1,
    "colspan": 2,
}

PROTECTED_CORE = (
    'setting.py',
    'edit_ui.py',
    'import_backup.py',
    'export_backup.py',
)

NEW_EXTENSION_TEMPLATE = """# Custom APK Runner Extension
from kivy.metrics import dp

ENABLED = True
GRID = {
    "row": 2,         # Row 0 is top bar; cards start below
    "col": 0,         # 0 to 11
    "rowspan": 2,     # Height in rows (1, 2, 3...)
    "colspan": 6,     # Width in columns (1 to 12)
}

def build_widget(app):
    btn = app.make_button(
        text="My Tool",
        font_size='15sp',
        bold=True,
        bg_color=(0.15, 0.55, 0.75, 1),
        radius=dp(12),
    )
    btn.bind(on_release=lambda *a: app._msg("My Tool", "Extension working!"))
    return btn
"""


def build_widget(app):
    btn = app.make_button(
        text="Set",
        font_size='12sp',
        bold=True,
        bg_color=(0.1, 0.65, 0.95, 1),
        radius=dp(8),
    )
    btn.bind(on_release=lambda *a: open_settings_screen(app))
    return btn


def open_ui_editor(app):
    ui_path = os.path.join(app.user_data_dir, "UI.py")
    try:
        with open(ui_path, 'r', encoding='utf-8') as f:
            src = f.read()
    except Exception:
        src = ""
    open_add_extension_popup(
        app,
        edit_filename="UI.py",
        initial_code=src,
        target_dir=app.user_data_dir,
    )


def open_settings_screen(app):
    app.current_screen = 'settings'
    Window.clearcolor = app.get_bg_color()
    app.root_layout.clear_widgets()

    scroll = ScrollView()
    box = BoxLayout(
        orientation='vertical',
        padding=dp(18),
        spacing=dp(12),
        size_hint_y=None,
    )
    box.bind(minimum_height=box.setter('height'))

    h_title = Label(
        text="Settings",
        font_size='24sp',
        bold=True,
        size_hint_y=None,
        height=dp(48),
        halign='left',
        valign='middle',
    )
    h_title.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(h_title)

    b_import = app.make_button(
        text="+ Import Profile (.zip / .py)",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(60),
        bg_color=(0.1, 0.65, 0.95, 1),
        radius=dp(16),
    )
    b_import.bind(on_release=app._pick_file)
    box.add_widget(b_import)

    b_edit_ui_py = app.make_button(
        text="Edit UI.py (Theme, BG & Grid)",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(60),
        bg_color=(0.16, 0.56, 0.72, 1),
        radius=dp(16),
    )
    b_edit_ui_py.bind(on_release=lambda *a: open_ui_editor(app))
    box.add_widget(b_edit_ui_py)

    b_add_ext = app.make_button(
        text="+ Add Extension (.py Code)",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(60),
        bg_color=(0.12, 0.68, 0.52, 1),
        radius=dp(16),
    )
    b_add_ext.bind(on_release=lambda *a: open_add_extension_popup(app))
    box.add_widget(b_add_ext)

    b_mgr_ext = app.make_button(
        text="Manage Extensions",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(60),
        bg_color=(0.28, 0.36, 0.54, 1),
        radius=dp(16),
    )
    b_mgr_ext.bind(on_release=lambda *a: open_manage_extensions(app))
    box.add_widget(b_mgr_ext)

    b_remove = app.make_button(
        text="Remove Profile",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(60),
        bg_color=(0.82, 0.22, 0.22, 1),
        radius=dp(16),
    )
    b_remove.bind(on_release=app.show_remove_profiles)
    box.add_widget(b_remove)

    hidden_cnt = sum(
        1 for c in app.settings['profiles'].values()
        if not c.get('visible', True)
    )
    hid_lbl = (
        f"Hidden Profiles: {'SHOWING' if app.show_hidden else 'HIDDEN'} ({hidden_cnt})"
    )
    b_hid = app.make_button(
        text=hid_lbl,
        font_size='15sp',
        bold=True,
        size_hint_y=None,
        height=dp(54),
        bg_color=(0.32, 0.35, 0.48, 1),
        radius=dp(16),
    )
    def _toggle_hid(*a):
        app.show_hidden = not app.show_hidden
        open_settings_screen(app)
    b_hid.bind(on_release=_toggle_hid)
    box.add_widget(b_hid)

    has_all = app.permission.has_all_files_access()
    perm_txt = (
        "All Files Access: GRANTED"
        if has_all else
        "All Files Access: OPTIONAL (Tap to Allow)"
    )
    perm_bg = (0.15, 0.6, 0.3, 1) if has_all else (0.5, 0.42, 0.18, 1)
    b_perm = app.make_button(
        text=perm_txt,
        font_size='15sp',
        bold=True,
        size_hint_y=None,
        height=dp(54),
        bg_color=perm_bg,
        radius=dp(16),
    )
    b_perm.bind(on_release=lambda *a: app.permission.request_all_files_access())
    box.add_widget(b_perm)

    b_hw_perm = app.make_button(
        text="Optional Permissions (BT / WiFi / Cam)",
        font_size='15sp',
        bold=True,
        size_hint_y=None,
        height=dp(54),
        bg_color=(0.24, 0.34, 0.48, 1),
        radius=dp(16),
    )
    b_hw_perm.bind(on_release=lambda *a: app.permission.request_all())
    box.add_widget(b_hw_perm)

    b_reset_ui = app.make_button(
        text="Reset UI.py to Default",
        font_size='14sp',
        bold=True,
        size_hint_y=None,
        height=dp(48),
        bg_color=(0.42, 0.25, 0.28, 1),
        radius=dp(14),
    )
    b_reset_ui.bind(on_release=lambda *a: app._msg(
        "Reset UI.py?",
        "Restore UI.py back to default black theme and 12-col grid?",
        [
            ("Cancel", None),
            ("Reset", lambda: (app.reset_default_ui(), app.show_home())),
        ]
    ))
    box.add_widget(b_reset_ui)

    scroll.add_widget(box)
    app.root_layout.add_widget(scroll)


def open_add_extension_popup(app, edit_filename=None, initial_code=None, target_dir=None):
    save_folder = target_dir or app.extensions_dir
    content = BoxLayout(orientation='vertical', padding=dp(10), spacing=dp(8))

    lbl_fn = Label(
        text="File Name (e.g. custom_btn.py or UI.py):",
        font_size='13sp',
        size_hint_y=None,
        height=dp(22),
        halign='left',
        valign='middle',
    )
    lbl_fn.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    content.add_widget(lbl_fn)

    fn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
    ti_fname = TextInput(
        text=edit_filename or "custom_tool.py",
        multiline=False,
        write_tab=False,
        keyboard_suggestions=False,
        font_size='15sp',
        readonly=bool(edit_filename),
    )
    fn_row.add_widget(ti_fname)

    active_ti = [None]

    b_bksp = app.make_button(
        text="<-",
        font_size='16sp',
        bold=True,
        size_hint=(None, None),
        size=(dp(50), dp(44)),
        bg_color=(0.52, 0.36, 0.18, 1),
        radius=dp(10),
    )
    def _do_bksp(*a):
        target = active_ti[0] or ti_code
        if target and not target.readonly:
            target.do_backspace()
            target.focus = True
    b_bksp.bind(on_release=_do_bksp)
    fn_row.add_widget(b_bksp)

    b_paste = app.make_button(
        text="Paste",
        font_size='13sp',
        bold=True,
        size_hint=(None, None),
        size=(dp(64), dp(44)),
        bg_color=(0.2, 0.5, 0.8, 1),
        radius=dp(10),
    )
    def _paste_clip(*a):
        try:
            from kivy.core.clipboard import Clipboard
            clip = Clipboard.paste()
            if clip:
                ti_code.text = clip
        except Exception:
            pass
    b_paste.bind(on_release=_paste_clip)
    fn_row.add_widget(b_paste)

    b_clear = app.make_button(
        text="Clear",
        font_size='13sp',
        bold=True,
        size_hint=(None, None),
        size=(dp(60), dp(44)),
        bg_color=(0.55, 0.25, 0.25, 1),
        radius=dp(10),
    )
    b_clear.bind(on_release=lambda *a: setattr(ti_code, 'text', ''))
    fn_row.add_widget(b_clear)
    content.add_widget(fn_row)

    ti_code = TextInput(
        text=initial_code if initial_code is not None else NEW_EXTENSION_TEMPLATE,
        multiline=True,
        write_tab=False,
        keyboard_suggestions=False,
        font_size='13sp',
    )
    active_ti[0] = ti_code
    ti_fname.bind(focus=lambda inst, val: active_ti.__setitem__(0, inst) if val else None)
    ti_code.bind(focus=lambda inst, val: active_ti.__setitem__(0, inst) if val else None)
    content.add_widget(ti_code)

    popup = Popup(
        title=f"Edit {edit_filename}" if edit_filename else "Add Extension (.py)",
        content=content,
        size_hint=(0.96, 0.9),
        auto_dismiss=False,
    )

    btn_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))

    def _safe_cancel(*a):
        ti_fname.focus = False
        ti_code.focus = False
        Clock.schedule_once(lambda dt: popup.dismiss(), 0.06)

    b_cancel = app.make_button(
        text="Cancel",
        font_size='15sp',
        bold=True,
        bg_color=(0.45, 0.3, 0.3, 1),
        radius=dp(12),
    )
    b_cancel.bind(on_release=_safe_cancel)
    btn_row.add_widget(b_cancel)

    b_save = app.make_button(
        text="Save & Apply",
        font_size='15sp',
        bold=True,
        bg_color=(0.15, 0.65, 0.3, 1),
        radius=dp(12),
    )

    saving = [False]

    def _save_ext(*a):
        if saving[0]:
            return
        raw_name = (ti_fname.text or "").strip()
        if not raw_name:
            app._msg("Error", "Please enter a file name.")
            return
        if not raw_name.endswith('.py'):
            raw_name += '.py'
        safe_fn = "".join(
            c if (c.isalnum() or c in '._-') else '_' for c in raw_name
        )
        if safe_fn in PROTECTED_CORE and not edit_filename:
            app._msg("Reserved Name", f"'{safe_fn}' is a core extension name.")
            return

        code_txt = ti_code.text or ""
        try:
            compile(code_txt, safe_fn, 'exec')
        except SyntaxError as se:
            app._msg("Syntax Error", f"Line {se.lineno}: {se.msg}")
            return

        saving[0] = True
        ti_fname.focus = False
        ti_code.focus = False

        def _finish(dt):
            target_path = os.path.join(save_folder, safe_fn)
            try:
                with open(target_path, 'w', encoding='utf-8') as f:
                    f.write(code_txt)
            except Exception as e:
                saving[0] = False
                app._msg("Save Failed", str(e))
                return

            if safe_fn.startswith('card_') and save_folder == app.extensions_dir:
                app.sync_card_from_extension(safe_fn)

            popup.dismiss()
            app.show_home()
            app._msg("Applied", f"'{safe_fn}' saved & applied live!")

        Clock.schedule_once(_finish, 0.06)

    b_save.bind(on_release=_save_ext)
    btn_row.add_widget(b_save)
    content.add_widget(btn_row)
    popup.open()


def open_manage_extensions(app):
    app.current_screen = 'ext_manager'
    Window.clearcolor = app.get_bg_color()
    app.root_layout.clear_widgets()

    box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
    h_title = Label(
        text="Manage UI & Extensions",
        font_size='22sp',
        bold=True,
        size_hint_y=None,
        height=dp(48),
        halign='left',
        valign='middle',
    )
    h_title.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(h_title)

    scroll = ScrollView()
    lst = BoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None)
    lst.bind(minimum_height=lst.setter('height'))

    b_ui = app.make_button(
        text="Edit: UI.py (Main Screen & Grid)",
        font_size='15sp',
        bold=True,
        size_hint_y=None,
        height=dp(54),
        bg_color=(0.16, 0.56, 0.72, 1),
        radius=dp(12),
    )
    b_ui.bind(on_release=lambda *a: open_ui_editor(app))
    lst.add_widget(b_ui)

    files = sorted(
        f for f in os.listdir(app.extensions_dir) if f.endswith('.py')
    )
    for fname in files:
        fpath = os.path.join(app.extensions_dir, fname)
        row = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(8))

        b_edit = app.make_button(
            text=f"Edit: {fname}",
            font_size='15sp',
            bold=True,
            bg_color=(0.18, 0.42, 0.65, 1),
            radius=dp(12),
        )
        def _edit_file(inst, fn=fname, fp=fpath):
            try:
                with open(fp, 'r', encoding='utf-8') as f:
                    src = f.read()
            except Exception:
                src = ""
            open_add_extension_popup(app, edit_filename=fn, initial_code=src)
        b_edit.bind(on_release=_edit_file)
        row.add_widget(b_edit)

        is_protected = fname in PROTECTED_CORE or fname.startswith('card_')
        if not is_protected:
            b_del = app.make_button(
                text="Del",
                font_size='14sp',
                bold=True,
                size_hint=(None, None),
                size=(dp(58), dp(54)),
                bg_color=(0.82, 0.2, 0.2, 1),
                radius=dp(12),
            )
            def _del_ext(inst, fn=fname, fp=fpath):
                app._msg(
                    "Delete Extension?",
                    f"Remove '{fn}'?",
                    [
                        ("Cancel", None),
                        ("Delete", lambda: (
                            os.remove(fp) if os.path.exists(fp) else None,
                            open_manage_extensions(app),
                        )),
                    ]
                )
            b_del.bind(on_release=_del_ext)
            row.add_widget(b_del)

        lst.add_widget(row)

    scroll.add_widget(lst)
    box.add_widget(scroll)
    app.root_layout.add_widget(box)
'''


# ================================================================
#  extensions/edit_ui.py (v7: FIXED Row 0, Col 8, 1x2 + Dynamic COLS)
# ================================================================
EDIT_UI_EXT_VERSION = "# EXT_EDIT_UI_VERSION: 7"

EDIT_UI_EXT_CODE = r'''# EXT_EDIT_UI_VERSION: 7
"""
extensions/edit_ui.py -- Fixed Edit UI button (Row 0, Col 8, 1x2) & Dynamic 12-Col Card Editor.
"""

import os
import sys
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.switch import Switch
from kivy.uix.textinput import TextInput
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp


ENABLED = True
GRID = {
    "row": 0,
    "col": 8,
    "rowspan": 1,
    "colspan": 2,
}


def _get_ui_cols():
    ui_mod = sys.modules.get("UI")
    try:
        return max(1, int(getattr(ui_mod, "COLS", 12)))
    except Exception:
        return 12


def build_widget(app):
    is_editing = bool(getattr(app, 'edit_ui_mode', False))
    btn = app.make_button(
        text="Done" if is_editing else "Edit",
        font_size='12sp',
        bold=True,
        color=(0, 0, 0, 1) if is_editing else (1, 1, 1, 1),
        bg_color=(0.39, 1.0, 0.85, 1) if is_editing else (0.25, 0.35, 0.55, 1),
        radius=dp(8),
    )
    def _toggle_edit(*a):
        app.edit_ui_mode = not getattr(app, 'edit_ui_mode', False)
        app.show_home()
    btn.bind(on_release=_toggle_edit)
    return btn


def open_card_editor(app, pname):
    cols = _get_ui_cols()
    max_col_idx = cols - 1

    app.current_screen = 'edit_card'
    Window.clearcolor = app.get_bg_color()

    cfg = dict(app.settings['profiles'].get(pname, {}))
    grid = dict(cfg.get('grid', {"row": 1, "col": 0, "rowspan": 2, "colspan": 6}))
    disp_val = cfg.get('display_name', pname)
    vis_init = bool(cfg.get('visible', True))
    pin_init = bool(cfg.get('pinned', False))
    bg_init = bool(cfg.get('background', False))

    try:
        cmod = app.get_extension_module(f"card_{pname}")
        if isinstance(getattr(cmod, 'GRID', None), dict):
            grid.update(cmod.GRID)
        if getattr(cmod, 'DISPLAY_NAME', None):
            disp_val = str(cmod.DISPLAY_NAME)
        if hasattr(cmod, 'VISIBLE'):
            vis_init = bool(cmod.VISIBLE)
        if hasattr(cmod, 'PINNED'):
            pin_init = bool(cmod.PINNED)
        if hasattr(cmod, 'BACKGROUND'):
            bg_init = bool(cmod.BACKGROUND)
    except Exception:
        pass

    p_dir = os.path.join(app.profiles_dir, pname)
    p_root = app._locate_root(p_dir)
    cur_entry = app._find_entry_file(p_root, cfg=cfg, pname=pname) or "main.py"
    card_ext_file = f"card_{pname}.py"

    app.root_layout.clear_widgets()
    scroll = ScrollView()
    box = BoxLayout(
        orientation='vertical',
        padding=dp(16),
        spacing=dp(11),
        size_hint_y=None,
    )
    box.bind(minimum_height=box.setter('height'))

    h_title = Label(
        text="Edit Card & Size",
        font_size='22sp',
        bold=True,
        size_hint_y=None,
        height=dp(42),
        halign='left',
        valign='middle',
    )
    h_title.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(h_title)

    lbl_meta = Label(
        text=f"Ext: {card_ext_file}  |  Entry: {cur_entry}  |  Grid: {cols}C",
        font_size='12sp',
        color=(0.39, 1.0, 0.85, 1),
        size_hint_y=None,
        height=dp(22),
        halign='left',
        valign='middle',
    )
    lbl_meta.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(lbl_meta)

    lbl_name = Label(
        text="Card Display Name (renames folder & .py):",
        font_size='13sp',
        size_hint_y=None,
        height=dp(24),
        halign='left',
        valign='middle',
    )
    lbl_name.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(lbl_name)

    name_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
    ti_name = TextInput(
        text=disp_val,
        multiline=False,
        write_tab=False,
        keyboard_suggestions=False,
        font_size='16sp',
        padding=[dp(12), dp(12), dp(12), dp(12)],
    )
    name_row.add_widget(ti_name)

    b_bksp = app.make_button(
        text="<-",
        font_size='16sp',
        bold=True,
        size_hint=(None, None),
        size=(dp(48), dp(48)),
        bg_color=(0.52, 0.36, 0.18, 1),
        radius=dp(12),
    )
    b_bksp.bind(on_release=lambda *a: (
        ti_name.do_backspace(),
        setattr(ti_name, 'focus', True),
    ))
    name_row.add_widget(b_bksp)

    b_clr = app.make_button(
        text="X",
        font_size='16sp',
        bold=True,
        size_hint=(None, None),
        size=(dp(48), dp(48)),
        bg_color=(0.5, 0.28, 0.32, 1),
        radius=dp(12),
    )
    b_clr.bind(on_release=lambda *a: (
        setattr(ti_name, 'text', ''),
        setattr(ti_name, 'focus', True),
    ))
    name_row.add_widget(b_clr)
    box.add_widget(name_row)

    lbl_grid = Label(
        text=f"{cols}-Column Grid Position & Card Size:",
        font_size='13sp',
        color=(0.75, 0.9, 1, 1),
        size_hint_y=None,
        height=dp(24),
        halign='left',
        valign='middle',
    )
    lbl_grid.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    box.add_widget(lbl_grid)

    def make_stepper(title_txt, init_val, min_v, max_v, on_change=None):
        state = [max(min_v, min(max_v, int(init_val)))]
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        lbl = Label(text=title_txt, font_size='14sp', halign='left', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        row.add_widget(lbl)

        b_minus = app.make_button(
            text="-", font_size='18sp', bold=True,
            size_hint=(None, None), size=(dp(46), dp(44)),
            bg_color=(0.3, 0.35, 0.5, 1), radius=dp(10),
        )
        val_lbl = Label(
            text=str(state[0]), font_size='16sp', bold=True,
            size_hint=(None, None), size=(dp(44), dp(44)),
        )
        b_plus = app.make_button(
            text="+", font_size='18sp', bold=True,
            size_hint=(None, None), size=(dp(46), dp(44)),
            bg_color=(0.3, 0.35, 0.5, 1), radius=dp(10),
        )

        def _dec(*a):
            if state[0] > min_v:
                state[0] -= 1
                val_lbl.text = str(state[0])
                if on_change:
                    on_change(state[0])

        def _inc(*a):
            if state[0] < max_v:
                state[0] += 1
                val_lbl.text = str(state[0])
                if on_change:
                    on_change(state[0])

        b_minus.bind(on_release=_dec)
        b_plus.bind(on_release=_inc)
        row.add_widget(b_minus)
        row.add_widget(val_lbl)
        row.add_widget(b_plus)
        return row, state, val_lbl

    r_row, st_row, _ = make_stepper("Row (0+):", grid.get('row', 1), 0, 40)
    box.add_widget(r_row)

    cs_holder = [None, None]

    def _on_col_changed(new_col):
        max_w = cols - new_col
        if cs_holder[0] is not None and cs_holder[0][0] > max_w:
            cs_holder[0][0] = max_w
            cs_holder[1].text = str(max_w)

    r_col, st_col, _ = make_stepper(
        f"Start Column (0 - {max_col_idx}):", grid.get('col', 0), 0, max_col_idx, on_change=_on_col_changed
    )
    box.add_widget(r_col)

    def _on_width_changed(new_w):
        max_w = cols - st_col[0]
        if new_w > max_w:
            cs_holder[0][0] = max_w
            cs_holder[1].text = str(max_w)

    r_cs, st_cs, lbl_cs = make_stepper(
        f"Width Columns (1 - {cols}):", grid.get('colspan', 6), 1, cols, on_change=_on_width_changed
    )
    cs_holder[0] = st_cs
    cs_holder[1] = lbl_cs
    _on_col_changed(st_col[0])
    box.add_widget(r_cs)

    r_rs, st_rs, _ = make_stepper("Height Rows (1 - 12):", grid.get('rowspan', 2), 1, 12)
    box.add_widget(r_rs)

    def make_toggle(label_txt, init_active):
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(10))
        lbl = Label(text=label_txt, font_size='14sp', halign='left', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        row.add_widget(lbl)
        sw = Switch(active=init_active)
        sw.size_hint_x = None
        sw.width = dp(80)
        row.add_widget(sw)
        return row, sw

    row_vis, sw_vis = make_toggle("Visible on Home", vis_init)
    box.add_widget(row_vis)

    row_pin, sw_pin = make_toggle("Pin Badge [PIN]", pin_init)
    box.add_widget(row_pin)

    row_bg, sw_bg = make_toggle("Background Tag [BG]", bg_init)
    box.add_widget(row_bg)

    b_code = app.make_button(
        text=f"Edit Extension File ({card_ext_file})",
        font_size='15sp',
        bold=True,
        size_hint_y=None,
        height=dp(48),
        bg_color=(0.25, 0.36, 0.56, 1),
        radius=dp(12),
    )
    def _edit_card_code(*a):
        cpath = os.path.join(app.extensions_dir, card_ext_file)
        try:
            with open(cpath, 'r', encoding='utf-8') as f:
                src = f.read()
        except Exception:
            src = ""
        setting_mod = app.get_extension_module("setting")
        setting_mod.open_add_extension_popup(
            app, edit_filename=card_ext_file, initial_code=src
        )
    b_code.bind(on_release=_edit_card_code)
    box.add_widget(b_code)

    saving = [False]

    def _commit(new_text, vis_v, pin_v, bg_v):
        col_v = max(0, min(max_col_idx, st_col[0]))
        cs_v = max(1, min(cols - col_v, st_cs[0]))
        new_grid = {
            "row": max(0, st_row[0]),
            "col": col_v,
            "rowspan": max(1, st_rs[0]),
            "colspan": cs_v,
        }
        app.update_profile_and_card(
            old_pname=pname,
            new_display=new_text,
            grid=new_grid,
            visible=vis_v,
            pinned=pin_v,
            background=bg_v,
        )
        app.show_home()

    def _on_save(*a):
        if saving[0]:
            return
        saving[0] = True
        txt = ti_name.text
        v1, v2, v3 = sw_vis.active, sw_pin.active, sw_bg.active
        ti_name.focus = False
        Clock.schedule_once(lambda dt: _commit(txt, v1, v2, v3), 0.06)

    b_save = app.make_button(
        text="Save Card Changes",
        font_size='16sp',
        bold=True,
        size_hint_y=None,
        height=dp(54),
        bg_color=(0.15, 0.65, 0.3, 1),
        radius=dp(14),
    )
    b_save.bind(on_release=_on_save)
    box.add_widget(b_save)

    scroll.add_widget(box)
    app.root_layout.add_widget(scroll)
'''


# ================================================================
#  CRASH GUARD (keeps APK alive if a running profile throws error)
# ================================================================
class _RunnerExceptionHandler(ExceptionHandler):
    def __init__(self, runner):
        super().__init__()
        self.runner = runner

    def handle_exception(self, inst):
        tb = traceback.format_exc()
        print("[runner-guard] Caught unhandled exception:\n", tb)
        if self.runner.current_screen == 'profile':
            Clock.schedule_once(
                lambda dt, t=tb: self.runner._handle_profile_crash(t), 0
            )
            return ExceptionManager.PASS
        Clock.schedule_once(
            lambda dt, err=str(inst): self.runner._msg("App Error", err), 0
        )
        return ExceptionManager.PASS


# ================================================================
#  Round-corner button (auto-wraps text inside any grid cell size)
# ================================================================
class RoundButton(ButtonBehavior, Label):
    def __init__(self, bg_color=(0.1, 0.65, 0.95, 1), radius=14, **kw):
        kw.setdefault('halign', 'center')
        kw.setdefault('valign', 'middle')
        super().__init__(**kw)
        with self.canvas.before:
            self._c = Color(*bg_color)
            self._r = RoundedRectangle(pos=self.pos, size=self.size,
                                       radius=[radius])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *a):
        self._r.pos = self.pos
        self._r.size = self.size
        self.text_size = (max(1, self.width - dp(6)), max(1, self.height - dp(2)))

    def set_bg_color(self, rgba):
        self._c.rgba = rgba


# ================================================================
#  Runner App (Pure Universal Sub-App Container + GPU-Safe Redraw)
# ================================================================
class RunnerApp(App):
    GFX_BOOT_DELAY = 0.10    # Surface settle (0.10s) -> 0.45s row-by-row draw
    GFX_RESUME_DELAY = 0.15  # Recents settle (0.15s) -> 0.45s row-by-row draw
    GFX_VERIFY_DELAY = 0.65  # Post row-redraw light safety check

    _TRACKED_WINDOW_EVENTS = (
        'on_keyboard',
        'on_key_down',
        'on_key_up',
        'on_resize',
        'on_touch_down',
        'on_touch_move',
        'on_touch_up',
        'on_motion',
        'on_request_close',
    )

    def make_button(self, **kw):
        return RoundButton(**kw)

    def get_bg_color(self):
        try:
            ui_mod = sys.modules.get("UI")
            if ui_mod and hasattr(ui_mod, "BG_COLOR"):
                return tuple(ui_mod.BG_COLOR)
        except Exception:
            pass
        return DEFAULT_BG_COLOR

    def get_grid_cols(self):
        try:
            ui_mod = sys.modules.get("UI")
            if ui_mod and hasattr(ui_mod, "COLS"):
                return max(1, int(ui_mod.COLS))
        except Exception:
            pass
        return 12

    def build(self):
        os.makedirs(self.user_data_dir, exist_ok=True)
        self.profiles_dir = os.path.join(self.user_data_dir, "profiles")
        os.makedirs(self.profiles_dir, exist_ok=True)
        self.extensions_dir = os.path.join(self.user_data_dir, "extensions")
        os.makedirs(self.extensions_dir, exist_ok=True)
        self.setting_file = os.path.join(self.user_data_dir, "setting.json")

        for p in (self.user_data_dir, self.extensions_dir):
            if p not in sys.path:
                sys.path.insert(0, p)

        self.permission = self._ensure_module_file(
            os.path.join(self.user_data_dir, "permission.py"),
            "permission",
            PERMISSION_MODULE_VERSION,
            PERMISSION_MODULE_CODE,
        )
        self._ensure_core_ui_and_extensions()

        self.settings = self._load_settings()
        if self.settings.get('first_run'):
            self.settings['first_run'] = False
            self.save_settings()

        self.original_cwd = os.getcwd()
        self.current_sub_app = None
        self.current_screen = 'home'
        self.edit_ui_mode = False
        self._active_profile_root = None
        self._handling_crash = False
        self.show_hidden = False
        self._picking_file = False

        # GPU-Safe Pause/Resume & Row-by-Row Graphics State
        self._gfx_cleared = False
        self._paused_screen = None
        self._paused_profile_widget = None
        self._gfx_resume_ev = None
        self._gfx_verify_ev = None
        self._row_draw_events = []

        # Immutable clean baseline (captured once before first profile runs)
        self._baseline_taken = False
        self._clean_builder_files = set()
        self._clean_builder_rules = []
        self._clean_builder_rulectx = set()
        self._clean_builder_templates = {}
        self._clean_global_idmap = {}
        self._clean_kv_includes = []
        self._clean_factory_classes = {}
        self._clean_factory_attrs = set()

        # Per-run runtime snapshots
        self._clock_events_before = set()
        self._window_observers_before = {}
        self._softinput_before = ''

        self._exc_handler = _RunnerExceptionHandler(self)
        ExceptionManager.add_handler(self._exc_handler)
        Window.bind(on_keyboard=self._on_keyboard)
        try:
            Window.bind(on_restore=self._on_gl_restore)
        except Exception:
            pass

        Window.clearcolor = self.get_bg_color()
        self.root_layout = BoxLayout(orientation='vertical')

        # Safe delayed first render -> triggers 0.45s row-by-row draw
        self._gfx_resume_ev = Clock.schedule_once(self._boot_render, self.GFX_BOOT_DELAY)
        return self.root_layout

    # ================================================================
    #  GPU-SAFE GRAPHICS CLEAR & ROW-BY-ROW REDRAW ENGINE
    # ================================================================
    def _cancel_gfx_timers(self):
        if self._gfx_resume_ev is not None:
            try:
                self._gfx_resume_ev.cancel()
            except Exception:
                pass
            self._gfx_resume_ev = None
        if self._gfx_verify_ev is not None:
            try:
                self._gfx_verify_ev.cancel()
            except Exception:
                pass
            self._gfx_verify_ev = None
        for ev in getattr(self, '_row_draw_events', []):
            try:
                ev.cancel()
            except Exception:
                pass
        self._row_draw_events = []

    def _has_open_modal(self):
        try:
            return any(isinstance(c, ModalView) for c in Window.children)
        except Exception:
            return False

    def _boot_render(self, dt=0):
        self._gfx_resume_ev = None
        try:
            if hasattr(Window, 'update_viewport'):
                Window.update_viewport()
        except Exception:
            pass
        self.show_home()
        self._gfx_verify_ev = Clock.schedule_once(
            self._verify_redraw_complete, self.GFX_VERIFY_DELAY
        )

    def _on_gl_restore(self, *args):
        """Triggered by Android SDL2 when OpenGL context is recreated."""
        self._schedule_safe_redraw(delay=self.GFX_RESUME_DELAY)

    def _schedule_safe_redraw(self, delay=None):
        if delay is None:
            delay = self.GFX_RESUME_DELAY
        self._cancel_gfx_timers()
        self._gfx_resume_ev = Clock.schedule_once(
            self._perform_safe_resume_redraw, delay
        )

    def _perform_safe_resume_redraw(self, dt=0):
        self._gfx_resume_ev = None
        try:
            if hasattr(Window, 'update_viewport'):
                Window.update_viewport()
        except Exception:
            pass

        try:
            # 1. Active sub-app/profile: re-attach detached root widget & resume cleanly
            if self.current_screen == 'profile':
                if self._paused_profile_widget is not None and not self.root_layout.children:
                    self.root_layout.add_widget(self._paused_profile_widget)
                    self._paused_profile_widget = None
                self._gfx_cleared = False
                self._paused_screen = None
                self._nudge_canvas()
                if self.current_sub_app and hasattr(self.current_sub_app, 'on_resume'):
                    try:
                        self.current_sub_app.on_resume()
                    except Exception:
                        pass
                self._gfx_verify_ev = Clock.schedule_once(
                    self._verify_redraw_complete, self.GFX_VERIFY_DELAY
                )
                return

            # 2. Runner screen cleared during pause: progressive row-by-row redraw
            if self._gfx_cleared or not self.root_layout.children:
                target = self._paused_screen or self.current_screen
                self._gfx_cleared = False
                self._paused_screen = None
                if target == 'settings':
                    self.get_extension_module("setting").open_settings_screen(self)
                elif target == 'remove':
                    self.show_remove_profiles()
                elif target == 'ext_manager':
                    self.get_extension_module("setting").open_manage_extensions(self)
                else:
                    self.show_home()
                self._nudge_canvas()
            else:
                # 3. Screen kept alive (e.g. active Popup / Card Editor): gentle single repaint
                Window.clearcolor = self.get_bg_color()
                self._nudge_canvas()
        except Exception as e:
            print(f"[gfx-redraw] error: {e}")
            self._gfx_cleared = False
            self._paused_screen = None
            self.show_home()

        self._gfx_verify_ev = Clock.schedule_once(
            self._verify_redraw_complete, self.GFX_VERIFY_DELAY
        )

    def _nudge_canvas(self):
        try:
            self.root_layout.do_layout()
            self.root_layout.canvas.ask_update()
            Window.canvas.ask_update()
            for child in list(Window.children):
                if child is not self.root_layout and hasattr(child, 'canvas'):
                    if hasattr(child, 'do_layout'):
                        child.do_layout()
                    child.canvas.ask_update()
        except Exception:
            pass

    def _verify_redraw_complete(self, dt=0):
        """Lightweight safety check; does nothing if screen is already rendered."""
        self._gfx_verify_ev = None
        try:
            if not self.root_layout.children:
                if self.current_screen == 'profile' and self._paused_profile_widget is not None:
                    self.root_layout.add_widget(self._paused_profile_widget)
                    self._paused_profile_widget = None
                elif self.current_screen != 'profile':
                    self.show_home()
                self._nudge_canvas()
        except Exception:
            pass

    # ================================================================
    #  CORE MODULE & EXTENSION LOADER
    # ================================================================
    def _ensure_module_file(self, filepath, mod_name, version_tag, code_text):
        need_write = True
        if os.path.exists(filepath):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    first = f.readline().strip()
                if first == version_tag:
                    need_write = False
            except Exception:
                need_write = True

        if need_write:
            try:
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(code_text)
            except Exception as e:
                print(f"[bootstrap] write failed for {filepath}: {e}")

        importlib.invalidate_caches()
        spec = importlib.util.spec_from_file_location(mod_name, filepath)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod

    def _ensure_core_ui_and_extensions(self):
        self._ensure_module_file(
            os.path.join(self.user_data_dir, "UI.py"),
            "UI",
            UI_MODULE_VERSION,
            UI_MODULE_CODE,
        )
        self._ensure_module_file(
            os.path.join(self.extensions_dir, "setting.py"),
            "setting",
            SETTING_EXT_VERSION,
            SETTING_EXT_CODE,
        )
        self._ensure_module_file(
            os.path.join(self.extensions_dir, "edit_ui.py"),
            "edit_ui",
            EDIT_UI_EXT_VERSION,
            EDIT_UI_EXT_CODE,
        )
        self._ensure_module_file(
            os.path.join(self.extensions_dir, "import_backup.py"),
            "import_backup",
            IMPORT_EXT_VERSION,
            IMPORT_EXT_CODE,
        )
        self._ensure_module_file(
            os.path.join(self.extensions_dir, "export_backup.py"),
            "export_backup",
            EXPORT_EXT_VERSION,
            EXPORT_EXT_CODE,
        )

    def reset_default_ui(self):
        ui_path = os.path.join(self.user_data_dir, "UI.py")
        try:
            with open(ui_path, 'w', encoding='utf-8') as f:
                f.write(UI_MODULE_CODE)
        except Exception as e:
            print(f"[ui-reset] failed: {e}")

    def get_extension_module(self, mod_name):
        importlib.invalidate_caches()
        fpath = os.path.join(self.extensions_dir, f"{mod_name}.py")
        spec = importlib.util.spec_from_file_location(mod_name, fpath)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod

    def _load_ui_module(self):
        importlib.invalidate_caches()
        ui_path = os.path.join(self.user_data_dir, "UI.py")
        spec = importlib.util.spec_from_file_location("UI", ui_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["UI"] = mod
        spec.loader.exec_module(mod)
        return mod

    # ================================================================
    #  PROFILE CARD EXTENSION GENERATOR (Dynamic 12-Col Placement)
    # ================================================================
    def _next_available_slot(self, colspan=6, rowspan=2):
        cols = self.get_grid_cols()
        colspan = min(cols, colspan)
        occupied = set()
        for cfg in self.settings['profiles'].values():
            g = cfg.get('grid', {})
            r0 = int(g.get('row', 1))
            c0 = int(g.get('col', 0))
            rs = max(1, int(g.get('rowspan', 2)))
            cs = max(1, int(g.get('colspan', 6)))
            for rr in range(r0, r0 + rs):
                for cc in range(c0, min(cols, c0 + cs)):
                    occupied.add((rr, cc))

        for r in range(1, 40):
            for c in range(0, cols - colspan + 1, colspan):
                free = all(
                    (rr, cc) not in occupied
                    for rr in range(r, r + rowspan)
                    for cc in range(c, c + colspan)
                )
                if free:
                    return {"row": r, "col": c, "rowspan": rowspan, "colspan": colspan}
        return {"row": 1, "col": 0, "rowspan": rowspan, "colspan": colspan}

    def sync_card_from_extension(self, fname):
        if not fname.startswith('card_') or not fname.endswith('.py'):
            return
        pname = fname[5:-3]
        if pname not in self.settings['profiles']:
            return
        try:
            cols = self.get_grid_cols()
            mod = self.get_extension_module(fname[:-3])
            cfg = self.settings['profiles'][pname]
            g = getattr(mod, 'GRID', None)
            if isinstance(g, dict):
                col = max(0, min(cols - 1, int(g.get('col', 0))))
                cs = max(1, min(cols - col, int(g.get('colspan', 6))))
                cfg['grid'] = {
                    "row": max(0, int(g.get('row', 1))),
                    "col": col,
                    "rowspan": max(1, int(g.get('rowspan', 2))),
                    "colspan": cs,
                }
            if getattr(mod, 'DISPLAY_NAME', None):
                cfg['display_name'] = str(mod.DISPLAY_NAME)
            if hasattr(mod, 'VISIBLE'):
                cfg['visible'] = bool(mod.VISIBLE)
            if hasattr(mod, 'PINNED'):
                cfg['pinned'] = bool(mod.PINNED)
            if hasattr(mod, 'BACKGROUND'):
                cfg['background'] = bool(mod.BACKGROUND)
            self.save_settings()
        except Exception as e:
            print(f"[card-sync] failed for {fname}: {e}")

    def _write_card_extension(self, pname, cfg):
        cols = self.get_grid_cols()
        card_path = os.path.join(self.extensions_dir, f"card_{pname}.py")
        g = cfg.get('grid', {"row": 1, "col": 0, "rowspan": 2, "colspan": 6})
        disp = cfg.get('display_name', pname)
        vis = bool(cfg.get('visible', True))
        pin = bool(cfg.get('pinned', False))
        bg = bool(cfg.get('background', False))
        entry = cfg.get('entry_file', 'main.py')

        row_v = max(0, int(g.get('row', 1)))
        col_v = max(0, min(cols - 1, int(g.get('col', 0))))
        rs_v = max(1, int(g.get('rowspan', 2)))
        cs_v = max(1, min(cols - col_v, int(g.get('colspan', 6))))

        code = f'''# AUTO-GENERATED PROFILE CARD EXTENSION
import os
from kivy.metrics import dp

PROFILE_NAME = {pname!r}
DISPLAY_NAME = {disp!r}
ENTRY_FILE = {entry!r}
VISIBLE = {vis!r}
PINNED = {pin!r}
BACKGROUND = {bg!r}
ENABLED = True

GRID = {{
    "row": {row_v},
    "col": {col_v},
    "rowspan": {rs_v},
    "colspan": {cs_v},
}}


def on_click(app):
    p_path = os.path.join(app.profiles_dir, PROFILE_NAME)
    if getattr(app, 'edit_ui_mode', False):
        app.get_extension_module("edit_ui").open_card_editor(app, PROFILE_NAME)
    else:
        app.run_profile(p_path)


def build_widget(app):
    prefix = ""
    if PINNED:
        prefix += "[PIN] "
    if BACKGROUND:
        prefix += "[BG] "
    if not VISIBLE:
        prefix += "[HIDDEN] "

    if getattr(app, 'edit_ui_mode', False):
        text = (
            f"[EDIT] {{prefix}}{{DISPLAY_NAME}}\\n"
            f"R{{GRID['row']}} C{{GRID['col']}} | {{GRID['colspan']}}x{{GRID['rowspan']}}"
        )
        bg_col = (0.14, 0.52, 0.58, 1)
    else:
        text = f"{{prefix}}{{DISPLAY_NAME}}"
        bg_col = (0.15, 0.4, 0.65, 1) if VISIBLE else (0.25, 0.3, 0.38, 1)

    btn = app.make_button(
        text=text,
        font_size='14sp',
        bold=True,
        bg_color=bg_col,
        radius=dp(12),
    )
    btn.bind(on_release=lambda *a: on_click(app))
    return btn
'''
        try:
            with open(card_path, 'w', encoding='utf-8') as f:
                f.write(code)
        except Exception as e:
            print(f"[card-ext] write failed for {pname}: {e}")

    def update_profile_and_card(self, old_pname, new_display, grid,
                                visible, pinned, background):
        cfg = dict(self.settings['profiles'].get(old_pname, {}))
        old_display = cfg.get('display_name', old_pname)
        clean_display = (new_display or "").strip() or old_display
        target_pname = old_pname

        cfg['display_name'] = clean_display
        cfg['grid'] = grid
        cfg['visible'] = bool(visible)
        cfg['pinned'] = bool(pinned)
        cfg['background'] = bool(background)

        safe_new = self._sanitize_name(clean_display)
        if safe_new and (clean_display != old_display or safe_new != old_pname):
            new_pname = self._unique_profile_name(safe_new, exclude=old_pname)
            old_dir = os.path.join(self.profiles_dir, old_pname)
            new_dir = os.path.join(self.profiles_dir, new_pname)

            if new_pname != old_pname and os.path.isdir(old_dir):
                try:
                    os.rename(old_dir, new_dir)
                    target_pname = new_pname
                except Exception as e:
                    print(f"[rename] folder rename failed: {e}")
                    target_pname = old_pname
                    new_dir = old_dir
            else:
                new_dir = old_dir

            new_root = self._locate_root(new_dir)
            old_entry = self._find_entry_file(new_root, cfg=cfg, pname=old_pname)
            if old_entry:
                new_entry = f"{safe_new}.py"
                old_py = os.path.join(new_root, old_entry)
                new_py = os.path.join(new_root, new_entry)
                if old_py != new_py:
                    if os.path.exists(new_py):
                        new_entry = f"{target_pname}.py"
                        new_py = os.path.join(new_root, new_entry)
                    if old_py != new_py and not os.path.exists(new_py):
                        try:
                            os.rename(old_py, new_py)
                            cfg['entry_file'] = new_entry
                        except Exception:
                            cfg['entry_file'] = old_entry
                    else:
                        cfg['entry_file'] = old_entry
                else:
                    cfg['entry_file'] = old_entry

        if target_pname != old_pname:
            old_card = os.path.join(self.extensions_dir, f"card_{old_pname}.py")
            if os.path.exists(old_card):
                try:
                    os.remove(old_card)
                except Exception:
                    pass
            self.settings['profiles'].pop(old_pname, None)
            if self.settings.get('last_profile') == old_pname:
                self.settings['last_profile'] = target_pname

        self.settings['profiles'][target_pname] = cfg
        self._write_card_extension(target_pname, cfg)
        self.save_settings()

    # ================================================================
    #  NAME & ENTRY-FILE HELPERS
    # ================================================================
    def _sanitize_name(self, name):
        cleaned = "".join(
            c if (c.isalnum() or c in '_-') else '_'
            for c in (name or "").strip()
        )
        while '__' in cleaned:
            cleaned = cleaned.replace('__', '_')
        return cleaned.strip('_-')

    def _unique_profile_name(self, base_name, exclude=None):
        base = self._sanitize_name(base_name) or "app"
        candidate = base
        idx = 2
        while (candidate != exclude and (
            candidate in self.settings['profiles']
            or os.path.exists(os.path.join(self.profiles_dir, candidate))
        )):
            candidate = f"{base}_{idx}"
            idx += 1
        return candidate

    def _find_entry_file(self, root, cfg=None, pname=None):
        if not root or not os.path.isdir(root):
            return None
        if cfg and cfg.get('entry_file'):
            ef = cfg['entry_file']
            if os.path.isfile(os.path.join(root, ef)):
                return ef
        if os.path.isfile(os.path.join(root, "main.py")):
            return "main.py"
        if pname:
            cand = f"{pname}.py"
            if os.path.isfile(os.path.join(root, cand)):
                return cand
        py_files = sorted(f for f in os.listdir(root) if f.endswith('.py'))
        return py_files[0] if py_files else None

    def _pick_profile_app_class(self, mod, main_py):
        own_apps = []
        any_apps = []

        for name in dir(mod):
            obj = getattr(mod, name)
            if (isinstance(obj, type)
                    and issubclass(obj, App)
                    and obj is not App
                    and obj is not RunnerApp):
                any_apps.append((name, obj))
                if getattr(obj, '__module__', '') == mod.__name__:
                    own_apps.append((name, obj))

        candidates = own_apps or any_apps
        if not candidates:
            return None

        try:
            with open(main_py, 'r', encoding='utf-8', errors='ignore') as f:
                src = f.read()
            matches = re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*\.run\s*\(', src)
            cand_map = dict(candidates)
            for cls_name in reversed(matches):
                if cls_name in cand_map:
                    return cand_map[cls_name]
        except Exception:
            pass

        return candidates[0][1]

    def _dismiss_focused_input(self):
        found = False
        roots = list(Window.children)
        if self.root_layout not in roots:
            roots.append(self.root_layout)
        for root_w in roots:
            try:
                for w in root_w.walk(restrict=True):
                    if isinstance(w, TextInput) and w.focus:
                        w.focus = False
                        found = True
            except Exception:
                pass
        return found

    # ================================================================
    #  LIFECYCLE (Clear Graphics on Pause -> Safe Delayed Redraw on Resume)
    # ================================================================
    def on_pause(self):
        self._cancel_gfx_timers()

        if self.current_screen == 'profile':
            if self.current_sub_app and hasattr(self.current_sub_app, 'on_pause'):
                try:
                    self.current_sub_app.on_pause()
                except Exception:
                    pass
            # Detach sub-app root widget while in background/Recents to free GPU draw passes
            if self.root_layout.children:
                self._paused_profile_widget = self.root_layout.children[0]
                self.root_layout.clear_widgets()
                self._gfx_cleared = True
        elif self.current_screen in ('home', 'settings', 'remove', 'ext_manager'):
            # Keep open modal popups (like Code Editor) intact so unsaved text is not lost
            if not self._has_open_modal():
                self._dismiss_focused_input()
                self._paused_screen = self.current_screen
                self._unbind_and_cancel_widgets(self.root_layout)
                self.root_layout.clear_widgets()
                self._gfx_cleared = True

        try:
            gc.collect()
        except Exception:
            pass
        return True

    def on_resume(self):
        self._schedule_safe_redraw(delay=self.GFX_RESUME_DELAY)

    def on_stop(self):
        self._cancel_gfx_timers()
        if self._active_profile_root or self.current_sub_app:
            self._cleanup_profile(self._active_profile_root)

    def _on_keyboard(self, window, key, scancode=None,
                     codepoint=None, modifier=None):
        if key != 27:
            return False

        if self.current_screen == 'profile':
            self.stop_profile(self._active_profile_root)
            return True

        if self.current_screen == 'error':
            self.stop_profile(self._active_profile_root)
            return True

        if self._dismiss_focused_input():
            return True

        for child in list(Window.children):
            if isinstance(child, ModalView):
                if getattr(child, 'auto_dismiss', True):
                    child.dismiss()
                return True

        if self.current_screen in ('remove', 'ext_manager'):
            self.get_extension_module("setting").open_settings_screen(self)
            return True
        if self.current_screen in ('settings', 'edit_card', 'ui_error'):
            self.show_home()
            return True

        if self.current_screen == 'home':
            if self.edit_ui_mode:
                self.edit_ui_mode = False
                self.show_home()
                return True
            self.stop()
            return True

        return False

    # ================================================================
    #  SETTINGS STORAGE & PROFILE <-> CARD EXTENSION SYNC
    # ================================================================
    def _load_settings(self):
        defaults = json.loads(json.dumps(DEFAULT_SETTINGS))
        if os.path.exists(self.setting_file):
            try:
                with open(self.setting_file, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
                return defaults
            except Exception as e:
                print(f"[settings] load failed, recreating: {e}")

        self.settings = defaults
        self.save_settings()
        return defaults

    def save_settings(self):
        try:
            os.makedirs(self.user_data_dir, exist_ok=True)
            with open(self.setting_file, 'w', encoding='utf-8') as f:
                json.dump(self.settings, f, indent=2)
        except Exception as e:
            print(f"[settings] save failed: {e}")

    def _sync_profiles(self):
        on_disk = set(
            d for d in os.listdir(self.profiles_dir)
            if os.path.isdir(os.path.join(self.profiles_dir, d))
        )
        registered = set(self.settings['profiles'].keys())
        changed = False

        for new in sorted(on_disk - registered):
            max_order = max(
                [p.get('order', 0) for p in self.settings['profiles'].values()],
                default=-1
            )
            p_root = self._locate_root(os.path.join(self.profiles_dir, new))
            entry = self._find_entry_file(p_root, pname=new)
            slot = self._next_available_slot(colspan=6, rowspan=2)
            cfg = {
                "display_name": new.replace('_', ' ').title(),
                "entry_file": entry,
                "order": max_order + 1,
                "visible": True,
                "pinned": False,
                "background": False,
                "grid": slot,
                "last_run": None,
                "added_at": datetime.datetime.now().isoformat(),
            }
            self.settings['profiles'][new] = cfg
            card_ext = os.path.join(self.extensions_dir, f"card_{new}.py")
            if not os.path.exists(card_ext):
                self._write_card_extension(new, cfg)
            changed = True

        for gone in registered - on_disk:
            del self.settings['profiles'][gone]
            card_ext = os.path.join(self.extensions_dir, f"card_{gone}.py")
            if os.path.exists(card_ext):
                try:
                    os.remove(card_ext)
                except Exception:
                    pass
            changed = True

        for pname, cfg in self.settings['profiles'].items():
            if not cfg.get('entry_file'):
                p_root = self._locate_root(os.path.join(self.profiles_dir, pname))
                entry = self._find_entry_file(p_root, cfg=cfg, pname=pname)
                if entry:
                    cfg['entry_file'] = entry
                    changed = True
            if 'grid' not in cfg:
                cfg['grid'] = self._next_available_slot(colspan=6, rowspan=2)
                changed = True
            card_ext = os.path.join(self.extensions_dir, f"card_{pname}.py")
            if not os.path.exists(card_ext):
                self._write_card_extension(pname, cfg)

        if changed:
            self.save_settings()

    # ================================================================
    #  HOME SCREEN (Delegated to UI.py + Safe Recovery Fallback)
    # ================================================================
    def show_home(self, *args):
        try:
            ui_mod = self._load_ui_module()
            ui_mod.render_home(self)
        except Exception:
            self._show_ui_recovery(traceback.format_exc())

    def _show_ui_recovery(self, tb_text):
        self.current_screen = 'ui_error'
        Window.clearcolor = DEFAULT_BG_COLOR
        self.root_layout.clear_widgets()

        box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(10))
        hdr = Label(
            text="UI.py Error — Fix or Reset Default UI",
            font_size='17sp', bold=True, color=(1, 0.55, 0.55, 1),
            size_hint_y=None, height=dp(36),
            halign='left', valign='middle',
        )
        hdr.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        box.add_widget(hdr)

        btn_row = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(10))
        b_edit = RoundButton(
            text="Edit UI.py", font_size='15sp', bold=True,
            bg_color=(0.16, 0.56, 0.72, 1), radius=dp(12),
        )
        b_edit.bind(on_release=lambda *a: self.get_extension_module("setting").open_ui_editor(self))
        btn_row.add_widget(b_edit)

        b_rst = RoundButton(
            text="Reset Default UI", font_size='15sp', bold=True,
            bg_color=(0.82, 0.22, 0.22, 1), radius=dp(12),
        )
        b_rst.bind(on_release=lambda *a: (self.reset_default_ui(), self.show_home()))
        btn_row.add_widget(b_rst)
        box.add_widget(btn_row)

        scroll = ScrollView()
        lbl = Label(
            text=tb_text, size_hint_y=None, color=(1, 0.45, 0.45, 1),
            halign='left', valign='top',
        )
        lbl.bind(width=lambda l, w: setattr(l, 'text_size', (w, None)))
        lbl.bind(texture_size=lambda l, ts: setattr(l, 'height', ts[1]))
        scroll.add_widget(lbl)
        box.add_widget(scroll)
        self.root_layout.add_widget(box)

    # ================================================================
    #  REMOVE PROFILES SCREEN
    # ================================================================
    def show_remove_profiles(self, *args):
        self._cancel_gfx_timers()
        self._sync_profiles()
        self.current_screen = 'remove'
        Window.clearcolor = self.get_bg_color()
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))

        h_title = Label(
            text="Remove Profiles", font_size='22sp', bold=True,
            size_hint_y=None, height=dp(48),
            halign='left', valign='middle'
        )
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        box.add_widget(h_title)

        all_profiles = sorted(
            self.settings['profiles'].items(),
            key=lambda x: (
                not x[1].get('pinned', False),
                x[1].get('order', 999)
            )
        )

        selected = set()
        normal_bg = (0.15, 0.38, 0.6, 1)
        selected_bg = (0.78, 0.22, 0.22, 1)

        info_lbl = Label(
            text="Tap profiles to select, then tap Remove Selected.",
            font_size='13sp', color=(0.8, 0.88, 0.96, 1),
            size_hint_y=None, height=dp(26),
            halign='left', valign='middle'
        )
        info_lbl.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                 (l.width, l.height)))
        box.add_widget(info_lbl)

        scroll = ScrollView()
        lst = BoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None)
        lst.bind(minimum_height=lst.setter('height'))

        b_remove_sel = RoundButton(
            text="Remove Selected (0)",
            font_size='16sp', bold=True,
            size_hint_y=None, height=dp(56),
            bg_color=(0.35, 0.35, 0.4, 1), radius=dp(14)
        )

        def update_remove_btn():
            cnt = len(selected)
            b_remove_sel.text = f"Remove Selected ({cnt})"
            b_remove_sel.set_bg_color(
                (0.85, 0.18, 0.18, 1) if cnt > 0 else (0.35, 0.35, 0.4, 1)
            )

        if not all_profiles:
            empty = Label(
                text="No Loaded Profiles Found.",
                halign='center', valign='middle',
                size_hint_y=None, height=dp(140)
            )
            empty.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                  (l.width, l.height)))
            lst.add_widget(empty)
        else:
            for pname, cfg in all_profiles:
                disp = cfg.get('display_name', pname)
                if not cfg.get('visible', True):
                    disp += " [HIDDEN]"

                btn = RoundButton(
                    text=f"[  ]  {disp}",
                    font_size='15sp', bold=True,
                    size_hint_y=None, height=dp(56),
                    bg_color=normal_bg, radius=dp(12)
                )

                def toggle_item(inst, name=pname, label=disp):
                    if name in selected:
                        selected.remove(name)
                        inst.text = f"[  ]  {label}"
                        inst.set_bg_color(normal_bg)
                    else:
                        selected.add(name)
                        inst.text = f"[X]  {label}"
                        inst.set_bg_color(selected_bg)
                    update_remove_btn()

                btn.bind(on_release=toggle_item)
                lst.add_widget(btn)

        scroll.add_widget(lst)
        box.add_widget(scroll)

        def on_remove_click(*a):
            if not selected:
                self._msg("No Selection",
                          "Please select at least one profile to remove.")
                return
            names_list = sorted(selected)
            if len(names_list) == 1:
                cname = self.settings['profiles'].get(
                    names_list[0], {}
                ).get('display_name', names_list[0])
                prompt = f"Remove '{cname}'?"
            else:
                prompt = f"Remove {len(names_list)} selected profiles?"

            self._msg(
                "Confirm Remove",
                prompt,
                [
                    ("Cancel", None),
                    ("Remove", lambda: self._do_delete_multiple(names_list)),
                ]
            )

        b_remove_sel.bind(on_release=on_remove_click)
        box.add_widget(b_remove_sel)

        self.root_layout.add_widget(box)

    def _do_delete_multiple(self, pnames):
        for pname in pnames:
            p_path = os.path.join(self.profiles_dir, pname)
            if os.path.exists(p_path):
                shutil.rmtree(p_path, ignore_errors=True)
            card_ext = os.path.join(self.extensions_dir, f"card_{pname}.py")
            if os.path.exists(card_ext):
                try:
                    os.remove(card_ext)
                except Exception:
                    pass
            if pname in self.settings['profiles']:
                del self.settings['profiles'][pname]
            if self.settings.get('last_profile') == pname:
                self.settings['last_profile'] = None
        self.save_settings()
        self.show_remove_profiles()

    # ================================================================
    #  IMPORT PROFILE FLOW (Safe 0.45s Delay After Resume Redraw)
    # ================================================================
    def _pick_file(self, *args):
        if platform != 'android':
            self._msg("Info", "Import only works on Android.")
            return
        if self._picking_file:
            return
        self._picking_file = True

        from android import activity
        Intent = autoclass('android.content.Intent')
        intent = Intent(Intent.ACTION_GET_CONTENT)
        intent.setType("*/*")
        intent.addCategory(Intent.CATEGORY_OPENABLE)

        def on_result(rc, res, data):
            if rc != 404:
                return
            activity.unbind(on_activity_result=on_result)
            self._picking_file = False
            if res == -1 and data is not None:
                uri = data.getData()
                if uri is not None:
                    Clock.schedule_once(
                        lambda dt, u=uri: self._import_uri(u), 0.45
                    )

        activity.bind(on_activity_result=on_result)
        try:
            autoclass('org.kivy.android.PythonActivity').mActivity \
                .startActivityForResult(intent, 404)
        except Exception as e:
            activity.unbind(on_activity_result=on_result)
            self._picking_file = False
            self._msg("Picker Error", str(e))

    def _import_uri(self, uri):
        try:
            PA = autoclass('org.kivy.android.PythonActivity')
            OC = autoclass('android.provider.OpenableColumns')
            resolver = PA.mActivity.getContentResolver()
            cur = resolver.query(uri, None, None, None, None)
            fname = "imported.zip"
            if cur is not None:
                try:
                    if cur.moveToFirst():
                        idx = cur.getColumnIndex(OC.DISPLAY_NAME)
                        if idx != -1:
                            fname = cur.getString(idx) or fname
                finally:
                    cur.close()

            base, ext = os.path.splitext(fname)
            ext = ext.lower()
            if ext not in ('.zip', '.py'):
                self._msg("Unsupported", "Only .zip or .py files are supported.")
                return

            tmp = os.path.join(self.user_data_dir, "tmp_import" + ext)
            istream = resolver.openInputStream(uri)
            if istream is None:
                self._msg("Import Error", "Could not open selected file.")
                return
            try:
                with open(tmp, 'wb') as f:
                    buf = bytearray(8192)
                    while True:
                        n = istream.read(buf)
                        if n == -1:
                            break
                        f.write(buf[:n])
            finally:
                istream.close()

            if ext == '.zip':
                try:
                    with zipfile.ZipFile(tmp, 'r') as zf:
                        bad = zf.testzip()
                        if bad is not None:
                            os.remove(tmp)
                            self._msg("Corrupt ZIP", f"CRC fail at: {bad}")
                            return
                except Exception as e:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    self._msg("Corrupt ZIP", str(e))
                    return

            raw_base = self._sanitize_name(base) or (
                "app_" + str(len(self.settings['profiles']) + 1)
            )
            safe = self._unique_profile_name(raw_base)
            target = os.path.join(self.profiles_dir, safe)
            os.makedirs(target, exist_ok=True)

            if ext == '.zip':
                self._extract_with_progress(tmp, target, safe)
            else:
                shutil.copy(tmp, os.path.join(target, "main.py"))
                os.remove(tmp)
                self._sync_profiles()
                if safe in self.settings['profiles']:
                    self.settings['profiles'][safe]['entry_file'] = "main.py"
                    self._write_card_extension(safe, self.settings['profiles'][safe])
                    self.save_settings()
                self.show_home()
                self._msg("Imported", f"'{safe}' is ready.",
                          [("Home", None),
                           ("Run", lambda: self.run_profile(target))])
        except Exception as e:
            self._msg("Import Error", str(e))

    def _extract_with_progress(self, tmp, target, name):
        content = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(14))
        status = Label(text="Verifying checksum...")
        bar = ProgressBar(max=100, value=0)
        content.add_widget(status)
        content.add_widget(bar)
        popup = Popup(title="Importing Profile", content=content,
                      size_hint=(0.9, 0.38), auto_dismiss=False)
        popup.open()

        def worker():
            try:
                with zipfile.ZipFile(tmp, 'r') as zf:
                    names = zf.namelist()
                    total = max(1, len(names))
                    Clock.schedule_once(
                        lambda dt: setattr(status, 'text', "Extracting..."), 0)
                    step = max(1, total // 60)
                    for i, n in enumerate(names):
                        zf.extract(n, target)
                        if i % step == 0 or i == total - 1:
                            pct = ((i + 1) / total) * 100
                            Clock.schedule_once(
                                lambda dt, p=pct: setattr(bar, 'value', p), 0)
                if os.path.exists(tmp):
                    os.remove(tmp)

                def done(dt):
                    popup.dismiss()
                    self._sync_profiles()
                    self.show_home()
                    self._msg("Success",
                              f"Profile '{name}' imported!",
                              [("Home", None),
                               ("Run Now",
                                lambda: self.run_profile(target))])
                Clock.schedule_once(done, 0.25)
            except Exception as e:
                def fail(dt):
                    popup.dismiss()
                    self._msg("Extract Error", str(e))
                Clock.schedule_once(fail, 0)

        threading.Thread(target=worker, daemon=True).start()

    # ================================================================
    #  CLEAN BASELINE & COMPLETE KIVY KV / PROXYAPP / FACTORY RESET
    # ================================================================
    def _reset_proxy_app(self):
        try:
            gmap = getattr(kv_parser, 'global_idmap', None)
            if isinstance(gmap, dict) and 'app' in gmap:
                proxy = gmap['app']
                try:
                    object.__setattr__(proxy, '_obj', None)
                except Exception:
                    pass
        except Exception:
            pass

    def _capture_clean_baseline_once(self):
        if self._baseline_taken:
            return
        self._baseline_taken = True
        self._clean_builder_files = set(Builder.files)
        self._clean_builder_rules = list(Builder.rules)
        self._clean_builder_rulectx = (
            set(Builder.rulectx.keys()) if hasattr(Builder, 'rulectx') else set()
        )
        self._clean_builder_templates = dict(Builder.templates)
        self._clean_global_idmap = dict(getattr(kv_parser, 'global_idmap', {}))
        self._clean_kv_includes = list(getattr(kv_parser, '__KV_INCLUDES__', []))
        self._clean_factory_classes = {
            k: dict(v) if isinstance(v, dict) else v
            for k, v in Factory.classes.items()
        }
        self._clean_factory_attrs = set(Factory.__dict__.keys())

    def _clear_kv_lang_cache(self):
        try:
            if hasattr(Builder, '_clear_matchcache'):
                Builder._clear_matchcache()
        except Exception:
            pass
        for attr in ('_match_cache', '_match_name_cache'):
            try:
                c = getattr(Builder, attr, None)
                if isinstance(c, dict):
                    c.clear()
            except Exception:
                pass
            if BuilderBase is not None:
                try:
                    c2 = getattr(BuilderBase, attr, None)
                    if isinstance(c2, dict):
                        c2.clear()
                except Exception:
                    pass
        try:
            Cache.remove('kv.lang')
        except Exception:
            pass

    def _reset_kivy_kv_and_factory_to_baseline(self, abs_root=None):
        self._reset_proxy_app()

        if not self._baseline_taken:
            self._clear_kv_lang_cache()
            return

        for kv_file in list(Builder.files):
            try:
                if (kv_file not in self._clean_builder_files
                        or (abs_root and os.path.abspath(kv_file).startswith(abs_root))):
                    Builder.unload_file(kv_file)
            except Exception:
                pass

        if abs_root and os.path.isdir(abs_root):
            for r_dir, _, files in os.walk(abs_root):
                for fname in files:
                    if fname.endswith('.kv'):
                        try:
                            Builder.unload_file(os.path.join(r_dir, fname))
                        except Exception:
                            pass

        try:
            Builder.files[:] = [
                f for f in Builder.files if f in self._clean_builder_files
            ]
        except Exception:
            pass

        Builder.rules[:] = list(self._clean_builder_rules)

        if hasattr(Builder, 'rulectx'):
            for rule_key in list(Builder.rulectx.keys()):
                if rule_key not in self._clean_builder_rulectx:
                    Builder.rulectx.pop(rule_key, None)

        Builder.templates.clear()
        Builder.templates.update(self._clean_builder_templates)

        try:
            gmap = getattr(kv_parser, 'global_idmap', None)
            if isinstance(gmap, dict) and self._clean_global_idmap:
                gmap.clear()
                gmap.update(self._clean_global_idmap)
        except Exception:
            pass
        self._reset_proxy_app()

        try:
            inc = getattr(kv_parser, '__KV_INCLUDES__', None)
            if isinstance(inc, list):
                inc[:] = list(self._clean_kv_includes)
        except Exception:
            pass

        self._clear_kv_lang_cache()

        for cls_name in list(Factory.classes.keys()):
            if cls_name not in self._clean_factory_classes:
                try:
                    Factory.unregister(cls_name)
                except Exception:
                    Factory.classes.pop(cls_name, None)
            else:
                orig = self._clean_factory_classes[cls_name]
                Factory.classes[cls_name] = (
                    dict(orig) if isinstance(orig, dict) else orig
                )

        for attr in list(Factory.__dict__.keys()):
            if attr not in self._clean_factory_attrs:
                try:
                    delattr(Factory, attr)
                except Exception:
                    pass

    def _get_clock_events(self):
        events = set()
        try:
            if hasattr(Clock, 'get_events'):
                for ev in Clock.get_events():
                    events.add(ev)
            elif hasattr(Clock, '_events'):
                for ev in Clock._events:
                    events.add(ev)
        except Exception:
            pass
        return events

    def _snapshot_window_observers(self):
        snap = {}
        for evt in self._TRACKED_WINDOW_EVENTS:
            try:
                snap[evt] = set(Window.get_property_observers(evt))
            except Exception:
                snap[evt] = set()
        return snap

    def _restore_window_observers(self):
        for evt in self._TRACKED_WINDOW_EVENTS:
            before = self._window_observers_before.get(evt, set())
            try:
                current = list(Window.get_property_observers(evt, args=True))
                for item in current:
                    if not isinstance(item, tuple) or len(item) < 4:
                        continue
                    func, largs, kwargs, is_ref = item[:4]
                    if is_ref:
                        try:
                            fn = func()
                        except Exception:
                            fn = None
                    else:
                        fn = func
                    if fn is None or fn == self._on_keyboard or fn in before:
                        continue
                    try:
                        if largs or kwargs:
                            Window.funbind(evt, fn, *largs, **kwargs)
                        else:
                            Window.unbind(**{evt: fn})
                    except Exception:
                        try:
                            Window.unbind(**{evt: fn})
                        except Exception:
                            pass
            except Exception:
                pass

        try:
            Window.unbind(on_keyboard=self._on_keyboard)
            Window.bind(on_keyboard=self._on_keyboard)
        except Exception:
            pass

    def _unbind_and_cancel_widgets(self, root_widget):
        try:
            for w in list(root_widget.walk(restrict=True)):
                try:
                    Animation.cancel_all(w)
                except Exception:
                    pass
                try:
                    Builder.unbind_widget(w.uid)
                except Exception:
                    pass
        except Exception:
            pass

    def _clear_pycache(self, root_dir):
        if not root_dir or not os.path.isdir(root_dir):
            return
        for r_dir, dirs, _ in os.walk(root_dir):
            if '__pycache__' in dirs:
                shutil.rmtree(
                    os.path.join(r_dir, '__pycache__'),
                    ignore_errors=True
                )
                dirs.remove('__pycache__')

    # ================================================================
    #  RUN PROFILE (Universal, Full-screen, Isolated & Crash-Guarded)
    # ================================================================
    def _locate_root(self, base):
        if not os.path.isdir(base):
            return base
        if any(f.endswith('.py') for f in os.listdir(base)):
            return base
        for d in os.listdir(base):
            inner = os.path.join(base, d)
            if os.path.isdir(inner):
                if any(f.endswith('.py') for f in os.listdir(inner)):
                    return inner
        return base

    def run_profile(self, profile_path):
        self._cancel_gfx_timers()
        self._paused_profile_widget = None
        self._gfx_cleared = False

        if self._active_profile_root or self.current_sub_app:
            self._cleanup_profile(self._active_profile_root)

        self._capture_clean_baseline_once()
        self._reset_kivy_kv_and_factory_to_baseline()

        pname = os.path.basename(profile_path)
        cfg = self.settings['profiles'].get(pname, {})
        root = os.path.abspath(self._locate_root(profile_path))

        entry_name = self._find_entry_file(root, cfg=cfg, pname=pname)
        if not entry_name:
            self._msg("Error", "No .py files found in profile!")
            return
        main_py = os.path.join(root, entry_name)

        self._clear_pycache(root)
        importlib.invalidate_caches()

        self._clock_events_before = self._get_clock_events()
        self._window_observers_before = self._snapshot_window_observers()
        self._softinput_before = getattr(Window, 'softinput_mode', '')

        self._active_profile_root = root
        self._handling_crash = False
        self.current_screen = 'profile'

        os.chdir(root)
        if root not in sys.path:
            sys.path.insert(0, root)
        if self.user_data_dir not in sys.path:
            sys.path.append(self.user_data_dir)

        self.root_layout.clear_widgets()

        orig_app_run = App.run
        captured_apps = []

        def _guarded_run(sub_self, *a, **kw):
            captured_apps.append(sub_self)

        App.run = _guarded_run
        try:
            spec = importlib.util.spec_from_file_location(
                "user_dynamic_app", main_py
            )
            mod = importlib.util.module_from_spec(spec)
            sys.modules["user_dynamic_app"] = mod
            spec.loader.exec_module(mod)

            sub_app = captured_apps[-1] if captured_apps else None
            if sub_app is None:
                app_cls = self._pick_profile_app_class(mod, main_py)
                if app_cls is not None:
                    sub_app = app_cls()

            if sub_app is None:
                self._handle_profile_crash(
                    "No Kivy App class found in profile."
                )
                return

            self.current_sub_app = sub_app
            App._running_app = sub_app
            self._reset_proxy_app()

            sub_app.stop = lambda *a, **kw: Clock.schedule_once(
                lambda dt: self.stop_profile(root), 0
            )

            try:
                sub_app.load_kv(filename=getattr(sub_app, 'kv_file', None))
            except Exception:
                pass

            widget = sub_app.build()
            if widget is None:
                widget = getattr(sub_app, 'root', None)
            else:
                sub_app.root = widget

            if widget is None:
                self._handle_profile_crash(
                    "Profile App.build() returned no root widget."
                )
                return

            self.root_layout.add_widget(widget)

            if hasattr(sub_app, 'on_start'):
                try:
                    sub_app.on_start()
                except Exception:
                    self._handle_profile_crash(traceback.format_exc())
                    return

            Window.unbind(on_keyboard=self._on_keyboard)
            Window.bind(on_keyboard=self._on_keyboard)

            self.settings['last_profile'] = pname
            if pname in self.settings['profiles']:
                self.settings['profiles'][pname]['last_run'] = \
                    datetime.datetime.now().isoformat()
            self.save_settings()

        except SystemExit:
            self.stop_profile(root)
        except Exception:
            self._handle_profile_crash(traceback.format_exc())
        finally:
            App.run = orig_app_run

    def _handle_profile_crash(self, tb_text):
        if self._handling_crash:
            return
        self._handling_crash = True
        root = self._active_profile_root
        self._cleanup_profile(root)
        self._active_profile_root = root
        self.current_screen = 'error'
        Window.clearcolor = self.get_bg_color()
        self.root_layout.clear_widgets()

        box = BoxLayout(orientation='vertical', padding=dp(15), spacing=dp(10))
        hdr = Label(
            text="Profile Error (Press Back to return Home)",
            font_size='16sp', bold=True, color=(1, 0.55, 0.55, 1),
            size_hint_y=None, height=dp(36),
            halign='left', valign='middle'
        )
        hdr.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        box.add_widget(hdr)

        scroll = ScrollView()
        lbl = Label(
            text=tb_text, size_hint_y=None, color=(1, 0.4, 0.4, 1),
            halign='left', valign='top'
        )
        lbl.bind(width=lambda l, w: setattr(l, 'text_size', (w, None)))
        lbl.bind(texture_size=lambda l, ts: setattr(l, 'height', ts[1]))
        scroll.add_widget(lbl)
        box.add_widget(scroll)
        self.root_layout.add_widget(box)

    def _cleanup_profile(self, profile_path):
        self._paused_profile_widget = None
        self._gfx_cleared = False

        if self.current_sub_app is not None:
            try:
                if hasattr(self.current_sub_app, 'dispatch'):
                    self.current_sub_app.dispatch('on_stop')
                elif hasattr(self.current_sub_app, 'on_stop'):
                    self.current_sub_app.on_stop()
            except Exception:
                try:
                    if hasattr(self.current_sub_app, 'on_stop'):
                        self.current_sub_app.on_stop()
                except Exception:
                    pass
            try:
                self.current_sub_app.root = None
            except Exception:
                pass
        self.current_sub_app = None
        App._running_app = self
        self._reset_proxy_app()

        self._unbind_and_cancel_widgets(self.root_layout)
        for child in list(Window.children):
            if child is not self.root_layout:
                self._unbind_and_cancel_widgets(child)
                if isinstance(child, ModalView):
                    try:
                        child.dismiss()
                    except Exception:
                        pass
                try:
                    Window.remove_widget(child)
                except Exception:
                    pass
        self.root_layout.clear_widgets()

        for ev in self._get_clock_events():
            if ev not in self._clock_events_before:
                try:
                    ev.cancel()
                except Exception:
                    try:
                        Clock.unschedule(ev)
                    except Exception:
                        pass

        self._restore_window_observers()
        Window.clearcolor = self.get_bg_color()
        try:
            Window.softinput_mode = self._softinput_before
        except Exception:
            pass

        try:
            os.chdir(self.original_cwd)
        except Exception:
            pass

        sys.modules.pop("user_dynamic_app", None)

        abs_root = os.path.abspath(profile_path) if profile_path else None
        if abs_root:
            for m in list(sys.modules.keys()):
                mod = sys.modules.get(m)
                f = getattr(mod, '__file__', '') or ''
                if f:
                    try:
                        if os.path.abspath(f).startswith(abs_root):
                            sys.modules.pop(m, None)
                    except Exception:
                        pass

            while abs_root in sys.path:
                sys.path.remove(abs_root)

            self._clear_pycache(abs_root)

        self._reset_kivy_kv_and_factory_to_baseline(abs_root)

        for cat in ('kv.image', 'kv.texture', 'kv.loader', 'kv.atlas'):
            try:
                objs = getattr(Cache, '_objects', {}).get(cat, {})
                for key in list(objs.keys()):
                    kstr = str(key)
                    if 'defaulttheme' in kstr:
                        continue
                    if (abs_root and abs_root in kstr) or cat == 'kv.loader':
                        Cache.remove(cat, key)
            except Exception:
                pass

        importlib.invalidate_caches()
        self._active_profile_root = None
        self._handling_crash = False
        gc.collect()

    def stop_profile(self, profile_path):
        self._cleanup_profile(profile_path)
        self.show_home()

    # ================================================================
    #  HELPER -- message popup
    # ================================================================
    def _msg(self, title, message, buttons=None):
        content = BoxLayout(orientation='vertical', padding=dp(15), spacing=dp(10))
        lbl = Label(text=message, halign='center', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size',
                                            (l.width, l.height)))
        content.add_widget(lbl)
        popup = Popup(title=title, content=content, size_hint=(0.88, 0.42))

        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        if buttons:
            for label_txt, cb in buttons:
                b = RoundButton(text=label_txt, bold=True,
                                bg_color=(0.15, 0.4, 0.65, 1), radius=dp(12))
                b.bind(on_release=lambda i, c=cb:
                       (popup.dismiss(), c() if c else None))
                row.add_widget(b)
        else:
            b = RoundButton(text="OK", bold=True,
                            bg_color=(0.15, 0.4, 0.65, 1), radius=dp(12))
            b.bind(on_release=popup.dismiss)
            row.add_widget(b)
        content.add_widget(row)
        popup.open()


if __name__ == '__main__':
    RunnerApp().run()
