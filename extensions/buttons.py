from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.slider import Slider


class ButtonManager:
    """Manages all cards, buttons, popups & 12x26 grid positions."""

    def __init__(self, app, grid, grafics, guide_mod):
        self.app = app
        self.grid = grid
        self.g = grafics
        self.guide_mod = guide_mod
        self.widgets = {}
        self.btn_chips = {}
        self._build_all()

    def _pos(self, key, default_rect):
        return self.app.settings.get("layout", {}).get(key, default_rect)

    def add_custom_button(self, wid_id, text, col, row, w, h, callback, border_hex=None):
        """Helper to add any new button on the 12x26 grid in 1 line."""
        btn = self.g.CyanButton(text=text, border_hex=border_hex)
        btn.bind(on_release=callback)
        self.widgets[wid_id] = btn
        self.grid.add_grid_widget(wid_id, btn, col, row, w, h)
        return btn

    def remove_item(self, wid_id):
        """Remove any button or card from the 12x26 grid."""
        self.grid.remove_grid_widget(wid_id)
        self.widgets.pop(wid_id, None)

    def _build_all(self):
        # 1. USB Header Status Card
        c, r, w, h = self._pos("header_usb", [0, 0, 6, 2])
        usb_card = self.g.DarkCard(orientation="vertical", padding=dp(6))
        self.lbl_usb = Label(text="USB: Checking...", font_size="12sp", bold=True, color=self.g.rgba(self.g.THEME["warn"]))
        usb_card.add_widget(self.lbl_usb)
        self.widgets["header_usb"] = usb_card
        self.grid.add_grid_widget("header_usb", usb_card, c, r, w, h)

        # 2. Bluetooth Header Status Card
        c, r, w, h = self._pos("header_bt", [6, 0, 6, 2])
        bt_card = self.g.DarkCard(orientation="vertical", padding=dp(6))
        self.lbl_bt = Label(text="BT: Disconnected", font_size="12sp", bold=True, color=self.g.rgba(self.g.THEME["err"]))
        bt_card.add_widget(self.lbl_bt)
        self.widgets["header_bt"] = bt_card
        self.grid.add_grid_widget("header_bt", bt_card, c, r, w, h)

        # 3. Dual Analog Stick Live Visual Card
        c, r, w, h = self._pos("stick_card", [0, 2, 12, 7])
        stick_card = self.g.DarkCard(orientation="vertical", padding=dp(6))
        self.stick_canvas = self.g.DualStickCanvas()
        self.lbl_axes = Label(
            text="LX:0  LY:0  |  RX:0  RY:0  |  L2:0 R2:0",
            size_hint_y=None, height=dp(22), font_size="12sp",
            color=self.g.rgba(self.g.THEME["accent"])
        )
        stick_card.add_widget(self.stick_canvas)
        stick_card.add_widget(self.lbl_axes)
        self.widgets["stick_card"] = stick_card
        self.grid.add_grid_widget("stick_card", stick_card, c, r, w, h)

        # 4. Live Button & D-Pad Indicator Card
        c, r, w, h = self._pos("btn_status_card", [0, 9, 12, 4])
        btn_card = self.g.DarkCard(orientation="vertical", padding=dp(6), spacing=dp(4))
        self.lbl_dpad = Label(
            text="D-PAD: (0, 0)   |   MASK: 0",
            size_hint_y=None, height=dp(20), font_size="12sp",
            color=self.g.rgba(self.g.THEME["muted"])
        )
        chip_grid = GridLayout(cols=6, spacing=dp(4))
        for b_id in [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
            name = self.app.usb.BTN_NAMES.get(b_id, f"B{b_id}")
            chip = self.g.DarkCard(bg_hex="#080C10", radius=6)
            lbl = Label(text=name, font_size="11sp", bold=True, color=self.g.rgba(self.g.THEME["muted"]))
            chip.add_widget(lbl)
            self.btn_chips[b_id] = (chip, lbl)
            chip_grid.add_widget(chip)
        btn_card.add_widget(self.lbl_dpad)
        btn_card.add_widget(chip_grid)
        self.widgets["btn_status_card"] = btn_card
        self.grid.add_grid_widget("btn_status_card", btn_card, c, r, w, h)

        # 5. Live Packet Monitor Card
        c, r, w, h = self._pos("packet_card", [0, 13, 12, 4])
        pkt_card = self.g.DarkCard(orientation="vertical", padding=dp(8), spacing=dp(2))
        self.lbl_pkt_title = Label(
            text="HC-05 TX PACKET (0 sent)",
            size_hint_y=None, height=dp(20), font_size="11sp",
            color=self.g.rgba(self.g.THEME["muted"])
        )
        self.lbl_pkt_val = Label(
            text="<0,0,0,0,0,0,0,0,0>",
            font_size="15sp", bold=True,
            color=self.g.rgba(self.g.THEME["accent"])
        )
        pkt_card.add_widget(self.lbl_pkt_title)
        pkt_card.add_widget(self.lbl_pkt_val)
        self.widgets["packet_card"] = pkt_card
        self.grid.add_grid_widget("packet_card", pkt_card, c, r, w, h)

        # 6. Action Buttons
        c, r, w, h = self._pos("btn_bt_connect", [0, 17, 6, 3])
        self.btn_bt = self.add_custom_button(
            "btn_bt_connect", "CONNECT HC-05", c, r, w, h, lambda *a: self.open_bt_popup()
        )

        c, r, w, h = self._pos("btn_usb_scan", [6, 17, 6, 3])
        self.add_custom_button(
            "btn_usb_scan", "SCAN USB OTG", c, r, w, h, lambda *a: self.app.usb.scan_usb_otg()
        )

        c, r, w, h = self._pos("btn_tx_toggle", [0, 20, 6, 3])
        tx_on = self.app.settings["bluetooth"].get("tx_enabled", True)
        self.btn_tx = self.add_custom_button(
            "btn_tx_toggle",
            "TX: ON" if tx_on else "TX: PAUSED",
            c, r, w, h,
            self.toggle_tx,
            border_hex=self.g.THEME["ok"] if tx_on else self.g.THEME["warn"]
        )

        c, r, w, h = self._pos("btn_settings", [6, 20, 6, 3])
        self.add_custom_button(
            "btn_settings", "SETTINGS", c, r, w, h, lambda *a: self.open_settings_popup()
        )

        c, r, w, h = self._pos("btn_guide", [0, 23, 12, 3])
        self.add_custom_button(
            "btn_guide", "USER GUIDE (FULL WORKING)", c, r, w, h,
            lambda *a: self.guide_mod.open_guide_popup(self.app, self.g),
            border_hex=self.g.THEME["border"]
        )

    def toggle_tx(self, *args):
        cur = not self.app.settings["bluetooth"].get("tx_enabled", True)
        self.app.settings["bluetooth"]["tx_enabled"] = cur
        self.app.save_settings()
        self.btn_tx.text = "TX: ON" if cur else "TX: PAUSED"
        self.btn_tx.set_style(border_hex=self.g.THEME["ok"] if cur else self.g.THEME["warn"])

    def update_ui(self, mod, pkt):
        # USB header
        self.lbl_usb.text = f"USB: {self.app.usb.usb_device_name}"
        u_col = self.g.THEME["ok"] if self.app.usb.usb_connected else self.g.THEME["warn"]
        self.lbl_usb.color = self.g.rgba(u_col)
        self.widgets["header_usb"].set_border_color(u_col)

        # BT header
        self.lbl_bt.text = self.app.bt.status_text
        b_col = self.g.THEME["ok"] if self.app.bt.connected else self.g.THEME["err"]
        self.lbl_bt.color = self.g.rgba(b_col)
        self.widgets["header_bt"].set_border_color(b_col)
        self.btn_bt.text = "DISCONNECT BT" if self.app.bt.connected else "CONNECT HC-05"

        # Stick visualizer
        dz = self.app.settings["usb"].get("deadzone", 12)
        self.stick_canvas.update_sticks(mod["norm"], dz)
        self.lbl_axes.text = (
            f"LX:{mod['lx']}  LY:{mod['ly']}  |  "
            f"RX:{mod['rx']}  RY:{mod['ry']}  |  L2:{mod['l2']} R2:{mod['r2']}"
        )

        # Buttons & D-pad
        self.lbl_dpad.text = f"D-PAD: ({mod['dx']}, {mod['dy']})   |   MASK: {mod['btn_mask']}"
        active_set = set(mod["buttons"])
        for b_id, (chip, lbl) in self.btn_chips.items():
            if b_id in active_set:
                chip.set_border_color(self.g.THEME["accent"])
                lbl.color = self.g.rgba(self.g.THEME["accent"])
            else:
                chip.set_border_color(self.g.THEME["border"])
                lbl.color = self.g.rgba(self.g.THEME["muted"])

        # Packet monitor
        self.lbl_pkt_title.text = f"HC-05 TX PACKET ({self.app.bt.tx_count} sent)"
        self.lbl_pkt_val.text = pkt.strip()

    def open_bt_popup(self):
        if self.app.bt.connected:
            self.app.bt.disconnect()
            return

        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(10))
        scroll = ScrollView()
        lst = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
        lst.bind(minimum_height=lst.setter("height"))

        devices = self.app.bt.get_paired_devices()
        pop = Popup(
            title="Select Paired HC-05",
            content=box,
            size_hint=(0.9, 0.7),
            separator_color=self.g.rgba(self.g.THEME["accent"])
        )

        if not devices:
            lst.add_widget(Label(text="Koi paired BT device nathi.\nAndroid Settings ma HC-05 pair karo.", size_hint_y=None, height=dp(60)))
        else:
            for name, mac in devices:
                btn = self.g.CyanButton(text=f"{name}\n{mac}", size_hint_y=None, height=dp(52))
                btn.bind(on_release=lambda inst, n=name, m=mac: (self.app.bt.connect(n, m), pop.dismiss()))
                lst.add_widget(btn)

        scroll.add_widget(lst)
        box.add_widget(scroll)
        close_btn = self.g.CyanButton(text="CLOSE", size_hint_y=None, height=dp(44), border_hex=self.g.THEME["err"])
        close_btn.bind(on_release=pop.dismiss)
        box.add_widget(close_btn)
        pop.open()

    def open_settings_popup(self):
        usb_cfg = self.app.settings["usb"]
        bt_cfg = self.app.settings["bluetooth"]
        grid_cfg = self.app.settings["grid"]

        root = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(10))

        # Deadzone slider
        lbl_dz = Label(text=f"Stick Deadzone: {usb_cfg['deadzone']}%", size_hint_y=None, height=dp(26))
        sld_dz = Slider(min=0, max=40, step=1, value=usb_cfg["deadzone"], size_hint_y=None, height=dp(36))
        def on_dz(inst, val):
            usb_cfg["deadzone"] = int(val)
            lbl_dz.text = f"Stick Deadzone: {int(val)}%"
        sld_dz.bind(value=on_dz)

        # TX interval slider
        lbl_tx = Label(text=f"BT Send Interval: {bt_cfg['tx_interval_ms']} ms", size_hint_y=None, height=dp(26))
        sld_tx = Slider(min=20, max=200, step=10, value=bt_cfg["tx_interval_ms"], size_hint_y=None, height=dp(36))
        def on_tx(inst, val):
            bt_cfg["tx_interval_ms"] = int(val)
            lbl_tx.text = f"BT Send Interval: {int(val)} ms"
        sld_tx.bind(value=on_tx)

        # Output range toggle
        btn_mode = self.g.CyanButton(
            text=f"Scale Mode: {usb_cfg['output_mode']} (-100..100 / 0..255)",
            size_hint_y=None, height=dp(42)
        )
        def toggle_mode(*a):
            usb_cfg["output_mode"] = "byte_255" if usb_cfg["output_mode"] == "signed_100" else "signed_100"
            btn_mode.text = f"Scale Mode: {usb_cfg['output_mode']}"
        btn_mode.bind(on_release=toggle_mode)

        # Invert Y toggle
        btn_inv = self.g.CyanButton(
            text=f"Invert LY & RY: {'ON' if usb_cfg['invert_ly'] else 'OFF'}",
            size_hint_y=None, height=dp(42)
        )
        def toggle_inv(*a):
            nv = not usb_cfg["invert_ly"]
            usb_cfg["invert_ly"] = nv
            usb_cfg["invert_ry"] = nv
            btn_inv.text = f"Invert LY & RY: {'ON' if nv else 'OFF'}"
        btn_inv.bind(on_release=toggle_inv)

        # Debug 12x26 grid toggle
        btn_grid = self.g.CyanButton(
            text=f"Show 12x26 Grid Lines: {'ON' if grid_cfg['show_debug_grid'] else 'OFF'}",
            size_hint_y=None, height=dp(42)
        )
        def toggle_grid(*a):
            nv = not grid_cfg["show_debug_grid"]
            grid_cfg["show_debug_grid"] = nv
            self.grid.set_debug_grid(nv)
            btn_grid.text = f"Show 12x26 Grid Lines: {'ON' if nv else 'OFF'}"
        btn_grid.bind(on_release=toggle_grid)

        for w in [lbl_dz, sld_dz, lbl_tx, sld_tx, btn_mode, btn_inv, btn_grid]:
            root.add_widget(w)

        pop = Popup(
            title="APK Settings (setting.json)",
            content=root,
            size_hint=(0.92, 0.78),
            separator_color=self.g.rgba(self.g.THEME["accent"])
        )
        save_btn = self.g.CyanButton(text="SAVE & CLOSE", size_hint_y=None, height=dp(46), border_hex=self.g.THEME["ok"])
        save_btn.bind(on_release=lambda *a: (self.app.save_settings(), pop.dismiss()))
        root.add_widget(save_btn)
        pop.open()
