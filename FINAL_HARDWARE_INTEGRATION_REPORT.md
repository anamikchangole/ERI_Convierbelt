# ConveyorGuard AI — Final Hardware Integration & Four-Scenario Implementation Report

- **Branch:** `feat/final-hardware-integration` (branched from `main` @ `b44ad16`, not merged)
- **Target MCU:** ESP32 Dev Module (`esp32:esp32:esp32`, Arduino Core `3.3.12`)
- **Database:** MongoDB Atlas (`conveyorguard` production; isolated `conveyorguard_test` for automated tests)
- **ML Artifact:** `rf-iso-20261206074628` (3-sensor 18-feature Random Forest + Isolation Forest + SHAP TreeExplainer)

---

## 1. Confirmed Hardware Configuration & Pin Map

All final pin assignments match `firmware/ConveyorGuard/config.h` and the UI wiring guide (`frontend/src/pages/SettingsPage.tsx`):

| Subsystem | Component / Interface | ESP32 GPIO | Details |
|---|---|---|---|
| Motor Driver Forward PWM | BTS7960 `RPWM` | `GPIO 25` | 20 kHz LEDC channel 0 (`0–255` duty) |
| Motor Driver Reverse PWM | BTS7960 `LPWM` | `GPIO 26` | Held `0` for unidirectional safety |
| Motor Driver Enables | BTS7960 `R_EN` / `L_EN` | `GPIO 27` / `GPIO 14` | Gated LOW when disarmed, stopped, or fault-latched |
| Thermal Probes (Dual) | DS18B20 Sensor 1 & 2 | `GPIO 4` | Shared OneWire bus, individual 64-bit ROM addressing, non-blocking conversion (`1000 ms` cycle) |
| IMU / Vibration | MPU6500 (`SDA` / `SCL`) | `GPIO 21` / `GPIO 22` | I2C `0x68`, `WHO_AM_I` `0x70` (compatible fallback `0x68`/`0x71`), 50 Hz sampling, gravity-removed RMS |
| Speed Sensing | A3144 Digital Hall Sensor | `GPIO 32` | 1 magnet/rev, falling-edge ISR (`SensorManager::onHallPulseIsr`), `2000 us` debounce, `1500 ms` zero-RPM timeout |
| Run Indicator | Green LED | `GPIO 18` | ON during normal/authorized continuous run |
| Stop Indicator | Red LED | `GPIO 19` | ON when stopped, communication-lost, or fault-latched |
| Alert Indicator | Yellow LED | `GPIO 23` | ON during active warning, 4-second demo alarm, or latched fault |
| Audible Annunciator | Active Buzzer | `GPIO 13` | Configurable polarity (`DEFAULT_BUZZER_ACTIVE_HIGH true`: `HIGH = ON`, `LOW = OFF`) |
| Current Sensor | INA226 | Removed | Physically removed; missing electrical metrics represented strictly as `null` (`None`) |

---

## 2. Firmware Architecture & Non-Blocking State Machine

Updated firmware modules:
- `firmware/ConveyorGuard/config.h` — Final pinout (`PIN_BUZZER_CTRL 13`, `PIN_DS18B20_DATA 4`, `PIN_I2C_SDA 21`/`22`, `PIN_HALL_SENSOR 32`, BTS7960 `25/26/27/14`, LEDs `18/19/23`), `DEMO_DURATION_MS 4000UL`, `WDT_TIMEOUT_SECONDS 8`, `DEFAULT_DEMO_SPEED_REDUCTION 0.65f`.
- `firmware/ConveyorGuard/sensors.h` — Direct I2C register driver for MPU6500 (`0x68`, `WHO_AM_I 0x70`), async non-blocking ROM-addressed dual DS18B20 acquisition (`temperature_1`, `temperature_2`, `temperature_difference`, individual `temperature_1_status` / `temperature_2_status`), and A3144 Hall ISR RPM computation (moving IRAM ISR definition into `ConveyorGuard.ino` for Xtensa linker placement).
- `firmware/ConveyorGuard/motor_protection.h` — 7-state FSM (`STOPPED`, `READY`, `NORMAL_RUNNING`, `DEMO_ACTIVE`, `FAULT_LATCHED`, `RECOVERY_PENDING`, `COMMUNICATION_LOST`), local 4-second `millis()` demonstration timer, continuous normal motor run (previous 3s/5s pulse test cycle removed), configurable buzzer polarity (`setBuzzerActiveHigh`), and strict hardware fault override priority.
- `firmware/ConveyorGuard/comms_protocol.h` & `firmware/ConveyorGuard/ConveyorGuard.ino` — Top-level JSON command parser, `device_id`, `auth_token`, `ttl_ms`, strictly increasing `seq` anti-replay + `cmd_id` duplicate cache, mbedtls HMAC-SHA256 verification, `boot` notification packet, and 5 Hz (`200 ms`) structured telemetry frames.
- `firmware/ConveyorGuard/secrets.example.h` & `.gitignore` — Credentials moved out of tracked source into gitignored `firmware/ConveyorGuard/secrets.h` matching local `.env`.

---

## 3. Backend, Hardware Demo Coordinator & MongoDB Atlas Integration

- **Authentication & Secret Hygiene:** `.env.example` and `backend/config.py` use `CHANGE_ME_*` placeholders, `AUTH_ENFORCE_API=true` default template, `cors_allowed_origins`, `buzzer_active_high`, and `demo_duration_ms`. CORS in `backend/main.py` is restricted to `settings.cors_allowed_origins`.
- **Serial & Motor Gateway (`backend/hardware/serial_manager.py`, `motor_controller.py`):** Sends signed `device_id` + `auth_token` + `ttl_ms` + `hmac_signature` + monotonic `seq`, handles `boot` frames, tracks heartbeat freshness (`is_heartbeat_fresh()`), and allowlists `ARM_HARDWARE`, `START_DEMO`, `STOP_DEMO`, and `QUERY_DEMO_STATE`.
- **Hardware Demonstration Coordinator (`backend/hardware/hardware_demo.py`):**
  - Strictly isolated from software-only `SIMULATION` mode (`backend/simulation/simulator.py`).
  - Requires ESP32 connection, fresh heartbeat, healthy physical sensors, zero active genuine fault, explicit hardware arming (`ARM_HARDWARE`), safe RPM calibration bounds, and unique `scenario_run_id`.
  - Executes the four mandatory scenarios cleanly while keeping genuine hardware fault override highest priority:
    1. `NORMAL`: Continuous safe conveyor operation, genuine telemetry stored in MongoDB Atlas, Green LED ON, Red/Yellow/Buzzer OFF.
    2. `MECHANICAL_FAULT`: Safe bounded ~65% speed reduction for 4 seconds on ESP32 (`millis()`), separately labelled `simulated_evidence`, immediate incident & XAI display, latched stop at 4s with Red/Yellow LED + Buzzer ON.
    3. `SENSOR_FAULT`: Labelled DS18B20 Sensor 2 (`DS18B20_2`) failure demonstration while preserving real `temperature_1` and `temperature_2` readings untouched, latched stop at 4s.
    4. `CYBERATTACK`: Isolated unauthorized command validation probe rejected before dispatch, `security_events` + `CYBERATTACK` incident created with rejection reason, latched stop at 4s.
  - **Two-Step Recovery:** Requires **both** `Resolve Incident` (`PATCH /api/incidents/{id}/resolve`) and `Stop Simulation` (`POST /api/simulation/stop` with `mode="HARDWARE_DEMO"`) in **either order**. Only after both are complete—and connected ESP32, fresh heartbeat, fresh healthy physical sensors, and zero genuine faults are verified—does the backend send `RESET_FAULT`, await positive ACK confirming fault latch cleared, return to `READY`, and keep the motor stopped until explicit operator `START_MOTOR`.
- **Safety Engine & Diagnostics (`backend/diagnostics/safety_engine.py`, `sensor_health.py`):** Normalizes missing electrical values (`motor_current`, `motor_voltage`, `motor_power`) strictly to `None`, monitors dual DS18B20 probes individually (plus non-conclusive `TEMPERATURE_MISMATCH` warning when Δ > 8°C between two valid probes), deduplicates incidents by `scenario_run_id`, and degrades gracefully when MongoDB is unreachable without blocking protective `EMERGENCY_FAULT`.
- **MongoDB Indexes & Models (`backend/database/session.py`, `models.py`):** Adds `scenario_runs` collection indexes, `ix_incidents_device_scenario_run`, `buzzer_active_high`, and `ds18b20_count: 2` defaults, preserving existing MongoDB collections and records.
- **ML & XAI (`backend/ml/features.py`, `predictor.py`, `backend/xai/shap_explainer.py`, `backend/reports/report_generator.py`):** Existing 18-feature 3-sensor model `rf-iso-20261206074628` (`99.94%` synthetic test accuracy across 1,600 held-out samples) operates without requiring INA226 features. Report exports (`PDF`, `HTML`, `JSON`, `CSV`) safely handle `None` fields and render dual DS18B20 temperatures plus `scenario_run_id` / `simulated_evidence` separately.

---

## 4. Frontend Updates (Theme & Architecture Preserved)

Preserved existing light/dark Bento/SCADA design, sidebar navigation, login flow, and multi-language preferences while extending:
- `frontend/src/types/conveyor.ts`, `frontend/src/services/api.ts`, `frontend/src/hooks/useLiveStream.ts` — Dual DS18B20 fields, nullable electrical metrics, `HardwareDemoStatus`, `armHardware`, `mode` parameter support, and ACK/state tracking.
- `frontend/src/App.tsx` — Persistent cross-page active warning banner during abnormal/latched states with two-step recovery status and quick `Stop Simulation` / `Resolve Incident` actions.
- `frontend/src/pages/SimulatorPage.tsx` — `Practice Simulator (Software Only)` vs `Hardware Demo Mode (Live ESP32)` selector, Hardware Arm button, live 4s countdown, scenario lock while active, and recovery progress card.
- `frontend/src/pages/ConveyorControlPage.tsx` — Hardware Arm/Disarm toggle, `system_state` badge, and distinct Stop Command Issued vs Physical Stop Confirmed (0 RPM) indicator.
- `frontend/src/pages/OverviewPage.tsx`, `LiveMonitoringPage.tsx`, `SensorHealthPage.tsx`, `IncidentHistoryPage.tsx`, `CybersecurityPage.tsx`, `XaiAnalysisPage.tsx`, `SettingsPage.tsx`, `ConveyorBeltSVG.tsx` — Updated for MPU6500 (`0x68`/`0x70`), dual DS18B20 probes, GPIO13 buzzer polarity toggle, separate demo evidence cards, and INA226 removal.

---

## 5. Verification Results (Latest Post-Edit Runs)

| Verification Step | Command | Result |
|---|---|---|
| **ESP32 Firmware Compile** | `"/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli" compile --fqbn esp32:esp32:esp32 firmware/ConveyorGuard/ConveyorGuard.ino` | Passed (`0` exit code): `349671 bytes` (`26%`) program storage, `25040 bytes` (`7%`) dynamic RAM |
| **Backend Automated Test Suite** | `.venv/bin/pytest backend/tests/test_conveyorguard.py -v` | **11 passed, 0 failed** (`1 warning` from Starlette httpx deprecation) in `25.45s` against Atlas `conveyorguard_test` (mocked ESP32 serial for hardware-in-loop scenarios) |
| **Frontend Production Build** | `cd frontend && npm run build` (`tsc -b && vite build`) | Passed (`0` exit code) in `2.33s` (`dist/` bundle generated cleanly) |

*Note: Physical hardware bench execution with live ESP32 USB serial, A3144 Hall pulses, BTS7960 driver power, MPU6500 `0x68`/`0x70`, dual DS18B20 probes, and GPIO13 buzzer actuation has not yet been executed in this session.*

---

## 6. Operator Physical Bench-Test Checklist

1. Flash `firmware/ConveyorGuard/ConveyorGuard.ino` (with matching local `secrets.h`) to ESP32 Dev Module at `115200` baud via Arduino IDE / `arduino-cli`.
2. Verify `.env` has the exact same `OPERATOR_SESSION_TOKEN`, `COMMAND_HMAC_SECRET`, and `MONGO_URI`.
3. Power BTS7960 logic/motor rail safely with mechanical clearance around the belt.
4. Connect ESP32 USB in **Motor Control**, verify `boot` + 5 Hz telemetry (`MPU6500` `0x70`, both `DS18B20_1`/`DS18B20_2`, `A3144`), and test **Arm Hardware** in Simulator/Control.
5. Run **Normal**, **Mechanical Fault** (4s speed reduction -> latch), **Sensor Fault** (`DS18B20_2` preserved physical temps -> latch), and **Cyberattack** (rejected command probe -> latch), confirming two-step recovery (`Stop Simulation` + `Resolve Incident` -> `RESET_FAULT` ACK -> `READY`, motor stays stopped).
