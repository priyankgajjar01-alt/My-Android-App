import time
import threading

SPP_UUID = "00001101-0000-1000-8000-00805F9B34FB"


class HC05BluetoothManager:
    """Builds packets from modified USB data and streams them to HC-05."""

    def __init__(self, app):
        self.app = app
        self.connected = False
        self.connecting = False
        self.sim_mode = False
        self.status_text = "BT Disconnected"
        self.socket = None
        self.out_stream = None
        self._stop_evt = threading.Event()
        self._tx_thread = None
        self.last_sent_packet = ""
        self.tx_count = 0

    def request_permissions(self):
        try:
            from android.permissions import request_permissions, Permission
            perms = []
            for p_name in ["BLUETOOTH_CONNECT", "BLUETOOTH_SCAN", "ACCESS_FINE_LOCATION"]:
                if hasattr(Permission, p_name):
                    perms.append(getattr(Permission, p_name))
            if perms:
                request_permissions(perms)
        except Exception:
            pass

    def get_paired_devices(self):
        """Returns list of (device_name, mac_address) from Android BluetoothAdapter."""
        try:
            from jnius import autoclass
            BluetoothAdapter = autoclass("android.bluetooth.BluetoothAdapter")
            adapter = BluetoothAdapter.getDefaultAdapter()
            if adapter is None:
                return []
            paired = adapter.getBondedDevices()
            devices = []
            it = paired.iterator()
            while it.hasNext():
                dev = it.next()
                devices.append((str(dev.getName() or "Unknown"), str(dev.getAddress())))
            return devices
        except Exception:
            # Simulation fallback for Pydroid 3 / Desktop UI testing
            return [("HC-05 (Test Sim)", "00:21:13:00:00:01")]

    def build_packet(self, mod_data):
        cfg = self.app.settings.get("bluetooth", {})
        pre = cfg.get("packet_prefix", "<")
        suf = cfg.get("packet_suffix", ">")
        sep = cfg.get("packet_sep", ",")
        fields = [
            mod_data["lx"], mod_data["ly"],
            mod_data["rx"], mod_data["ry"],
            mod_data["l2"], mod_data["r2"],
            mod_data["dx"], mod_data["dy"],
            mod_data["btn_mask"]
        ]
        return f"{pre}{sep.join(str(x) for x in fields)}{suf}\n"

    def connect(self, dev_name, dev_mac):
        if self.connecting:
            return
        self.disconnect()
        self.connecting = True
        self.status_text = f"Connecting {dev_name}..."
        self.app.settings["bluetooth"]["device_name"] = dev_name
        self.app.settings["bluetooth"]["device_mac"] = dev_mac
        self.app.save_settings()

        threading.Thread(
            target=self._connect_worker, args=(dev_name, dev_mac), daemon=True
        ).start()

    def _connect_worker(self, dev_name, dev_mac):
        try:
            from jnius import autoclass
            BluetoothAdapter = autoclass("android.bluetooth.BluetoothAdapter")
            UUID = autoclass("java.util.UUID")

            adapter = BluetoothAdapter.getDefaultAdapter()
            adapter.cancelDiscovery()
            device = adapter.getRemoteDevice(dev_mac)
            sock = device.createRfcommSocketToServiceRecord(UUID.fromString(SPP_UUID))
            sock.connect()

            self.socket = sock
            self.out_stream = sock.getOutputStream()
            self.sim_mode = False
            self.connected = True
            self.connecting = False
            self.status_text = f"Connected: {dev_name}"
            self._start_tx_loop()
        except ImportError:
            # Running outside Android APK (Simulation mode)
            self.sim_mode = True
            self.connected = True
            self.connecting = False
            self.status_text = f"Sim TX: {dev_name}"
            self._start_tx_loop()
        except Exception as e:
            self.connected = False
            self.connecting = False
            self.status_text = f"BT Err: {str(e)[:20]}"

    def _start_tx_loop(self):
        self._stop_evt.clear()
        self._tx_thread = threading.Thread(target=self._tx_worker, daemon=True)
        self._tx_thread.start()

    def _tx_worker(self):
        while not self._stop_evt.is_set() and self.connected:
            cfg = self.app.settings.get("bluetooth", {})
            interval = max(0.02, cfg.get("tx_interval_ms", 50) / 1000.0)

            if cfg.get("tx_enabled", True):
                mod_data = self.app.usb.get_modified_data()
                pkt = self.build_packet(mod_data)
                only_change = cfg.get("send_only_on_change", False)

                if (not only_change) or (pkt != self.last_sent_packet):
                    try:
                        if not self.sim_mode and self.out_stream:
                            self.out_stream.write(pkt.encode("utf-8"))
                            self.out_stream.flush()
                        self.last_sent_packet = pkt
                        self.tx_count += 1
                    except Exception:
                        self.status_text = "HC-05 Link Lost"
                        self.connected = False
                        break

            time.sleep(interval)

    def disconnect(self):
        self._stop_evt.set()
        self.connected = False
        self.connecting = False
        try:
            if self.out_stream:
                self.out_stream.close()
            if self.socket:
                self.socket.close()
        except Exception:
            pass
        self.out_stream = None
        self.socket = None
        self.status_text = "BT Disconnected"
