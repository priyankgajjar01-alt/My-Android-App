import os

# Kivy import thaya pehla SDL2 HIDAPI disable karo (OTG hijack fix)
os.environ["SDL_JOYSTICK_HIDAPI"] = "0"
os.environ["SDL_HINT_JOYSTICK_HIDAPI"] = "0"

import json
import importlib.util

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.graphics import Color, Line, Rectangle
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.boxlayout import BoxLayout

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_SETTINGS = {
    "bluetooth": {
        "device_name": "HC-05",
        "device_mac": "",
        "tx_enabled": True,
        "tx_interval_ms": 50,
        "send_only_on_change": False,
        "packet_prefix": "<",
        "packet_suffix": ">",
        "packet_sep": ","
    },
    "usb": {
        "deadzone": 12,
        "output_mode": "signed_100",
        "invert_lx": False,
        "invert_ly": True,
        "invert_rx": False,
        "invert_ry": True,
        "axis_map": {"lx": 0, "ly": 1, "rx": 2, "ry": 3, "l2": 4, "r2": 5}
    },
    "grid": {"cols": 12, "rows": 26, "show_debug_grid": False},
    "layout": {
        "header_usb": [0, 0, 6, 2],
        "header_bt": [6, 0, 6, 2],
        "stick_card": [0, 2, 12, 7],
        "btn_status_card": [0, 9, 12, 4],
        "packet_card": [0, 13, 12, 4],
        "btn_bt_connect": [0, 17, 6, 3],
        "btn_usb_scan": [6, 17, 6, 3],
        "btn_tx_toggle": [0, 20, 6, 3],
        "btn_settings": [6, 20, 6, 3],
        "btn_guide": [0, 23, 12, 3]
    }
}


def find_extensions_dir():
    """Auto-detect extensions folder (case/spelling safe)."""
    candidates = ["extensions", "Extensions", "extentions", "Extentions"]
    for name in candidates:
        p = os.path.join(BASE_DIR, name)
        if os.path.isdir(p):
            return p
    return os.path.join(BASE_DIR, "extensions")


def load_all_py_extensions(ext_dir):
    """
    Folder ni badhi .py files load kare 6e ane file name nahi,
    pan andar na classes/functions parthi role detect kare 6e.
    """
    roles = {
        "grafics": None,
        "usb": None,
        "bt": None,
        "button": None,
        "guide": None,
    }
    loaded_modules = []
    extra_plugins = []
    load_errors = {}

    if not os.path.isdir(ext_dir):
        raise FileNotFoundError(f"Extensions folder nathi malyu: {ext_dir}")

    py_files = sorted(
        f for f in os.listdir(ext_dir)
        if f.lower().endswith(".py") and not f.startswith("_")
    )

    for idx, fname in enumerate(py_files):
        fpath = os.path.join(ext_dir, fname)
        mod_name = f"ext_auto_{idx}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, fpath)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            loaded_modules.append((fname, module))
        except Exception as e:
            load_errors[fname] = str(e)
            continue

        # Code parthi extension ni olakh (filename ignore)
        if hasattr(module, "DarkCard") and hasattr(module, "CyanButton"):
            roles["grafics"] = module
        if hasattr(module, "USBGamepadHandler"):
            roles["usb"] = module
        if hasattr(module, "HC05BluetoothManager"):
            roles["bt"] = module
        if hasattr(module, "ButtonManager"):
            roles["button"] = module
        if hasattr(module, "open_guide_popup"):
            roles["guide"] = module

        # Extra custom .py plugin hook (future extensions mate)
        for hook in ("register", "init_extension", "setup"):
            if callable(getattr(module, hook, None)):
                extra_plugins.append((fname, getattr(module, hook)))
                break

    return roles, loaded_modules, extra_plugins, py_files, load_errors


class _FallbackGuide:
    @staticmethod
    def open_guide_popup(app, grafics):
        pass


class InvisibleGrid(FloatLayout):
    """12-column x 26-row invisible grid for effortless widget placement."""

    def __init__(self, cols=12, rows=26, show_debug=False, **kwargs):
        super().__init__(**kwargs)
        self.cols = cols
        self.rows = rows
        self.show_debug = show_debug
        self.cells = {}

        with self.canvas.before:
            Color(0, 0, 0, 1)
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)

        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *args):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self.canvas.after.clear()
        if not self.show_debug:
            return
        with self.canvas.after:
            Color(0.0, 1.0, 0.78, 0.18)
            cw = self.width / float(self.cols)
            rh = self.height / float(self.rows)
            for c in range(self.cols + 1):
                x = self.x + c * cw
                Line(points=[x, self.y, x, self.top], width=1)
            for r in range(self.rows + 1):
                y = self.y + r * rh
                Line(points=[self.x, y, self.right, y], width=1)

    def set_debug_grid(self, visible):
        self.show_debug = bool(visible)
        self._redraw()

    def add_grid_widget(self, wid_id, widget, col, row, w, h, pad=3):
        """Place widget using top-left coordinates: col (0-11), row (0-25)."""
        self.remove_grid_widget(wid_id)
        holder = BoxLayout(
            padding=dp(pad),
            size_hint=(w / float(self.cols), h / float(self.rows)),
            pos_hint={
                "x": col / float(self.cols),
                "top": 1.0 - (row / float(self.rows))
            }
        )
        holder.add_widget(widget)
        self.cells[wid_id] = holder
        self.add_widget(holder)
        return holder

    def remove_grid_widget(self, wid_id):
        if wid_id in self.cells:
            self.remove_widget(self.cells.pop(wid_id))


class GamepadHC05App(App):
    def build(self):
        self.title = "USB Gamepad to HC-05"
        Window.clearcolor = (0, 0, 0, 1)
        self._ui_ev = None

        self.settings_path = self._resolve_settings_path()
        self.settings = self.load_settings()

        # Extensions folder mathi badhi .py files code-based auto-load
        self.ext_dir = find_extensions_dir()
        roles, loaded_mods, extra_plugins, py_files, load_errors = load_all_py_extensions(self.ext_dir)
        self.loaded_extensions = loaded_mods

        # Check ke 4 core modules na code malya 6e ke nahi
        missing = [k for k in ("grafics", "usb", "bt", "button") if roles[k] is None]
        if missing:
            err_detail = f"Core code missing: {missing}\nScanned .py files: {py_files}"
            if load_errors:
                err_detail += f"\nLoad errors: {load_errors}"
            raise RuntimeError(err_detail)

        self.ext_grafics = roles["grafics"]
        self.ext_usb = roles["usb"]
        self.ext_bt = roles["bt"]
        self.ext_button = roles["button"]
        self.ext_guide = roles["guide"] or _FallbackGuide()

        g_cfg = self.settings.get("grid", {})
        self.grid = InvisibleGrid(
            cols=g_cfg.get("cols", 12),
            rows=g_cfg.get("rows", 26),
            show_debug=g_cfg.get("show_debug_grid", False)
        )

        # Initialize USB, Bluetooth & UI
        self.usb = self.ext_usb.USBGamepadHandler(self)
        self.bt = self.ext_bt.HC05BluetoothManager(self)
        self.ui = self.ext_button.ButtonManager(
            self, self.grid, self.ext_grafics, self.ext_guide
        )

        # Koi pan extra .py extension ma register(app)/setup(app) hoy to run kare
        for fname, hook_fn in extra_plugins:
            try:
                hook_fn(self)
            except Exception as e:
                print(f"Plugin hook error ({fname}):", e)

        # Bind Kivy native USB/OTG Gamepad events (fallback for Pydroid3/Desktop)
        Window.bind(
            on_joy_axis=self.usb.on_joy_axis,
            on_joy_hat=self.usb.on_joy_hat,
            on_joy_button_down=self.usb.on_joy_button_down,
            on_joy_button_up=self.usb.on_joy_button_up
        )

        Clock.schedule_once(lambda dt: self._startup_tasks(), 0.4)
        self._ui_ev = Clock.schedule_interval(self._ui_loop, 0.05)
        return self.grid

    def _resolve_settings_path(self):
        local_path = os.path.join(BASE_DIR, "setting.json")
        try:
            with open(local_path, "a"):
                pass
            return local_path
        except Exception:
            os.makedirs(self.user_data_dir, exist_ok=True)
            return os.path.join(self.user_data_dir, "setting.json")

    def load_settings(self):
        data = json.loads(json.dumps(DEFAULT_SETTINGS))
        if os.path.exists(self.settings_path):
            try:
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                for k, v in loaded.items():
                    if isinstance(v, dict) and k in data:
                        data[k].update(v)
                    else:
                        data[k] = v
            except Exception:
                pass
        else:
            self.save_settings(data)
        return data

    def save_settings(self, custom_data=None):
        payload = custom_data if custom_data is not None else self.settings
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except Exception as e:
            print("Settings save error:", e)

    def _startup_tasks(self):
        self.bt.request_permissions()
        self.usb.scan_usb_otg()

    def _ui_loop(self, dt):
        mod_data = self.usb.get_modified_data()
        pkt = self.bt.build_packet(mod_data)
        self.ui.update_ui(mod_data, pkt)

    def on_pause(self):
        # Android par app background ma jay to crash na thay ane resume support rahe
        return True

    def on_resume(self):
        if hasattr(self, "usb") and hasattr(self.usb, "on_app_resume"):
            self.usb.on_app_resume()
        return True

    def on_stop(self):
        if self._ui_ev:
            self._ui_ev.cancel()
        if hasattr(self, "usb"):
            if hasattr(self.usb, "cleanup"):
                self.usb.cleanup()
            Window.unbind(
                on_joy_axis=self.usb.on_joy_axis,
                on_joy_hat=self.usb.on_joy_hat,
                on_joy_button_down=self.usb.on_joy_button_down,
                on_joy_button_up=self.usb.on_joy_button_up
            )
        if hasattr(self, "bt"):
            self.bt.disconnect()
        self.save_settings()


if __name__ == "__main__":
    GamepadHC05App().run()
