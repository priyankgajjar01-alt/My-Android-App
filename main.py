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

    # ================================================================
    #  GLOBAL ANDROID BACKSPACE FIX (Runner + ALL Imported Sub-Apps)
    # ================================================================
    _orig_ti_init = TextInput.__init__
    _orig_ti_show_kb = TextInput.show_keyboard

    def _patched_ti_init(self, **kwargs):
        kwargs['keyboard_suggestions'] = False
        if kwargs.get('input_type', 'null') == 'text':
            kwargs['input_type'] = 'null'
        _orig_ti_init(self, **kwargs)
        self.keyboard_suggestions = False
        if getattr(self, 'input_type', 'null') == 'text':
            self.input_type = 'null'

    def _patched_ti_show_kb(self, *args, **kwargs):
        self.keyboard_suggestions = False
        if getattr(self, 'input_type', 'null') == 'text':
            self.input_type = 'null'
        return _orig_ti_show_kb(self, *args, **kwargs)

    TextInput.__init__ = _patched_ti_init
    TextInput.show_keyboard = _patched_ti_show_kb

DEFAULT_BG_COLOR = (0, 0.12, 0.25, 1)
Window.clearcolor = DEFAULT_BG_COLOR


# ================================================================
#  EMBEDDED DEFAULTS & MODULAR TEMPLATES (auto-created on launch)
# ================================================================
DEFAULT_SETTINGS = {
    "version": 4,
    "theme": "navy",
    "first_run": True,
    "last_profile": None,
    "profiles": {},
}

PERMISSION_MODULE_VERSION = "# PERMISSION_MODULE_VERSION: 3"

PERMISSION_MODULE_CODE = r'''# PERMISSION_MODULE_VERSION: 3
"""
permission.py -- Optional on-demand permissions helper for sub-apps that need
Bluetooth, WiFi, Camera, Location, or Storage. Not forced on Runner startup.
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
#  UI.py CODE (Fixed Non-Scrollable 6-Column Invisible Grid)
# ================================================================
UI_MODULE_VERSION = "# UI_MODULE_VERSION: 4"

UI_MODULE_CODE = r'''# UI_MODULE_VERSION: 4
"""
UI.py -- Main Home Screen with FIXED (Non-Scrollable) 6-Column Invisible Grid.
Every extension (setting.py, edit_ui.py, custom tools, and profile cards)
supports full row, col (0-5), rowspan (1+), and colspan (1-6).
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


COLS = 6
ROW_HEIGHT = dp(64)   # Base height of 1 grid row (same as Settings button)
PAD = dp(12)
GAP = dp(8)


def load_extensions(extensions_dir):
    """Freshly load all .py extensions from extensions/ folder."""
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
    """Convert (row, col, rowspan, colspan) on the 6-column grid into (x, y, w, h)."""
    col = max(0, min(COLS - 1, int(col)))
    colspan = max(1, min(COLS - col, int(colspan)))
    row = max(0, int(row))
    rowspan = max(1, int(rowspan))

    usable_w = max(dp(60), area_width - (PAD * 2))
    col_w = (usable_w - (COLS - 1) * GAP) / float(COLS)

    w = colspan * col_w + (colspan - 1) * GAP
    h = rowspan * ROW_HEIGHT + (rowspan - 1) * GAP
    x = PAD + col * (col_w + GAP)
    y = area_height - PAD - (row + rowspan) * ROW_HEIGHT - (row + rowspan - 1) * GAP
    return x, y, w, h


def _update_grid_overlay(overlay_group, width, height, total_rows, show_lines=False):
    """Draw faint 6-column grid lines across the fixed screen when Edit UI is ON."""
    overlay_group.clear()
    if not show_lines or width <= 0 or height <= 0:
        return
    overlay_group.add(Color(0.39, 1.0, 0.85, 0.18))
    for r in range(total_rows):
        for c in range(COLS):
            gx, gy, gw, gh = calc_cell_rect(width, height, r, c, 1, 1)
            overlay_group.add(Line(rectangle=(gx, gy, gw, gh), width=1))


def render_home(app):
    """Render APK Runner's fixed non-scrollable 6-column invisible grid screen."""
    app.current_screen = 'home'
    Window.clearcolor = (0, 0.12, 0.25, 1)
    try:
        Window.softinput_mode = ''
    except Exception:
        pass

    app._sync_profiles()
    app.root_layout.clear_widgets()

    exts = load_extensions(app.extensions_dir)

    grid_items = []
    has_non_core_item = False

    for fname, fpath, mod in exts:
        if getattr(mod, 'ENABLED', True) is False:
            continue
        if not hasattr(mod, 'build_widget'):
            continue
        if not app.show_hidden and getattr(mod, 'VISIBLE', True) is False:
            continue

        grid = dict(getattr(mod, 'GRID', {}) or {})
        try:
            widget = mod.build_widget(app)
            if widget is None:
                continue
            widget.size_hint = (None, None)
            grid_items.append((widget, grid))
            if fname not in ('setting.py', 'edit_ui.py'):
                has_non_core_item = True
        except Exception as e:
            print(f"[UI] Extension '{fname}' build error: {e}")
            traceback.print_exc()

    grid_canvas = RelativeLayout(size_hint=(1, 1))
    grid_overlay = InstructionGroup()
    grid_canvas.canvas.before.add(grid_overlay)

    title_txt = "EDIT UI" if app.edit_ui_mode else "APK Runner"
    lbl_title = Label(
        text=title_txt,
        font_size='17sp' if app.edit_ui_mode else '19sp',
        bold=True,
        color=(0.39, 1.0, 0.85, 1) if app.edit_ui_mode else (1, 1, 1, 1),
        halign='left',
        valign='middle',
        size_hint=(None, None),
    )
    lbl_title.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
    grid_canvas.add_widget(lbl_title)

    for w, _ in grid_items:
        grid_canvas.add_widget(w)

    empty_lbl = None
    if not has_non_core_item:
        empty_lbl = Label(
            text="No Profiles Installed.\nTap Settings -> + Import Profile.",
            halign='center',
            valign='middle',
            size_hint=(None, None),
        )
        empty_lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        grid_canvas.add_widget(empty_lbl)

    def _layout_grid(*a):
        bw_total = grid_canvas.width or Window.width
        bh_total = grid_canvas.height or Window.height

        usable_h = max(ROW_HEIGHT, bh_total - (PAD * 2))
        total_rows = max(4, int((usable_h + GAP) // (ROW_HEIGHT + GAP)))

        _update_grid_overlay(
            grid_overlay, bw_total, bh_total, total_rows, show_lines=app.edit_ui_mode
        )

        tx, ty, tw, th = calc_cell_rect(bw_total, bh_total, row=0, col=0, rowspan=1, colspan=2)
        lbl_title.size = (tw, th)
        lbl_title.pos = (tx, ty)

        for widget, grid in grid_items:
            cx, cy, cw, ch = calc_cell_rect(
                bw_total,
                bh_total,
                row=grid.get('row', 1),
                col=grid.get('col', 0),
                rowspan=grid.get('rowspan', 1),
                colspan=grid.get('colspan', 3),
            )
            widget.size = (cw, ch)
            widget.pos = (cx, cy)

        if empty_lbl is not None:
            ex, ey, ew, eh = calc_cell_rect(bw_total, bh_total, row=2, col=0, rowspan=2, colspan=6)
            empty_lbl.size = (ew, eh)
            empty_lbl.pos = (ex, ey)

    grid_canvas.bind(size=_layout_grid)
    app.root_layout.add_widget(grid_canvas)
    Clock.schedule_once(lambda dt: _layout_grid(), 0)
'''


# ================================================================
#  extensions/setting.py (v4: Backspace-fixed Editor + Optional Perms)
# ================================================================
SETTING_EXT_VERSION = "# EXT_SETTING_VERSION: 4"

SETTING_EXT_CODE = r'''# EXT_SETTING_VERSION: 4
"""
extensions/setting.py -- Settings button & screen (Import, Add Extension, Remove, Optional Perms).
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
    "col": 4,
    "rowspan": 1,
    "colspan": 2,
}


NEW_EXTENSION_TEMPLATE = """# Custom APK Runner Extension
from kivy.metrics import dp

ENABLED = True
GRID = {
    "row": 1,         # Row 0 is top bar; cards start from Row 1
    "col": 0,         # 0 to 5
    "rowspan": 2,     # Height in rows (1, 2, 3...)
    "colspan": 3,     # Width in columns (1 to 6)
}

def build_widget(app):
    btn = app.make_button(
        text="My Tool",
        font_size='16sp',
        bold=True,
        bg_color=(0.15, 0.55, 0.75, 1),
        radius=dp(12),
    )
    btn.bind(on_release=lambda *a: app._msg("My Tool", "Extension working!"))
    return btn
"""


def build_widget(app):
    btn = app.make_button(
        text="Settings",
        font_size='16sp',
        bold=True,
        bg_color=(0.1, 0.65, 0.95, 1),
        radius=dp(14),
    )
    btn.bind(on_release=lambda *a: open_settings_screen(app))
    return btn


def open_settings_screen(app):
    app.current_screen = 'settings'
    Window.clearcolor = (0, 0.12, 0.25, 1)
    app.root_layout.clear_widgets()

    scroll = ScrollView()
    box = BoxLayout(
        orientation='vertical',
        padding=dp(18),
        spacing=dp(14),
        size_hint_y=None,
    )
    box.bind(minimum_height=box.setter('height'))

    h_title = Label(
        text="Settings",
        font_size='24sp',
        bold=True,
        size_hint_y=None,
        height=dp(50),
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
        height=dp(64),
        bg_color=(0.1, 0.65, 0.95, 1),
        radius=dp(16),
    )
    b_import.bind(on_release=app._pick_file)
    box.add_widget(b_import)

    b_add_ext = app.make_button(
        text="+ Add Extension (.py Code)",
        font_size='17sp',
        bold=True,
        size_hint_y=None,
        height=dp(64),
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
        height=dp(64),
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
        height=dp(64),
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
        font_size='16sp',
        bold=True,
        size_hint_y=None,
        height=dp(58),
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
        height=dp(56),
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
        height=dp(56),
        bg_color=(0.24, 0.34, 0.48, 1),
        radius=dp(16),
    )
    b_hw_perm.bind(on_release=lambda *a: app.permission.request_all())
    box.add_widget(b_hw_perm)

    scroll.add_widget(box)
    app.root_layout.add_widget(scroll)


def open_add_extension_popup(app, edit_filename=None, initial_code=None):
    """Popup to write or paste Python extension code with Android Backspace fix."""
    content = BoxLayout(orientation='vertical', padding=dp(10), spacing=dp(8))

    lbl_fn = Label(
        text="Extension File Name (e.g. custom_btn.py):",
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
        input_type='null',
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
        input_type='null',
        font_size='13sp',
    )
    active_ti[0] = ti_code
    ti_fname.bind(focus=lambda inst, val: active_ti.__setitem__(0, inst) if val else None)
    ti_code.bind(focus=lambda inst, val: active_ti.__setitem__(0, inst) if val else None)
    content.add_widget(ti_code)

    popup = Popup(
        title="Edit Extension" if edit_filename else "Add Extension (.py)",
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
        text="Save Extension",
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
            app._msg("Error", "Please enter an extension file name.")
            return
        if not raw_name.endswith('.py'):
            raw_name += '.py'
        safe_fn = "".join(
            c if (c.isalnum() or c in '._-') else '_' for c in raw_name
        )
        if safe_fn in ('setting.py', 'edit_ui.py') and not edit_filename:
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
            target_path = os.path.join(app.extensions_dir, safe_fn)
            try:
                with open(target_path, 'w', encoding='utf-8') as f:
                    f.write(code_txt)
            except Exception as e:
                saving[0] = False
                app._msg("Save Failed", str(e))
                return

            if safe_fn.startswith('card_'):
                app.sync_card_from_extension(safe_fn)

            popup.dismiss()
            app.show_home()
            app._msg("Extension Saved", f"'{safe_fn}' updated on UI!")

        Clock.schedule_once(_finish, 0.06)

    b_save.bind(on_release=_save_ext)
    btn_row.add_widget(b_save)
    content.add_widget(btn_row)
    popup.open()


def open_manage_extensions(app):
    """List extensions in extensions/ folder to edit code or delete custom ones."""
    app.current_screen = 'ext_manager'
    Window.clearcolor = (0, 0.12, 0.25, 1)
    app.root_layout.clear_widgets()

    box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
    h_title = Label(
        text="Manage Extensions",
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

        is_protected = fname in ('setting.py', 'edit_ui.py') or fname.startswith('card_')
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
#  extensions/edit_ui.py (v4: Backspace-fixed Name Input + Grid Size)
# ================================================================
EDIT_UI_EXT_VERSION = "# EXT_EDIT_UI_VERSION: 4"

EDIT_UI_EXT_CODE = r'''# EXT_EDIT_UI_VERSION: 4
"""
extensions/edit_ui.py -- Edit UI button & Card Size/Position/Code editor.
"""

import os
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
    "col": 2,
    "rowspan": 1,
    "colspan": 2,
}


def build_widget(app):
    is_editing = bool(getattr(app, 'edit_ui_mode', False))
    btn = app.make_button(
        text="Done UI" if is_editing else "Edit UI",
        font_size='15sp',
        bold=True,
        color=(0, 0, 0, 1) if is_editing else (1, 1, 1, 1),
        bg_color=(0.39, 1.0, 0.85, 1) if is_editing else (0.25, 0.35, 0.55, 1),
        radius=dp(14),
    )
    def _toggle_edit(*a):
        app.edit_ui_mode = not getattr(app, 'edit_ui_mode', False)
        app.show_home()
    btn.bind(on_release=_toggle_edit)
    return btn


def open_card_editor(app, pname):
    """Edit profile card name, size (colspan x rowspan), grid position & code."""
    app.current_screen = 'edit_card'
    Window.clearcolor = (0, 0.12, 0.25, 1)

    cfg = dict(app.settings['profiles'].get(pname, {}))
    grid = dict(cfg.get('grid', {"row": 1, "col": 0, "rowspan": 1, "colspan": 3}))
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
        text=f"Ext: {card_ext_file}  |  Entry: {cur_entry}",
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
        input_type='null',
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
        text="6-Column Grid Position & Card Size:",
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

    r_row, st_row, _ = make_stepper("Row (0+):", grid.get('row', 1), 0, 20)
    box.add_widget(r_row)

    cs_holder = [None, None]

    def _on_col_changed(new_col):
        max_w = 6 - new_col
        if cs_holder[0] is not None and cs_holder[0][0] > max_w:
            cs_holder[0][0] = max_w
            cs_holder[1].text = str(max_w)

    r_col, st_col, _ = make_stepper(
        "Start Column (0 - 5):", grid.get('col', 0), 0, 5, on_change=_on_col_changed
    )
    box.add_widget(r_col)

    def _on_width_changed(new_w):
        max_w = 6 - st_col[0]
        if new_w > max_w:
            cs_holder[0][0] = max_w
            cs_holder[1].text = str(max_w)

    r_cs, st_cs, lbl_cs = make_stepper(
        "Width Columns (1 - 6):", grid.get('colspan', 3), 1, 6, on_change=_on_width_changed
    )
    cs_holder[0] = st_cs
    cs_holder[1] = lbl_cs
    _on_col_changed(st_col[0])
    box.add_widget(r_cs)

    r_rs, st_rs, _ = make_stepper("Height Rows (1 - 6):", grid.get('rowspan', 1), 1, 6)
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
        col_v = max(0, min(5, st_col[0]))
        cs_v = max(1, min(6 - col_v, st_cs[0]))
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
        self.text_size = (max(1, self.width - dp(10)), max(1, self.height - dp(4)))

    def set_bg_color(self, rgba):
        self._c.rgba = rgba


# ================================================================
#  Runner App (Pure Universal Sub-App Container + Extension Host)
# ================================================================
class RunnerApp(App):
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

        self.root_layout = BoxLayout(orientation='vertical')
        self.show_home()
        return self.root_layout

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
    #  PROFILE CARD EXTENSION GENERATOR (Smart 6-Col Slot Placement)
    # ================================================================
    def _next_available_slot(self, colspan=3, rowspan=1):
        occupied = set()
        for cfg in self.settings['profiles'].values():
            g = cfg.get('grid', {})
            r0 = int(g.get('row', 1))
            c0 = int(g.get('col', 0))
            rs = max(1, int(g.get('rowspan', 1)))
            cs = max(1, int(g.get('colspan', 3)))
            for rr in range(r0, r0 + rs):
                for cc in range(c0, min(6, c0 + cs)):
                    occupied.add((rr, cc))

        for r in range(1, 30):
            for c in range(0, 6 - colspan + 1, colspan):
                free = True
                for rr in range(r, r + rowspan):
                    for cc in range(c, c + colspan):
                        if (rr, cc) in occupied:
                            free = False
                            break
                    if not free:
                        break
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
            mod = self.get_extension_module(fname[:-3])
            cfg = self.settings['profiles'][pname]
            g = getattr(mod, 'GRID', None)
            if isinstance(g, dict):
                col = max(0, min(5, int(g.get('col', 0))))
                cs = max(1, min(6 - col, int(g.get('colspan', 3))))
                cfg['grid'] = {
                    "row": max(0, int(g.get('row', 1))),
                    "col": col,
                    "rowspan": max(1, int(g.get('rowspan', 1))),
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
        card_path = os.path.join(self.extensions_dir, f"card_{pname}.py")
        g = cfg.get('grid', {"row": 1, "col": 0, "rowspan": 1, "colspan": 3})
        disp = cfg.get('display_name', pname)
        vis = bool(cfg.get('visible', True))
        pin = bool(cfg.get('pinned', False))
        bg = bool(cfg.get('background', False))
        entry = cfg.get('entry_file', 'main.py')

        row_v = max(0, int(g.get('row', 1)))
        col_v = max(0, min(5, int(g.get('col', 0))))
        rs_v = max(1, int(g.get('rowspan', 1)))
        cs_v = max(1, min(6 - col_v, int(g.get('colspan', 3))))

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
            f"R{{GRID['row']}} C{{GRID['col']}}  |  {{GRID['colspan']}}x{{GRID['rowspan']}}"
        )
        bg_col = (0.14, 0.52, 0.58, 1)
    else:
        text = f"{{prefix}}{{DISPLAY_NAME}}"
        bg_col = (0.15, 0.4, 0.65, 1) if VISIBLE else (0.25, 0.3, 0.38, 1)

    btn = app.make_button(
        text=text,
        font_size='15sp',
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
    #  LIFECYCLE & ANDROID SYSTEM BACK NAVIGATION
    # ================================================================
    def on_pause(self):
        if self.current_sub_app and hasattr(self.current_sub_app, 'on_pause'):
            try:
                self.current_sub_app.on_pause()
            except Exception:
                pass
        return True

    def on_resume(self):
        if self.current_sub_app and hasattr(self.current_sub_app, 'on_resume'):
            try:
                self.current_sub_app.on_resume()
            except Exception:
                pass
        elif self.current_screen == 'settings':
            Clock.schedule_once(
                lambda dt: self.get_extension_module("setting").open_settings_screen(self),
                0.1,
            )

    def on_stop(self):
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
        if self.current_screen in ('settings', 'edit_card'):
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

        if self.settings.get('version', 0) < 4:
            for pname, cfg in self.settings['profiles'].items():
                g = cfg.get('grid')
                if isinstance(g, dict):
                    if g.get('zone') == 'body':
                        g['row'] = int(g.get('row', 0)) + 1
                    g.pop('zone', None)
                    self._write_card_extension(pname, cfg)
            self.settings['version'] = 4
            changed = True

        for new in sorted(on_disk - registered):
            max_order = max(
                [p.get('order', 0) for p in self.settings['profiles'].values()],
                default=-1
            )
            p_root = self._locate_root(os.path.join(self.profiles_dir, new))
            entry = self._find_entry_file(p_root, pname=new)
            slot = self._next_available_slot(colspan=3, rowspan=1)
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
                cfg['grid'] = self._next_available_slot(colspan=3, rowspan=1)
                changed = True
            card_ext = os.path.join(self.extensions_dir, f"card_{pname}.py")
            if not os.path.exists(card_ext):
                self._write_card_extension(pname, cfg)

        if changed:
            self.save_settings()

    # ================================================================
    #  HOME SCREEN (Delegated to UI.py)
    # ================================================================
    def show_home(self, *args):
        ui_mod = self._load_ui_module()
        ui_mod.render_home(self)

    # ================================================================
    #  REMOVE PROFILES SCREEN (Called from extensions/setting.py)
    # ================================================================
    def show_remove_profiles(self, *args):
        self._sync_profiles()
        self.current_screen = 'remove'
        Window.clearcolor = DEFAULT_BG_COLOR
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
    #  IMPORT FLOW (Creates unique profile + card_<name>.py extension)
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
                        lambda dt, u=uri: self._import_uri(u), 0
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
        """CRITICAL: Clear Kivy's ProxyApp._obj so KV 'app' always resolves to current App."""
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
        """Capture clean Kivy Builder/Parser/Factory state ONCE before any profile runs."""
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
        """Wipe EVERY Kivy KV match cache (_match_cache, _match_name_cache, kv.lang)."""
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
        """Restore Kivy Builder, Parser, ProxyApp, and Factory to clean pre-profile state."""
        self._reset_proxy_app()

        if not self._baseline_taken:
            self._clear_kv_lang_cache()
            return

        # 1. Unload any KV files loaded after baseline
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

        # 2. Restore exact clean Builder.files, rules, rulectx, templates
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

        # 3. Restore kv_parser.global_idmap (clears #:import / #:set) & reset ProxyApp._obj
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

        # 4. Wipe ALL KV match caches (including _match_name_cache)
        self._clear_kv_lang_cache()

        # 5. Deep-restore Factory.classes & delete cached Factory.<Widget> attributes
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
            # Force KV's ProxyApp to bind to this exact new sub_app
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
        Window.clearcolor = DEFAULT_BG_COLOR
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
        Window.clearcolor = DEFAULT_BG_COLOR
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
