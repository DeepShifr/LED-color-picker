# LED Color Picker

<img width="545" height="725" alt="изображение" src="https://github.com/user-attachments/assets/3b3cadb7-37c9-4e73-8120-15acd5f76ac3" />
<img width="545" height="725" alt="изображение" src="https://github.com/user-attachments/assets/41e765fd-4ad2-4aa0-85b2-edcb4ed4765c" />

A lightweight desktop application in Python using PyQt6 for controlling a BLE LED strip. Pick colors with an interactive color wheel, adjust brightness, control power, and switch between color, palette, and rainbow-gradient modes. Runs in the system tray and autostarts via systemd.

## ✨ Features

- **Color Wheel** — interactive color selection with live RGB value display
- **Brightness Control** — slider with a gradient visualization from black to the selected color
- **Power Control** — single smart button (grey when disconnected, green when ON, red when OFF)
- **Modes** — Color Wheel, 9-color palette, Rainbow gradient
- **Bluetooth Low Energy** — built-in device scanner with RSSI signal bars and automatic reconnection
- **Persistent Config** — device MAC/name and installation state stored in a single `config.json`
- **System Tray** — minimizes to tray, runs in the background
- **Systemd Autostart** — installs itself into `~/.config/systemd/user/` and runs as a user service
- **Isolated Environment** — automatically creates a `venv` and installs dependencies on first launch
- **Asynchronous BLE** — dedicated asyncio thread with a command queue
- **Input Debouncing** — delay timers to reduce the number of BLE commands sent

## 📋 Requirements

- **Linux** (with systemd user session and graphical session)
- **Python 3.8+** (with `python3-venv`)
- **Bluetooth** adapter with BLE support
- On first run, the app bootstraps a virtual environment and installs:
  - **PyQt6**
  - **bleak**
  - **sounddevice**
  - **numpy**

## 🚀 Installation

### 1. Clone the repository
```bash
git clone https://github.com/vad5m/LED-color-picker.git
cd LED-color-picker
python3 main.py
```



<pre>
  ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀   ⠀⠀⠀⣤⣄⢘⣒⣀⣀⣀⣀
  ⠀⠀⠀ ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣽⣿⣛⠛⢛⣿⣿⡿⠟⠂
  ⠀ ⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣀⣀⣀⣀⡀⠀⣤⣾⣿⣿⣿⣿⣿⣿⣿⣷⣿⡆
  ⠀ ⠀⠀⠀⠀⠀⠀⣀⣤⣶⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⡿⠁
  ⠀ ⠀⠀⠀⢀⣴⣾⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⡇
  ⠀⠀⠀⠀⣠⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⡇
  ⠀⠀⠀⠀⠀⠻⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⠟⠜
  ⠀⠀⠀⠀⠀⢿⣿⣿⣿⣿⠿⠿⣿⣿⡿⢿⣿⣿⠈⣿⣿⣿⡏⣠⡴
⠀⠀ ⠀ ⠀⣠⣿⣿⣿⡿⢁⣴⣶⣄⠀⠀⠉⠉⠉⠀⢻⣿⡿⢰⣿⡇
  ⠀⠀⠀⠀⢿⣿⠟⠋⠀⠈⠛⣿⣿⠀⠀⠀⠀⠀⠀⠸⣿⡇⢸⣿⡇⠀
  ⠀⠀ ⠀⢸⣿⠀⠀⠀⠀⠀⠘⠿⠆⠀⠀⠀⠀⠀⠀⣿⡇⠀⠿⠇ 
</pre>
