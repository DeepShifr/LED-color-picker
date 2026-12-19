import sys
import os
import json
import math
import time
import asyncio
import threading
import subprocess
import shutil

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "DeepShifr", "LED")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
VENV_DIR = os.path.join(CONFIG_DIR, "venv")
VENV_PYTHON = os.path.join(VENV_DIR, "bin", "python")
SELF_COPY = os.path.join(CONFIG_DIR, "main.py")
SYSTEMD_USER_DIR = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user")
SERVICE_NAME = "deepshifr-led.service"
SERVICE_FILE = os.path.join(SYSTEMD_USER_DIR, SERVICE_NAME)
REQUIRED_PKGS = ["PyQt6", "bleak", "sounddevice", "numpy"]


def cprint(msg):
    print(msg, flush=True)


def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True, None
    except Exception as e:
        return False, str(e)


def pyqt6_available():
    try:
        import PyQt6
        return True
    except Exception:
        return False


def is_installed():
    cfg = load_config()
    return (
        cfg.get("installed") is True
        and os.path.exists(VENV_PYTHON)
        and os.path.exists(SELF_COPY)
    )


def create_venv_and_install(verbose=True):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(VENV_PYTHON):
        rc = subprocess.run(
            [sys.executable, "-m", "venv", VENV_DIR],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ).returncode
        if rc != 0:
            return False, "venv creation failed"

    subprocess.run(
        [VENV_PYTHON, "-m", "pip", "install", "--upgrade", "pip"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )

    for pkg in REQUIRED_PKGS:
        rc = subprocess.run(
            [VENV_PYTHON, "-m", "pip", "install", pkg],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ).returncode
        if rc != 0:
            return False, f"Failed to install {pkg}"

    try:
        src = os.path.realpath(os.path.abspath(__file__))
        dst = os.path.realpath(os.path.abspath(SELF_COPY))
        same = False
        try:
            same = os.path.samefile(src, dst)
        except Exception:
            same = src == dst
        if not same:
            shutil.copy2(src, dst)
    except Exception as e:
        return False, f"copy main.py: {e}"

    os.makedirs(SYSTEMD_USER_DIR, exist_ok=True)
    unit = f"""[Unit]
Description=DeepShifr LED Color Picker
After=graphical-session.target

[Service]
Type=simple
ExecStart={VENV_PYTHON} {SELF_COPY}
Restart=on-failure
RestartSec=3
Environment=DISPLAY=:0
Environment=XAUTHORITY=%h/.Xauthority
Environment=DEEPSHIFR_FROM_SYSTEMD=1

[Install]
WantedBy=default.target
"""
    with open(SERVICE_FILE, "w", encoding="utf-8") as f:
        f.write(unit)

    subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    subprocess.run(
        ["systemctl", "--user", "enable", SERVICE_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )

    cfg = load_config()
    cfg["installed"] = True
    save_config(cfg)
    return True, None


def launch_via_systemd():
    subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    rc = subprocess.run(
        ["systemctl", "--user", "restart", SERVICE_NAME],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ).returncode
    return rc == 0


def ensure_installed_and_reexec():
    in_venv = os.path.abspath(sys.executable) == os.path.abspath(VENV_PYTHON)

    if in_venv and is_installed():
        return True

    if not pyqt6_available():
        ok, err = create_venv_and_install(verbose=True)
        if not ok:
            cprint(f"Bootstrap failed: {err}")
            return False
        return False

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    ok, err = create_venv_and_install(verbose=False)
    if not ok:
        QMessageBox.critical(None, "Installation failed", err)
        return False
    return False


from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QSlider,
    QSystemTrayIcon, QMenu, QLabel, QPushButton, QGridLayout, QButtonGroup,
    QDialog, QListWidget, QListWidgetItem, QLineEdit, QMessageBox,
    QDialogButtonBox
)
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QFont, QConicalGradient,
    QIcon, QPixmap, QAction, QLinearGradient, QImage
)
from PyQt6.QtCore import Qt, QPointF, QRectF, pyqtSignal, QObject, QTimer, QSize


CHARACTERISTIC_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"


def _cmd_on():
    return [0x7e, 0x07, 0x04, 0xff, 0x00, 0x01, 0x02, 0x01, 0xef]


def _cmd_off():
    return [0x7e, 0x07, 0x04, 0x00, 0x00, 0x00, 0x02, 0x01, 0xef]


def _cmd_color(r, g, b):
    return [0x7e, 0x07, 0x05, 0x03, r, g, b, 0x10, 0xef]


def _cmd_brightness(level):
    level = max(0, min(100, int(level)))
    return [0x7e, 0x04, 0x01, level, 0x01, 0xff, 0x02, 0x01, 0xef]


class BLEWorker(QObject):
    status = pyqtSignal(str)
    connected = pyqtSignal(bool)
    deviceChanged = pyqtSignal(str, str)

    def __init__(self):
        super().__init__()
        self._loop = None
        self._thread = None
        self._client = None
        self._queue = None
        cfg = load_config()
        self._mac = cfg.get("mac", "")
        self._name = cfg.get("name", "")
        self._mac_lock = threading.Lock()

    def get_mac(self):
        with self._mac_lock:
            return self._mac

    def get_name(self):
        with self._mac_lock:
            return self._name

    def set_device(self, mac, name=""):
        with self._mac_lock:
            self._mac = mac
            self._name = name
        cfg = load_config()
        cfg["mac"] = mac
        cfg["name"] = name
        save_config(cfg)
        self.deviceChanged.emit(mac, name)
        if self._loop is not None and self._client is not None:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._client.disconnect(), self._loop
                )
            except Exception:
                pass

    def start(self):
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._queue = asyncio.Queue()
        try:
            self._loop.run_until_complete(self._main_loop())
        finally:
            self._loop.close()

    async def _main_loop(self):
        while True:
            await self._try_connect()
            await asyncio.sleep(5.0)

    async def _find_device(self):
        from bleak import BleakScanner
        mac = self.get_mac()
        name = self.get_name()
        if not mac and not name:
            return None
        device = None
        if mac:
            try:
                device = await BleakScanner.find_device_by_address(mac, timeout=10.0)
            except Exception:
                device = None
        if device is None and name:
            try:
                device = await BleakScanner.find_device_by_name(name, timeout=10.0)
            except Exception:
                device = None
        return device

    async def _try_connect(self):
        from bleak import BleakClient
        device = await self._find_device()
        if not device:
            if self.get_mac() or self.get_name():
                self.status.emit(f"Device not found: {self.get_mac() or self.get_name()}")
            return

        try:
            async with BleakClient(device) as client:
                self._client = client
                self.connected.emit(True)
                self.status.emit(f"Connected: {device.name or self.get_mac()}")
                await client.write_gatt_char(
                    CHARACTERISTIC_UUID, bytes(_cmd_on())
                )
                while client.is_connected:
                    if self.get_mac() != getattr(device, "address", self.get_mac()):
                        break
                    try:
                        cmd = await asyncio.wait_for(
                            self._queue.get(), timeout=1.0
                        )
                    except asyncio.TimeoutError:
                        continue
                    try:
                        await client.write_gatt_char(
                            CHARACTERISTIC_UUID, bytes(cmd)
                        )
                    except Exception:
                        break
        except Exception as e:
            self.status.emit(f"Connection error: {e}")
        finally:
            self._client = None
            self.connected.emit(False)

    def send(self, cmd_bytes):
        if self._loop is None or self._queue is None:
            return
        self._loop.call_soon_threadsafe(self._queue.put_nowait, cmd_bytes)

    def send_on(self):
        self.send(_cmd_on())

    def send_off(self):
        self.send(_cmd_off())

    def send_color(self, r, g, b):
        self.send(_cmd_color(r, g, b))

    def send_brightness(self, level):
        self.send(_cmd_brightness(level))


class DeviceScanner(QObject):
    found = pyqtSignal(str, str, int)
    finished = pyqtSignal()
    error = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._stop = False

    def start(self, timeout=8.0):
        self._stop = False
        threading.Thread(
            target=self._run, args=(timeout,), daemon=True
        ).start()

    def stop(self):
        self._stop = True

    def _run(self, timeout):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._scan(timeout))
        finally:
            loop.close()
            self.finished.emit()

    async def _scan(self, timeout):
        from bleak import BleakScanner
        try:
            seen = {}

            def callback(device, adv):
                if self._stop:
                    return
                mac = device.address
                name = device.name or adv.local_name or ""
                name = (name or "").strip()
                rssi = adv.rssi if adv.rssi is not None else -999
                if mac not in seen or rssi > seen[mac][1]:
                    seen[mac] = (name, rssi)
                    self.found.emit(mac, name, int(rssi))

            scanner = BleakScanner(detection_callback=callback)
            await scanner.start()
            await asyncio.sleep(timeout)
            await scanner.stop()
        except Exception as e:
            self.error.emit(str(e))


def rssi_bars(rssi: int) -> int:
    if rssi >= -60:
        return 4
    if rssi >= -70:
        return 3
    if rssi >= -80:
        return 2
    return 1


class SignalBars(QWidget):
    def __init__(self, bars: int, parent=None):
        super().__init__(parent)
        self.bars = bars
        self.setFixedSize(36, 22)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        w = 6
        gap = 3
        base_y = self.height() - 2
        for i in range(4):
            x = i * (w + gap)
            h = 4 + i * 4
            color = QColor(120, 220, 120) if i < self.bars else QColor(70, 70, 70)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, base_y - h, w, h), 1.5, 1.5)
        p.end()


class DeviceRow(QWidget):
    def __init__(self, name, mac, rssi):
        super().__init__()
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(8)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        display = name if name else "(no name)"
        lbl_name = QLabel(display)
        lbl_name.setStyleSheet("color: #eee; font-size: 14px; font-weight: 600;")
        lbl_mac = QLabel(mac)
        lbl_mac.setStyleSheet("color: #888; font-size: 11px;")
        left.addWidget(lbl_name)
        left.addWidget(lbl_mac)
        lay.addLayout(left, stretch=1)
        bars = SignalBars(rssi_bars(rssi))
        lay.addWidget(bars, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)


class DeviceDialog(QDialog):
    def __init__(self, parent, ble):
        super().__init__(parent)
        self.ble = ble
        self.setWindowTitle("Select Bluetooth device")
        self.setStyleSheet("background-color: #202020; color: #eee;")
        self.resize(520, 520)
        self._items = {}
        self._closed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        self.lbl_scan = QLabel("Scanning...")
        self.lbl_scan.setStyleSheet("color: #ffaa00; font-size: 13px;")
        layout.addWidget(self.lbl_scan)
        self.list = QListWidget()
        self.list.setStyleSheet(
            "QListWidget { background:#1a1a1a; border:1px solid #333; "
            "border-radius:6px; }"
            "QListWidget::item { padding:0px; }"
            "QListWidget::item:hover { background:#2a3f5a; }"
            "QListWidget::item:selected { background:#3d5a80; }"
        )
        self.list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list, stretch=1)
        cur = ble.get_mac()
        cur_name = ble.get_name()
        if cur:
            txt = f"Current: {cur}" + (f" ({cur_name})" if cur_name else "")
        else:
            txt = "Current: not set"
        self.lbl_cur = QLabel(txt)
        self.lbl_cur.setStyleSheet("color:#888; font-size:12px;")
        layout.addWidget(self.lbl_cur)
        btns = QHBoxLayout()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setStyleSheet(
            "QPushButton { background:#333; color:#eee; padding:8px 16px; "
            "border-radius:6px; font-size:14px; }"
            "QPushButton:hover { background:#444; }"
        )
        self.btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(self.btn_cancel)
        layout.addLayout(btns)
        self.scanner = DeviceScanner()
        self.scanner.found.connect(self._on_found)
        self.scanner.finished.connect(self._on_finished)
        self.scanner.error.connect(self._on_error)
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(1500)
        self._restart_timer.timeout.connect(self._start_scan)
        self._start_scan()

    def _start_scan(self):
        if self._closed:
            return
        self.lbl_scan.setText("Scanning...")
        self.scanner.start(timeout=8.0)

    def _on_found(self, mac, name, rssi):
        if mac in self._items:
            return
        self._items[mac] = name
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, mac)
        item.setData(Qt.ItemDataRole.UserRole + 1, name)
        item.setData(Qt.ItemDataRole.UserRole + 2, rssi)
        item.setSizeHint(QSize(0, 56))
        self.list.addItem(item)
        self.list.setItemWidget(item, DeviceRow(name, mac, rssi))
        self._resort()

    def _resort(self):
        cur = self.list.currentItem()
        selected_mac = cur.data(Qt.ItemDataRole.UserRole) if cur else None
        items = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            mac = it.data(Qt.ItemDataRole.UserRole)
            name = it.data(Qt.ItemDataRole.UserRole + 1) or ""
            rssi = it.data(Qt.ItemDataRole.UserRole + 2)
            if rssi is None:
                rssi = -999
            items.append((rssi, mac, name, it))
        items.sort(key=lambda x: x[0], reverse=True)
        self.list.clear()
        for rssi, mac, name, it in items:
            new_it = QListWidgetItem()
            new_it.setData(Qt.ItemDataRole.UserRole, mac)
            new_it.setData(Qt.ItemDataRole.UserRole + 1, name)
            new_it.setData(Qt.ItemDataRole.UserRole + 2, rssi)
            new_it.setSizeHint(QSize(0, 56))
            self.list.addItem(new_it)
            self.list.setItemWidget(new_it, DeviceRow(name, mac, rssi))
            if mac == selected_mac:
                self.list.setCurrentItem(new_it)

    def _on_finished(self):
        if self._closed:
            return
        self.lbl_scan.setText(f"Found: {len(self._items)}   (scanning again...)")
        self._restart_timer.start()

    def _on_error(self, msg):
        if self._closed:
            return
        self.lbl_scan.setText(f"Scan error: {msg}")
        self._restart_timer.start()

    def _on_item_clicked(self, item):
        mac = item.data(Qt.ItemDataRole.UserRole)
        name = item.data(Qt.ItemDataRole.UserRole + 1) or ""
        if not mac:
            return
        self.ble.set_device(mac, name)
        self.accept()

    def closeEvent(self, event):
        self._closed = True
        self._restart_timer.stop()
        self.scanner.stop()
        super().closeEvent(event)


def icon_wheel(size=48):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QConicalGradient(size / 2, size / 2, 90)
    for i in range(0, 361, 15):
        grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QRectF(4, 4, size - 8, size - 8))
    p.setBrush(QColor(32, 32, 32))
    p.drawEllipse(QRectF(size * 0.32, size * 0.32, size * 0.36, size * 0.36))
    p.end()
    return QIcon(pm)


def icon_grid(size=48):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    colors = [
        QColor(255, 0, 0), QColor(255, 255, 0), QColor(0, 255, 0),
        QColor(0, 255, 255), QColor(0, 0, 255), QColor(255, 0, 255),
        QColor(255, 128, 0), QColor(255, 255, 255), QColor(128, 0, 255),
    ]
    pad = 4
    cell = (size - pad * 4) / 3.0
    for i in range(9):
        r, c = divmod(i, 3)
        x = pad + c * (cell + pad)
        y = pad + r * (cell + pad)
        p.setBrush(colors[i])
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(x, y, cell, cell), 3, 3)
    p.end()
    return QIcon(pm)


def icon_gradient(size=48):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(4, size / 2, size - 4, size / 2)
    grad.setColorAt(0.0, QColor(255, 0, 0))
    grad.setColorAt(0.25, QColor(255, 255, 0))
    grad.setColorAt(0.5, QColor(0, 255, 0))
    grad.setColorAt(0.75, QColor(0, 200, 255))
    grad.setColorAt(1.0, QColor(160, 0, 255))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(4, size * 0.25, size - 8, size * 0.5), 6, 6)
    p.end()
    return QIcon(pm)


def icon_gear(size=48):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(230, 230, 230))
    cx = cy = size / 2.0
    r_outer = size * 0.42
    r_inner = size * 0.30
    teeth = 8
    for i in range(teeth):
        ang = (360.0 / teeth) * i
        p.save()
        p.translate(cx, cy)
        p.rotate(ang)
        p.drawRoundedRect(
            QRectF(-size * 0.07, -r_outer, size * 0.14, size * 0.18), 2, 2
        )
        p.restore()
    p.setBrush(QColor(230, 230, 230))
    p.drawEllipse(QPointF(cx, cy), r_inner, r_inner)
    p.setBrush(QColor(32, 32, 32))
    p.drawEllipse(QPointF(cx, cy), r_inner * 0.45, r_inner * 0.45)
    p.end()
    return QIcon(pm)


class ModeButton(QPushButton):
    def __init__(self, icon, tooltip):
        super().__init__()
        self.setIcon(icon)
        self.setIconSize(QSize(28, 28))
        self.setCheckable(True)
        self.setFixedHeight(46)
        self.setToolTip(tooltip)
        self.setStyleSheet(
            "QPushButton { background:#2a2a2a; border:1px solid #3a3a3a; "
            "border-radius:8px; }"
            "QPushButton:hover { background:#383838; }"
            "QPushButton:checked { background:#3d5a80; border:1px solid #6ea8ff; }"
        )


class ColorWheel(QWidget):
    colorChanged = pyqtSignal(int, int, int)

    def __init__(self):
        super().__init__()
        self.hue = 0.0
        self.value = 1.0
        self.rgb = (255, 255, 255)
        self._dragging = False
        self._wheel_img = None
        self._wheel_img_size = 0
        self._wheel_img_value = -1.0

    def _build_wheel_image(self, size):
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0, 0))
        cx = cy = size / 2.0
        outer = size / 2.0
        inner = outer * 0.75
        v = self.value
        for y in range(size):
            dy = y + 0.5 - cy
            for x in range(size):
                dx = x + 0.5 - cx
                r = math.hypot(dx, dy)
                if r > outer or r < inner:
                    continue
                hue = math.degrees(math.atan2(dx, -dy)) % 360.0
                c = QColor.fromHsvF(hue / 360.0, 1.0, v)
                img.setPixelColor(x, y, c)
        return img

    def _ensure_wheel_image(self):
        size = int(min(self.width(), self.height()))
        if size <= 0:
            return
        if (self._wheel_img is None
                or self._wheel_img_size != size
                or abs(self._wheel_img_value - self.value) > 1e-3):
            self._wheel_img = self._build_wheel_image(size)
            self._wheel_img_size = size
            self._wheel_img_value = self.value

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = self.width() / 2
        cy = self.height() / 2
        outer = min(self.width(), self.height()) / 2 - 20
        inner = outer * 0.75
        mid_r = (outer + inner) / 2
        self._ensure_wheel_image()
        if self._wheel_img is not None:
            img_size = self._wheel_img_size
            target = outer * 2
            scale = target / img_size
            p.save()
            p.translate(cx, cy)
            p.scale(scale, scale)
            p.drawImage(QPointF(-img_size / 2, -img_size / 2), self._wheel_img)
            p.restore()
        color = QColor(*self.rgb)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy), inner * 0.55, inner * 0.55)
        p.setPen(QColor(0, 0, 0) if sum(self.rgb) > 380 else QColor(255, 255, 255))
        font = QFont()
        font.setPointSize(max(8, int(inner * 0.13)))
        font.setBold(True)
        p.setFont(font)
        text = f"{self.rgb[0]}, {self.rgb[1]}, {self.rgb[2]}"
        p.drawText(QRectF(cx - inner, cy - 30, inner * 2, 60),
                   Qt.AlignmentFlag.AlignCenter, text)
        ang = math.radians(self.hue)
        px = cx + mid_r * math.sin(ang)
        py = cy - mid_r * math.cos(ang)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0), 3))
        p.drawEllipse(QPointF(px, py), 12, 12)
        p.setPen(QPen(QColor(255, 255, 255), 3))
        p.drawEllipse(QPointF(px, py), 9, 9)

    def mousePressEvent(self, event):
        self._dragging = True
        self._update(event.position())

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._update(event.position())

    def mouseReleaseEvent(self, event):
        self._dragging = False

    def _update(self, pos):
        cx = self.width() / 2
        cy = self.height() / 2
        dx = pos.x() - cx
        dy = pos.y() - cy
        hue = math.degrees(math.atan2(dx, -dy)) % 360.0
        self.hue = hue
        self._recalc()

    def set_value(self, v):
        self.value = v
        self._recalc()

    def set_rgb_external(self, r, g, b):
        c = QColor(r, g, b)
        h, s, v, _ = c.getHsvF()
        self.hue = (h * 360.0) if h >= 0 else 0.0
        self.value = max(0.0, min(1.0, v))
        self.rgb = (r, g, b)
        self.update()

    def _recalc(self):
        color = QColor.fromHsvF((self.hue % 360) / 360.0, 1.0, self.value)
        self.rgb = (color.red(), color.green(), color.blue())
        self.update()
        self.colorChanged.emit(*self.rgb)


class BrightnessSlider(QSlider):
    def __init__(self, wheel):
        super().__init__(Qt.Orientation.Horizontal)
        self.wheel = wheel
        self.setRange(0, 100)
        self.setValue(100)
        self.setFixedHeight(30)
        self.valueChanged.connect(self._on_change)

    def _on_change(self, v):
        self.wheel.set_value(v / 100.0)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QColor.fromHsvF((self.wheel.hue % 360) / 360.0, 1.0, 1.0)
        grad = QLinearGradient(0, 0, self.width(), 0)
        grad.setColorAt(0.0, QColor(0, 0, 0))
        grad.setColorAt(1.0, base)
        rect = QRectF(4, 8, self.width() - 8, self.height() - 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(rect, 4, 4)
        ratio = self.value() / self.maximum()
        hx = rect.left() + ratio * rect.width()
        p.setBrush(QColor(255, 255, 255))
        p.setPen(QPen(QColor(0, 0, 0), 2))
        p.drawEllipse(QPointF(hx, self.height() / 2), 9, 9)


class PowerButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._connected = False
        self._on = False
        self.setText("OFF")
        self.setFixedSize(92, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_style()
        self.clicked.connect(self._toggle)

    def set_connected(self, ok):
        self._connected = ok
        if not ok:
            self._on = False
        self._update_style()

    def set_on(self, on):
        self._on = on
        self._update_style()

    def _toggle(self):
        if not self._connected:
            return
        self._on = not self._on
        self._update_style()
        if self._on:
            self.parent().ble.send_on()
        else:
            self.parent().ble.send_off()

    def _update_style(self):
        if not self._connected:
            self.setText("OFF")
            self.setStyleSheet(
                "QPushButton { background:#3a3a3a; color:#777; "
                "border:1px solid #444; border-radius:8px; "
                "font-size:13px; font-weight:bold; }"
            )
        elif self._on:
            self.setText("ON")
            self.setStyleSheet(
                "QPushButton { background:#2d5a2d; color:#9f9; "
                "border:1px solid #44dd44; border-radius:8px; "
                "font-size:13px; font-weight:bold; }"
                "QPushButton:hover { background:#3a6a3a; }"
            )
        else:
            self.setText("OFF")
            self.setStyleSheet(
                "QPushButton { background:#5a2d2d; color:#f99; "
                "border:1px solid #dd4444; border-radius:8px; "
                "font-size:13px; font-weight:bold; }"
                "QPushButton:hover { background:#6a3a3a; }"
            )


class PickerWindow(QWidget):
    def __init__(self, ble, tray_icon=None):
        super().__init__()
        self.ble = ble
        self.tray_icon = tray_icon
        self.setWindowTitle("LED Color Picker by DeepShifr")
        self.setStyleSheet("background-color: #202020;")
        self.resize(520, 800)
        self.mode = "wheel"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.lbl_device = QLabel()
        self.lbl_device.setStyleSheet("color:#aaa; font-size:12px;")
        self.lbl_device.setWordWrap(True)
        self._update_device_label()
        header.addWidget(self.lbl_device, stretch=1)
        self.conn_label = QLabel("Connecting...")
        self.conn_label.setStyleSheet(
            "color: #ffaa00; font-size: 13px; font-weight: bold;"
        )
        header.addWidget(self.conn_label)
        self.btn_device = QPushButton()
        self.btn_device.setIcon(icon_gear())
        self.btn_device.setIconSize(QSize(22, 22))
        self.btn_device.setFixedSize(38, 34)
        self.btn_device.setToolTip("Select Bluetooth device")
        self.btn_device.setStyleSheet(
            "QPushButton { background:#2a2a2a; border:1px solid #3a3a3a; "
            "border-radius:8px; }"
            "QPushButton:hover { background:#383838; }"
        )
        self.btn_device.clicked.connect(self.open_device_dialog)
        header.addWidget(self.btn_device)
        self.btn_power = PowerButton(self)
        header.addWidget(self.btn_power)
        layout.addLayout(header)

        self.wheel = ColorWheel()
        layout.addWidget(self.wheel, stretch=1)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self.btn_mode_wheel = ModeButton(icon_wheel(), "Color wheel")
        self.btn_mode_grid = ModeButton(icon_grid(), "9-color palette")
        self.btn_mode_gradient = ModeButton(icon_gradient(), "Rainbow gradient")
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for b in (self.btn_mode_wheel, self.btn_mode_grid, self.btn_mode_gradient):
            self.mode_group.addButton(b)
            mode_row.addWidget(b)
        self.btn_mode_wheel.setChecked(True)
        self.btn_mode_wheel.clicked.connect(lambda: self.set_mode("wheel"))
        self.btn_mode_grid.clicked.connect(lambda: self.set_mode("grid"))
        self.btn_mode_gradient.clicked.connect(lambda: self.set_mode("gradient"))
        layout.addLayout(mode_row)

        self.grid_widget = QWidget()
        grid = QGridLayout(self.grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self._grid_colors = [
            (255, 0, 0), (255, 165, 0), (255, 255, 0),
            (0, 255, 0), (0, 255, 255), (0, 0, 255),
            (128, 0, 255), (255, 0, 255), (255, 255, 255),
        ]
        for i, (r, g, b) in enumerate(self._grid_colors):
            rr, cc = divmod(i, 3)
            btn = QPushButton()
            btn.setFixedHeight(52)
            btn.setStyleSheet(
                f"QPushButton {{ background: rgb({r},{g},{b}); "
                f"border:1px solid #444; border-radius:8px; }}"
                f"QPushButton:hover {{ border:2px solid #fff; }}"
            )
            btn.clicked.connect(lambda _=False, r=r, g=g, b=b: self._apply_grid_color(r, g, b))
            grid.addWidget(btn, rr, cc)
        self.grid_widget.setVisible(False)
        layout.addWidget(self.grid_widget)

        row = QHBoxLayout()
        lbl = QLabel("Brightness:")
        lbl.setStyleSheet("color: #ddd; font-size: 14px;")
        lbl.setFixedWidth(80)
        self.slider = BrightnessSlider(self.wheel)
        row.addWidget(lbl)
        row.addWidget(self.slider, stretch=1)
        layout.addLayout(row)

        self._color_timer = QTimer(self)
        self._color_timer.setSingleShot(True)
        self._color_timer.setInterval(80)
        self._color_timer.timeout.connect(self._flush_color)
        self._bright_timer = QTimer(self)
        self._bright_timer.setSingleShot(True)
        self._bright_timer.setInterval(80)
        self._bright_timer.timeout.connect(self._flush_brightness)
        self._pending_rgb = (255, 255, 255)
        self._pending_brightness = 100
        self.wheel.colorChanged.connect(self._on_color_changed)
        self.slider.valueChanged.connect(self._on_brightness_changed)
        self._gradient_timer = QTimer(self)
        self._gradient_timer.setInterval(60)
        self._gradient_timer.timeout.connect(self._tick_gradient)
        self._gradient_hue = 0.0

        self.ble.connected.connect(self._on_connection)
        self.ble.deviceChanged.connect(self._on_device_changed)

    def _update_device_label(self):
        mac = self.ble.get_mac()
        name = self.ble.get_name()
        if not mac and not name:
            self.lbl_device.setText("BLE: not set")
        elif name:
            self.lbl_device.setText(f"BLE: {name}  ({mac})" if mac else f"BLE: {name}")
        else:
            self.lbl_device.setText(f"BLE: {mac}")

    def _on_device_changed(self, mac, name):
        self._update_device_label()

    def open_device_dialog(self):
        dlg = DeviceDialog(self, self.ble)
        dlg.exec()

    def set_mode(self, mode):
        self.mode = mode
        self.grid_widget.setVisible(mode == "grid")
        self._gradient_timer.stop()
        if mode == "gradient":
            self._gradient_timer.start()

    def _apply_grid_color(self, r, g, b):
        self.wheel.set_rgb_external(r, g, b)
        self._pending_rgb = (r, g, b)
        self.ble.send_color(r, g, b)

    def _tick_gradient(self):
        self._gradient_hue = (self._gradient_hue + 4.0) % 360.0
        c = QColor.fromHsvF(self._gradient_hue / 360.0, 1.0, 1.0)
        r, g, b = c.red(), c.green(), c.blue()
        self.wheel.set_rgb_external(r, g, b)
        self.ble.send_color(r, g, b)

    def _on_color_changed(self, r, g, b):
        self._pending_rgb = (r, g, b)
        self._color_timer.start()

    def _on_brightness_changed(self, v):
        self._pending_brightness = v
        self._bright_timer.start()

    def _flush_color(self):
        r, g, b = self._pending_rgb
        self.ble.send_color(r, g, b)

    def _flush_brightness(self):
        self.ble.send_brightness(self._pending_brightness)

    def _on_connection(self, ok):
        self.btn_power.set_connected(ok)
        if ok:
            self.conn_label.setText("Connected")
            self.conn_label.setStyleSheet(
                "color: #44dd44; font-size: 13px; font-weight: bold;"
            )
        else:
            self.conn_label.setText("Reconnecting...")
            self.conn_label.setStyleSheet(
                "color: #ffaa00; font-size: 13px; font-weight: bold;"
            )

    def closeEvent(self, event):
        event.ignore()
        self.hide()


def make_tray_icon_pixmap():
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QConicalGradient(32, 32, 90)
    for i in range(0, 361, 15):
        grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QRectF(4, 4, 56, 56))
    p.setBrush(QColor(0, 0, 0, 0))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.drawEllipse(QRectF(18, 18, 28, 28))
    p.end()
    return pm


def main():
    ascii_art = """
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣴⣶⣶⠀⠀⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣿⠀⢸⣄⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⢰⠛⠀⠀⠹⣧⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⣿⠀⠀⠀⠀⣿⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⣿⢠⠀⡄⠀⣿⠀⢀⣤⣤⠀⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⢰⡏⠚⠀⠃⠀⣿⣴⠞⠉⢹⠀⠀⠀
    ⠀⣀⡀⠀⠀⠀⠀⢀⣸⠇⠀⠀⠀⠀⠈⠀⠀⣀⡿⠀⠀⠀
    ⢸⣟⠛⢳⣤⣤⡶⠛⠃⠀⣠⠀⠀⠀⠚⣶⡾⠟⠀⠀⠀⠀
    ⠀⠉⢷⣤⣀⣀⣀⣀⣠⡾⠻⣧⡀⠀⠀⢘⣷⣄⣀⣤⣄⠀⠀⠀⠀
    ⠀⠀⠀⠈⠉⠉⠉⠉⠉⠀⠀⠘⠻⣦⣤⣈⣁⣀⣠⣾⠋⠀⠀⠀⠀
    ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠉⠉⠉⠉⠉⠀
    """
    print(ascii_art)
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    ble = BLEWorker()
    ble.start()
    tray = QSystemTrayIcon(QIcon(make_tray_icon_pixmap()), app)
    tray.setToolTip("LED Color Picker")
    menu = QMenu()
    act_show = QAction("Open", app)
    act_quit = QAction("Quit", app)
    menu.addAction(act_show)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    window = PickerWindow(ble=ble, tray_icon=tray)

    def show_window():
        window.show()
        window.raise_()
        window.activateWindow()

    def on_tray_click(reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            show_window()

    act_show.triggered.connect(show_window)
    act_quit.triggered.connect(app.quit)
    tray.activated.connect(on_tray_click)
    tray.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    if os.environ.get("DEEPSHIFR_FROM_SYSTEMD") == "1":
        main()
    else:
        if not ensure_installed_and_reexec():
            if is_installed():
                launch_via_systemd()
            sys.exit(0)
        main()
