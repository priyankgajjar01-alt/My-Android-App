from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView

GUIDE_TEXT = """[b][color=00FFC8]USB GAMEPAD -> HC-05 APK GUIDE[/color][/b]

[b]1. Gamepad & OTG Connection[/b]
- Phone ma OTG cable lagavi 2.4GHz USB dongle plug karo.
- Phone Settings ma "OTG Connection" ON karjo (jo off hoy to).
- Gamepad par HOME button press kari ne connect karo.
- Jo joystick values na aave to HOME button 3-5 sec dabavi rakhine mode switch (X-Input / Android D-Input LED) check karjo.
- App ma "SCAN USB OTG" press karso etle status Green thai jase.

[b]2. HC-05 Bluetooth Pairing & Connect[/b]
- Pehla Android Bluetooth settings ma HC-05 pair karo (PIN: 1234 athva 0000).
- App ma "CONNECT HC-05" par click kari HC-05 select karo.
- Connect thata j packet automatic send thavanu sharu thai jase.

[b]3. Data Packet Format (HC-05 -> Arduino)[/b]
Packet structure:
[color=00FFC8]<LX,LY,RX,RY,L2,R2,DX,DY,BTN>[/color]

- LX, LY : Left Stick (-100 to 100 athva 0 to 255)
- RX, RY : Right Stick (-100 to 100 athva 0 to 255)
- L2, R2 : Triggers (0 to 100 athva 0 to 255)
- DX, DY : D-Pad (-1, 0, 1)
- BTN    : Pressed buttons no bitmask (A=1, B=2, X=4, Y=8, L1=16, R1=32...)

[b]4. 12x26 Invisible Grid Positioning[/b]
- Aakhi screen 12 columns (0 to 11) ane 26 rows (0 to 25) ma divide 6e.
- Settings ma "Show 12x26 Grid Lines" ON karine grid dekhi sako 6o.
- Koi pan card/button ni position badalva mate setting.json ma [col, row, width, height] change kari do.
- Navu button add karva extensions/button.py ma:
  self.add_custom_button("my_btn", "HORN", 0, 23, 4, 3, callback)

[b]5. Modular Extensions Folder[/b]
- button.py     : Screen buttons, cards & popups
- grafics.py    : Pure black/cyan UI & stick visualizer
- usb.py        : OTG read + deadzone/invert/scaling
- blutooth.py   : Packet build & HC-05 background TX
- User guide.py : Aa complete manual
"""


def open_guide_popup(app, grafics):
    root = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(10))
    scroll = ScrollView()

    lbl = Label(
        text=GUIDE_TEXT,
        markup=True,
        size_hint_y=None,
        halign="left",
        valign="top",
        font_size="13sp",
        color=grafics.rgba(grafics.THEME["text"])
    )
    lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w - dp(12), None)))
    lbl.bind(texture_size=lambda inst, s: setattr(inst, "height", s[1] + dp(16)))

    scroll.add_widget(lbl)
    root.add_widget(scroll)

    pop = Popup(
        title="APK User Guide",
        content=root,
        size_hint=(0.94, 0.85),
        separator_color=grafics.rgba(grafics.THEME["accent"])
    )
    btn_close = grafics.CyanButton(
        text="CLOSE", size_hint_y=None, height=dp(44), border_hex=grafics.THEME["accent"]
    )
    btn_close.bind(on_release=pop.dismiss)
    root.add_widget(btn_close)
    pop.open()
