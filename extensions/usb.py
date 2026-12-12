class USBGamepadHandler:
    """Captures USB OTG HID gamepad events and modifies values per setting.json."""

    BTN_NAMES = {
        0: "A", 1: "B", 2: "X", 3: "Y",
        4: "L1", 5: "R1", 6: "SEL", 7: "ST",
        8: "HOME", 9: "L3", 10: "R3"
    }

    def __init__(self, app):
        self.app = app
        self.usb_connected = False
        self.usb_device_name = "OTG Not Detected"
        self.raw_axes = {0: 0, 1: 0, 2: 0, 3: 0, 4: -32768, 5: -32768}
        self.hat = (0, 0)
        self.pressed_buttons = set()

    def scan_usb_otg(self):
        """Checks Android UsbManager for plugged-in 2.4GHz OTG dongle."""
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Context = autoclass("android.content.Context")
            activity = PythonActivity.mActivity
            usb_mgr = activity.getSystemService(Context.USB_SERVICE)
            dev_map = usb_mgr.getDeviceList()

            if dev_map and dev_map.size() > 0:
                it = dev_map.values().iterator()
                names = []
                while it.hasNext():
                    dev = it.next()
                    pname = dev.getProductName() or f"USB {hex(dev.getVendorId())}"
                    names.append(str(pname))
                self.usb_connected = True
                self.usb_device_name = names[0][:22]
                return True, self.usb_device_name
            else:
                self.usb_connected = False
                self.usb_device_name = "No USB OTG Found"
                return False, self.usb_device_name
        except Exception:
            # Pydroid 3 / Desktop fallback: SDL2 still receives HID gamepad input
            self.usb_device_name = "HID Ready (Move Stick)"
            return self.usb_connected, self.usb_device_name

    # --- Kivy SDL2 Joystick Callbacks ---
    def on_joy_axis(self, win, stickid, axisid, value):
        self.usb_connected = True
        if "Ready" in self.usb_device_name or "No USB" in self.usb_device_name:
            self.usb_device_name = f"Gamepad #{stickid} Active"
        self.raw_axes[axisid] = int(value)

    def on_joy_hat(self, win, stickid, hatid, value):
        self.usb_connected = True
        self.hat = (int(value[0]), int(value[1]))

    def on_joy_button_down(self, win, stickid, buttonid):
        self.usb_connected = True
        self.pressed_buttons.add(int(buttonid))

    def on_joy_button_up(self, win, stickid, buttonid):
        self.pressed_buttons.discard(int(buttonid))

    # --- Data Modification Logic ---
    def _process_stick(self, raw_val, deadzone_pct, invert, output_mode):
        norm = max(-1.0, min(1.0, raw_val / 32767.0))
        dz = deadzone_pct / 100.0
        if abs(norm) < dz:
            norm = 0.0
        else:
            # Smooth rescale outside deadzone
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
        # SDL2 triggers usually range from -32768 (released) to 32767 (pressed)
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

        btn_mask = 0
        for b in self.pressed_buttons:
            if 0 <= b < 16:
                btn_mask |= (1 << b)

        return {
            "lx": lx, "ly": ly,
            "rx": rx, "ry": ry,
            "l2": l2, "r2": r2,
            "dx": self.hat[0], "dy": self.hat[1],
            "btn_mask": btn_mask,
            "buttons": sorted(list(self.pressed_buttons)),
            "norm": {"lx": nlx, "ly": nly, "rx": nrx, "ry": nry, "l2": nl2, "r2": nr2}
        }
