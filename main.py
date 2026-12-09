from kivy.config import Config
Config.set('kivy', 'exit_on_escape', '0')

import os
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

DEFAULT_BG_COLOR = (0, 0.12, 0.25, 1)
Window.clearcolor = DEFAULT_BG_COLOR


# ================================================================
#  EMBEDDED DEFAULTS (auto-created in APK data folder on launch)
# ================================================================
DEFAULT_SETTINGS = {
    "version": 2,
    "theme": "navy",
    "first_run": True,
    "last_profile": None,
    "profiles": {},
}

PERMISSION_MODULE_VERSION = "# PERMISSION_MODULE_VERSION: 3"

PERMISSION_MODULE_CODE = r'''# PERMISSION_MODULE_VERSION: 3
"""
permission.py -- APK Runner's single source of truth for ALL permissions.
Auto-created by main.py inside user_data_dir so runner & sub-apps can import it.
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
    """Check Android 11+ (API 30+) MANAGE_EXTERNAL_STORAGE status."""
    if platform != 'android':
        return True
    sdk = _sdk_int()
    if sdk < 30:
        return has('WRITE_EXTERNAL_STORAGE')
    try:
        Environment = autoclass('android.os.Environment')
        return bool(Environment.isExternalStorageManager())
    except Exception as e:
        print(f"[permission] isExternalStorageManager check failed: {e}")
        return False


def request_all_files_access():
    """Open Android System Settings page to grant All Files Access."""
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
#  Round-corner button
# ================================================================
class RoundButton(ButtonBehavior, Label):
    def __init__(self, bg_color=(0.1, 0.65, 0.95, 1), radius=14, **kw):
        super().__init__(**kw)
        with self.canvas.before:
            self._c = Color(*bg_color)
            self._r = RoundedRectangle(pos=self.pos, size=self.size,
                                       radius=[radius])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *a):
        self._r.pos = self.pos
        self._r.size = self.size

    def set_bg_color(self, rgba):
        self._c.rgba = rgba


# ================================================================
#  Runner App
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

    def build(self):
        # ---- Ensure APK data folder & profiles folder exist ----
        os.makedirs(self.user_data_dir, exist_ok=True)
        self.profiles_dir = os.path.join(self.user_data_dir, "profiles")
        os.makedirs(self.profiles_dir, exist_ok=True)
        self.setting_file = os.path.join(self.user_data_dir, "setting.json")

        # ---- Auto-create permission.py in APK folder & load it ----
        self.permission = self._ensure_permission_module()

        # ---- Auto-create / load setting.json ----
        self.settings = self._load_settings()

        self.original_cwd = os.getcwd()
        self.current_sub_app = None
        self.current_screen = 'home'
        self._active_profile_root = None
        self._handling_crash = False
        self.show_hidden = False
        self._picking_file = False

        # Snapshots for complete profile cache cleanup
        self._clock_events_before = set()
        self._builder_files_before = set()
        self._builder_rules_before = []
        self._builder_templates_before = {}
        self._factory_classes_before = {}
        self._window_observers_before = {}
        self._softinput_before = ''

        # ---- Install crash guard & System Back handler ----
        self._exc_handler = _RunnerExceptionHandler(self)
        ExceptionManager.add_handler(self._exc_handler)
        Window.bind(on_keyboard=self._on_keyboard)

        # ---- Request runtime permissions + All Files Access prompt ----
        def _on_perm_result(perms, grants):
            if self.settings.get('first_run'):
                print("[runner] Granted:", self.permission.check_all())
                self.settings['first_run'] = False
                self.save_settings()
            if not self.permission.has_all_files_access():
                Clock.schedule_once(lambda dt: self._prompt_all_files_access(), 0.3)

        self.permission.request_all(callback=_on_perm_result)

        self.root_layout = BoxLayout(orientation='vertical')
        self.show_home()
        return self.root_layout

    def _prompt_all_files_access(self):
        if self.permission.has_all_files_access():
            return
        self._msg(
            "All Files Access",
            "Storage ma badhi files access karva mate 'All files access' ON karo.",
            [
                ("Later", None),
                ("Allow Now", lambda: self.permission.request_all_files_access()),
            ]
        )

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

    def _dismiss_focused_input(self):
        found = False
        try:
            for w in self.root_layout.walk(restrict=True):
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
            # Refresh All Files Access status when returning from Android Settings
            Clock.schedule_once(lambda dt: self.show_settings(), 0.1)

    def on_stop(self):
        if self._active_profile_root or self.current_sub_app:
            self._cleanup_profile(self._active_profile_root)

    def _on_keyboard(self, window, key, scancode=None,
                     codepoint=None, modifier=None):
        # 27 = Android System Back button / Back gesture / Esc
        if key != 27:
            return False

        # 1. If a profile is running -> complete close + full cache clear -> Home
        if self.current_screen == 'profile':
            self.stop_profile(self._active_profile_root)
            return True

        # 2. If crash traceback screen is open -> Home
        if self.current_screen == 'error':
            self.stop_profile(self._active_profile_root)
            return True

        # 3. If keyboard is open in TextInput, unfocus first
        if self._dismiss_focused_input():
            return True

        # 4. If any RunnerApp popup is open -> dismiss if allowed
        for child in list(Window.children):
            if isinstance(child, ModalView):
                if getattr(child, 'auto_dismiss', True):
                    child.dismiss()
                return True

        # 5. RunnerApp screen navigation via System Back
        if self.current_screen == 'remove':
            self.show_settings()
            return True
        if self.current_screen in ('settings', 'options'):
            self.show_home()
            return True

        # 6. On Home screen -> exit APK Runner cleanly
        if self.current_screen == 'home':
            self.stop()
            return True

        return False

    # ================================================================
    #  PERMISSION MODULE AUTO-CREATOR
    # ================================================================
    def _ensure_permission_module(self):
        perm_path = os.path.join(self.user_data_dir, "permission.py")
        need_write = True

        if os.path.exists(perm_path):
            try:
                with open(perm_path, 'r', encoding='utf-8') as f:
                    first_line = f.readline().strip()
                if first_line == PERMISSION_MODULE_VERSION:
                    need_write = False
            except Exception:
                need_write = True

        if need_write:
            try:
                with open(perm_path, 'w', encoding='utf-8') as f:
                    f.write(PERMISSION_MODULE_CODE)
            except Exception as e:
                print(f"[permission] write failed: {e}")

        if self.user_data_dir not in sys.path:
            sys.path.insert(0, self.user_data_dir)

        spec = importlib.util.spec_from_file_location("permission", perm_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["permission"] = mod
        spec.loader.exec_module(mod)
        return mod

    # ================================================================
    #  SETTINGS STORAGE (auto-creates setting.json on first run)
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
                [p.get('order', 0)
                 for p in self.settings['profiles'].values()],
                default=-1
            )
            p_root = self._locate_root(os.path.join(self.profiles_dir, new))
            entry = self._find_entry_file(p_root, pname=new)
            self.settings['profiles'][new] = {
                "display_name": new.replace('_', ' ').title(),
                "entry_file": entry,
                "order": max_order + 1,
                "visible": True,
                "pinned": False,
                "background": False,
                "last_run": None,
                "added_at": datetime.datetime.now().isoformat(),
            }
            changed = True

        for gone in registered - on_disk:
            del self.settings['profiles'][gone]
            changed = True

        for pname, cfg in self.settings['profiles'].items():
            if not cfg.get('entry_file'):
                p_root = self._locate_root(
                    os.path.join(self.profiles_dir, pname)
                )
                entry = self._find_entry_file(p_root, cfg=cfg, pname=pname)
                if entry:
                    cfg['entry_file'] = entry
                    changed = True

        if changed:
            self.save_settings()

    # ================================================================
    #  HOME SCREEN
    # ================================================================
    def show_home(self, *args):
        self.current_screen = 'home'
        Window.clearcolor = DEFAULT_BG_COLOR
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))

        self._sync_profiles()

        hidden_count = sum(
            1 for cfg in self.settings['profiles'].values()
            if not cfg.get('visible', True)
        )

        # ---- Header (4x larger Settings button) ----
        header = BoxLayout(size_hint_y=None, height=dp(72), spacing=dp(10))
        title = Label(text="APK Runner", font_size='22sp', bold=True,
                      halign='left', valign='middle')
        title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                             (l.width, l.height)))
        header.add_widget(title)

        if hidden_count > 0 or self.show_hidden:
            hid_text = "Hide" if self.show_hidden else f"Hidden ({hidden_count})"
            btn_hid = RoundButton(
                text=hid_text, font_size='13sp', bold=True,
                size_hint=(None, None), size=(dp(90), dp(46)),
                pos_hint={'center_y': 0.5},
                bg_color=(0.3, 0.35, 0.5, 1), radius=dp(14)
            )
            btn_hid.bind(on_release=self._toggle_hidden)
            header.add_widget(btn_hid)

        btn_settings = RoundButton(
            text="Settings", font_size='18sp', bold=True,
            size_hint=(None, None), size=(dp(150), dp(64)),
            pos_hint={'center_y': 0.5},
            bg_color=(0.1, 0.65, 0.95, 1), radius=dp(16)
        )
        btn_settings.bind(on_release=self.show_settings)
        header.add_widget(btn_settings)
        box.add_widget(header)

        # ---- Profiles list (pinned first, then order) ----
        items = [
            (name, cfg)
            for name, cfg in self.settings['profiles'].items()
            if self.show_hidden or cfg.get('visible', True)
        ]
        items.sort(key=lambda x: (
            not x[1].get('pinned', False),
            x[1].get('order', 999)
        ))

        scroll = ScrollView()
        lst = BoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None)
        lst.bind(minimum_height=lst.setter('height'))

        if not items:
            empty = Label(
                text="No Profiles Installed.\nOpen Settings to Import.",
                halign='center', valign='middle',
                size_hint_y=None, height=dp(140)
            )
            empty.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                  (l.width, l.height)))
            lst.add_widget(empty)
        else:
            for pname, cfg in items:
                p_path = os.path.join(self.profiles_dir, pname)
                row = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(8))

                prefix = ""
                if cfg.get('pinned'):
                    prefix += "[PIN] "
                if cfg.get('background'):
                    prefix += "[BG] "
                if not cfg.get('visible', True):
                    prefix += "[HIDDEN] "

                label_text = f"{prefix}{cfg.get('display_name', pname)}"
                run_bg = (
                    (0.15, 0.4, 0.65, 1)
                    if cfg.get('visible', True)
                    else (0.25, 0.3, 0.38, 1)
                )

                b_run = RoundButton(text=label_text, font_size='16sp',
                                    bg_color=run_bg, radius=dp(12))
                b_run.bind(on_release=lambda i, p=p_path: self.run_profile(p))
                row.add_widget(b_run)

                b_opts = RoundButton(
                    text="Opt", font_size='14sp', bold=True,
                    size_hint=(None, None), size=(dp(60), dp(46)),
                    pos_hint={'center_y': 0.5},
                    bg_color=(0.3, 0.35, 0.5, 1), radius=dp(12)
                )
                b_opts.bind(on_release=lambda i, n=pname:
                            self._profile_options(n))
                row.add_widget(b_opts)

                lst.add_widget(row)

        scroll.add_widget(lst)
        box.add_widget(scroll)
        self.root_layout.add_widget(box)

    def _toggle_hidden(self, *args):
        self.show_hidden = not self.show_hidden
        self.show_home()

    # ================================================================
    #  SETTINGS SCREEN (Import + Remove + All Files Access)
    # ================================================================
    def show_settings(self, *args):
        self.current_screen = 'settings'
        Window.clearcolor = DEFAULT_BG_COLOR
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(16))

        h_title = Label(
            text="Settings", font_size='24sp', bold=True,
            size_hint_y=None, height=dp(52),
            halign='left', valign='middle'
        )
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        box.add_widget(h_title)

        b_import = RoundButton(
            text="+ Import Profile (.zip / .py)",
            font_size='18sp', bold=True,
            size_hint_y=None, height=dp(68),
            bg_color=(0.1, 0.65, 0.95, 1), radius=dp(16)
        )
        b_import.bind(on_release=self._pick_file)
        box.add_widget(b_import)

        b_remove = RoundButton(
            text="Remove Profile",
            font_size='18sp', bold=True,
            size_hint_y=None, height=dp(68),
            bg_color=(0.82, 0.22, 0.22, 1), radius=dp(16)
        )
        b_remove.bind(on_release=self.show_remove_profiles)
        box.add_widget(b_remove)

        has_all = self.permission.has_all_files_access()
        perm_txt = (
            "All Files Access: GRANTED"
            if has_all else
            "All Files Access: TAP TO ALLOW"
        )
        perm_bg = (0.15, 0.6, 0.3, 1) if has_all else (0.85, 0.5, 0.1, 1)
        b_perm = RoundButton(
            text=perm_txt,
            font_size='16sp', bold=True,
            size_hint_y=None, height=dp(62),
            bg_color=perm_bg, radius=dp(16)
        )
        b_perm.bind(on_release=lambda *a: self.permission.request_all_files_access())
        box.add_widget(b_perm)

        box.add_widget(Label())
        self.root_layout.add_widget(box)

    # ================================================================
    #  REMOVE PROFILES SCREEN (System Back returns to Settings)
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
            if pname in self.settings['profiles']:
                del self.settings['profiles'][pname]
            if self.settings.get('last_profile') == pname:
                self.settings['last_profile'] = None
        self.save_settings()
        self.show_remove_profiles()

    # ================================================================
    #  PROFILE OPTIONS (Repeatable Rename: Folder + entry .py)
    # ================================================================
    def _profile_options(self, pname):
        self.current_screen = 'options'
        cfg = dict(self.settings['profiles'].get(pname, {}))
        p_dir = os.path.join(self.profiles_dir, pname)
        p_root = self._locate_root(p_dir)
        cur_entry = self._find_entry_file(p_root, cfg=cfg, pname=pname) or "main.py"

        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(12))

        h_title = Label(
            text="Profile Options", font_size='22sp', bold=True,
            size_hint_y=None, height=dp(44),
            halign='left', valign='middle'
        )
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        box.add_widget(h_title)

        lbl_info = Label(
            text=f"Folder: {pname}   |   File: {cur_entry}",
            font_size='12sp', color=(0.65, 0.85, 0.95, 1),
            size_hint_y=None, height=dp(24),
            halign='left', valign='middle'
        )
        lbl_info.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                 (l.width, l.height)))
        box.add_widget(lbl_info)

        lbl_name = Label(text="Display Name", size_hint_y=None, height=dp(26),
                         halign='left', valign='middle')
        lbl_name.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                 (l.width, l.height)))
        box.add_widget(lbl_name)

        # Input row with quick Clear button so user can type fresh name easily
        name_row = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(8))
        ti_name = TextInput(
            text=cfg.get('display_name', pname),
            multiline=False,
            write_tab=False,
            font_size='16sp',
            padding=[dp(12), dp(12), dp(12), dp(12)],
        )
        ti_name.bind(on_text_validate=lambda *a: setattr(ti_name, 'focus', False))
        name_row.add_widget(ti_name)

        b_clear = RoundButton(
            text="X", font_size='16sp', bold=True,
            size_hint=(None, None), size=(dp(48), dp(50)),
            bg_color=(0.45, 0.3, 0.35, 1), radius=dp(12)
        )
        b_clear.bind(on_release=lambda *a: (
            setattr(ti_name, 'text', ''),
            setattr(ti_name, 'focus', True)
        ))
        name_row.add_widget(b_clear)
        box.add_widget(name_row)

        def make_toggle(label_txt, key, default=False):
            row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(10))
            lbl = Label(text=label_txt, halign='left', valign='middle')
            lbl.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
            row.add_widget(lbl)
            sw = Switch(active=cfg.get(key, default))
            sw.size_hint_x = None
            sw.width = dp(80)
            row.add_widget(sw)
            return row, sw

        row_vis, sw_vis = make_toggle("Visible on Home", 'visible', True)
        box.add_widget(row_vis)

        row_pin, sw_pin = make_toggle("Pin to Top", 'pinned', False)
        box.add_widget(row_pin)

        row_bg, sw_bg = make_toggle("Run in Background", 'background', False)
        box.add_widget(row_bg)

        saving_flag = [False]

        def _commit_save(captured_text, vis_val, pin_val, bg_val):
            old_display = cfg.get('display_name', pname)
            new_display = (captured_text or "").strip() or old_display
            target_pname = pname

            cfg['display_name'] = new_display
            cfg['visible'] = vis_val
            cfg['pinned'] = pin_val
            cfg['background'] = bg_val

            safe_new = self._sanitize_name(new_display)
            if safe_new and (new_display != old_display or safe_new != pname):
                new_pname = self._unique_profile_name(
                    safe_new, exclude=pname
                )
                old_dir = os.path.join(self.profiles_dir, pname)
                new_dir = os.path.join(self.profiles_dir, new_pname)

                # 1. Rename profile folder
                if new_pname != pname and os.path.isdir(old_dir):
                    try:
                        os.rename(old_dir, new_dir)
                        target_pname = new_pname
                    except Exception as e:
                        print(f"[rename] folder rename failed: {e}")
                        target_pname = pname
                        new_dir = old_dir
                else:
                    new_dir = old_dir

                # 2. Rename entry .py file to match new display name
                new_root = self._locate_root(new_dir)
                old_entry = self._find_entry_file(
                    new_root, cfg=cfg, pname=pname
                )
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
                            except Exception as e:
                                print(f"[rename] py rename failed: {e}")
                                cfg['entry_file'] = old_entry
                        else:
                            cfg['entry_file'] = old_entry
                    else:
                        cfg['entry_file'] = old_entry

            if target_pname != pname:
                self.settings['profiles'].pop(pname, None)
                if self.settings.get('last_profile') == pname:
                    self.settings['last_profile'] = target_pname

            self.settings['profiles'][target_pname] = cfg
            self.save_settings()
            self.show_home()

        def save(*args):
            if saving_flag[0]:
                return
            saving_flag[0] = True
            captured_text = ti_name.text
            vis_val = sw_vis.active
            pin_val = sw_pin.active
            bg_val = sw_bg.active
            # Unfocus TextInput first so Android IME closes cleanly before widget removal
            ti_name.focus = False
            Clock.schedule_once(
                lambda dt: _commit_save(captured_text, vis_val, pin_val, bg_val),
                0.06
            )

        b_save = RoundButton(text="Save",
                             size_hint_y=None, height=dp(56),
                             font_size='16sp', bold=True,
                             bg_color=(0.15, 0.65, 0.3, 1), radius=dp(14))
        b_save.bind(on_release=save)
        box.add_widget(b_save)

        box.add_widget(Label())
        self.root_layout.add_widget(box)

    # ================================================================
    #  IMPORT FLOW (Never overwrites existing profiles)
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
    #  STATE SNAPSHOT & COMPLETE CACHE CLEANUP HELPERS
    # ================================================================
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

    def _cancel_widget_animations(self, root_widget):
        try:
            for w in root_widget.walk(restrict=True):
                try:
                    Animation.cancel_all(w)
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
    #  RUN PROFILE (Full screen, crash-guarded, clean isolation)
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
        self._builder_files_before = set(Builder.files)
        self._builder_rules_before = list(Builder.rules)
        self._builder_templates_before = dict(Builder.templates)
        self._factory_classes_before = dict(Factory.classes)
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
                for name in dir(mod):
                    obj = getattr(mod, name)
                    if (isinstance(obj, type)
                            and issubclass(obj, App)
                            and obj is not App
                            and obj is not RunnerApp):
                        sub_app = obj()
                        break

            if sub_app is None:
                self._handle_profile_crash(
                    "No Kivy App class found in profile."
                )
                return

            self.current_sub_app = sub_app
            App._running_app = sub_app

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
            if hasattr(self.current_sub_app, 'on_stop'):
                try:
                    self.current_sub_app.on_stop()
                except Exception:
                    pass
            try:
                self.current_sub_app.root = None
            except Exception:
                pass
        self.current_sub_app = None
        App._running_app = self

        self._cancel_widget_animations(self.root_layout)
        for child in list(Window.children):
            if child is not self.root_layout:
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

        if profile_path:
            abs_root = os.path.abspath(profile_path)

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

            for kv_file in list(Builder.files):
                try:
                    if (kv_file not in self._builder_files_before
                            or os.path.abspath(kv_file).startswith(abs_root)):
                        Builder.unload_file(kv_file)
                except Exception:
                    pass

            if os.path.isdir(abs_root):
                for r_dir, _, files in os.walk(abs_root):
                    for fname in files:
                        if fname.endswith('.kv'):
                            try:
                                Builder.unload_file(os.path.join(r_dir, fname))
                            except Exception:
                                pass

            if self._builder_rules_before:
                Builder.rules[:] = self._builder_rules_before
            else:
                Builder.rules.clear()

            if self._builder_templates_before is not None:
                Builder.templates.clear()
                Builder.templates.update(self._builder_templates_before)

            if hasattr(Builder, '_match_cache'):
                Builder._match_cache.clear()

            self._clear_pycache(abs_root)

        if self._factory_classes_before:
            for cls_name in list(Factory.classes.keys()):
                if cls_name not in self._factory_classes_before:
                    try:
                        Factory.unregister(cls_name)
                    except Exception:
                        Factory.classes.pop(cls_name, None)
                elif Factory.classes[cls_name] != self._factory_classes_before[cls_name]:
                    Factory.classes[cls_name] = self._factory_classes_before[cls_name]

        for cat in ('kv.image', 'kv.texture', 'kv.loader', 'kv.atlas'):
            try:
                Cache.remove(cat)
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
