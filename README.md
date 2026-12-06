# ConveyorGuard AI — Intelligent Cyber-Physical Conveyor Belt Protection & Fault Detection System

ConveyorGuard AI is an Industrial IoT monitoring, cyber-physical intrusion detection, and Explainable AI (XAI) fault protection platform built for an ESP32-controlled 12V conveyor belt prototype on macOS (Apple Silicon compatible).

## Key Capabilities

- **4 Operating Scenarios:** Normal Operation, Mechanical Fault, Sensor Fault, and Cyberattack (plus Communication Failure distinction).
- **Autonomous ESP32 Firmware (`firmware/ConveyorGuard/`):** Non-blocking DS18B20, INA226 (configurable shunt), gravity-removed MPU6050 RMS vibration, Hall-effect interrupt RPM, BTS7960 PWM control, hardware watchdog, latched fault protection, and hardware LED/buzzer state machine.
- **7-Layer Hybrid Protection Pipeline:** Local ESP32 safety thresholds -> Individual sensor health monitoring -> Cross-parameter mechanical diagnostics -> Random Forest & Isolation Forest ML -> Cyber-physical IDS -> Real SHAP `TreeExplainer` attributions -> Automatic protective shutdown & deduplicated incident reporting.
- **Isolated Scenario Simulator:** Interactive simulation engine for safe testing without actuating the physical motor.
- **Professional SCADA/SOC Dashboard:** Dark-navy React + TypeScript + Recharts UI with real-time SVG conveyor twin driven by measured RPM, 9 live telemetry charts, SHAP charts, IDS logs, and PDF/HTML/JSON/CSV incident report export.

## Quick Start (macOS Apple Silicon)

### 1. Backend & AI Setup

Requires **MongoDB** (local `mongod` via `mongodb://127.0.0.1:27017` or a hosted **MongoDB Atlas** cluster URI via `MONGO_URI` in `.env`).

```bash
cd ConveyorGuard-AI
cp .env.example .env
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/train_models.py
```

### 2. Frontend Setup

```bash
cd frontend
npm install
cd ..
```

### 3. Run Both Servers

```bash
chmod +x scripts/start_dev.sh
./scripts/start_dev.sh
```

Open **http://127.0.0.1:5173** in your browser.

### 4. Run Automated Tests

```bash
.venv/bin/pytest backend/tests/test_conveyorguard.py -v
```

### 5. Hardware & Firmware Setup

See [documentation/HARDWARE_WIRING_AND_FIRMWARE.md](documentation/HARDWARE_WIRING_AND_FIRMWARE.md) for the exact GPIO pinout, 12V common-ground wiring, INA226 shunt calibration, and Arduino upload steps.
