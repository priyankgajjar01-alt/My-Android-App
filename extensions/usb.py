import time
from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.button import Button

# Android InputDevice / MotionEvent / KeyEvent constants
SOURCE_CLASS_JOYSTICK = 0x00000010
SOURCE_GAMEPAD = 0x00000401
SOURCE_DPAD = 0x00000201
SOURCE_JOYSTICK = 0x01000010

ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

AXIS_X = 0
AXIS_Y = 1
AXIS_Z = 11
AXIS_RX = 12
AXIS_RY = 13
AXIS_RZ = 14
AXIS_HAT_X = 15
AXIS_HAT_Y = 16
AXIS_LTRIGGER = 17
AXIS_RTRIGGER = 18
AXIS_GAS = 22
AXIS_BRAKE = 23

# Android KeyEvent -> internal button index (0..10)
ANDROID_BTN_MAP = {
    96: 0,   # KEYCODE_BUTTON_A
    97: 1,   # KEYCODE_BUTTON_B
    99: 2,   # KEYCODE_BUTTON_X
    100: 3,  # KEYCODE_BUTTON_Y
    102: 4,  # KEYCODE_BUTTON_L1
    103: 5,  # KEYCODE_BUTTON_R1
    109: 6,  # KEYCODE_BUTTON_SELECT
    108: 7,  # KEYCODE_BUTTON_START
    110: 8,  # KEYCODE_BUTTON_MODE (HOME)
    106: 9,  # KEYCODE_BUTTON_THUMBL (L3)
    107: 10, # KEYCODE_BUTTON_THUMBR (R3)
    # Generic D-Input fallback (BUTTON_1 .. BUTTON_11)
    188: 0, 189: 1, 190: 2, 191: 3,
    192: 4, 193: 5, 194: 6, 195: 7,
    196: 8, 197: 9, 198: 10,
}

KEYCODE_BUTTON_L2 = 104
KEYCODE_BUTTON_R2 = 105
KEYCODE_DPAD_UP = 19
KEYCODE_DPAD_DOWN = 20
KEYCODE_DPAD_LEFT = 21
KEYCODE_DPAD_RIGHT = 22


def _make_accessible(member):
    """Pyjnius safe setAccessible via AccessibleObject cast."""
    from jnius import cast
    try:
        member.setAccessible(True)
        return
    except Exception:
        pass
    cast("java.lang.reflect.AccessibleObject", member).setAccessible(True)


def _collect_views(view, vg_cls, out_list):
    """Recursively collect Android Views using explicit ViewGroup cast."""
    from jnius import cast
    if view is None:
        return
    out_list.append(view)
    try:
        if vg_cls.isInstance(view):
            vg = cast("android.view.ViewGroup", view)
            count = int(vg.getChildCount())
            for i in range(count):
                _collect_views(vg.getChildAt(i), vg_cls, out_list)
    except Exception:
        pass


def _build_android_listeners():
    """Create Pyjnius listener classes only when running on Android."""
    from jnius import PythonJavaClass, java_method

    class NativeMotionListener(PythonJavaClass):
        __javainterfaces__ = ["android/view/View$OnGenericMotionListener"]
        __javacontext__ = "app"

        def __init__(self, handler):
            super().__init__()
            self.handler = handler

        @java_method("(Landroid/view/View;Landroid/view/MotionEvent;)Z")
        def onGenericMotion(self, view, event):
            return self.handler._handle_native_motion(event)

    class NativeKeyListener(PythonJavaClass):
        __javainterfaces__ = ["android/view/View$OnKeyListener"]
        __javacontext__ = "app"

        def __init__(self, handler, orig_key_listener):
            super().__init__()
            self.handler = handler
            self.orig_key_listener = orig_key_listener

        @java_method("(Landroid/view/View;ILandroid/view/KeyEvent;)Z")
        def onKey(self, view, key_code, event):
            if self.handler._handle_native_key(key_code, event):
                return True
            try:
                if self.orig_key_listener is not None:
                    return bool(self.orig_key_listener.onKey(view, key_code, event))
            except Exception:
                pass
            return False

    class NativeInputDeviceListener(PythonJavaClass):
        __javainterfaces__ = ["android/hardware/input/InputManager$InputDeviceListener"]
        __javacontext__ = "app"

        def __init__(self, handler):
            super().__init__()
            self.handler = handler

        @java_method("(I)V")
        def onInputDeviceAdded(self, device_id):
            self.handler._on_android_device_event("ADDED", int(device_id))

        @java_method("(I)V")
        def onInputDeviceRemoved(self, device_id):
            self.handler._on_android_device_event("REMOVED", int(device_id))

        @java_method("(I)V")
        def onInputDeviceChanged(self, device_id):
            self.handler._on_android_device_event("CHANGED", int(device_id))

    return NativeMotionListener, NativeKeyListener, NativeInputDeviceListener


class USBGamepadHandler:
    """Hot-plug safe Android Native + SDL2 fallback USB OTG gamepad handler."""

    BTN_NAMES = {
        0: "A", 1: "B", 2: "X", 3: "Y",
        4: "L1", 5: "R1", 6: "SEL", 7: "ST",
        8: "HOME", 9: "L3", 10: "R3"
    }

    def __init__(self, app):
        self.app = app
        self._init_time = time.monotonic()
        self.usb_connected = False
        self.usb_device_name = "OTG Not Detected"

        self.native_hooked = False
        self.hid_kill_status = "Pending"
        self.hook_status = "Pending"
        self.last_dev_event = "None"
        self.cnt_motion = 0
        self.cnt_key = 0
        self.cnt_sdl = 0
        self._last_native_ts = 0.0

        self._motion_listener = None
        self._key_listener = None
        self._input_dev_listener = None
        self._input_mgr_ref = None
        self._surface_ref = None
        self._right_axes_cache = {}
        self._digital_l2 = False
        self._digital_r2 = False
        self._dpad_keys = {"u": False, "d": False, "l": False, "r": False}

        self.raw_axes = {0: 0, 1: 0, 2: 0, 3: 0, 4: -32768, 5: -32768}
        self.hat = (0, 0)
        self.pressed_buttons = set()

        self._release_sdl_hid_manager()
        Clock.schedule_once(lambda dt: self._init_android_hotplug(), 0.25)
        Clock.schedule_once(lambda dt: self._retry_hook_if_needed(), 1.2)
        self._poll_ev = Clock.schedule_interval(lambda dt: self.scan_usb_otg(show_diag=False), 1.0)

    def _reset_inputs(self):
        """Failsafe: OTG unplug thay to badhi values 0 par reset kari de."""
        self.raw_axes = {0: 0, 1: 0, 2: 0, 3: 0, 4: -32768, 5: -32768}
        self.hat = (0, 0)
        self.pressed_buttons.clear()
        self._digital_l2 = False
        self._digital_r2 = False
        self._dpad_keys = {"u": False, "d": False, "l": False, "r": False}

    def _init_android_hotplug(self):
        self._release_sdl_hid_manager()
        self._attach_native_listeners()
        self._poll_sdl_controllers()
        self.scan_usb_otg(show_diag=False)

    def _retry_hook_if_needed(self):
        if not self.native_hooked:
            self._attach_native_listeners()

    def _release_sdl_hid_manager(self):
        """SDL2 HIDDeviceManager ne safely release kare 6e (AccessibleObject cast sathe)."""
        try:
            from jnius import autoclass
            Class = autoclass("java.lang.Class")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            HIDDeviceManager = autoclass("org.libsdl.app.HIDDeviceManager")

            activity = PythonActivity.mActivity
            steps = []

            if activity is not None:
                cls = activity.getClass()
                while cls is not None:
                    try:
                        f = cls.getDeclaredField("mHIDDeviceManager")
                        _make_accessible(f)
                        mgr = f.get(activity)
                        if mgr is not None:
                            HIDDeviceManager.release(mgr)
                            f.set(activity, None)
                            steps.append("inst:released")
                        else:
                            steps.append("inst:null")
                        break
                    except Exception:
                        cls = cls.getSuperclass()

            hid_cls = Class.forName("org.libsdl.app.HIDDeviceManager")
            f_sm = hid_cls.getDeclaredField("sManager")
            _make_accessible(f_sm)
            sm = f_sm.get(None)

            if sm is not None:
                for _ in range(6):
                    cur = f_sm.get(None)
                    if cur is None:
                        break
                    HIDDeviceManager.release(cur)

                cur = f_sm.get(None)
                if cur is not None:
                    for m in hid_cls.getDeclaredMethods():
                        if m.getName() == "close" and len(m.getParameterTypes()) == 0:
                            _make_accessible(m)
                            m.invoke(cur, None)
                            break
                    f_sm.set(None, None)
                    try:
                        f_rc = hid_cls.getDeclaredField("sManagerRefCount")
                        _make_accessible(f_rc)
                        f_rc.setInt(None, 0)
                    except Exception:
                        pass
                steps.append("static:closed")
            else:
                steps.append("static:null")

            self.hid_kill_status = "OK (" + ", ".join(steps) + ")"
        except ImportError:
            self.hid_kill_status = "Non-Android"
        except Exception as e:
            self.hid_kill_status = f"ERR: {str(e)[:45]}"

    def _poll_sdl_controllers(self):
        try:
            from jnius import autoclass
            from android.runnable import run_on_ui_thread
            SDLControllerManager = autoclass("org.libsdl.app.SDLControllerManager")

            @run_on_ui_thread
            def _poll():
                try:
                    SDLControllerManager.pollInputDevices()
                except Exception:
                    pass

            _poll()
        except Exception:
            pass

    def _attach_native_listeners(self):
        """ViewGroup cast thi SDLSurface shodhine Motion/Key + InputDeviceListener lagave 6e."""
        try:
            from jnius import autoclass, cast
            from android.runnable import run_on_ui_thread

            NativeMotionListener, NativeKeyListener, NativeInputDeviceListener = _build_android_listeners()
            Class = autoclass("java.lang.Class")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            SDLActivity = autoclass("org.libsdl.app.SDLActivity")
            Context = autoclass("android.content.Context")

            @run_on_ui_thread
            def _do_attach():
                try:
                    vg_cls = Class.forName("android.view.ViewGroup")
                    key_iface_cls = Class.forName("android.view.View$OnKeyListener")

                    content = None
                    try:
                        content = SDLActivity.getContentView()
                    except Exception:
                        pass

                    act = PythonActivity.mActivity
                    if content is None and act is not None:
                        content = act.getWindow().getDecorView()

                    views = []
                    _collect_views(content, vg_cls, views)

                    surface = None
                    for v in views:
                        cname = str(v.getClass().getName())
                        if "SDLSurface" in cname or "SurfaceView" in cname:
                            surface = v
                            break

                    if surface is None and views:
                        surface = views[-1]

                    if surface is None:
                        self.hook_status = "No Surface Found"
                        return

                    orig_key = None
                    try:
                        if key_iface_cls.isInstance(surface):
                            orig_key = cast("android.view.View$OnKeyListener", surface)
                    except Exception:
                        pass

                    self._surface_ref = surface
                    self._motion_listener = NativeMotionListener(self)
                    self._key_listener = NativeKeyListener(self, orig_key)

                    # Surface + ContentView banne par attach karo
                    surface.setOnGenericMotionListener(self._motion_listener)
                    surface.setOnKeyListener(self._key_listener)
                    if content is not None and content != surface:
                        content.setOnGenericMotionListener(self._motion_listener)

                    surface.setFocusable(True)
                    surface.setFocusableInTouchMode(True)
                    surface.requestFocus()

                    # Hot-plug InputDeviceListener register karo
                    im_ok = False
                    try:
                        if act is not None and self._input_dev_listener is None:
                            im = act.getSystemService(Context.INPUT_SERVICE)
                            if im is not None:
                                self._input_mgr_ref = im
                                self._input_dev_listener = NativeInputDeviceListener(self)
                                im.registerInputDeviceListener(self._input_dev_listener, None)
                                im_ok = True
                        elif self._input_dev_listener is not None:
                            im_ok = True
                    except Exception:
                        pass

                    sname = str(surface.getClass().getSimpleName())
                    self.native_hooked = True
                    self.hook_status = f"OK ({sname}, IM={'Y' if im_ok else 'N'})"
                except Exception as e:
                    self.hook_status = f"ERR: {str(e)[:45]}"

            _do_attach()
        except ImportError:
            self.hook_status = "Non-Android"
        except Exception as e:
            self.hook_status = f"ERR: {str(e)[:45]}"

    def _on_android_device_event(self, evt_type, device_id):
        self.last_dev_event = f"{evt_type} #{device_id}"
        self._right_axes_cache.pop(device_id, None)
        if evt_type in ("ADDED", "CHANGED"):
            self._release_sdl_hid_manager()
            self._refocus_surface()
            self._poll_sdl_controllers()
        elif evt_type == "REMOVED":
            self._reset_inputs()
        Clock.schedule_once(lambda dt: self.scan_usb_otg(show_diag=False), 0.15)

    def _refocus_surface(self):
        if self._surface_ref is None:
            return
        try:
            from android.runnable import run_on_ui_thread

            @run_on_ui_thread
            def _focus():
                try:
                    self._surface_ref.setFocusable(True)
                    self._surface_ref.setFocusableInTouchMode(True)
                    self._surface_ref.requestFocus()
                except Exception:
                    pass

            _focus()
        except Exception:
            pass

    def on_app_resume(self):
        self._release_sdl_hid_manager()
        if not self.native_hooked:
            self._attach_native_listeners()
        else:
            self._refocus_surface()
        self._poll_sdl_controllers()
        self.scan_usb_otg(show_diag=False)

    def _get_diagnostic_report(self):
        lines = [
            f"HID Kill : {self.hid_kill_status}",
            f"Hook     : {self.hook_status}",
            f"Last Evt : {self.last_dev_event}",
            f"Events   : Motion={self.cnt_motion}  Key={self.cnt_key}  SDL={self.cnt_sdl}",
            ""
        ]
        try:
            from jnius import autoclass
            InputDevice = autoclass("android.view.InputDevice")
            pads = []
            for did in (InputDevice.getDeviceIds() or []):
                dev = InputDevice.getDevice(int(did))
                if dev is None:
                    continue
                src = int(dev.getSources())
                if ((src & SOURCE_JOYSTICK) == SOURCE_JOYSTICK) or ((src & SOURCE_GAMEPAD) == SOURCE_GAMEPAD):
                    pads.append(f"#{did}: {dev.getName()} (0x{src:x})")
            lines.append("InputDevice Gamepads:")
            lines.extend(["  " + p for p in pads] if pads else ["  (None found)"])

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Context = autoclass("android.content.Context")
            usb_mgr = PythonActivity.mActivity.getSystemService(Context.USB_SERVICE)
            dev_map = usb_mgr.getDeviceList()
            usbs = []
            if dev_map and dev_map.size() > 0:
                it = dev_map.values().iterator()
                while it.hasNext():
                    d = it.next()
                    usbs.append(
                        f"{d.getProductName()} [{hex(d.getVendorId())}:{hex(d.getProductId())}] "
                        f"perm={usb_mgr.hasPermission(d)}"
                    )
            lines.append("")
            lines.append("Raw USB OTG Devices:")
            lines.extend(["  " + u for u in usbs] if usbs else ["  (None found)"])
        except Exception as e:
            lines.append(f"Diag err: {e}")
        return "\n".join(lines)

    def _open_diag_popup(self):
        root = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(10))
        lbl = Label(
            text=self._get_diagnostic_report(),
            halign="left",
            valign="top",
            font_size="12sp"
        )
        lbl.bind(size=lambda inst, s: setattr(inst, "text_size", (s[0] - dp(8), s[1])))
        root.add_widget(lbl)

        pop = Popup(title="USB / OTG Diagnostics", content=root, size_hint=(0.94, 0.72))
        btn = Button(text="CLOSE", size_hint_y=None, height=dp(44))
        btn.bind(on_release=pop.dismiss)
        root.add_widget(btn)
        pop.open()

    def scan_usb_otg(self, show_diag=True):
        """Android InputManager + UsbManager banne thi live gamepad/OTG scan kare 6e."""
        user_clicked = show_diag and (time.monotonic() - self._init_time > 2.0)
        if user_clicked:
            self._release_sdl_hid_manager()
            if not self.native_hooked:
                self._attach_native_listeners()
            else:
                self._refocus_surface()
            self._poll_sdl_controllers()

        try:
            from jnius import autoclass
            InputDevice = autoclass("android.view.InputDevice")

            found_name = None
            dev_ids = InputDevice.getDeviceIds()
            if dev_ids is not None:
                for did in dev_ids:
                    dev = InputDevice.getDevice(int(did))
                    if dev is None:
                        continue
                    src = int(dev.getSources())
                    is_pad = (
                        ((src & SOURCE_JOYSTICK) == SOURCE_JOYSTICK)
                        or ((src & SOURCE_GAMEPAD) == SOURCE_GAMEPAD)
                    )
                    if is_pad:
                        found_name = str(dev.getName() or f"Gamepad #{did}")[:22]
                        break

            if found_name:
                if not self.usb_connected:
                    self._refocus_surface()
                self.usb_connected = True
                self.usb_device_name = found_name
                if user_clicked:
                    self._open_diag_popup()
                return True, self.usb_device_name

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Context = autoclass("android.content.Context")
            usb_mgr = PythonActivity.mActivity.getSystemService(Context.USB_SERVICE)
            dev_map = usb_mgr.getDeviceList()
            if dev_map and dev_map.size() > 0:
                if self.usb_connected:
                    self._reset_inputs()
                self.usb_connected = False
                self.usb_device_name = "OTG In - Pair Remote"
                if user_clicked:
                    self._open_diag_popup()
                return False, self.usb_device_name

            if self.usb_connected:
                self._reset_inputs()
            self.usb_connected = False
            self.usb_device_name = "No USB OTG Found"
            if user_clicked:
                self._open_diag_popup()
            return False, self.usb_device_name
        except Exception:
            if not self.usb_connected:
                self.usb_device_name = "HID Ready (Move Stick)"
            if user_clicked:
                self._open_diag_popup()
            return self.usb_connected, self.usb_device_name

    # --- Android Native Hot-Plug Input Handlers ---
    def _detect_right_stick_axes(self, event):
        did = int(event.getDeviceId())
        if did in self._right_axes_cache:
            return self._right_axes_cache[did]
        rx_ax, ry_ax = AXIS_Z, AXIS_RZ
        try:
            dev = event.getDevice()
            if dev is not None:
                has_z = dev.getMotionRange(AXIS_Z) is not None
                has_rz = dev.getMotionRange(AXIS_RZ) is not None
                has_rx = dev.getMotionRange(AXIS_RX) is not None
                has_ry = dev.getMotionRange(AXIS_RY) is not None
                if (not has_z or not has_rz) and has_rx and has_ry:
                    rx_ax, ry_ax = AXIS_RX, AXIS_RY
        except Exception:
            pass
        self._right_axes_cache[did] = (rx_ax, ry_ax)
        return rx_ax, ry_ax

    def _handle_native_motion(self, event):
        try:
            src = int(event.getSource())
            if (src & SOURCE_CLASS_JOYSTICK) == 0:
                return False
            if int(event.getAction()) != ACTION_MOVE:
                return False

            self._last_native_ts = time.monotonic()
            self.cnt_motion += 1
            self.usb_connected = True

            rx_ax, ry_ax = self._detect_right_stick_axes(event)
            lx = float(event.getAxisValue(AXIS_X))
            ly = float(event.getAxisValue(AXIS_Y))
            rx = float(event.getAxisValue(rx_ax))
            ry = float(event.getAxisValue(ry_ax))

            l2 = max(
                float(event.getAxisValue(AXIS_LTRIGGER)),
                float(event.getAxisValue(AXIS_BRAKE)),
                1.0 if self._digital_l2 else 0.0
            )
            r2 = max(
                float(event.getAxisValue(AXIS_RTRIGGER)),
                float(event.getAxisValue(AXIS_GAS)),
                1.0 if self._digital_r2 else 0.0
            )

            self.raw_axes[0] = int(max(-1.0, min(1.0, lx)) * 32767)
            self.raw_axes[1] = int(max(-1.0, min(1.0, ly)) * 32767)
            self.raw_axes[2] = int(max(-1.0, min(1.0, rx)) * 32767)
            self.raw_axes[3] = int(max(-1.0, min(1.0, ry)) * 32767)
            self.raw_axes[4] = int(max(0.0, min(1.0, l2)) * 65535 - 32768)
            self.raw_axes[5] = int(max(0.0, min(1.0, r2)) * 65535 - 32768)

            hx = int(round(float(event.getAxisValue(AXIS_HAT_X))))
            hy = int(round(float(event.getAxisValue(AXIS_HAT_Y))))
            self.hat = (hx, -hy)
            return True
        except Exception:
            return False

    def _handle_native_key(self, key_code, event):
        try:
            kc = int(key_code)
            act = int(event.getAction())
            src = int(event.getSource())
            is_pad_src = (
                ((src & SOURCE_GAMEPAD) == SOURCE_GAMEPAD)
                or ((src & SOURCE_JOYSTICK) == SOURCE_JOYSTICK)
                or ((src & SOURCE_DPAD) == SOURCE_DPAD)
            )

            if kc in ANDROID_BTN_MAP:
                self._last_native_ts = time.monotonic()
                self.cnt_key += 1
                self.usb_connected = True
                bid = ANDROID_BTN_MAP[kc]
                if act == ACTION_DOWN:
                    self.pressed_buttons.add(bid)
                elif act == ACTION_UP:
                    self.pressed_buttons.discard(bid)
                return True

            if kc == KEYCODE_BUTTON_L2:
                self._last_native_ts = time.monotonic()
                self.cnt_key += 1
                self.usb_connected = True
                self._digital_l2 = (act == ACTION_DOWN)
                self.raw_axes[4] = 32767 if self._digital_l2 else -32768
                return True

            if kc == KEYCODE_BUTTON_R2:
                self._last_native_ts = time.monotonic()
                self.cnt_key += 1
                self.usb_connected = True
                self._digital_r2 = (act == ACTION_DOWN)
                self.raw_axes[5] = 32767 if self._digital_r2 else -32768
                return True

            if is_pad_src and kc in (
                KEYCODE_DPAD_UP, KEYCODE_DPAD_DOWN, KEYCODE_DPAD_LEFT, KEYCODE_DPAD_RIGHT
            ):
                self._last_native_ts = time.monotonic()
                self.cnt_key += 1
                self.usb_connected = True
                down = (act == ACTION_DOWN)
                if kc == KEYCODE_DPAD_UP:
                    self._dpad_keys["u"] = down
                elif kc == KEYCODE_DPAD_DOWN:
                    self._dpad_keys["d"] = down
                elif kc == KEYCODE_DPAD_LEFT:
                    self._dpad_keys["l"] = down
                elif kc == KEYCODE_DPAD_RIGHT:
                    self._dpad_keys["r"] = down
                dx = (1 if self._dpad_keys["r"] else 0) - (1 if self._dpad_keys["l"] else 0)
                dy = (1 if self._dpad_keys["u"] else 0) - (1 if self._dpad_keys["d"] else 0)
                self.hat = (dx, dy)
                return True

            return False
        except Exception:
            return False

    # --- Kivy SDL2 Fallback Callbacks ---
    def _native_recently_active(self):
        return (time.monotonic() - self._last_native_ts) < 2.0

    def on_joy_axis(self, win, stickid, axisid, value):
        if self._native_recently_active():
            return
        self.cnt_sdl += 1
        self.usb_connected = True
        if "Ready" in self.usb_device_name or "No USB" in self.usb_device_name:
            self.usb_device_name = f"Gamepad #{stickid} Active"
        self.raw_axes[axisid] = int(value)

    def on_joy_hat(self, win, stickid, hatid, value):
        if self._native_recently_active():
            return
        self.cnt_sdl += 1
        self.usb_connected = True
        self.hat = (int(value[0]), int(value[1]))

    def on_joy_button_down(self, win, stickid, buttonid):
        if self._native_recently_active():
            return
        self.cnt_sdl += 1
        self.usb_connected = True
        self.pressed_buttons.add(int(buttonid))

    def on_joy_button_up(self, win, stickid, buttonid):
        if self._native_recently_active():
            return
        self.pressed_buttons.discard(int(buttonid))

    # --- Data Modification Logic ---
    def _process_stick(self, raw_val, deadzone_pct, invert, output_mode):
        norm = max(-1.0, min(1.0, raw_val / 32767.0))
        dz = deadzone_pct / 100.0
        if abs(norm) < dz:
            norm = 0.0
        else:
            sign = 1.0 if norm > 0 else -1.0
            norm = sign * ((abs(norm) - dz) / max(0.01, 1.0 - dz))

        if invert:
            norm = -norm

        if output_mode == "byte_255":
            out = int(round((norm + 1.0) * 127.5))
            out = max(0, min(255, out))
        else:
            out = int(round(norm * 100))
            out = max(-100, min(100, out))
        return out, norm

    def _process_trigger(self, raw_val, output_mode):
        norm = max(0.0, min(1.0, (raw_val + 32768.0) / 65535.0))
        if norm < 0.05:
            norm = 0.0
        if output_mode == "byte_255":
            return int(round(norm * 255)), norm
        return int(round(norm * 100)), norm

    def get_modified_data(self):
        cfg = self.app.settings.get("usb", {})
        dz = cfg.get("deadzone", 12)
        mode = cfg.get("output_mode", "signed_100")
        amap = cfg.get("axis_map", {"lx": 0, "ly": 1, "rx": 2, "ry": 3, "l2": 4, "r2": 5})

        lx, nlx = self._process_stick(self.raw_axes.get(amap["lx"], 0), dz, cfg.get("invert_lx", False), mode)
        ly, nly = self._process_stick(self.raw_axes.get(amap["ly"], 0), dz, cfg.get("invert_ly", True), mode)
        rx, nrx = self._process_stick(self.raw_axes.get(amap["rx"], 0), dz, cfg.get("invert_rx", False), mode)
        ry, nry = self._process_stick(self.raw_axes.get(amap["ry"], 0), dz, cfg.get("invert_ry", True), mode)
        l2, nl2 = self._process_trigger(self.raw_axes.get(amap["l2"], -32768), mode)
        r2, nr2 = self._process_trigger(self.raw_axes.get(amap["r2"], -32768), mode)

        btns_snapshot = sorted(list(self.pressed_buttons))
        btn_mask = 0
        for b in btns_snapshot:
            if 0 <= b < 16:
                btn_mask |= (1 << b)

        return {
            "lx": lx, "ly": ly,
            "rx": rx, "ry": ry,
            "l2": l2, "r2": r2,
            "dx": self.hat[0], "dy": self.hat[1],
            "btn_mask": btn_mask,
            "buttons": btns_snapshot,
            "norm": {"lx": nlx, "ly": nly, "rx": nrx, "ry": nry, "l2": nl2, "r2": nr2}
        }

    def cleanup(self):
        if self._poll_ev:
            self._poll_ev.cancel()
        try:
            if self._input_mgr_ref is not None and self._input_dev_listener is not None:
                self._input_mgr_ref.unregisterInputDeviceListener(self._input_dev_listener)
        except Exception:
            pass
