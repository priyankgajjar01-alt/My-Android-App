import os
import json
import threading
import time
import socket
from kivy.app import App
from kivy.lang import Builder
from kivy.clock import Clock, mainthread
from kivy.properties import StringProperty, NumericProperty, BooleanProperty
from kivy.uix.popup import Popup
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.widget import Widget
from kivy.core.window import Window
from kivy.utils import platform
from kivy.metrics import dp

# JNI Check (Android mate)
is_real_android = False
run_on_ui_thread = None
if platform == 'android':
    try:
        from jnius import autoclass
        BluetoothAdapter = autoclass('android.bluetooth.BluetoothAdapter')
        UUID = autoclass('java.util.UUID')
        InputStreamReader = autoclass('java.io.InputStreamReader')
        BufferedReader = autoclass('java.io.BufferedReader')
        JavaString = autoclass('java.lang.String')
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        Context = autoclass('android.content.Context')
        AndroidProcess = autoclass('android.os.Process')
        try:
            from android.runnable import run_on_ui_thread
        except Exception:
            run_on_ui_thread = None
        is_real_android = True
    except Exception as e:
        print("JNI Loading Error:", e)

# Dark Navy Background
Window.clearcolor = (10/255, 25/255, 47/255, 1)

KV = '''
<CustomTextInput@TextInput>:
    background_normal: ''
    background_color: [0.04, 0.1, 0.18, 1]
    foreground_color: [0.39, 1.0, 0.85, 1]
    cursor_color: [0.39, 1.0, 0.85, 1]
    multiline: False
    halign: 'center'
    font_size: '14sp'
    size_hint_y: None
    height: '34dp'
    padding_y: (self.height - self.line_height) / 2
    use_bubble: False
    use_handles: False

<RoundedButton@Button>:
    background_color: [0, 0, 0, 0]
    background_normal: ''
    bg_color: [0.39, 1.0, 0.85, 1]
    color: [0.04, 0.1, 0.18, 1]
    canvas.before:
        Color:
            rgba: self.bg_color if self.state == 'normal' else [self.bg_color[0]*0.8, self.bg_color[1]*0.8, self.bg_color[2]*0.8, 1]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [18, 18, 18, 18]

# ===== FORCE UPDATE BUTTON (with glow) =====
<ForceButton@Button>:
    background_normal: ''
    background_color: [0, 0, 0, 0]
    bold: True
    font_size: '15sp'
    color: [0.04, 0.1, 0.18, 1] if self.state == 'down' else [0.39, 1.0, 0.85, 1]
    canvas.before:
        Color:
            rgba: [0.39, 1.0, 0.85, 0.35] if self.state == 'down' else [0, 0, 0, 0]
        RoundedRectangle:
            pos: self.x - 4, self.y - 4
            size: self.width + 8, self.height + 8
            radius: [28, 28, 28, 28]
        Color:
            rgba: [0.39, 1.0, 0.85, 1] if self.state == 'down' else [0.1, 0.2, 0.3, 1]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [25, 25, 25, 25]
        Color:
            rgba: [0.39, 1.0, 0.85, 1]
        Line:
            rounded_rectangle: [self.x, self.y, self.width, self.height, 25]
            width: 2

# ===== ROUNDED CONNECTION BAR (Matches Settings Button Shape & Height) =====
<StatusLabel@Label>:
    bg_color: [0.82, 0.18, 0.18, 1]
    selectable: False
    halign: 'center'
    valign: 'middle'
    text_size: self.size
    shorten: True
    padding: ['10dp', '0dp']
    canvas.before:
        Color:
            rgba: self.bg_color
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [18, 18, 18, 18]

# ===== LOG VIEW CARD (Extra Compact Rounded Card + ScrollView) =====
<LogCard>:
    orientation: 'vertical'
    padding: ['10dp', '4dp', '10dp', '4dp']
    spacing: '2dp'
    canvas.before:
        Color:
            rgba: [0.04, 0.09, 0.18, 0.95]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [12, 12, 12, 12]
        Color:
            rgba: [0.25, 0.55, 0.85, 0.65]
        Line:
            rounded_rectangle: [self.x, self.y, self.width, self.height, 12]
            width: 1.2

# ===== ANALOG SENSOR CARD (A0 - A5: Editable Top-Left Name, Card Height - 10dp Value, +50% Yellow Unit) =====
<AnalogCard>:
    size_hint: 1, None
    height: '54dp'
    pin_title: 'A0'
    val_text: '0.0'
    unit_text: ''
    is_live: False
    canvas.before:
        Color:
            rgba: [0.05, 0.16, 0.28, 0.90]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [12, 12, 12, 12]
        Color:
            rgba: [0.39, 0.86, 1.0, 0.75]
        Line:
            rounded_rectangle: [self.x, self.y, self.width, self.height, 12]
            width: 1.2

    # Editable top-left sensor name (default A0..A5)
    Label:
        text: root.pin_title
        color: [0.40, 0.86, 1.0, 1]
        font_size: '12sp'
        bold: True
        size_hint: 0.70, None
        height: '18dp'
        pos_hint: {'x': 0, 'top': 1}
        padding: ['8dp', '4dp', '0dp', '0dp']
        halign: 'left'
        valign: 'top'
        text_size: self.size
        shorten: True
        selectable: False

    # Right-to-left value immediately before bottom-right yellow unit (+50% larger unit font)
    BoxLayout:
        orientation: 'horizontal'
        size_hint: 1, 1
        pos_hint: {'center_x': 0.5, 'center_y': 0.5}
        padding: ['8dp', '0dp', '8dp', '0dp']
        spacing: '2dp' if root.unit_text else 0

        Label:
            text: root.val_text
            color: [0.25, 0.96, 0.55, 1] if root.is_live else [0.55, 0.60, 0.66, 1]
            font_size: max(dp(12), root.height - dp(10))
            bold: True
            size_hint: 1, 1
            text_size: self.size
            halign: 'right'
            valign: 'middle'
            shorten: False
            selectable: False

        Label:
            id: unit_lbl
            text: root.unit_text
            color: [1.0, 0.92, 0.15, 1]
            font_size: '20sp'
            bold: True
            size_hint: None, None
            size: (self.texture_size[0], self.texture_size[1]) if root.unit_text else (0, 0)
            pos_hint: {'y': 0}
            padding: ['0dp', '0dp', '0dp', '3dp']
            selectable: False

# ===== CONTROL CARD =====
<ControlCard>:
    orientation: 'vertical'
    spacing: '4dp'
    padding: ['6dp', '5dp', '6dp', '5dp']
    size_hint_y: None
    height: '58dp'
    card_name: 'S1'
    card_id: 1
    is_on: False
    canvas.before:
        Color:
            rgba: [0.08, 0.22, 0.24, 0.85] if root.is_on else [0.06, 0.13, 0.24, 0.85]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [12, 12, 12, 12]
        Color:
            rgba: [0.25, 0.95, 0.65, 0.85] if root.is_on else [0.25, 0.50, 0.80, 0.45]
        Line:
            rounded_rectangle: [self.x, self.y, self.width, self.height, 12]
            width: 1.2

    Label:
        text: root.card_name
        color: [0.39, 1.0, 0.85, 1]
        font_size: '14sp'
        bold: True
        size_hint_y: None
        height: '18dp'
        halign: 'center'
        valign: 'middle'
        text_size: self.size
        shorten: True
        selectable: False

    Button:
        text: 'ON' if root.is_on else 'OFF'
        background_normal: ''
        background_color: [0, 0, 0, 0]
        color: [0.04, 0.1, 0.18, 1] if root.is_on else [0.88, 0.94, 1.0, 1]
        bold: True
        font_size: '13sp'
        size_hint_y: 1
        on_release: app.toggle_card(root.card_id)
        canvas.before:
            Color:
                rgba: [0.15, 0.82, 0.45, 1] if root.is_on else [0.14, 0.28, 0.48, 0.95]
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [9, 9, 9, 9]

# ===== PURE BLACK BOTTOM BAR (Matches Android Swipe/Navigation Bar Height) =====
<BottomBlackBar>:
    size_hint_y: None
    height: app.bottom_bar_height
    canvas.before:
        Color:
            rgba: [0, 0, 0, 1]
        Rectangle:
            pos: self.pos
            size: self.size

# ===== MAC CONFIG ROW INSIDE SETTINGS =====
<MacConfigRow>:
    orientation: 'vertical'
    size_hint_y: None
    height: '66dp'
    spacing: '4dp'
    padding: ['6dp', '4dp', '6dp', '4dp']
    mac_id: 1
    mac_text: ''
    mac_enabled: False
    mac_status: 'OFF'
    canvas.before:
        Color:
            rgba: [0.06, 0.13, 0.23, 0.95]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [10, 10, 10, 10]
        Color:
            rgba: [0.15, 0.82, 0.45, 0.85] if root.mac_status == 'Connected' else ([0.90, 0.60, 0.10, 0.85] if root.mac_status == 'Connecting...' else ([0.82, 0.22, 0.22, 0.75] if root.mac_enabled else [0.35, 0.42, 0.50, 0.45]))
        Line:
            rounded_rectangle: [self.x, self.y, self.width, self.height, 10]
            width: 1.1

    BoxLayout:
        orientation: 'horizontal'
        size_hint_y: None
        height: '24dp'
        spacing: '6dp'

        Label:
            text: f'MAC {root.mac_id}'
            color: [0.39, 1.0, 0.85, 1]
            bold: True
            font_size: '13sp'
            size_hint_x: None
            width: '54dp'
            halign: 'left'
            valign: 'middle'
            text_size: self.size
            selectable: False

        Label:
            text: root.mac_status
            color: [0.25, 0.96, 0.55, 1] if root.mac_status == 'Connected' else ([1.0, 0.75, 0.20, 1] if root.mac_status == 'Connecting...' else ([1.0, 0.42, 0.42, 1] if root.mac_enabled else [0.55, 0.62, 0.70, 1]))
            bold: True
            font_size: '12sp'
            halign: 'left'
            valign: 'middle'
            text_size: self.size
            selectable: False

        Button:
            text: 'ON' if root.mac_enabled else 'OFF'
            background_normal: ''
            background_color: [0, 0, 0, 0]
            color: [0.04, 0.1, 0.18, 1] if root.mac_enabled else [0.85, 0.90, 0.96, 1]
            bold: True
            font_size: '12sp'
            size_hint: None, None
            size: '58dp', '24dp'
            on_release: app.toggle_mac_enabled(root.mac_id)
            canvas.before:
                Color:
                    rgba: [0.15, 0.82, 0.45, 1] if root.mac_enabled else [0.35, 0.40, 0.48, 0.95]
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [8, 8, 8, 8]

    CustomTextInput:
        text: root.mac_text
        hint_text: '98:D3:31:F4:XX:XX'
        height: '30dp'
        font_size: '13sp'
        on_text: app.on_setting_text_change(f'mac{root.mac_id}', self.text)

# ===== SWITCH -> MAC ASSIGNMENT ROW INSIDE ADVANCED SETTINGS =====
<SwitchMacRow>:
    orientation: 'horizontal'
    size_hint_y: None
    height: '38dp'
    spacing: '6dp'
    padding: ['8dp', '4dp', '8dp', '4dp']
    switch_id: 1
    switch_name: 'S1'
    selected_mac: 1
    canvas.before:
        Color:
            rgba: [0.06, 0.13, 0.23, 0.95]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [8, 8, 8, 8]

    Label:
        text: f'S{root.switch_id} - {root.switch_name}'
        color: [0.85, 0.92, 1.0, 1]
        font_size: '13sp'
        bold: True
        halign: 'left'
        valign: 'middle'
        text_size: self.size
        shorten: True
        selectable: False

    Button:
        text: 'MAC 1'
        background_normal: ''
        background_color: [0, 0, 0, 0]
        color: [0.04, 0.1, 0.18, 1] if root.selected_mac == 1 else [0.75, 0.84, 0.95, 1]
        bold: True
        font_size: '11sp'
        size_hint_x: None
        width: '54dp'
        on_release: app.set_switch_mac(root.switch_id, 1)
        canvas.before:
            Color:
                rgba: [0.39, 1.0, 0.85, 1] if root.selected_mac == 1 else [0.12, 0.22, 0.36, 1]
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [7, 7, 7, 7]

    Button:
        text: 'MAC 2'
        background_normal: ''
        background_color: [0, 0, 0, 0]
        color: [0.04, 0.1, 0.18, 1] if root.selected_mac == 2 else [0.75, 0.84, 0.95, 1]
        bold: True
        font_size: '11sp'
        size_hint_x: None
        width: '54dp'
        on_release: app.set_switch_mac(root.switch_id, 2)
        canvas.before:
            Color:
                rgba: [0.39, 1.0, 0.85, 1] if root.selected_mac == 2 else [0.12, 0.22, 0.36, 1]
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [7, 7, 7, 7]

    Button:
        text: 'MAC 3'
        background_normal: ''
        background_color: [0, 0, 0, 0]
        color: [0.04, 0.1, 0.18, 1] if root.selected_mac == 3 else [0.75, 0.84, 0.95, 1]
        bold: True
        font_size: '11sp'
        size_hint_x: None
        width: '54dp'
        on_release: app.set_switch_mac(root.switch_id, 3)
        canvas.before:
            Color:
                rgba: [0.39, 1.0, 0.85, 1] if root.selected_mac == 3 else [0.12, 0.22, 0.36, 1]
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [7, 7, 7, 7]

# ===== ADVANCED SETTINGS POPUP (Switch -> MAC Routing) =====
<AdvancedSettingsPopup>:
    title: 'Advanced Settings (Switch -> MAC)'
    title_color: [0.39, 1.0, 0.85, 1]
    title_size: '16sp'
    separator_color: [0.39, 1.0, 0.85, 1]
    background_color: [0.11, 0.14, 0.18, 1]
    size_hint: 0.95, 0.90
    auto_dismiss: True

    BoxLayout:
        orientation: 'vertical'
        padding: '10dp'
        spacing: '8dp'

        Label:
            text: 'Select target HC-05 MAC (1 / 2 / 3) for each switch:'
            color: [0.75, 0.85, 0.95, 1]
            font_size: '12sp'
            size_hint_y: None
            height: '20dp'
            halign: 'left'
            valign: 'middle'
            text_size: self.size
            selectable: False

        ScrollView:
            bar_width: '5dp'
            do_scroll_x: False
            BoxLayout:
                orientation: 'vertical'
                spacing: '5dp'
                size_hint_y: None
                height: self.minimum_height

                SwitchMacRow:
                    switch_id: 1
                    switch_name: app.s1_name
                    selected_mac: app.s1_mac
                SwitchMacRow:
                    switch_id: 2
                    switch_name: app.s2_name
                    selected_mac: app.s2_mac
                SwitchMacRow:
                    switch_id: 3
                    switch_name: app.s3_name
                    selected_mac: app.s3_mac
                SwitchMacRow:
                    switch_id: 4
                    switch_name: app.s4_name
                    selected_mac: app.s4_mac
                SwitchMacRow:
                    switch_id: 5
                    switch_name: app.s5_name
                    selected_mac: app.s5_mac
                SwitchMacRow:
                    switch_id: 6
                    switch_name: app.s6_name
                    selected_mac: app.s6_mac
                SwitchMacRow:
                    switch_id: 7
                    switch_name: app.s7_name
                    selected_mac: app.s7_mac
                SwitchMacRow:
                    switch_id: 8
                    switch_name: app.s8_name
                    selected_mac: app.s8_mac
                SwitchMacRow:
                    switch_id: 9
                    switch_name: app.s9_name
                    selected_mac: app.s9_mac
                SwitchMacRow:
                    switch_id: 10
                    switch_name: app.s10_name
                    selected_mac: app.s10_mac
                SwitchMacRow:
                    switch_id: 11
                    switch_name: app.s11_name
                    selected_mac: app.s11_mac
                SwitchMacRow:
                    switch_id: 12
                    switch_name: app.s12_name
                    selected_mac: app.s12_mac
                SwitchMacRow:
                    switch_id: 13
                    switch_name: app.s13_name
                    selected_mac: app.s13_mac
                SwitchMacRow:
                    switch_id: 14
                    switch_name: app.s14_name
                    selected_mac: app.s14_mac
                SwitchMacRow:
                    switch_id: 15
                    switch_name: app.s15_name
                    selected_mac: app.s15_mac

        Button:
            text: 'Save & Back'
            background_color: [0.0, 0.78, 0.32, 1]
            background_normal: ''
            color: [0.04, 0.1, 0.18, 1]
            bold: True
            font_size: '15sp'
            size_hint_y: None
            height: '44dp'
            on_release: app.close_advanced_settings()

# ===== DATA FORMAT POPUP =====
<DataFormatPopup>:
    title: 'Data Format & Logic'
    title_color: [0.39, 1.0, 0.85, 1]
    title_size: '18sp'
    separator_color: [0.39, 1.0, 0.85, 1]
    background_color: [0.11, 0.14, 0.18, 1]
    size_hint: 0.9, 0.8
    auto_dismiss: True

    BoxLayout:
        orientation: 'vertical'
        padding: '15dp'
        spacing: '10dp'

        ScrollView:
            bar_width: '5dp'
            do_scroll_x: False
            Label:
                text: 'TX Format:\\n    <on_delay,off_delay,s1,s2,s3,s4,s5,s6,s7,s8,s9,s10,s11,s12,s13,s14,s15,force>\\\\n\\nExample:\\n    <1000,1000,1,0,0,1,0,0,1,0,0,0,0,0,0,1,0,0>\\\\n\\nRX Format:\\n    <A0,val>\\\\n, <A1,val>\\\\n, <A2,val>\\\\n,\\n    <A3,val>\\\\n, <A4,val>\\\\n, <A5,val>\\\\n\\nMulti-MAC Rules (MAC 1 - MAC 3):\\n    - Only MACs switched ON will connect\\n    - Each switch (S1-S15) routes to its assigned MAC in Advanced Settings\\n    - Force Update sends force=1 then force=0 (after OK/DONE) to all active MACs\\n    - Per-MAC ACK hold: packets hold until OK/DONE arrives on that MAC\\n    - Every 5s a null byte (0x00) checks each active BT link\\n    - On BT disconnect, related A0-A5 RX values reset to grey 0.0\\n    - All settings (MACs, names, units, delays, switches) auto-save to JSON'
                color: [0.8, 0.84, 0.96, 1]
                font_size: '12sp'
                halign: 'left'
                valign: 'top'
                text_size: self.width, None
                size_hint_y: None
                height: self.texture_size[1] + dp(12)
                selectable: False

        Button:
            text: 'Close'
            background_color: [0.8, 0.2, 0.2, 1]
            background_normal: ''
            color: [1, 1, 1, 1]
            bold: True
            size_hint_y: None
            height: '45dp'
            on_release: root.dismiss()

# ===== CONTROLLER SETTINGS POPUP =====
<SettingsPopup>:
    title: ''
    separator_height: 0
    background_color: [0.11, 0.14, 0.18, 1]
    size_hint: 0.95, 0.95
    auto_dismiss: False

    BoxLayout:
        orientation: 'vertical'
        padding: '12dp'
        spacing: '6dp'

        BoxLayout:
            orientation: 'horizontal'
            size_hint_y: None
            height: '26dp'
            spacing: '6dp'

            Label:
                text: 'Controller Settings'
                color: [0.39, 1.0, 0.85, 1]
                bold: True
                font_size: '17sp'
                halign: 'left'
                valign: 'middle'
                text_size: self.size
                selectable: False

            Label:
                text: app.settings_conn_summary
                color: [1.0, 0.92, 0.15, 1]
                bold: True
                font_size: '12sp'
                size_hint_x: None
                width: '130dp'
                halign: 'right'
                valign: 'middle'
                text_size: self.size
                selectable: False

        Widget:
            size_hint_y: None
            height: '2dp'
            canvas:
                Color:
                    rgba: [0.39, 1.0, 0.85, 1]
                Rectangle:
                    pos: self.pos
                    size: self.size

        ScrollView:
            bar_width: '4dp'
            do_scroll_x: False
            BoxLayout:
                orientation: 'vertical'
                spacing: '8dp'
                size_hint_y: None
                height: self.minimum_height

                # --- 3 MAC Configuration Section ---
                Label:
                    text: 'Bluetooth Devices (MAC 1 - MAC 3)'
                    color: [0.39, 1.0, 0.85, 1]
                    bold: True
                    font_size: '14sp'
                    halign: 'left'
                    valign: 'middle'
                    text_size: self.size
                    size_hint_y: None
                    height: '20dp'
                    selectable: False

                MacConfigRow:
                    mac_id: 1
                    mac_text: app.mac1
                    mac_enabled: app.mac1_enabled
                    mac_status: app.mac1_status

                MacConfigRow:
                    mac_id: 2
                    mac_text: app.mac2
                    mac_enabled: app.mac2_enabled
                    mac_status: app.mac2_status

                MacConfigRow:
                    mac_id: 3
                    mac_text: app.mac3
                    mac_enabled: app.mac3_enabled
                    mac_status: app.mac3_status

                # --- Delays ---
                GridLayout:
                    cols: 2
                    spacing: '6dp'
                    row_default_height: '34dp'
                    row_force_default: True
                    size_hint_y: None
                    height: '74dp'

                    Label:
                        text: 'ON Delay (ms)'
                        color: [0.7, 0.8, 0.9, 1]
                        halign: 'left'
                        valign: 'middle'
                        text_size: self.size
                        selectable: False
                    CustomTextInput:
                        text: app.on_delay
                        on_text: app.on_setting_text_change('on_delay', self.text)

                    Label:
                        text: 'OFF Delay (ms)'
                        color: [0.7, 0.8, 0.9, 1]
                        halign: 'left'
                        valign: 'middle'
                        text_size: self.size
                        selectable: False
                    CustomTextInput:
                        text: app.off_delay
                        on_text: app.on_setting_text_change('off_delay', self.text)

                # --- A0 - A5 Names & Units (Auto-Saved to JSON) ---
                Label:
                    text: 'A0 - A5 Sensor Names & Units'
                    color: [1.0, 0.92, 0.15, 1]
                    bold: True
                    font_size: '14sp'
                    halign: 'left'
                    valign: 'middle'
                    text_size: self.size
                    size_hint_y: None
                    height: '20dp'
                    selectable: False

                GridLayout:
                    cols: 3
                    spacing: '6dp'
                    row_default_height: '34dp'
                    row_force_default: True
                    size_hint_y: None
                    height: '234dp'

                    Label:
                        text: 'A0'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a0_name_input
                        hint_text: 'Name (A0)'
                        text: app.a0_name
                        on_text: app.on_setting_text_change('a0_name', self.text)
                    CustomTextInput:
                        id: a0_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a0_unit
                        on_text: app.on_setting_text_change('a0_unit', self.text)

                    Label:
                        text: 'A1'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a1_name_input
                        hint_text: 'Name (A1)'
                        text: app.a1_name
                        on_text: app.on_setting_text_change('a1_name', self.text)
                    CustomTextInput:
                        id: a1_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a1_unit
                        on_text: app.on_setting_text_change('a1_unit', self.text)

                    Label:
                        text: 'A2'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a2_name_input
                        hint_text: 'Name (A2)'
                        text: app.a2_name
                        on_text: app.on_setting_text_change('a2_name', self.text)
                    CustomTextInput:
                        id: a2_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a2_unit
                        on_text: app.on_setting_text_change('a2_unit', self.text)

                    Label:
                        text: 'A3'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a3_name_input
                        hint_text: 'Name (A3)'
                        text: app.a3_name
                        on_text: app.on_setting_text_change('a3_name', self.text)
                    CustomTextInput:
                        id: a3_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a3_unit
                        on_text: app.on_setting_text_change('a3_unit', self.text)

                    Label:
                        text: 'A4'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a4_name_input
                        hint_text: 'Name (A4)'
                        text: app.a4_name
                        on_text: app.on_setting_text_change('a4_name', self.text)
                    CustomTextInput:
                        id: a4_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a4_unit
                        on_text: app.on_setting_text_change('a4_unit', self.text)

                    Label:
                        text: 'A5'
                        color: [0.40, 0.86, 1.0, 1]
                        bold: True
                        size_hint_x: None
                        width: '34dp'
                        selectable: False
                    CustomTextInput:
                        id: a5_name_input
                        hint_text: 'Name (A5)'
                        text: app.a5_name
                        on_text: app.on_setting_text_change('a5_name', self.text)
                    CustomTextInput:
                        id: a5_unit_input
                        hint_text: 'Unit (V, C)'
                        text: app.a5_unit
                        on_text: app.on_setting_text_change('a5_unit', self.text)

                # --- Switch Names (S1 - S15) ---
                Label:
                    text: 'Switch Names (S1 - S15)'
                    color: [0.39, 1.0, 0.85, 1]
                    bold: True
                    font_size: '14sp'
                    halign: 'left'
                    valign: 'middle'
                    text_size: self.size
                    size_hint_y: None
                    height: '20dp'
                    selectable: False

                GridLayout:
                    cols: 3
                    spacing: '6dp'
                    row_default_height: '34dp'
                    row_force_default: True
                    size_hint_y: None
                    height: '194dp'

                    CustomTextInput:
                        hint_text: 'S1'
                        text: app.s1_name
                        on_text: app.on_setting_text_change('s1_name', self.text)
                    CustomTextInput:
                        hint_text: 'S2'
                        text: app.s2_name
                        on_text: app.on_setting_text_change('s2_name', self.text)
                    CustomTextInput:
                        hint_text: 'S3'
                        text: app.s3_name
                        on_text: app.on_setting_text_change('s3_name', self.text)
                    CustomTextInput:
                        hint_text: 'S4'
                        text: app.s4_name
                        on_text: app.on_setting_text_change('s4_name', self.text)
                    CustomTextInput:
                        hint_text: 'S5'
                        text: app.s5_name
                        on_text: app.on_setting_text_change('s5_name', self.text)
                    CustomTextInput:
                        hint_text: 'S6'
                        text: app.s6_name
                        on_text: app.on_setting_text_change('s6_name', self.text)
                    CustomTextInput:
                        hint_text: 'S7'
                        text: app.s7_name
                        on_text: app.on_setting_text_change('s7_name', self.text)
                    CustomTextInput:
                        hint_text: 'S8'
                        text: app.s8_name
                        on_text: app.on_setting_text_change('s8_name', self.text)
                    CustomTextInput:
                        hint_text: 'S9'
                        text: app.s9_name
                        on_text: app.on_setting_text_change('s9_name', self.text)
                    CustomTextInput:
                        hint_text: 'S10'
                        text: app.s10_name
                        on_text: app.on_setting_text_change('s10_name', self.text)
                    CustomTextInput:
                        hint_text: 'S11'
                        text: app.s11_name
                        on_text: app.on_setting_text_change('s11_name', self.text)
                    CustomTextInput:
                        hint_text: 'S12'
                        text: app.s12_name
                        on_text: app.on_setting_text_change('s12_name', self.text)
                    CustomTextInput:
                        hint_text: 'S13'
                        text: app.s13_name
                        on_text: app.on_setting_text_change('s13_name', self.text)
                    CustomTextInput:
                        hint_text: 'S14'
                        text: app.s14_name
                        on_text: app.on_setting_text_change('s14_name', self.text)
                    CustomTextInput:
                        hint_text: 'S15'
                        text: app.s15_name
                        on_text: app.on_setting_text_change('s15_name', self.text)

                # --- Advanced Settings Button Bar ---
                Button:
                    text: 'Advanced Settings (Switch -> MAC)'
                    background_color: [0.12, 0.27, 0.42, 1]
                    background_normal: ''
                    color: [1.0, 0.92, 0.15, 1]
                    bold: True
                    font_size: '14sp'
                    size_hint_y: None
                    height: '40dp'
                    on_release: app.open_advanced_settings()

                Button:
                    text: 'View Data Format & Logic'
                    background_color: [0.1, 0.2, 0.3, 1]
                    background_normal: ''
                    color: [0.39, 1.0, 0.85, 1]
                    bold: True
                    font_size: '14sp'
                    size_hint_y: None
                    height: '38dp'
                    on_release: app.show_data_format_popup()

        ForceButton:
            text: 'Force Update Settings'
            size_hint_y: None
            height: '44dp'
            on_press: app.force_update_and_close()

        Button:
            text: 'Save & Close'
            background_color: [0.0, 0.78, 0.32, 1]
            background_normal: ''
            color: [0.04, 0.1, 0.18, 1]
            bold: True
            font_size: '16sp'
            size_hint_y: None
            height: '44dp'
            on_release: app.save_and_close_settings()

# ===== MAIN LAYOUT =====
BoxLayout:
    orientation: 'vertical'

    # Top Row: Rounded Connection Bar (Left) + Rounded Settings Button (Right, same 40dp height, fixed 140dp width)
    BoxLayout:
        orientation: 'horizontal'
        size_hint_y: None
        height: '52dp'
        padding: ['10dp', '8dp', '10dp', '4dp']
        spacing: '8dp'

        StatusLabel:
            id: status_lbl
            text: 'System Starting...'
            size_hint_x: 1
            size_hint_y: None
            height: '40dp'
            bold: True
            font_size: '14sp'
            color: [1, 1, 1, 1]
            bg_color: [0.85, 0.53, 0.1, 1]
            on_touch_up:
                if self.collide_point(*args[1].pos): app.reconnect_bluetooth()

        RoundedButton:
            text: 'Settings'
            size_hint: None, None
            size: '140dp', '40dp'
            bg_color: [0.39, 1.0, 0.85, 1]
            bold: True
            font_size: '16sp'
            on_release: app.open_settings()

    # Compact Log View Card (Auto-shrinks for bottom navy gap + black swipe bar)
    BoxLayout:
        size_hint_y: 1
        padding: ['10dp', '4dp', '10dp', '0dp']

        LogCard:
            Label:
                text: 'LOG VIEW'
                color: [0.40, 0.86, 1.0, 1]
                font_size: '10sp'
                bold: True
                size_hint_y: None
                height: '13dp'
                halign: 'left'
                valign: 'middle'
                text_size: self.size
                selectable: False

            ScrollView:
                id: log_scroll
                bar_width: '5dp'
                bar_color: [0.39, 1.0, 0.85, 0.85]
                bar_inactive_color: [0.39, 1.0, 0.85, 0.30]
                scroll_type: ['bars', 'content']
                do_scroll_x: False
                do_scroll_y: True

                BoxLayout:
                    id: log_container
                    orientation: 'vertical'
                    size_hint_x: 1
                    size_hint_y: None
                    height: self.minimum_height
                    spacing: '2dp'
                    padding: ['2dp', '2dp', '6dp', '2dp']

    # Cards Block (6 Analog RX Cards A0-A5 + 15 Switch Cards S1-S15 - Unchanged Sizes)
    BoxLayout:
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        padding: ['10dp', '6dp', '10dp', '8dp']

        BoxLayout:
            orientation: 'vertical'
            spacing: '5dp'
            size_hint_y: None
            height: self.minimum_height

            # 2x3 Analog Sensor Cards Grid (A0, A1 / A2, A3 / A4, A5)
            GridLayout:
                cols: 2
                rows: 3
                spacing: '5dp'
                size_hint_y: None
                height: self.minimum_height

                AnalogCard:
                    id: card_a0
                    pin_title: app.a0_name.strip() if app.a0_name.strip() else 'A0'
                    val_text: app.a0_val if app.a0_val else '0.0'
                    unit_text: app.a0_unit.strip()
                    is_live: bool(app.a0_val)

                AnalogCard:
                    id: card_a1
                    pin_title: app.a1_name.strip() if app.a1_name.strip() else 'A1'
                    val_text: app.a1_val if app.a1_val else '0.0'
                    unit_text: app.a1_unit.strip()
                    is_live: bool(app.a1_val)

                AnalogCard:
                    id: card_a2
                    pin_title: app.a2_name.strip() if app.a2_name.strip() else 'A2'
                    val_text: app.a2_val if app.a2_val else '0.0'
                    unit_text: app.a2_unit.strip()
                    is_live: bool(app.a2_val)

                AnalogCard:
                    id: card_a3
                    pin_title: app.a3_name.strip() if app.a3_name.strip() else 'A3'
                    val_text: app.a3_val if app.a3_val else '0.0'
                    unit_text: app.a3_unit.strip()
                    is_live: bool(app.a3_val)

                AnalogCard:
                    id: card_a4
                    pin_title: app.a4_name.strip() if app.a4_name.strip() else 'A4'
                    val_text: app.a4_val if app.a4_val else '0.0'
                    unit_text: app.a4_unit.strip()
                    is_live: bool(app.a4_val)

                AnalogCard:
                    id: card_a5
                    pin_title: app.a5_name.strip() if app.a5_name.strip() else 'A5'
                    val_text: app.a5_val if app.a5_val else '0.0'
                    unit_text: app.a5_unit.strip()
                    is_live: bool(app.a5_val)

            # Main 3x4 Switch Grid (S1 - S12)
            GridLayout:
                cols: 3
                rows: 4
                spacing: '5dp'
                size_hint_y: None
                height: self.minimum_height

                ControlCard:
                    card_name: app.s1_name
                    card_id: 1
                    is_on: bool(app.s1_state)
                ControlCard:
                    card_name: app.s2_name
                    card_id: 2
                    is_on: bool(app.s2_state)
                ControlCard:
                    card_name: app.s3_name
                    card_id: 3
                    is_on: bool(app.s3_state)
                ControlCard:
                    card_name: app.s4_name
                    card_id: 4
                    is_on: bool(app.s4_state)
                ControlCard:
                    card_name: app.s5_name
                    card_id: 5
                    is_on: bool(app.s5_state)
                ControlCard:
                    card_name: app.s6_name
                    card_id: 6
                    is_on: bool(app.s6_state)
                ControlCard:
                    card_name: app.s7_name
                    card_id: 7
                    is_on: bool(app.s7_state)
                ControlCard:
                    card_name: app.s8_name
                    card_id: 8
                    is_on: bool(app.s8_state)
                ControlCard:
                    card_name: app.s9_name
                    card_id: 9
                    is_on: bool(app.s9_state)
                ControlCard:
                    card_name: app.s10_name
                    card_id: 10
                    is_on: bool(app.s10_state)
                ControlCard:
                    card_name: app.s11_name
                    card_id: 11
                    is_on: bool(app.s11_state)
                ControlCard:
                    card_name: app.s12_name
                    card_id: 12
                    is_on: bool(app.s12_state)

            # Last Row: 3 Switches (S13 - S15) included in TX format & Settings
            GridLayout:
                cols: 3
                rows: 1
                spacing: '5dp'
                size_hint_y: None
                height: self.minimum_height

                ControlCard:
                    card_name: app.s13_name
                    card_id: 13
                    is_on: bool(app.s13_state)
                ControlCard:
                    card_name: app.s14_name
                    card_id: 14
                    is_on: bool(app.s14_state)
                ControlCard:
                    card_name: app.s15_name
                    card_id: 15
                    is_on: bool(app.s15_state)

    # Bottom App-Background Gap below S13-S15 (40dp = exact height of Connect & Settings buttons)
    Widget:
        size_hint_y: None
        height: '40dp'

    # Pure Black Bottom Bar matching Android Swipe / Navigation Bar height (fallback 20dp)
    BottomBlackBar:
'''


class LogCard(BoxLayout):
    pass


class AnalogCard(FloatLayout):
    pin_title = StringProperty('A0')
    val_text = StringProperty('0.0')
    unit_text = StringProperty('')
    is_live = BooleanProperty(False)


class ControlCard(BoxLayout):
    card_name = StringProperty('S1')
    card_id = NumericProperty(1)
    is_on = BooleanProperty(False)


class BottomBlackBar(Widget):
    pass


class MacConfigRow(BoxLayout):
    mac_id = NumericProperty(1)
    mac_text = StringProperty('')
    mac_enabled = BooleanProperty(False)
    mac_status = StringProperty('OFF')


class SwitchMacRow(BoxLayout):
    switch_id = NumericProperty(1)
    switch_name = StringProperty('S1')
    selected_mac = NumericProperty(1)


class SettingsPopup(Popup):
    pass


class AdvancedSettingsPopup(Popup):
    pass


class DataFormatPopup(Popup):
    pass


class MACChannel:
    """Independent state container for one HC-05 Bluetooth connection."""

    def __init__(self, mac_id):
        self.mac_id = mac_id
        self.bt_socket = None
        self.bt_out = None
        self.bt_in = None
        self.is_connected = False
        self.is_connecting = False
        self.connected_mac = ""
        self.waiting_ack = False
        self.latest_held_packet = None
        self.send_force_reset_on_ack = False
        self.tx_lock = threading.Lock()
        self.io_lock = threading.Lock()
        self.conn_id = 0


class BluetoothApp(App):
    ANALOG_UPDATE_INTERVAL = 0.25
    HEARTBEAT_INTERVAL = 5.0
    ANALOG_PINS = ("A0", "A1", "A2", "A3", "A4", "A5")
    MAC_IDS = (1, 2, 3)

    # Bottom black bar height (auto-detected from Android swipe/nav bar, fallback 20dp)
    bottom_bar_height = NumericProperty(dp(20))

    # 3 MAC Addresses, Enable toggles, and Live Statuses
    mac1 = StringProperty("98:D3:31:F4:XX:XX")
    mac2 = StringProperty("98:D3:31:F4:XX:02")
    mac3 = StringProperty("98:D3:31:F4:XX:03")

    mac1_enabled = BooleanProperty(True)
    mac2_enabled = BooleanProperty(False)
    mac3_enabled = BooleanProperty(False)

    mac1_status = StringProperty("Disconnected")
    mac2_status = StringProperty("OFF")
    mac3_status = StringProperty("OFF")

    settings_conn_summary = StringProperty("Connected: 0/1")

    on_delay = StringProperty("1000")
    off_delay = StringProperty("1000")

    # A0 - A5 Editable Names, Live Values, and Units
    a0_name = StringProperty("A0")
    a1_name = StringProperty("A1")
    a2_name = StringProperty("A2")
    a3_name = StringProperty("A3")
    a4_name = StringProperty("A4")
    a5_name = StringProperty("A5")

    a0_val = StringProperty("")
    a1_val = StringProperty("")
    a2_val = StringProperty("")
    a3_val = StringProperty("")
    a4_val = StringProperty("")
    a5_val = StringProperty("")

    a0_unit = StringProperty("")
    a1_unit = StringProperty("")
    a2_unit = StringProperty("")
    a3_unit = StringProperty("")
    a4_unit = StringProperty("")
    a5_unit = StringProperty("")

    # S1 - S15 Names
    s1_name = StringProperty("S1")
    s2_name = StringProperty("S2")
    s3_name = StringProperty("S3")
    s4_name = StringProperty("S4")
    s5_name = StringProperty("S5")
    s6_name = StringProperty("S6")
    s7_name = StringProperty("S7")
    s8_name = StringProperty("S8")
    s9_name = StringProperty("S9")
    s10_name = StringProperty("S10")
    s11_name = StringProperty("S11")
    s12_name = StringProperty("S12")
    s13_name = StringProperty("S13")
    s14_name = StringProperty("S14")
    s15_name = StringProperty("S15")

    # S1 - S15 States
    s1_state = NumericProperty(0)
    s2_state = NumericProperty(0)
    s3_state = NumericProperty(0)
    s4_state = NumericProperty(0)
    s5_state = NumericProperty(0)
    s6_state = NumericProperty(0)
    s7_state = NumericProperty(0)
    s8_state = NumericProperty(0)
    s9_state = NumericProperty(0)
    s10_state = NumericProperty(0)
    s11_state = NumericProperty(0)
    s12_state = NumericProperty(0)
    s13_state = NumericProperty(0)
    s14_state = NumericProperty(0)
    s15_state = NumericProperty(0)

    # S1 - S15 Target MAC Assignments (1, 2, or 3)
    s1_mac = NumericProperty(1)
    s2_mac = NumericProperty(1)
    s3_mac = NumericProperty(1)
    s4_mac = NumericProperty(1)
    s5_mac = NumericProperty(1)
    s6_mac = NumericProperty(1)
    s7_mac = NumericProperty(1)
    s8_mac = NumericProperty(1)
    s9_mac = NumericProperty(1)
    s10_mac = NumericProperty(1)
    s11_mac = NumericProperty(1)
    s12_mac = NumericProperty(1)
    s13_mac = NumericProperty(1)
    s14_mac = NumericProperty(1)
    s15_mac = NumericProperty(1)

    force_state = NumericProperty(0)

    def build(self):
        self.channels = {m_id: MACChannel(m_id) for m_id in self.MAC_IDS}
        self._is_paused = False
        self._file_lock = threading.Lock()
        self._save_ev = None
        self._settings_loaded = False
        self._ui_ready = False
        self._logged_bar_height = False

        self._latest_analog_rx = {p: None for p in self.ANALOG_PINS}
        self._analog_last_ui_time = {p: 0.0 for p in self.ANALOG_PINS}
        self._analog_flush_events = {p: None for p in self.ANALOG_PINS}
        self._analog_pin_source = {p: None for p in self.ANALOG_PINS}

        # 1. Resolve persistent Android path & load settings from JSON first
        self.settings_path = self._get_settings_path()
        self.load_settings()

        # 2. Build UI strictly from JSON-loaded properties (_ui_ready=False prevents init overwrites)
        self.root = Builder.load_string(KV)
        self.settings_popup = SettingsPopup()
        self.advanced_settings_popup = AdvancedSettingsPopup()
        self.data_format_popup = DataFormatPopup()
        self._ui_ready = True

        self._refresh_all_status_ui()
        return self.root

    # ==========================================
    # ANDROID BOTTOM SWIPE BAR DETECTION (FALLBACK 20dp)
    # ==========================================
    @mainthread
    def _apply_bottom_bar_height(self, px_val, source_label):
        min_px = dp(16)
        max_px = dp(56)
        if px_val and px_val > 0:
            final_px = max(min_px, min(max_px, float(px_val)))
        else:
            final_px = float(dp(20))
            source_label = "fallback 20dp"

        self.bottom_bar_height = final_px
        if not self._logged_bar_height:
            self._logged_bar_height = True
            self.log(f"Bottom black bar: {int(round(final_px))}px ({source_label})")

    def _detect_android_bottom_bar_height(self):
        """Read Android swipe/navigation bar height even when hidden in immersive mode."""
        if not is_real_android:
            self._apply_bottom_bar_height(dp(20), "default 20dp")
            return

        def _query():
            nav_px = 0
            src = "fallback 20dp"
            try:
                activity = PythonActivity.mActivity
                if activity is not None:
                    window = activity.getWindow()
                    decor = window.getDecorView() if window is not None else None
                    insets = decor.getRootWindowInsets() if decor is not None else None

                    # 1. Android 11+ (API 30+): exact bar height even while hidden
                    if insets is not None:
                        try:
                            WindowInsetsType = autoclass('android.view.WindowInsets$Type')
                            nav_insets = insets.getInsetsIgnoringVisibility(WindowInsetsType.navigationBars())
                            if nav_insets is not None and int(nav_insets.bottom) > 0:
                                nav_px = int(nav_insets.bottom)
                                src = "navBars inset"
                            if nav_px <= 0:
                                gest_insets = insets.getInsets(WindowInsetsType.mandatorySystemGestures())
                                if gest_insets is not None and int(gest_insets.bottom) > 0:
                                    nav_px = int(gest_insets.bottom)
                                    src = "gesture inset"
                        except Exception:
                            pass

                        # 2. Android 6-10 stable inset fallback
                        if nav_px <= 0:
                            try:
                                stable_b = int(insets.getStableInsetBottom())
                                if stable_b > 0:
                                    nav_px = stable_b
                                    src = "stable inset"
                            except Exception:
                                pass

                    # 3. System resource fallback (gesture height or navigation_bar_height)
                    if nav_px <= 0:
                        try:
                            res = activity.getResources()
                            for dimen_name in ("navigation_bar_gesture_height", "navigation_bar_height"):
                                res_id = res.getIdentifier(dimen_name, "dimen", "android")
                                if res_id > 0:
                                    val = int(res.getDimensionPixelSize(res_id))
                                    if val > 0:
                                        nav_px = val
                                        src = dimen_name
                                        break
                        except Exception:
                            pass
            except Exception as e:
                print("Bottom bar detect error:", e)

            self._apply_bottom_bar_height(nav_px, src)

        if run_on_ui_thread is not None:
            try:
                run_on_ui_thread(_query)()
                return
            except Exception:
                pass
        _query()

    # ==========================================
    # PERSISTENT JSON STORAGE (ATOMIC & SINGLE SOURCE OF TRUTH)
    # ==========================================
    def _get_settings_path(self):
        """Store bt_settings.json in Android persistent user_data_dir (with legacy migration)."""
        try:
            base_dir = self.user_data_dir
            if base_dir and not os.path.exists(base_dir):
                os.makedirs(base_dir, exist_ok=True)
            persistent_path = os.path.join(base_dir, "bt_settings.json")
            legacy_path = os.path.abspath("bt_settings.json")

            if not os.path.exists(persistent_path) and os.path.exists(legacy_path) and legacy_path != persistent_path:
                try:
                    with open(legacy_path, "r", encoding="utf-8") as src:
                        legacy_data = json.load(src)
                    if isinstance(legacy_data, dict):
                        tmp_path = persistent_path + ".tmp"
                        with open(tmp_path, "w", encoding="utf-8") as dst:
                            json.dump(legacy_data, dst, indent=2)
                            dst.flush()
                            os.fsync(dst.fileno())
                        os.replace(tmp_path, persistent_path)
                except Exception:
                    pass
            return persistent_path
        except Exception:
            return "bt_settings.json"

    def on_setting_text_change(self, prop_name, text):
        """Update property and auto-save to JSON whenever user edits any Settings text box."""
        if not self._ui_ready:
            return
        if hasattr(self, prop_name):
            val = str(text)
            if getattr(self, prop_name) != val:
                setattr(self, prop_name, val)
            self.schedule_save_settings()

    def schedule_save_settings(self, delay=0.25):
        """Debounced JSON write so rapid typing saves cleanly without lag."""
        if not self._settings_loaded:
            return
        if self._save_ev is not None:
            self._save_ev.cancel()
        self._save_ev = Clock.schedule_once(lambda dt: self.save_settings_to_file(), delay)

    def _collect_settings_dict(self):
        data = {
            "mac1": self.mac1.strip(),
            "mac2": self.mac2.strip(),
            "mac3": self.mac3.strip(),
            "mac1_enabled": bool(self.mac1_enabled),
            "mac2_enabled": bool(self.mac2_enabled),
            "mac3_enabled": bool(self.mac3_enabled),
            "on_delay": self.on_delay.strip() or "1000",
            "off_delay": self.off_delay.strip() or "1000",
        }
        for idx in range(len(self.ANALOG_PINS)):
            n_key = f"a{idx}_name"
            u_key = f"a{idx}_unit"
            n_val = getattr(self, n_key).strip()
            data[n_key] = n_val if n_val else f"A{idx}"
            data[u_key] = getattr(self, u_key).strip()
        for i in range(1, 16):
            s_name = getattr(self, f"s{i}_name").strip()
            data[f"s{i}_name"] = s_name if s_name else f"S{i}"
            data[f"s{i}_state"] = int(getattr(self, f"s{i}_state"))
            m_val = int(getattr(self, f"s{i}_mac"))
            data[f"s{i}_mac"] = m_val if m_val in self.MAC_IDS else 1
        return data

    def load_settings(self):
        """Read bt_settings.json and apply all persisted settings to the app."""
        prev_ready = self._ui_ready
        self._ui_ready = False
        loaded_from_file = False

        with self._file_lock:
            if os.path.exists(self.settings_path):
                try:
                    with open(self.settings_path, "r", encoding="utf-8") as f:
                        data = json.load(f)

                    if isinstance(data, dict):
                        if "mac1" in data:
                            self.mac1 = str(data["mac1"]).strip()
                        elif "mac" in data:
                            self.mac1 = str(data["mac"]).strip()
                        if "mac2" in data:
                            self.mac2 = str(data["mac2"]).strip()
                        if "mac3" in data:
                            self.mac3 = str(data["mac3"]).strip()

                        for m_id in self.MAC_IDS:
                            en_key = f"mac{m_id}_enabled"
                            if en_key in data:
                                setattr(self, en_key, bool(data[en_key]))

                        if "on_delay" in data:
                            self.on_delay = str(data["on_delay"]).strip()
                        if "off_delay" in data:
                            self.off_delay = str(data["off_delay"]).strip()

                        for idx in range(len(self.ANALOG_PINS)):
                            n_key = f"a{idx}_name"
                            if n_key in data and str(data[n_key]).strip():
                                setattr(self, n_key, str(data[n_key]).strip())
                            u_key = f"a{idx}_unit"
                            if u_key in data:
                                setattr(self, u_key, str(data[u_key]).strip())

                        for i in range(1, 16):
                            n_key = f"s{i}_name"
                            if n_key in data and str(data[n_key]).strip():
                                setattr(self, n_key, str(data[n_key]).strip())
                            s_key = f"s{i}_state"
                            if s_key in data:
                                setattr(self, s_key, 1 if int(data[s_key]) else 0)
                            m_key = f"s{i}_mac"
                            if m_key in data:
                                m_val = int(data[m_key])
                                if m_val in self.MAC_IDS:
                                    setattr(self, m_key, m_val)
                        loaded_from_file = True
                except Exception as e:
                    print("Settings load error:", e)

        self._settings_loaded = True
        self._ui_ready = prev_ready

        # Create initial JSON file on first run so app always has a valid JSON source
        if not loaded_from_file and not os.path.exists(self.settings_path):
            self.save_settings_to_file()

    def save_settings_to_file(self):
        """Atomically save all settings to bt_settings.json (never overwrites with partial/empty data)."""
        if not self._settings_loaded:
            return
        if self._save_ev is not None:
            self._save_ev.cancel()
            self._save_ev = None

        data = self._collect_settings_dict()
        with self._file_lock:
            try:
                folder = os.path.dirname(self.settings_path)
                if folder and not os.path.exists(folder):
                    os.makedirs(folder, exist_ok=True)
                tmp_path = self.settings_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, self.settings_path)
            except Exception as e:
                print("Settings save error:", e)

    # ==========================================
    # ANDROID SCREEN-LOCK AUTO-KILL (STAYS IN RECENTS)
    # ==========================================
    def _is_screen_locked_or_off(self):
        if not is_real_android:
            return False
        try:
            activity = PythonActivity.mActivity
            if activity is None:
                return False
            pm = activity.getSystemService(Context.POWER_SERVICE)
            if pm is not None:
                try:
                    if not pm.isInteractive():
                        return True
                except Exception:
                    try:
                        if not pm.isScreenOn():
                            return True
                    except Exception:
                        pass
            km = activity.getSystemService(Context.KEYGUARD_SERVICE)
            if km is not None:
                try:
                    if km.isKeyguardLocked():
                        return True
                except Exception:
                    pass
        except Exception:
            pass
        return False

    def _kill_process_keep_in_recents(self):
        """Atomically flush JSON settings, close all BT channels, and kill process cleanly."""
        try:
            self.save_settings_to_file()
        except Exception:
            pass
        for m_id in self.MAC_IDS:
            try:
                self._close_bt_resources(m_id)
            except Exception:
                pass
        if is_real_android:
            try:
                AndroidProcess.killProcess(AndroidProcess.myPid())
            except Exception:
                pass
        os._exit(0)

    def _delayed_lock_check(self):
        for delay in (0.35, 0.85):
            time.sleep(delay)
            if not self._is_paused:
                return
            if self._is_screen_locked_or_off():
                self._kill_process_keep_in_recents()
                return

    def on_pause(self):
        self._is_paused = True
        self.save_settings_to_file()
        if is_real_android:
            if self._is_screen_locked_or_off():
                self._kill_process_keep_in_recents()
                return False
            threading.Thread(target=self._delayed_lock_check, daemon=True).start()
        return True

    def on_resume(self):
        self._is_paused = False
        # Re-apply from JSON & re-check swipe bar height on resume
        self.load_settings()
        Clock.schedule_once(lambda dt: self._detect_android_bottom_bar_height(), 0.25)

    # ==========================================
    # MULTI-MAC HELPERS & STATUS UI
    # ==========================================
    def get_mac_address(self, mac_id):
        return getattr(self, f"mac{mac_id}").strip()

    def is_mac_enabled(self, mac_id):
        return bool(getattr(self, f"mac{mac_id}_enabled"))

    def toggle_mac_enabled(self, mac_id):
        prop = f"mac{mac_id}_enabled"
        new_state = not bool(getattr(self, prop))
        setattr(self, prop, new_state)
        self.save_settings_to_file()
        if new_state:
            self.log(f"[M{mac_id}] Enabled -> connecting...")
            self._start_mac_connection(mac_id)
        else:
            self.log(f"[M{mac_id}] Disabled -> disconnecting...")
            self._disconnect_mac(mac_id, status_text="OFF")
        self._refresh_all_status_ui()

    def set_switch_mac(self, switch_id, mac_id):
        if 1 <= switch_id <= 15 and mac_id in self.MAC_IDS:
            setattr(self, f"s{switch_id}_mac", int(mac_id))
            self.save_settings_to_file()

    @mainthread
    def _set_mac_status(self, mac_id, text):
        setattr(self, f"mac{mac_id}_status", text)
        self._refresh_all_status_ui()

    @mainthread
    def _refresh_all_status_ui(self):
        enabled_ids = [m for m in self.MAC_IDS if self.is_mac_enabled(m)]
        connected_ids = [m for m in enabled_ids if self.channels[m].is_connected]
        connecting_ids = [m for m in enabled_ids if self.channels[m].is_connecting and not self.channels[m].is_connected]

        for m in self.MAC_IDS:
            if not self.is_mac_enabled(m):
                setattr(self, f"mac{m}_status", "OFF")
            elif self.channels[m].is_connected:
                setattr(self, f"mac{m}_status", "Connected")
            elif self.channels[m].is_connecting:
                setattr(self, f"mac{m}_status", "Connecting...")
            else:
                setattr(self, f"mac{m}_status", "Disconnected")

        self.settings_conn_summary = f"Connected: {len(connected_ids)}/{len(enabled_ids)}"

        if not self.root or "status_lbl" not in self.root.ids:
            return

        if not enabled_ids:
            self.root.ids.status_lbl.text = "All MACs OFF"
            self.root.ids.status_lbl.bg_color = [0.40, 0.45, 0.52, 1]
            return

        conn_str = ", ".join(f"M{m}" for m in connected_ids)
        if len(connected_ids) == len(enabled_ids):
            self.root.ids.status_lbl.text = f"Connected ({conn_str})"
            self.root.ids.status_lbl.bg_color = [0.0, 0.78, 0.32, 1]
        elif connected_ids:
            self.root.ids.status_lbl.text = f"Connected: {conn_str} ({len(connected_ids)}/{len(enabled_ids)})"
            self.root.ids.status_lbl.bg_color = [0.85, 0.53, 0.1, 1]
        elif connecting_ids:
            try_str = ", ".join(f"M{m}" for m in connecting_ids)
            self.root.ids.status_lbl.text = f"Connecting ({try_str})..."
            self.root.ids.status_lbl.bg_color = [0.85, 0.53, 0.1, 1]
        else:
            en_str = ", ".join(f"M{m}" for m in enabled_ids)
            self.root.ids.status_lbl.text = f"Disconnected ({en_str})"
            self.root.ids.status_lbl.bg_color = [0.82, 0.18, 0.18, 1]

    def on_start(self):
        self.log("System Ready (3-MAC, A0-A5 Controller)...")
        self.log(f"Settings JSON loaded: {os.path.basename(self.settings_path)}")
        enabled_list = [f"M{m}:{self.get_mac_address(m)}" for m in self.MAC_IDS if self.is_mac_enabled(m)]
        self.log("Active MACs: " + (", ".join(enabled_list) if enabled_list else "None"))

        # Detect Android swipe/navigation bar height once DecorView attaches
        Clock.schedule_once(lambda dt: self._detect_android_bottom_bar_height(), 0.2)
        Clock.schedule_once(lambda dt: self._detect_android_bottom_bar_height(), 0.9)

        if is_real_android:
            try:
                from android.permissions import request_permissions
                request_permissions([
                    'android.permission.BLUETOOTH_CONNECT',
                    'android.permission.BLUETOOTH_SCAN',
                    'android.permission.ACCESS_FINE_LOCATION',
                    'android.permission.BLUETOOTH',
                    'android.permission.BLUETOOTH_ADMIN'
                ])
                self.update_status("Waiting for Permissions...", [0.85, 0.53, 0.1, 1])
                Clock.schedule_once(lambda dt: self.sync_mac_connections(), 4)
            except Exception:
                Clock.schedule_once(lambda dt: self.sync_mac_connections(), 1)
        else:
            Clock.schedule_once(lambda dt: self.sync_mac_connections(), 1)

    def _close_bt_resources(self, mac_id):
        ch = self.channels[mac_id]
        with ch.io_lock:
            for stream in (ch.bt_in, ch.bt_out, ch.bt_socket):
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass
            ch.bt_in = None
            ch.bt_out = None
            ch.bt_socket = None

    def _disconnect_mac(self, mac_id, status_text="Disconnected"):
        ch = self.channels[mac_id]
        with ch.tx_lock:
            ch.conn_id += 1
            ch.is_connected = False
            ch.is_connecting = False
            ch.connected_mac = ""
            ch.waiting_ack = False
            ch.latest_held_packet = None
            ch.send_force_reset_on_ack = False
        self._close_bt_resources(mac_id)
        self._reset_analog_values(mac_id)
        self._set_mac_status(mac_id, status_text)

    def _handle_connection_lost(self, mac_id, conn_id, reason="Connection lost"):
        ch = self.channels[mac_id]
        with ch.tx_lock:
            if conn_id != ch.conn_id or not ch.is_connected:
                return
            ch.is_connected = False
            ch.is_connecting = False
            ch.connected_mac = ""
            ch.waiting_ack = False
            ch.latest_held_packet = None
            ch.send_force_reset_on_ack = False

        self._close_bt_resources(mac_id)
        self._reset_analog_values(mac_id)
        self._set_mac_status(mac_id, "Disconnected" if self.is_mac_enabled(mac_id) else "OFF")
        self.log(f"[M{mac_id}] Disconnected ({reason})")

    def _start_mac_connection(self, mac_id):
        if not self.is_mac_enabled(mac_id):
            self._disconnect_mac(mac_id, status_text="OFF")
            return
        ch = self.channels[mac_id]
        target_mac = self.get_mac_address(mac_id)
        if ch.is_connected and ch.connected_mac == target_mac:
            return
        if ch.is_connecting:
            return
        if ch.is_connected and ch.connected_mac != target_mac:
            self._disconnect_mac(mac_id, status_text="Disconnected")

        ch.is_connecting = True
        self._set_mac_status(mac_id, "Connecting...")
        threading.Thread(target=self.connect_bluetooth, args=(mac_id,), daemon=True).start()

    def sync_mac_connections(self):
        """Connect only enabled MACs; disconnect disabled or address-changed MACs."""
        for m_id in self.MAC_IDS:
            if self.is_mac_enabled(m_id):
                self._start_mac_connection(m_id)
            else:
                self._disconnect_mac(m_id, status_text="OFF")
        self._refresh_all_status_ui()

    def reconnect_bluetooth(self):
        """Reconnect any enabled MACs that are currently disconnected."""
        enabled_ids = [m for m in self.MAC_IDS if self.is_mac_enabled(m)]
        if not enabled_ids:
            self.log("All MACs are OFF. Enable a MAC in Settings.")
            return

        restarted = []
        for m_id in enabled_ids:
            ch = self.channels[m_id]
            if not ch.is_connected and not ch.is_connecting:
                self._disconnect_mac(m_id, status_text="Connecting...")
                self._start_mac_connection(m_id)
                restarted.append(f"M{m_id}")

        if restarted:
            self.log("Manual reconnect -> " + ", ".join(restarted))
        else:
            self.log("All active MACs are already connected or connecting.")

    # ==========================================
    # POPUPS
    # ==========================================
    def open_settings(self):
        self.load_settings()
        self._refresh_all_status_ui()
        self.settings_popup.open()

    def open_advanced_settings(self):
        self.advanced_settings_popup.open()

    def close_advanced_settings(self):
        self.save_settings_to_file()
        self.advanced_settings_popup.dismiss()

    def show_data_format_popup(self):
        self.data_format_popup.open()

    def save_and_close_settings(self):
        for m_id in self.MAC_IDS:
            with self.channels[m_id].tx_lock:
                self.channels[m_id].send_force_reset_on_ack = False
        self.force_state = 0
        self.save_settings_to_file()
        self.load_settings()
        self.sync_mac_connections()
        for m_id in self.MAC_IDS:
            if self.is_mac_enabled(m_id) and self.channels[m_id].is_connected:
                self.send_full_state(mac_id=m_id)
        self.settings_popup.dismiss()

    def force_update_and_close(self):
        self.save_settings_to_file()
        self.load_settings()
        self.force_state = 1
        sent_any = False
        for m_id in self.MAC_IDS:
            if not self.is_mac_enabled(m_id):
                continue
            with self.channels[m_id].tx_lock:
                self.channels[m_id].send_force_reset_on_ack = True
            self.log(f"[M{m_id}] Force Update (1) -> sending now; will send 0 after OK/DONE")
            self.send_full_state(mac_id=m_id, force_val=1)
            sent_any = True
        if not sent_any:
            self.log("No MAC enabled for Force Update.")
        self.force_state = 0
        try:
            self.settings_popup.dismiss()
        except Exception:
            pass

    # ==========================================
    # LOG & STATUS HELPERS
    # ==========================================
    @mainthread
    def log(self, msg):
        if not self.root or "log_container" not in self.root.ids:
            return
        log_scroll = self.root.ids.log_scroll
        container = self.root.ids.log_container
        was_at_bottom = (container.height <= log_scroll.height) or (log_scroll.scroll_y <= 0.15)

        lbl = Label(
            text=str(msg),
            color=[0.39, 1.0, 0.85, 1],
            font_size='12sp',
            halign='left',
            valign='top',
            size_hint_x=1,
            size_hint_y=None,
        )
        lbl.bind(width=lambda inst, w: setattr(inst, 'text_size', (w, None)))
        lbl.bind(texture_size=lambda inst, ts: setattr(inst, 'height', ts[1] + dp(2)))
        container.add_widget(lbl)

        if len(container.children) > 200:
            container.remove_widget(container.children[-1])

        if was_at_bottom:
            Clock.schedule_once(lambda dt: setattr(log_scroll, 'scroll_y', 0), 0.05)

    @mainthread
    def update_status(self, text, bg_color):
        if not self.root or "status_lbl" not in self.root.ids:
            return
        self.root.ids.status_lbl.text = text
        self.root.ids.status_lbl.bg_color = bg_color

    # ==========================================
    # ANALOG TELEMETRY (A0 - A5, 0.25s THROTTLE + DISCONNECT RESET)
    # ==========================================
    @mainthread
    def _reset_analog_values(self, mac_id=None):
        """Reset A0-A5 RX values to grey 0.0 when their source MAC (or all MACs) disconnect."""
        no_mac_connected = not any(ch.is_connected for ch in self.channels.values())
        for pin in self.ANALOG_PINS:
            if mac_id is None or no_mac_connected or self._analog_pin_source.get(pin) == mac_id:
                ev = self._analog_flush_events.get(pin)
                if ev is not None:
                    ev.cancel()
                    self._analog_flush_events[pin] = None
                self._latest_analog_rx[pin] = None
                self._analog_pin_source[pin] = None
                self._analog_last_ui_time[pin] = 0.0
                prop = f"{pin.lower()}_val"
                if hasattr(self, prop):
                    setattr(self, prop, "")

    def _commit_analog_ui(self, pin):
        self._analog_flush_events[pin] = None
        val = self._latest_analog_rx.get(pin)
        if val is None:
            return
        src_mac = self._analog_pin_source.get(pin)
        if src_mac in self.channels and not self.channels[src_mac].is_connected:
            return
        self._analog_last_ui_time[pin] = time.monotonic()
        prop = f"{pin.lower()}_val"
        if hasattr(self, prop):
            setattr(self, prop, val)

    @mainthread
    def _queue_analog_rx(self, pin, val, mac_id):
        if mac_id in self.channels and not self.channels[mac_id].is_connected:
            return
        self._latest_analog_rx[pin] = val
        self._analog_pin_source[pin] = mac_id
        now = time.monotonic()
        elapsed = now - self._analog_last_ui_time[pin]

        if elapsed >= self.ANALOG_UPDATE_INTERVAL and self._analog_flush_events[pin] is None:
            self._commit_analog_ui(pin)
        elif self._analog_flush_events[pin] is None:
            rem = max(0.01, self.ANALOG_UPDATE_INTERVAL - elapsed)
            self._analog_flush_events[pin] = Clock.schedule_once(
                lambda dt, p=pin: self._commit_analog_ui(p),
                rem
            )

    def _parse_analog_packet(self, mac_id, line):
        s = str(line).strip()
        if s.startswith("<") and s.endswith(">"):
            s = s[1:-1].strip()
        if "," not in s:
            return False
        parts = s.split(",", 1)
        pin = parts[0].strip().upper()
        val = parts[1].strip()
        if pin in self.ANALOG_PINS and val != "":
            self._queue_analog_rx(pin, val, mac_id)
            return True
        return False

    # ==========================================
    # PER-MAC BLUETOOTH CONNECTION, HEARTBEAT & RX
    # ==========================================
    def connect_bluetooth(self, mac_id):
        ch = self.channels[mac_id]
        mac = self.get_mac_address(mac_id)

        if not self.is_mac_enabled(mac_id):
            ch.is_connecting = False
            self._set_mac_status(mac_id, "OFF")
            return

        if not mac or "XX" in mac.upper():
            ch.is_connecting = False
            self._set_mac_status(mac_id, "Disconnected")
            self.log(f"[M{mac_id}] Set valid MAC in Settings")
            return

        self.log(f"[M{mac_id}] Connecting to {mac}...")
        self._set_mac_status(mac_id, "Connecting...")

        with ch.tx_lock:
            ch.conn_id += 1
            active_conn_id = ch.conn_id

        try:
            if is_real_android:
                adapter = BluetoothAdapter.getDefaultAdapter()
                device = adapter.getRemoteDevice(mac)
                spp_uuid = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
                sock = device.createRfcommSocketToServiceRecord(spp_uuid)
                adapter.cancelDiscovery()
                sock.connect()
                if not self.is_mac_enabled(mac_id) or active_conn_id != ch.conn_id:
                    try:
                        sock.close()
                    except Exception:
                        pass
                    return
                with ch.io_lock:
                    ch.bt_socket = sock
                    ch.bt_out = sock.getOutputStream()
                    ch.bt_in = BufferedReader(InputStreamReader(sock.getInputStream()))
                ch.is_connected = True
                ch.connected_mac = mac
            else:
                if hasattr(socket, 'AF_BLUETOOTH'):
                    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                    sock.connect((mac, 1))
                    with ch.io_lock:
                        ch.bt_socket = sock
                    ch.is_connected = True
                    ch.connected_mac = mac
                else:
                    self.log(f"[M{mac_id}] AF_BLUETOOTH missing. Simulated Mode.")

            if ch.is_connected:
                ch.is_connecting = False
                threading.Thread(
                    target=self.listen_for_ack, args=(mac_id, active_conn_id), daemon=True
                ).start()
                threading.Thread(
                    target=self.connection_heartbeat_loop, args=(mac_id, active_conn_id), daemon=True
                ).start()
                self._set_mac_status(mac_id, "Connected")
                self.log(f"[M{mac_id}] Connected Successfully ({mac})")

        except Exception as e:
            ch.is_connected = False
            ch.connected_mac = ""
            self._close_bt_resources(mac_id)
            self._reset_analog_values(mac_id)
            self._set_mac_status(mac_id, "Disconnected" if self.is_mac_enabled(mac_id) else "OFF")
            self.log(f"[M{mac_id}] Failed: {str(e)}")

        finally:
            ch.is_connecting = False
            self._refresh_all_status_ui()

    def connection_heartbeat_loop(self, mac_id, conn_id):
        """Every 5 seconds send a single null byte (0x00) on this MAC to detect dropped links."""
        ch = self.channels[mac_id]
        while ch.is_connected and conn_id == ch.conn_id and self.is_mac_enabled(mac_id):
            for _ in range(int(self.HEARTBEAT_INTERVAL / 0.5)):
                if not ch.is_connected or conn_id != ch.conn_id or not self.is_mac_enabled(mac_id):
                    return
                time.sleep(0.5)

            if not ch.is_connected or conn_id != ch.conn_id or not self.is_mac_enabled(mac_id):
                return

            try:
                with ch.io_lock:
                    if not ch.bt_socket:
                        raise IOError("Socket closed")
                    if is_real_android:
                        if not ch.bt_socket.isConnected() or not ch.bt_out:
                            raise IOError("Socket not connected")
                        ch.bt_out.write(0)
                        ch.bt_out.flush()
                    else:
                        ch.bt_socket.send(b'\x00')
            except Exception as e:
                self._handle_connection_lost(mac_id, conn_id, f"Heartbeat failed: {e}")
                return

    def _on_reply_received(self, mac_id, recv_data):
        """Parse A0..A5 telemetry and release per-MAC ACK lock on OK/DONE."""
        self._parse_analog_packet(mac_id, recv_data)

        upper = recv_data.upper()
        if "OK" not in upper and "DONE" not in upper:
            return

        ch = self.channels[mac_id]
        held_to_send = None
        send_force_reset = False
        with ch.tx_lock:
            ch.waiting_ack = False
            if ch.latest_held_packet is not None:
                held_to_send = ch.latest_held_packet
                ch.latest_held_packet = None
            elif ch.send_force_reset_on_ack:
                ch.send_force_reset_on_ack = False
                send_force_reset = True

        if held_to_send is not None:
            self.log(f"[M{mac_id}] Reply -> Sending held: {held_to_send}")
            self._transmit_packet(mac_id, held_to_send)
        elif send_force_reset:
            reset_pkt = self.build_state_message(force_val=0)
            self.log(f"[M{mac_id}] Reply -> Sending force=0: {reset_pkt}")
            self._transmit_packet(mac_id, reset_pkt)

    def listen_for_ack(self, mac_id, conn_id):
        ch = self.channels[mac_id]
        while ch.is_connected and conn_id == ch.conn_id and ch.bt_socket:
            try:
                if is_real_android:
                    bt_in = ch.bt_in
                    if bt_in is None:
                        break
                    if bt_in.ready():
                        recv_data = bt_in.readLine()
                        if recv_data is None:
                            self._handle_connection_lost(mac_id, conn_id, "Stream EOF")
                            return
                        clean = recv_data.strip()
                        if clean:
                            self.log(f"[M{mac_id}] RCV: {clean}")
                            self._on_reply_received(mac_id, clean)
                    else:
                        time.sleep(0.05)
                else:
                    raw = ch.bt_socket.recv(1024)
                    if not raw:
                        self._handle_connection_lost(mac_id, conn_id, "Socket closed")
                        return
                    recv_data = raw.decode("utf-8", errors="ignore").strip()
                    if recv_data:
                        for line in recv_data.splitlines():
                            clean = line.strip()
                            if clean:
                                self.log(f"[M{mac_id}] RCV: {clean}")
                                self._on_reply_received(mac_id, clean)
            except Exception as e:
                self._handle_connection_lost(mac_id, conn_id, f"Read error: {e}")
                return

    # ==========================================
    # PACKET BUILDING & TARGETED TX
    # ==========================================
    def build_state_message(self, force_val=None):
        on_d = str(self.on_delay).strip() or "1000"
        off_d = str(self.off_delay).strip() or "1000"
        f_val = int(self.force_state) if force_val is None else int(force_val)
        parts = [on_d, off_d]
        for i in range(1, 16):
            parts.append(str(int(getattr(self, f"s{i}_state"))))
        parts.append(str(f_val))
        return "<" + ",".join(parts) + ">"

    def send_full_state(self, mac_id=1, force_val=None):
        packet = self.build_state_message(force_val=force_val)
        self.send_data(mac_id, packet)

    def _transmit_packet(self, mac_id, packet):
        ch = self.channels[mac_id]
        conn_id = ch.conn_id
        if not self.is_mac_enabled(mac_id):
            self.log(f"[M{mac_id}] OFF (packet not sent): {packet}")
            return

        if ch.is_connected and ch.bt_socket:
            try:
                msg = packet + "\n"
                with ch.io_lock:
                    if not ch.bt_socket:
                        raise IOError("Socket closed")
                    if is_real_android:
                        java_msg = JavaString(msg).getBytes()
                        ch.bt_out.write(java_msg)
                        ch.bt_out.flush()
                    else:
                        ch.bt_socket.send(msg.encode("utf-8"))

                with ch.tx_lock:
                    ch.waiting_ack = True
                self.log(f"[M{mac_id}] SENT: {packet} (waiting OK/DONE)")
            except Exception as e:
                self._handle_connection_lost(mac_id, conn_id, f"Write failed: {e}")
        else:
            self.log(f"[M{mac_id}] Offline/Simulated SENT: {packet}")

    def send_data(self, mac_id, data):
        ch = self.channels[mac_id]
        with ch.tx_lock:
            if ch.waiting_ack:
                ch.latest_held_packet = data
                self.log(f"[M{mac_id}] HELD (waiting OK/DONE): {data}")
                return
        self._transmit_packet(mac_id, data)

    def toggle_card(self, card_id):
        target_mac = 1
        if 1 <= card_id <= 15:
            prop = f"s{card_id}_state"
            new_val = 0 if int(getattr(self, prop)) else 1
            setattr(self, prop, new_val)
            target_mac = int(getattr(self, f"s{card_id}_mac"))
            if target_mac not in self.MAC_IDS:
                target_mac = 1
            self.save_settings_to_file()
        self.send_full_state(mac_id=target_mac)

    def on_stop(self):
        self.save_settings_to_file()
        self._reset_analog_values()
        if self.root and "log_container" in self.root.ids:
            self.root.ids.log_container.clear_widgets()
        for m_id in self.MAC_IDS:
            self._disconnect_mac(m_id, status_text="OFF")


if __name__ == "__main__":
    try:
        BluetoothApp().run()
    except Exception:
        import traceback
        with open("crash_log.txt", "w") as f:
            f.write(traceback.format_exc())
