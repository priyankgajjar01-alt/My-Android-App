from kivy.config import Config
Config.set('kivy', 'exit_on_escape', '0')

import os
import sys
import gc
import json
import types
import shutil
import zipfile
import datetime
import threading
import traceback

from kivy.app import App
from kivy.base import ExceptionHandler, ExceptionManager
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.behaviors import ButtonBehavior
from kivy.graphics import Color, RoundedRectangle
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.utils import platform

if platform == 'android':
    from jnius import autoclass

DEFAULT_BG_COLOR = (0.0, 0.0, 0.0, 1.0)
Window.clearcolor = DEFAULT_BG_COLOR

DOWNLOAD_DIR = "/storage/emulated/0/Download"
REQ_IMPORT_BACKUP = 501
REQ_IMPORT_EXT = 502
REQ_IMPORT_MAIN = 504

DEFAULT_SETTINGS = {
    "version": 6,
    "theme": "black",
    "last_profile": None,
    "profiles": {},
}


# ================================================================
#  GLOBAL CRASH GUARD (Delegates to Extension or Shows Safe Popup)
# ================================================================
class _CoreExceptionHandler(ExceptionHandler):
    def __init__(self, app):
        super().__init__()
        self.app = app

    def handle_exception(self, inst):
        tb = traceback.format_exc()
        print("[core-guard] Unhandled exception:\n", tb)
        handled = self.app.call_first_hook('on_unhandled_exception', inst, tb)
        if not handled:
            Clock.schedule_once(
                lambda dt, err=str(inst): self.app.msg("App Error", err), 0
            )
        return ExceptionManager.PASS


# ================================================================
#  ROUND BUTTON WIDGET (Shared by Core + All .txt Extensions)
# ================================================================
class RoundButton(ButtonBehavior, Label):
    def __init__(self, bg_color=(0.1, 0.65, 0.95, 1), radius=12, **kw):
        kw.setdefault('halign', 'center')
        kw.setdefault('valign', 'middle')
        super().__init__(**kw)
        with self.canvas.before:
            self._c = Color(*bg_color)
            self._r = RoundedRectangle(pos=self.pos, size=self.size, radius=[radius])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *a):
        self._r.pos = self.pos
        self._r.size = self.size
        self.text_size = (max(1, self.width - dp(6)), max(1, self.height - dp(2)))

    def set_bg_color(self, rgba):
        self._c.rgba = rgba


# ================================================================
#  MINIMAL APK RUNNER CORE (Import / Export / Relaunch + .txt Host)
# ================================================================
class RunnerApp(App):
    def __init__(self, boot_error=None, **kw):
        super().__init__(**kw)
        self._boot_error = boot_error

    def make_button(self, **kw):
        return RoundButton(**kw)

    def get_bg_color(self):
        for _, _, mod in self.loaded_extensions:
            if getattr(mod, 'ENABLED', True) and hasattr(mod, 'BG_COLOR'):
                try:
                    return tuple(mod.BG_COLOR)
                except Exception:
                    pass
        return DEFAULT_BG_COLOR

    def build(self):
        os.makedirs(self.user_data_dir, exist_ok=True)
        self.extensions_dir = os.path.join(self.user_data_dir, "extensions")
        self.profiles_dir = os.path.join(self.user_data_dir, "profiles")
        os.makedirs(self.extensions_dir, exist_ok=True)
        os.makedirs(self.profiles_dir, exist_ok=True)
        self.setting_file = os.path.join(self.user_data_dir, "setting.json")

        for p in (self.user_data_dir, self.extensions_dir):
            if p not in sys.path:
                sys.path.insert(0, p)

        self.original_cwd = os.getcwd()
        self.current_screen = 'home'
        self.current_sub_app = None
        self.edit_ui_mode = False
        self.show_hidden = False
        self.defer_initial_render = False
        self._restoring_lock = False

        self._picking = False
        self.loaded_extensions = []  # list of (fname, mod_name, mod)
        self.extensions = {}         # mod_name -> mod
        self.ext_errors = {}         # fname -> traceback str
        self.settings = self.load_settings()

        self._exc_handler = _CoreExceptionHandler(self)
        ExceptionManager.add_handler(self._exc_handler)
        Window.bind(on_keyboard=self._on_keyboard)
        try:
            Window.bind(on_restore=self._on_gl_restore)
        except Exception:
            pass

        Window.clearcolor = DEFAULT_BG_COLOR
        self.root_layout = BoxLayout(orientation='vertical')

        self.reload_extensions(trigger_start=True)

        if self._boot_error:
            Clock.schedule_once(
                lambda dt: self._show_recovery_screen(
                    "main.py (Reverted to Safe Core)", self._boot_error
                ),
                0.15,
            )
        elif not self.defer_initial_render:
            Clock.schedule_once(lambda dt: self.show_home(), 0.15)

        return self.root_layout

    # ================================================================
    #  CLEAN ANDROID PROCESS RELAUNCH
    # ================================================================
    def relaunch_app(self, *args, save=True):
        if save and not getattr(self, '_restoring_lock', False):
            self.save_settings()
        if platform == 'android':
            def _do_restart():
                try:
                    PA = autoclass('org.kivy.android.PythonActivity')
                    Intent = autoclass('android.content.Intent')
                    Runtime = autoclass('java.lang.Runtime')

                    act = PA.mActivity
                    pm = act.getPackageManager()
                    launch_intent = pm.getLaunchIntentForPackage(act.getPackageName())
                    if launch_intent is not None:
                        comp = launch_intent.getComponent()
                        restart_intent = Intent.makeRestartActivityTask(comp)
                        act.startActivity(restart_intent)
                        act.finish()
                        Runtime.getRuntime().exit(0)
                        return
                except Exception as e:
                    print(f"[core-relaunch] failed: {e}")
                    traceback.print_exc()
                self.stop()

            try:
                from android.runnable import run_on_ui_thread
                run_on_ui_thread(_do_restart)()
            except Exception:
                _do_restart()
        else:
            self._restoring_lock = False
            self.settings = self.load_settings()
            self.reload_extensions(trigger_start=True)
            self.show_home()

    # ================================================================
    #  SETTINGS STORAGE (Atomic Write + Restore Lock Safe)
    # ================================================================
    def load_settings(self):
        data = json.loads(json.dumps(DEFAULT_SETTINGS))
        if os.path.exists(self.setting_file):
            try:
                with open(self.setting_file, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data.update(loaded)
            except Exception as e:
                print(f"[core-settings] load failed: {e}")
        return data

    def save_settings(self):
        if getattr(self, '_restoring_lock', False):
            return
        try:
            os.makedirs(self.user_data_dir, exist_ok=True)
            tmp_path = self.setting_file + ".tmp"
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(self.settings, f, indent=2)
            os.replace(tmp_path, self.setting_file)
        except Exception as e:
            print(f"[core-settings] save failed: {e}")

    # ================================================================
    #  .TXT EXTENSION LOADER & HOOK ENGINE
    # ================================================================
    def reload_extensions(self, trigger_start=False):
        self.loaded_extensions = []
        self.extensions = {}
        self.ext_errors = {}

        if not os.path.isdir(self.extensions_dir):
            return

        files = sorted(
            f for f in os.listdir(self.extensions_dir)
            if f.endswith('.txt') and not f.startswith('_')
        )

        for fname in files:
            fpath = os.path.join(self.extensions_dir, fname)
            mod_name = os.path.splitext(fname)[0]
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    src = f.read()
                code_obj = compile(src, fpath, 'exec')
                mod = types.ModuleType(mod_name)
                mod.__file__ = fpath
                mod.__ext_file__ = fname
                sys.modules[mod_name] = mod
                exec(code_obj, mod.__dict__)
                self.loaded_extensions.append((fname, mod_name, mod))
                self.extensions[mod_name] = mod
            except Exception:
                tb = traceback.format_exc()
                print(f"[ext-load] Failed '{fname}':\n{tb}")
                self.ext_errors[fname] = tb

        if trigger_start:
            self.call_hook('on_app_start')

    def get_extension(self, name):
        clean = name[:-4] if name.endswith('.txt') else name
        return self.extensions.get(clean)

    def call_hook(self, hook_name, *args, **kwargs):
        called = False
        for fname, _, mod in list(self.loaded_extensions):
            if getattr(mod, 'ENABLED', True) is False:
                continue
            fn = getattr(mod, hook_name, None)
            if callable(fn):
                called = True
                try:
                    fn(self, *args, **kwargs)
                except Exception:
                    print(f"[ext-hook] {fname}.{hook_name} error:")
                    traceback.print_exc()
        return called

    def call_first_hook(self, hook_name, *args, **kwargs):
        for fname, _, mod in list(self.loaded_extensions):
            if getattr(mod, 'ENABLED', True) is False:
                continue
            fn = getattr(mod, hook_name, None)
            if callable(fn):
                try:
                    res = fn(self, *args, **kwargs)
                    if res:
                        return res
                except Exception:
                    print(f"[ext-hook] {fname}.{hook_name} error:")
                    traceback.print_exc()
        return False

    # ================================================================
    #  LIFECYCLE (Delegated to Graphics / Runner .txt Extensions)
    # ================================================================
    def on_pause(self):
        self.call_hook('on_pause')
        return True

    def on_resume(self):
        handled = self.call_hook('on_resume')
        if not handled:
            Clock.schedule_once(self._fallback_repaint, 0.25)

    def _on_gl_restore(self, *args):
        handled = self.call_hook('on_gl_restore')
        if not handled:
            Clock.schedule_once(self._fallback_repaint, 0.25)

    def _fallback_repaint(self, dt=0):
        try:
            if hasattr(Window, 'update_viewport'):
                Window.update_viewport()
            Window.canvas.ask_update()
            self.root_layout.do_layout()
            self.root_layout.canvas.ask_update()
        except Exception:
            pass

    def on_stop(self):
        self.call_hook('on_stop')

    def _on_keyboard(self, window, key, scancode=None, codepoint=None, modifier=None):
        if self.call_first_hook('on_keyboard', window, key, scancode, codepoint, modifier):
            return True

        if key != 27:
            return False

        for child in list(Window.children):
            if isinstance(child, ModalView):
                if getattr(child, 'auto_dismiss', True):
                    child.dismiss()
                return True

        if self.current_screen != 'home':
            self.show_home()
            return True

        self.stop()
        return True

    # ================================================================
    #  HOME RENDERER (Uses UI .txt Extension or Built-in Safe Shell)
    # ================================================================
    def show_home(self, *args):
        self.current_screen = 'home'
        Window.clearcolor = self.get_bg_color()

        for fname, _, mod in list(self.loaded_extensions):
            if getattr(mod, 'ENABLED', True) is False:
                continue
            render_fn = getattr(mod, 'on_render_home', None)
            if callable(render_fn):
                try:
                    render_fn(self)
                    return
                except Exception:
                    self._show_recovery_screen(fname, traceback.format_exc())
                    return

        self._render_builtin_shell()

    def _render_builtin_shell(self):
        """Clean fallback screen when no UI .txt extension is installed yet."""
        self.root_layout.clear_widgets()
        Window.clearcolor = DEFAULT_BG_COLOR

        box = BoxLayout(orientation='vertical', padding=dp(14), spacing=dp(12))

        top = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        mode_tag = "Override" if os.environ.get('APK_RUNNER_OVERRIDE_ACTIVE') == '1' else "Core"
        lbl = Label(
            text=f"APK {mode_tag}", font_size='16sp', bold=True,
            color=(0.39, 1.0, 0.85, 1), halign='left', valign='middle'
        )
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        top.add_widget(lbl)

        b_imp = self.make_button(
            text="Import", font_size='13sp', bold=True,
            size_hint=(None, 1), width=dp(86),
            bg_color=(0.82, 0.48, 0.15, 1), radius=dp(10)
        )
        b_imp.bind(on_release=lambda *a: self.open_import_popup())
        top.add_widget(b_imp)

        b_exp = self.make_button(
            text="Export", font_size='13sp', bold=True,
            size_hint=(None, 1), width=dp(86),
            bg_color=(0.12, 0.58, 0.45, 1), radius=dp(10)
        )
        b_exp.bind(on_release=lambda *a: self.export_full_backup())
        top.add_widget(b_exp)
        box.add_widget(top)

        ext_cnt = len(self.loaded_extensions)
        err_cnt = len(self.ext_errors)
        info_txt = (
            f"APK Runner Ready ({mode_tag})\n\n"
            f"Loaded .txt Extensions: {ext_cnt}  |  Errors: {err_cnt}\n\n"
            f"Tap 'Import' upar to:\n"
            f"1. Import Full Backup (.zip + main.py)\n"
            f"2. Import Extension Files (.txt)\n"
            f"3. Import Core File (main.py)"
        )
        info = Label(
            text=info_txt, font_size='15sp', halign='center', valign='middle',
            color=(0.85, 0.92, 1.0, 1)
        )
        info.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        box.add_widget(info)

        if self.ext_errors:
            b_err = self.make_button(
                text=f"View Extension Errors ({err_cnt})", font_size='14sp', bold=True,
                size_hint_y=None, height=dp(48),
                bg_color=(0.78, 0.22, 0.22, 1), radius=dp(12)
            )
            first_bad = next(iter(self.ext_errors))
            b_err.bind(on_release=lambda *a: self._show_recovery_screen(
                first_bad, self.ext_errors[first_bad]
            ))
            box.add_widget(b_err)

        self.root_layout.add_widget(box)

    def _show_recovery_screen(self, bad_fname, tb_text):
        self.current_screen = 'recovery'
        Window.clearcolor = DEFAULT_BG_COLOR
        self.root_layout.clear_widgets()

        is_main_err = bad_fname.startswith("main.py")

        box = BoxLayout(orientation='vertical', padding=dp(14), spacing=dp(10))
        hdr = Label(
            text=f"Error: {bad_fname}",
            font_size='15sp', bold=True, color=(1, 0.45, 0.45, 1),
            size_hint_y=None, height=dp(36), halign='left', valign='middle'
        )
        hdr.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        box.add_widget(hdr)

        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        b_imp = self.make_button(
            text="Import Fix", font_size='13sp', bold=True,
            bg_color=(0.82, 0.48, 0.15, 1), radius=dp(10)
        )
        b_imp.bind(on_release=lambda *a: self.open_import_popup())
        row.add_widget(b_imp)

        if is_main_err:
            b_home = self.make_button(
                text="Continue Home", font_size='13sp', bold=True,
                bg_color=(0.15, 0.45, 0.72, 1), radius=dp(10)
            )
            b_home.bind(on_release=lambda *a: self.show_home())
            row.add_widget(b_home)
        else:
            b_del = self.make_button(
                text="Delete Bad Ext", font_size='13sp', bold=True,
                bg_color=(0.82, 0.22, 0.22, 1), radius=dp(10)
            )
            def _del_bad(*a):
                fp = os.path.join(self.extensions_dir, bad_fname)
                if os.path.exists(fp):
                    try:
                        os.remove(fp)
                    except Exception:
                        pass
                self.reload_extensions(trigger_start=True)
                self.show_home()
            b_del.bind(on_release=_del_bad)
            row.add_widget(b_del)

        b_exp = self.make_button(
            text="Export", font_size='13sp', bold=True,
            bg_color=(0.12, 0.58, 0.45, 1), radius=dp(10)
        )
        b_exp.bind(on_release=lambda *a: self.export_full_backup())
        row.add_widget(b_exp)
        box.add_widget(row)

        scroll = ScrollView()
        lbl = Label(
            text=tb_text, size_hint_y=None, color=(1, 0.55, 0.55, 1),
            halign='left', valign='top'
        )
        lbl.bind(width=lambda l, w: setattr(l, 'text_size', (w, None)))
        lbl.bind(texture_size=lambda l, ts: setattr(l, 'height', ts[1]))
        scroll.add_widget(lbl)
        box.add_widget(scroll)
        self.root_layout.add_widget(box)

    # ================================================================
    #  STORAGE PERMISSION HELPER (For Download/ Export)
    # ================================================================
    def has_all_files_access(self):
        if platform != 'android':
            return True
        try:
            sdk = autoclass('android.os.Build$VERSION').SDK_INT
            if sdk < 30:
                return True
            return bool(autoclass('android.os.Environment').isExternalStorageManager())
        except Exception:
            return False

    def request_all_files_access(self):
        if platform != 'android':
            return
        try:
            PA = autoclass('org.kivy.android.PythonActivity')
            Intent = autoclass('android.content.Intent')
            Settings = autoclass('android.provider.Settings')
            Uri = autoclass('android.net.Uri')
            act = PA.mActivity
            try:
                intent = Intent(
                    Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:" + act.getPackageName())
                )
                act.startActivity(intent)
            except Exception:
                act.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
        except Exception as e:
            self.msg("Permission Error", str(e))

    # ================================================================
    #  CORE IMPORT POPUP (1. Full Backup | 2. Extension | 3. main.py)
    # ================================================================
    def open_import_popup(self, *args):
        content = BoxLayout(orientation='vertical', padding=dp(14), spacing=dp(10))

        b_full = self.make_button(
            text="1. Import Full Backup (.zip)",
            font_size='15sp', bold=True,
            size_hint_y=None, height=dp(52),
            bg_color=(0.82, 0.48, 0.15, 1), radius=dp(12)
        )
        b_ext = self.make_button(
            text="2. Import Extension File (.txt)",
            font_size='15sp', bold=True,
            size_hint_y=None, height=dp(52),
            bg_color=(0.12, 0.62, 0.50, 1), radius=dp(12)
        )
        b_main = self.make_button(
            text="3. Import Core File (main.py)",
            font_size='15sp', bold=True,
            size_hint_y=None, height=dp(52),
            bg_color=(0.20, 0.46, 0.78, 1), radius=dp(12)
        )
        b_cancel = self.make_button(
            text="Cancel",
            font_size='14sp', bold=True,
            size_hint_y=None, height=dp(42),
            bg_color=(0.35, 0.35, 0.42, 1), radius=dp(10)
        )

        popup = Popup(
            title="Import Options",
            content=content,
            size_hint=(0.9, None),
            height=dp(296),
        )

        b_full.bind(on_release=lambda *a: (
            popup.dismiss(),
            self._launch_picker(REQ_IMPORT_BACKUP, allow_multiple=False)
        ))
        b_ext.bind(on_release=lambda *a: (
            popup.dismiss(),
            self._launch_picker(REQ_IMPORT_EXT, allow_multiple=True)
        ))
        b_main.bind(on_release=lambda *a: (
            popup.dismiss(),
            self._launch_picker(REQ_IMPORT_MAIN, allow_multiple=False)
        ))
        b_cancel.bind(on_release=popup.dismiss)

        content.add_widget(b_full)
        content.add_widget(b_ext)
        content.add_widget(b_main)
        content.add_widget(b_cancel)
        popup.open()

    def _launch_picker(self, req_code, allow_multiple=False):
        if platform != 'android':
            self.msg("Info", "File picker khali Android par chale chhe.")
            return
        if self._picking:
            return
        self._picking = True

        from android import activity
        Intent = autoclass('android.content.Intent')
        intent = Intent(Intent.ACTION_GET_CONTENT)
        intent.setType("*/*")
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        if allow_multiple:
            try:
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, True)
            except Exception:
                pass

        def on_result(rc, res, data):
            if rc != req_code:
                return
            activity.unbind(on_activity_result=on_result)
            self._picking = False
            if res != -1 or data is None:
                return

            uris = []
            try:
                clip = data.getClipData()
                if clip is not None:
                    for i in range(clip.getItemCount()):
                        u = clip.getItemAt(i).getUri()
                        if u is not None:
                            uris.append(u)
                else:
                    u = data.getData()
                    if u is not None:
                        uris.append(u)
            except Exception:
                u = data.getData()
                if u is not None:
                    uris.append(u)

            if not uris:
                return

            # 0.40s safe delay after picker returns so OpenGL surface resumes cleanly
            if req_code == REQ_IMPORT_BACKUP:
                Clock.schedule_once(lambda dt, u=uris[0]: self._restore_full_backup_uri(u), 0.40)
            elif req_code == REQ_IMPORT_EXT:
                Clock.schedule_once(lambda dt, ul=uris: self._import_extension_uris(ul), 0.40)
            elif req_code == REQ_IMPORT_MAIN:
                Clock.schedule_once(lambda dt, u=uris[0]: self._import_main_uri(u), 0.40)

        activity.bind(on_activity_result=on_result)
        try:
            autoclass('org.kivy.android.PythonActivity').mActivity.startActivityForResult(
                intent, req_code
            )
        except Exception as e:
            activity.unbind(on_activity_result=on_result)
            self._picking = False
            self.msg("Picker Error", str(e))

    def _query_uri_filename(self, resolver, uri, fallback="file.txt"):
        try:
            OC = autoclass('android.provider.OpenableColumns')
            cur = resolver.query(uri, None, None, None, None)
            if cur is not None:
                try:
                    if cur.moveToFirst():
                        idx = cur.getColumnIndex(OC.DISPLAY_NAME)
                        if idx != -1:
                            return cur.getString(idx) or fallback
                finally:
                    cur.close()
        except Exception:
            pass
        return fallback

    def _read_uri_bytes(self, resolver, uri):
        istream = resolver.openInputStream(uri)
        if istream is None:
            raise IOError("Selected file open na thai saki.")
        chunks = []
        try:
            buf = bytearray(8192)
            while True:
                n = istream.read(buf)
                if n == -1:
                    break
                chunks.append(bytes(buf[:n]))
        finally:
            istream.close()
        return b"".join(chunks)

    # ---- Option 3: Import Core main.py Directly + Auto Relaunch ----
    def _import_main_uri(self, uri):
        try:
            PA = autoclass('org.kivy.android.PythonActivity')
            resolver = PA.mActivity.getContentResolver()
            raw_bytes = self._read_uri_bytes(resolver, uri)
            try:
                code_txt = raw_bytes.decode('utf-8-sig')
            except UnicodeDecodeError:
                code_txt = raw_bytes.decode('latin-1')

            if not code_txt.strip():
                raise ValueError("Selected main.py file khali chhe.")

            try:
                compile(code_txt, "main.py", "exec")
            except SyntaxError as se:
                raise ValueError(
                    f"main.py ma Syntax Error chhe (Line {se.lineno}): {se.msg}"
                )

            dest_path = os.path.join(self.user_data_dir, "main.py")
            tmp_path = os.path.join(self.user_data_dir, "tmp_main_override.py")
            with open(tmp_path, 'w', encoding='utf-8') as f:
                f.write(code_txt)
            os.replace(tmp_path, dest_path)

            self._restoring_lock = True
            self.msg(
                "main.py Updated",
                "Navu main.py save thai gayu chhe!\nAPK Runner relaunch thai rahyu chhe..."
            )
            Clock.schedule_once(lambda dt: self.relaunch_app(save=False), 0.55)
        except Exception as e:
            self._restoring_lock = False
            traceback.print_exc()
            self.msg("main.py Import Error", str(e))

    # ---- Option 2: Import .txt Extension File(s) ----
    def _import_extension_uris(self, uris):
        try:
            PA = autoclass('org.kivy.android.PythonActivity')
            resolver = PA.mActivity.getContentResolver()
            imported = []
            errors = []

            for uri in uris:
                raw_name = self._query_uri_filename(resolver, uri, "extension.txt")
                base, _ = os.path.splitext(raw_name.strip())
                safe_base = "".join(
                    c if (c.isalnum() or c in '._-') else '_' for c in base
                ).strip('._-') or "ext"
                target_name = f"{safe_base}.txt"

                raw_bytes = self._read_uri_bytes(resolver, uri)
                try:
                    code_txt = raw_bytes.decode('utf-8-sig')
                except UnicodeDecodeError:
                    code_txt = raw_bytes.decode('latin-1')

                try:
                    compile(code_txt, target_name, 'exec')
                except SyntaxError as se:
                    errors.append(f"{target_name}: Line {se.lineno} - {se.msg}")
                    continue

                dest_path = os.path.join(self.extensions_dir, target_name)
                with open(dest_path, 'w', encoding='utf-8') as f:
                    f.write(code_txt)
                imported.append(target_name)

            if imported:
                self.reload_extensions(trigger_start=True)
                self.show_home()

            summary = ""
            if imported:
                summary += "Applied:\n" + "\n".join(f"- {n}" for n in imported)
            if errors:
                summary += ("\n\n" if summary else "") + "Syntax Errors:\n" + "\n".join(errors)
            self.msg("Extension Import", summary or "Koi extension import nathi thayu.")
        except Exception as e:
            traceback.print_exc()
            self.msg("Extension Import Error", str(e))

    # ---- Option 1: Import Full Backup (.zip) -> Safe Restore + Auto Relaunch ----
    def _restore_full_backup_uri(self, uri):
        content = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
        lbl = Label(text="Reading backup ZIP...", halign='center', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        bar = ProgressBar(max=100, value=5)
        content.add_widget(lbl)
        content.add_widget(bar)

        popup = Popup(
            title="Importing Full Backup",
            content=content,
            size_hint=(0.9, 0.36),
            auto_dismiss=False,
        )
        popup.open()

        tmp_zip = os.path.join(self.user_data_dir, "tmp_full_restore.zip")

        def _worker():
            restored = 0
            main_updated = False
            try:
                PA = autoclass('org.kivy.android.PythonActivity')
                resolver = PA.mActivity.getContentResolver()
                istream = resolver.openInputStream(uri)
                if istream is None:
                    raise IOError("Backup ZIP open na thai saki.")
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

                Clock.schedule_once(lambda dt: (
                    setattr(lbl, 'text', "Verifying ZIP, main.py & settings..."),
                    setattr(bar, 'value', 15),
                ), 0)

                with zipfile.ZipFile(tmp_zip, 'r') as zf:
                    bad = zf.testzip()
                    if bad is not None:
                        raise ValueError(f"Corrupt ZIP at: {bad}")

                    raw_entries = []
                    for m in zf.infolist():
                        if m.is_dir() or m.filename.startswith("__MACOSX/"):
                            continue
                        norm = os.path.normpath(m.filename).replace("\\", "/").lstrip("/")
                        if not norm or norm.startswith(".."):
                            continue
                        raw_entries.append((m, norm))

                    def _is_valid_rel(rel):
                        return (
                            rel in ("main.py", "setting.json")
                            or rel.startswith("extensions/")
                            or rel.startswith("profiles/")
                        )

                    valid = [(m, p) for m, p in raw_entries if _is_valid_rel(p)]
                    if not valid and raw_entries:
                        # Support ZIP re-compressed inside a single outer folder (e.g. ZArchiver)
                        prefixes = {p.split("/", 1)[0] for _, p in raw_entries if "/" in p}
                        if len(prefixes) == 1:
                            pfx = next(iter(prefixes)) + "/"
                            stripped = [
                                (m, p[len(pfx):]) for m, p in raw_entries
                                if p.startswith(pfx)
                            ]
                            valid = [(m, p) for m, p in stripped if _is_valid_rel(p)]

                    if not valid:
                        raise ValueError(
                            "Valid backup ZIP nathi (main.py, setting.json, extensions/, ke profiles/ nathi malya)."
                        )

                    # Pre-validate main.py & setting.json BEFORE touching any existing files
                    for member, norm_rel in valid:
                        if norm_rel == "main.py":
                            with zf.open(member, 'r') as src:
                                raw_main = src.read()
                            try:
                                main_code = raw_main.decode('utf-8-sig')
                            except UnicodeDecodeError:
                                main_code = raw_main.decode('latin-1')
                            try:
                                compile(main_code, "main.py", "exec")
                            except SyntaxError as se:
                                raise ValueError(
                                    f"ZIP ma main.py ma Syntax Error chhe (Line {se.lineno}): {se.msg}"
                                )
                        elif norm_rel == "setting.json":
                            with zf.open(member, 'r') as src:
                                raw_cfg = src.read().decode('utf-8-sig')
                            try:
                                parsed = json.loads(raw_cfg)
                                if not isinstance(parsed, dict):
                                    raise ValueError("setting.json valid JSON object nathi.")
                            except Exception as je:
                                raise ValueError(f"ZIP ma setting.json corrupt chhe: {je}")

                    # Lock settings writes so nothing can overwrite restored setting.json before relaunch
                    self._restoring_lock = True

                    base_abs = os.path.abspath(self.user_data_dir)
                    total = max(1, len(valid))
                    step = max(1, total // 50)

                    for i, (member, norm_rel) in enumerate(valid):
                        dest_path = os.path.abspath(os.path.join(base_abs, norm_rel))
                        if not dest_path.startswith(base_abs + os.sep):
                            continue
                        os.makedirs(os.path.dirname(dest_path), exist_ok=True)

                        if norm_rel == "main.py":
                            tmp_main = os.path.join(base_abs, "tmp_main_override.py")
                            with zf.open(member, 'r') as src, open(tmp_main, 'wb') as dst:
                                shutil.copyfileobj(src, dst)
                            os.replace(tmp_main, dest_path)
                            main_updated = True
                        elif norm_rel == "setting.json":
                            tmp_cfg = os.path.join(base_abs, "tmp_setting_restore.json")
                            with zf.open(member, 'r') as src, open(tmp_cfg, 'wb') as dst:
                                shutil.copyfileobj(src, dst)
                            os.replace(tmp_cfg, dest_path)
                        else:
                            with zf.open(member, 'r') as src, open(dest_path, 'wb') as dst:
                                shutil.copyfileobj(src, dst)
                        restored += 1

                        if i % step == 0 or i == total - 1:
                            pct = 20 + ((i + 1) / total) * 80
                            Clock.schedule_once(lambda dt, p=pct, n=i + 1: (
                                setattr(bar, 'value', p),
                                setattr(lbl, 'text', f"Restoring {n}/{total}..."),
                            ), 0)

                if os.path.exists(tmp_zip):
                    os.remove(tmp_zip)

                def _trigger_relaunch(dt):
                    self.settings = self.load_settings()
                    extra = " + main.py" if main_updated else ""
                    lbl.text = f"Restored {restored} files{extra}!\nRelaunching APK Runner..."
                    bar.value = 100
                    Clock.schedule_once(lambda _dt: self.relaunch_app(save=False), 0.45)

                Clock.schedule_once(_trigger_relaunch, 0.15)

            except Exception as e:
                self._restoring_lock = False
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
                    self.show_home()
                    self.msg("Restore Error", err)

                Clock.schedule_once(_fail, 0.10)

        threading.Thread(target=_worker, daemon=True).start()

    # ================================================================
    #  CORE FULL EXPORT TO DOWNLOAD/ (.zip includes main.py + all data)
    # ================================================================
    def _find_exportable_main_py(self):
        here = os.path.abspath(__file__)
        candidates = [
            os.path.join(self.user_data_dir, "main.py"),
            here,
            os.path.join(os.path.dirname(here), "main.py"),
            os.path.join(self.original_cwd, "main.py"),
        ]
        for p in candidates:
            if p and p.endswith('.py') and os.path.isfile(p):
                return p
        return None

    def export_full_backup(self, *args):
        self.save_settings()
        base = os.path.abspath(self.user_data_dir)
        items = []

        main_src = self._find_exportable_main_py()
        has_main = bool(main_src)
        if main_src:
            items.append((main_src, "main.py"))

        if os.path.isfile(self.setting_file):
            items.append((self.setting_file, "setting.json"))

        for folder_name in ("extensions", "profiles"):
            folder_path = os.path.join(base, folder_name)
            if not os.path.isdir(folder_path):
                continue
            for root_dir, dirs, files in os.walk(folder_path):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for fname in files:
                    if fname.endswith(".pyc") or fname.startswith("tmp_"):
                        continue
                    full_p = os.path.join(root_dir, fname)
                    rel_p = os.path.relpath(full_p, base).replace("\\", "/")
                    items.append((full_p, rel_p))

        if not items:
            self.msg("Export", "Backup karva mate koi files mali nathi.")
            return

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_name = f"APK_Runner_FullBackup_{ts}.zip"
        target_dir = (
            DOWNLOAD_DIR
            if (platform == 'android' and os.path.isdir(DOWNLOAD_DIR))
            else self.user_data_dir
        )
        target_zip = os.path.join(target_dir, zip_name)

        content = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(12))
        lbl = Label(text="Creating Full Backup ZIP...", halign='center', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        bar = ProgressBar(max=100, value=0)
        content.add_widget(lbl)
        content.add_widget(bar)

        popup = Popup(
            title="Exporting Full Backup",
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
                    final_path = os.path.join(self.user_data_dir, zip_name)
                    zf = zipfile.ZipFile(final_path, 'w', compression=zipfile.ZIP_DEFLATED)
                    used_fallback = True

                with zf:
                    for i, (src_path, arc_name) in enumerate(items):
                        if os.path.isfile(src_path):
                            zf.write(src_path, arc_name)
                        if i % step == 0 or i == total - 1:
                            pct = ((i + 1) / total) * 100
                            Clock.schedule_once(lambda dt, p=pct, n=i + 1: (
                                setattr(bar, 'value', p),
                                setattr(lbl, 'text', f"Zipping {n}/{total}..."),
                            ), 0)

                size_kb = max(1, os.path.getsize(final_path) // 1024)
                main_status = "Included" if has_main else "Missing (Import main.py once)"

                def _done(dt):
                    try:
                        popup.dismiss()
                    except Exception:
                        pass
                    if used_fallback:
                        self.msg(
                            "Permission Needed",
                            f"Download folder lock chhe.\nApp folder ma save thayu: {zip_name}\n"
                            f"main.py: {main_status}\n\n"
                            "Download ma direct save karva 'All Files Access' allow karo.",
                            [
                                ("Close", None),
                                ("Allow Access", lambda: self.request_all_files_access()),
                            ]
                        )
                    else:
                        self.msg(
                            "Export Complete",
                            f"Full Backup Download ma save thai gayu!\n\n"
                            f"File: {zip_name}\n"
                            f"Files: {total} | Size: {size_kb} KB\n"
                            f"main.py: {main_status}"
                        )

                Clock.schedule_once(_done, 0.15)

            except Exception as e:
                traceback.print_exc()

                def _fail(dt, err=str(e)):
                    try:
                        popup.dismiss()
                    except Exception:
                        pass
                    self.msg("Export Error", err)

                Clock.schedule_once(_fail, 0)

        threading.Thread(target=_worker, daemon=True).start()

    # ================================================================
    #  SHARED MESSAGE POPUP (alias _msg for extension compatibility)
    # ================================================================
    def msg(self, title, message, buttons=None):
        content = BoxLayout(orientation='vertical', padding=dp(14), spacing=dp(10))
        lbl = Label(text=str(message), halign='center', valign='middle')
        lbl.bind(size=lambda l, *_: setattr(l, 'text_size', (l.width, l.height)))
        content.add_widget(lbl)
        popup = Popup(title=str(title), content=content, size_hint=(0.88, 0.44))

        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(10))
        if buttons:
            for label_txt, cb in buttons:
                b = RoundButton(
                    text=label_txt, bold=True,
                    bg_color=(0.15, 0.4, 0.65, 1), radius=dp(12)
                )
                b.bind(on_release=lambda i, c=cb: (popup.dismiss(), c() if c else None))
                row.add_widget(b)
        else:
            b = RoundButton(
                text="OK", bold=True,
                bg_color=(0.15, 0.4, 0.65, 1), radius=dp(12)
            )
            b.bind(on_release=popup.dismiss)
            row.add_widget(b)
        content.add_widget(row)
        popup.open()

    _msg = msg


# ================================================================
#  CRASH-PROOF OVERRIDE BOOTLOADER
# ================================================================
def _boot_runner():
    if os.environ.get('APK_RUNNER_OVERRIDE_ACTIVE') == '1':
        RunnerApp().run()
        return

    probe = RunnerApp()
    udd = probe.user_data_dir
    del probe

    override_main = os.path.join(udd, "main.py")
    if os.path.isfile(override_main):
        try:
            with open(override_main, 'r', encoding='utf-8-sig') as f:
                src = f.read()
            code_obj = compile(src, override_main, 'exec')
            os.environ['APK_RUNNER_OVERRIDE_ACTIVE'] = '1'
            ns = {
                '__name__': '__main__',
                '__file__': override_main,
                '__package__': None,
                '__builtins__': __builtins__,
            }
            exec(code_obj, ns)
            return
        except Exception:
            tb = traceback.format_exc()
            print("[bootloader] Override main.py failed, reverting to safe core:\n", tb)
            os.environ.pop('APK_RUNNER_OVERRIDE_ACTIVE', None)
            try:
                broken_dst = os.path.join(udd, "main_broken.py")
                os.replace(override_main, broken_dst)
            except Exception:
                try:
                    os.remove(override_main)
                except Exception:
                    pass
            RunnerApp(boot_error=tb).run()
            return

    RunnerApp().run()


if __name__ == '__main__':
    _boot_runner()
