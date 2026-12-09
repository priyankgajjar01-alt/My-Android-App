import os
import sys
import json
import shutil
import zipfile
import datetime
import threading
import traceback
import importlib.util

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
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

Window.clearcolor = (0, 0.12, 0.25, 1)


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

PERMISSION_MODULE_VERSION = "# PERMISSION_MODULE_VERSION: 2"

PERMISSION_MODULE_CODE = r'''# PERMISSION_MODULE_VERSION: 2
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


# INSTALL-TIME permissions (must also be declared in buildozer / p4a build)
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
]

# RUNTIME permissions (requested from user at runtime)
RUNTIME_PERMISSIONS = [
    'ACCESS_FINE_LOCATION',
    'ACCESS_COARSE_LOCATION',
    'CAMERA',
    'RECORD_AUDIO',
    'READ_EXTERNAL_STORAGE',
    'WRITE_EXTERNAL_STORAGE',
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
        elif name in ('POST_NOTIFICATIONS', 'NEARBY_WIFI_DEVICES'):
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


def request_all(callback=None):
    """Request all applicable runtime permissions for this Android version."""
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
    """Example: if permission.has('CAMERA'): ..."""
    if platform != 'android':
        return False
    try:
        return bool(check_permission(_resolve_perm(perm_name)))
    except Exception:
        return False


def check_all():
    """Debug: returns {'CAMERA': True, 'BLUETOOTH_CONNECT': False, ...}"""
    if platform != 'android':
        return {}
    result = {}
    for name in _active_runtime_permissions():
        try:
            result[name] = bool(check_permission(_resolve_perm(name)))
        except Exception:
            result[name] = None
    return result
'''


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
        self.show_hidden = False
        self._picking_file = False

        # ---- Request runtime permissions ----
        def _on_perm_result(perms, grants):
            if self.settings.get('first_run'):
                print("[runner] Granted:", self.permission.check_all())
                self.settings['first_run'] = False
                self.save_settings()

        self.permission.request_all(callback=_on_perm_result)

        self.root_layout = BoxLayout(orientation='vertical')
        self.show_home()
        return self.root_layout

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
        """Folder <-> setting.json auto-sync."""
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
            self.settings['profiles'][new] = {
                "display_name": new.replace('_', ' ').title(),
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

        if changed:
            self.save_settings()

    # ================================================================
    #  HOME SCREEN
    # ================================================================
    def show_home(self, *args):
        Window.clearcolor = (0, 0.12, 0.25, 1)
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
    #  SETTINGS SCREEN (Import + Remove)
    # ================================================================
    def show_settings(self, *args):
        Window.clearcolor = (0, 0.12, 0.25, 1)
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(16))

        # Header
        h = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(10))
        b_back = RoundButton(
            text="< Back", font_size='15sp', bold=True,
            size_hint=(None, None), size=(dp(96), dp(46)),
            pos_hint={'center_y': 0.5},
            bg_color=(0.45, 0.3, 0.3, 1), radius=dp(14)
        )
        b_back.bind(on_release=self.show_home)
        h.add_widget(b_back)

        h_title = Label(text="Settings", font_size='22sp', bold=True,
                        halign='left', valign='middle')
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        h.add_widget(h_title)
        box.add_widget(h)

        # Import Button
        b_import = RoundButton(
            text="+ Import Profile (.zip / .py)",
            font_size='18sp', bold=True,
            size_hint_y=None, height=dp(68),
            bg_color=(0.1, 0.65, 0.95, 1), radius=dp(16)
        )
        b_import.bind(on_release=self._pick_file)
        box.add_widget(b_import)

        # Remove Button
        b_remove = RoundButton(
            text="Remove Profile",
            font_size='18sp', bold=True,
            size_hint_y=None, height=dp(68),
            bg_color=(0.82, 0.22, 0.22, 1), radius=dp(16)
        )
        b_remove.bind(on_release=self.show_remove_profiles)
        box.add_widget(b_remove)

        # Spacer
        box.add_widget(Label())
        self.root_layout.add_widget(box)

    # ================================================================
    #  REMOVE PROFILES SCREEN (Select from loaded list & remove)
    # ================================================================
    def show_remove_profiles(self, *args):
        self._sync_profiles()
        Window.clearcolor = (0, 0.12, 0.25, 1)
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))

        # Header
        h = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(10))
        b_back = RoundButton(
            text="< Back", font_size='15sp', bold=True,
            size_hint=(None, None), size=(dp(96), dp(46)),
            pos_hint={'center_y': 0.5},
            bg_color=(0.45, 0.3, 0.3, 1), radius=dp(14)
        )
        b_back.bind(on_release=self.show_settings)
        h.add_widget(b_back)

        h_title = Label(text="Remove Profiles", font_size='20sp', bold=True,
                        halign='left', valign='middle')
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        h.add_widget(h_title)
        box.add_widget(h)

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
                shutil.rmtree(p_path)
            if pname in self.settings['profiles']:
                del self.settings['profiles'][pname]
            if self.settings.get('last_profile') == pname:
                self.settings['last_profile'] = None
        self.save_settings()
        self.show_remove_profiles()

    # ================================================================
    #  PROFILE OPTIONS (rename / hide / pin / background)
    # ================================================================
    def _profile_options(self, pname):
        cfg = self.settings['profiles'].get(pname, {})
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(14))

        h = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(10))
        b_back = RoundButton(
            text="< Back",
            size_hint=(None, None), size=(dp(96), dp(46)),
            pos_hint={'center_y': 0.5},
            font_size='15sp', bold=True,
            bg_color=(0.45, 0.3, 0.3, 1), radius=dp(14)
        )
        b_back.bind(on_release=self.show_home)
        h.add_widget(b_back)

        h_title = Label(text="Profile Options", font_size='20sp', bold=True,
                        halign='left', valign='middle')
        h_title.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        h.add_widget(h_title)
        box.add_widget(h)

        lbl_name = Label(text="Display Name", size_hint_y=None, height=dp(28),
                         halign='left', valign='middle')
        lbl_name.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                 (l.width, l.height)))
        box.add_widget(lbl_name)

        ti_name = TextInput(text=cfg.get('display_name', pname),
                            multiline=False, size_hint_y=None, height=dp(46))
        box.add_widget(ti_name)

        def make_toggle(label_txt, key, default=False):
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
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

        def save(*args):
            cfg['display_name'] = ti_name.text.strip() or pname
            cfg['visible'] = sw_vis.active
            cfg['pinned'] = sw_pin.active
            cfg['background'] = sw_bg.active
            self.settings['profiles'][pname] = cfg
            self.save_settings()
            self.show_home()

        b_save = RoundButton(text="Save",
                             size_hint_y=None, height=dp(54),
                             font_size='16sp', bold=True,
                             bg_color=(0.15, 0.65, 0.3, 1), radius=dp(14))
        b_save.bind(on_release=save)
        box.add_widget(b_save)

        box.add_widget(Label())
        self.root_layout.add_widget(box)

    # ================================================================
    #  IMPORT FLOW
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

            safe = "".join(c for c in base
                           if c.isalnum() or c in ' _-').strip()
            if not safe:
                safe = "app_" + str(len(self.settings['profiles']) + 1)

            target = os.path.join(self.profiles_dir, safe)
            if os.path.exists(target):
                shutil.rmtree(target)
            os.makedirs(target, exist_ok=True)

            if ext == '.zip':
                self._extract_with_progress(tmp, target, safe)
            else:
                shutil.copy(tmp, os.path.join(target, "main.py"))
                os.remove(tmp)
                self._sync_profiles()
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
    #  RUN PROFILE
    # ================================================================
    def _locate_root(self, base):
        if any(f.endswith('.py') for f in os.listdir(base)):
            return base
        for d in os.listdir(base):
            inner = os.path.join(base, d)
            if os.path.isdir(inner):
                if any(f.endswith('.py') for f in os.listdir(inner)):
                    return inner
        return base

    def run_profile(self, profile_path):
        root = os.path.abspath(self._locate_root(profile_path))
        os.chdir(root)
        if root not in sys.path:
            sys.path.insert(0, root)
        if self.user_data_dir not in sys.path:
            sys.path.append(self.user_data_dir)

        main_py = os.path.join(root, "main.py")
        if not os.path.exists(main_py):
            py_files = sorted(f for f in os.listdir(root) if f.endswith('.py'))
            if not py_files:
                self._msg("Error", "No .py files found in profile!")
                return
            main_py = os.path.join(root, py_files[0])

        self.root_layout.clear_widgets()

        nav = BoxLayout(size_hint_y=None, height=dp(50),
                        padding=[dp(8), dp(4)], spacing=dp(8))
        b_exit = RoundButton(
            text="X Exit", font_size='14sp', bold=True,
            size_hint=(None, None), size=(dp(90), dp(40)),
            pos_hint={'center_y': 0.5},
            bg_color=(0.8, 0.1, 0.1, 1), radius=dp(12)
        )
        b_exit.bind(on_release=lambda x: self.stop_profile(root))
        nav.add_widget(b_exit)

        nav_lbl = Label(text=os.path.basename(profile_path), font_size='15sp',
                        halign='left', valign='middle')
        nav_lbl.bind(size=lambda l, *_: setattr(l, 'text_size',
                                                (l.width, l.height)))
        nav.add_widget(nav_lbl)
        self.root_layout.add_widget(nav)

        try:
            spec = importlib.util.spec_from_file_location(
                "user_dynamic_app", main_py)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["user_dynamic_app"] = mod
            spec.loader.exec_module(mod)

            widget = None
            for name in dir(mod):
                obj = getattr(mod, name)
                if (isinstance(obj, type)
                        and issubclass(obj, App)
                        and obj is not App
                        and obj is not RunnerApp):
                    self.current_sub_app = obj()
                    App._running_app = self.current_sub_app
                    widget = self.current_sub_app.build()
                    self.current_sub_app.root = widget
                    break

            if widget:
                self.root_layout.add_widget(widget)
                pname = os.path.basename(profile_path)
                self.settings['last_profile'] = pname
                if pname in self.settings['profiles']:
                    self.settings['profiles'][pname]['last_run'] = \
                        datetime.datetime.now().isoformat()
                self.save_settings()
            else:
                App._running_app = self
                self._err(root, "No Kivy App class found in profile.")

        except Exception:
            App._running_app = self
            self._err(root, traceback.format_exc())

    def _err(self, p, text):
        self.root_layout.clear_widgets()
        box = BoxLayout(orientation='vertical', padding=dp(15), spacing=dp(10))
        b = RoundButton(text="< Back to Home",
                        size_hint=(None, None), size=(dp(180), dp(46)),
                        pos_hint={'center_x': 0.5}, bold=True,
                        bg_color=(0.8, 0.2, 0.2, 1), radius=dp(12))
        b.bind(on_release=lambda x: self.stop_profile(p))
        box.add_widget(b)

        scroll = ScrollView()
        lbl = Label(text=text, size_hint_y=None, color=(1, 0.4, 0.4, 1),
                    halign='left', valign='top')
        lbl.bind(width=lambda l, w: setattr(l, 'text_size', (w, None)))
        lbl.bind(texture_size=lambda l, ts: setattr(l, 'height', ts[1]))
        scroll.add_widget(lbl)
        box.add_widget(scroll)
        self.root_layout.add_widget(box)

    def stop_profile(self, profile_path):
        if self.current_sub_app and hasattr(self.current_sub_app, 'on_stop'):
            try:
                self.current_sub_app.on_stop()
            except Exception:
                pass
        self.current_sub_app = None
        App._running_app = self

        os.chdir(self.original_cwd)
        sys.modules.pop("user_dynamic_app", None)

        if profile_path:
            abs_root = os.path.abspath(profile_path)
            for m in list(sys.modules.keys()):
                mod = sys.modules.get(m)
                f = getattr(mod, '__file__', '') or ''
                if f and os.path.abspath(f).startswith(abs_root):
                    sys.modules.pop(m, None)
            if abs_root in sys.path:
                sys.path.remove(abs_root)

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
