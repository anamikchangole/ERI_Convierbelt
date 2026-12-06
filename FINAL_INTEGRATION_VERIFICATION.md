# ConveyorGuard AI — Phase 10 Final Integration Verification Audit

- **Repository:** `https://github.com/anamikchangole/ERI_Convierbelt`
- **Branch:** `feat/final-hardware-integration` (branched from `main` @ `b44ad16`; prior integration commit `29cda9b`; NOT merged into `main`)
- **Audit Scope:** Independent-style verification of ESP32 firmware, bidirectional serial communication, four-scenario runtime execution, recovery workflows, safety interlocks, MongoDB Atlas persistence, React/TypeScript frontend, automated tests, and build compilation.
- **Physical Motor / Deploy Policy:** No automated firmware upload, no live motor actuation, and no production deployment performed. All ESP32 serial interactions in pytest use explicit `MagicMock` serial harnesses against MongoDB Atlas `conveyorguard_test`.

---

## 1. Requirement-by-Requirement Verification Matrix

### 1.1 Firmware Verification
| Requirement | Verified Implementation & Exact File / Line References | Status |
|---|---|---|
| Confirmed GPIO assignments (`BTS7960 25/26/27/14`, `DS18B20 4`, `MPU6500 21/22`, `Hall 32`, `LEDs 18/19/23`, `Buzzer 13`) | [config.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/config.h#L25-L41), [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L60-L84) | Verified |
| GPIO13 Active-HIGH buzzer (configurable HIGH/LOW polarity) | `PIN_BUZZER_CTRL 13` + `DEFAULT_BUZZER_ACTIVE_HIGH true` in [config.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/config.h#L40-L41); polarity output logic in [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L564-L565); runtime toggle in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L521-L523) | Verified |
| A3144 Hall on GPIO32, 1 magnet/rev, falling-edge ISR | `DEFAULT_PULSES_PER_REV 1`, `attachInterrupt(digitalPinToInterrupt(PIN_HALL_SENSOR), onHallPulseIsr, FALLING)` in [sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L267-L271); IRAM ISR definition in [ConveyorGuard.ino](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/ConveyorGuard.ino#L32-L41) | Verified |
| Dual DS18B20 on GPIO4 with stable ROM identification across restarts | NVS-persisted canonical 64-bit ROM pairing (`cg_roms` namespace, sorted order + persistent slot matching when 1 probe disconnects) in [sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L230-L310); non-blocking async conversion in [sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L380-L426) | Verified (Fixed during audit) |
| MPU6500 `WHO_AM_I 0x70` @ `0x68` register driver + gravity-removed RMS | Register initialization checking `0x70`/`0x68`/`0x71`, wake `0x6B=0x01`, `±4g` (`0x1C=0x08`), accel DLPF (`0x1D=0x03`), EMA gravity removal & 25-sample RMS in [sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L194-L347) | Verified |
| Complete removal of INA226 dependencies | Emits `"motor_current":null,"motor_voltage":null,"motor_power":null` in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L38-L40); zero I2C/health checks for INA226 | Verified |
| Continuous normal run (no 3s/5s cycle), safe boot/reset outputs | `motorController.begin()` sets `R_EN/L_EN LOW`, `RPWM/LPWM 0`, `SYS_STOPPED` in [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L60-L100); `NORMAL` stays `SYS_NORMAL_RUNNING` indefinitely in [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L256-L267) | Verified |
| Non-blocking 4-second `millis()` demo timer + real fault override priority | 4-second timer in [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L438-L447); genuine sensor/temp/vib/stall/comm checks execute BEFORE demo timer in [motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L370-L436) | Verified |
| Comm timeout shutdown & Task Watchdog & zero auto-restart after latch | Heartbeat timeout latches `SYS_COMMUNICATION_LOST` ([motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L375-L383)); ESP32 `esp_task_wdt` (`8s`) in [ConveyorGuard.ino](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/ConveyorGuard.ino#L53-L79); `resetFault()` leaves `_commandedRpm = 0` / `_systemState = SYS_READY` ([motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L346-L359)) | Verified |

### 1.2 Serial Communication Verification
| Requirement | Verified Implementation & Exact File / Line References | Status |
|---|---|---|
| JSON telemetry & command serialization parity | Telemetry JSON fields emitted in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L26-L97); serialized commands in [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L220-L245) | Verified |
| Mandatory HMAC-SHA256 verification + shared test vector | Payload `"{cmd_id}:{cmd}:{seq}:{device_id}:{ttl_ms}:{boot_epoch}:{esp_deadline_ms}"`; firmware mbedtls in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L301-L406); Python `compute_serial_hmac()` in [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L192-L208); fixed test vector `feb81d608edab0229652cb183270d6f3950320032472d6657fe313a34c3445ab` verified in pytest | Verified (Fixed mandatory enforcement during audit) |
| Command authentication, expiry enforcement, sequence & duplicate check | Token check + `ttlMs <= 60000` + `espDeadlineMs > millis()` check + `isDuplicateCmdId` + `seq <= _lastCmdSeq` in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L389-L416); Python `expires_at` / `issued_at + ttl_ms` check in [ids_monitor.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/cybersecurity/ids_monitor.py#L81-L103) | Verified (Fixed during audit) |
| Replay rejection across device & backend restarts | Firmware NVS `boot_epoch` (`cg_sec` namespace) rejected if stale in [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L22-L35), [comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L407-L410); `SerialManager` watermark sync from `boot`/`telemetry` packets in [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L316-L335); backend `hydrate_from_db()` in [ids_monitor.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/cybersecurity/ids_monitor.py#L60-L76) | Verified (Fixed during audit) |
| ACK/NACK handling, heartbeat timeout, boot handling | `PendingAck` matching `cmd_id`, `is_heartbeat_fresh()`, `on_boot` callback in [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L19-L130); `_handle_esp32_boot` in [routes.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/api/routes.py#L225-L242) | Verified |

### 1.3 Four-Scenario & Genuine Override Verification
| Scenario / Condition | Behavior & Evidence Separation | Status |
|---|---|---|
| `NORMAL` | Continuous authorized run, real sensors saved in `sensor_readings`, Green LED ON, Red/Yellow/Buzzer OFF, zero fault incidents | Verified |
| `MECHANICAL_FAULT` | Bounded speed reduction (`demo_speed_reduction_factor`, default `0.65`) for `4s`, immediate XAI + single incident (`scenario_run_id`), separate `simulated_evidence_json`, latches stopped at 4s with Red/Yellow/Buzzer ON | Verified |
| `SENSOR_FAULT` | Labelled synthetic `DS18B20_2` failure in `simulated_evidence`, real physical `temperature_1`/`temperature_2` preserved untouched in telemetry and MongoDB, single incident, latches stopped at 4s | Verified |
| `CYBERATTACK` | Isolated rogue probe rejected by `ids_monitor` prior to serial dispatch, `security_events` + `CYBERATTACK` incident created with `rejected_command`, latches stopped at 4s | Verified |
| Genuine Hardware Fault Override | Aborts active demo immediately (`ABORTED_REAL_FAULT`), dispatches `EMERGENCY_FAULT` immediately without waiting 4s, strips `simulated_evidence` | Verified |

### 1.4 Recovery & Edge-Case Verification
| Edge Case Tested | Outcome Verified in Code & Automated Tests | Status |
|---|---|---|
| `Resolve Incident` only | `recovered: False`; `RESET_FAULT` NOT sent; motor remains stopped | Verified |
| `Stop Simulation` only | `recovered: False`; `RESET_FAULT` NOT sent; motor remains stopped | Verified |
| `Resolve Incident` -> `Stop Simulation` | Triggers `_attempt_recovery()`, verifies hardware & healthy sensors, sends `RESET_FAULT`, waits for positive ACK, transitions to `READY`, zero auto-start | Verified |
| `Stop Simulation` -> `Resolve Incident` | Triggers `_attempt_recovery()`, verifies hardware & healthy sensors, sends `RESET_FAULT`, waits for positive ACK, transitions to `READY`, zero auto-start | Verified |
| Recovery while ESP32 disconnected / stale HB / genuine sensor fault | Blocked cleanly (`recovered: False`), `RESET_FAULT` NOT dispatched | Verified |
| Recovery with negative `RESET_FAULT` ACK (`fault_latched: true`) | Fault latch preserved (`recovered: False`), motor remains stopped | Verified |
| Browser refresh / backend restart / ESP32 restart during fault | Backend `sync_from_db()` restores fault/incident state ([safety_engine.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/diagnostics/safety_engine.py#L81-L270)); ESP32 `boot` resets active demo state via `on_esp32_boot` | Verified |

### 1.5 Safety & Authorization Verification
- **Hall Sensor Physical Stop Distinction:** `motor_controller.py` ([lines 40-75](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/motor_controller.py#L40-L75)) and `safety_engine.py` ([lines 935-962](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/diagnostics/safety_engine.py#L935-L962)) plus ESP32 `hallOperationEstablished` ([sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L455-L470)) separate `motor_output_disabled`, `zero_measured_rpm`, `hall_sensor_verified`, and `verified_physical_stop`. Zero Hall pulses when Hall operation was never established (or when A3144 is faulted) sets `verified_physical_stop = False` and renders `Output Disabled · 0 Measured (Hall Unverified)` in the UI.
- **Configurable Safe Speed Reduction:** `demo_speed_reduction_factor` is validated to `[0.30, 0.90]` in [CalibrationUpdateRequest](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/api/routes.py#L75-L85), synced to ESP32 via `SET_CALIBRATION`, clamped between `minRpm` and `maxRpm` in firmware ([motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L276-L286)), and editable in [SettingsPage.tsx](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/frontend/src/pages/SettingsPage.tsx).
- **Unauthorized Remote Hardware Arming Blocked:** `/api/hardware/arm` and `/api/simulation/start` (`mode="HARDWARE_DEMO"`) require valid local operator credentials/JWT and run `ids_monitor.inspect_incoming_command()`; remote unauthenticated callers or empty/rogue `auth_token` payloads are blocked (`BLOCKED_BY_IDS`) and logged in `security_events` ([routes.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/api/routes.py#L342-L405), [routes.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/api/routes.py#L1150-L1195)).

### 1.6 MongoDB & Website Verification
- Genuine readings, `scenario_runs`, deduplicated `incidents`, `security_events`, `ai_predictions`/`xai_explanations`, and recovery updates persist cleanly to MongoDB (`conveyorguard_test` in automated runs).
- MongoDB outage fallback verified via `patch("backend.diagnostics.safety_engine.db_session", side_effect=...)`: protective `EMERGENCY_FAULT` dispatch continues unaffected and returns `db_persisted: False`.
- Frontend WebSocket `/ws/live` reconnects every `2500ms` (`useLiveStream.ts`), persistent alert banner stays visible across tab switches (`App.tsx`), zero current-sensor dependencies remain, and `git grep` confirmed zero committed secrets.

---

## 2. Bugs Identified & Fixed During This Audit

1. **Mandatory Serial HMAC Enforcement ([comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L399-L405)):** Firmware previously checked `if (hmacSig.length() > 0 && ...)`, allowing unsigned serial commands to pass if `hmac_signature` was omitted. Fixed to require a valid 64-char hex HMAC-SHA256 signature on all serial commands (`MISSING_HMAC_SIGNATURE` / `HMAC_SIGNATURE_MISMATCH`).
2. **Replay & Expiry Across ESP32 and Backend Restarts ([comms_protocol.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/comms_protocol.h#L22-L35), [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L192-L245), [ids_monitor.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/cybersecurity/ids_monitor.py#L60-L103)):**
   - Added NVS `boot_epoch` counter (`cg_sec`) in firmware, included `boot_epoch` + `esp_deadline_ms` inside signed HMAC digest and command envelope, enforced `millis() <= esp_deadline_ms`, and hydrated backend `ids_monitor` sequence watermarks from `command_logs` on restart.
3. **DS18B20 ROM Slot Stability Across Partial Disconnects ([sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L230-L310)):**
   - Previously, index-based `getAddress(_rom1, 0)` would shift Probe 2 into Probe 1 (`temperature_1`) if Probe 1 disconnected across a reboot. Fixed by sorting paired 64-bit ROMs and persisting them in ESP32 NVS (`cg_roms`).
4. **False Physical Stop Confirmation From Unverified Zero Hall Pulses ([sensors.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/sensors.h#L455-L470), [motor_controller.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/motor_controller.py#L40-L75), [safety_engine.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/diagnostics/safety_engine.py#L935-L962), [ConveyorControlPage.tsx](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/frontend/src/pages/ConveyorControlPage.tsx), [ConveyorBeltSVG.tsx](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/frontend/src/components/ConveyorBeltSVG.tsx)):**
   - Added `hall_operation_established` tracking so zero Hall RPM does not claim `verified_physical_stop` when Hall sensor operation has never been verified or is faulted.
5. **Unauthorized Remote Arming / Token Coercion ([routes.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/api/routes.py#L342-L405), [serial_manager.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/serial_manager.py#L228)):**
   - Fixed `req.auth_token or settings.operator_session_token` empty-string fallback bug and added origin + JWT + IDS validation to `/api/hardware/arm` and `/api/simulation/start` (`HARDWARE_DEMO`).
6. **Configurable Mechanical Demo Speed Factor ([motor_protection.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/motor_protection.h#L276-L286), [hardware_demo.py](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/backend/hardware/hardware_demo.py), [SettingsPage.tsx](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/frontend/src/pages/SettingsPage.tsx)):**
   - Replaced fixed `0.65` demo factor with validated configurable `demo_speed_reduction_factor` (`[0.30, 0.90]`).

---

## 3. Verification Commands & Observed Results (Latest Run)

| Check | Exact Command | Result | Scope / Notes |
|---|---|---|---|
| **ESP32 Firmware Compile** | `"/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli" compile --fqbn esp32:esp32:esp32 firmware/ConveyorGuard/ConveyorGuard.ino` | **PASSED** (exit `0`) | `360295 bytes` (`27%`) program storage; `25064 bytes` (`7%`) RAM |
| **Backend Automated Tests** | `.venv/bin/pytest backend/tests/test_conveyorguard.py -v` | **14 passed, 0 failed** (`1 warning`) in `27.97s` | Runs against real MongoDB Atlas `conveyorguard_test` (dropped on teardown); ESP32 serial uses `MagicMock` (`_setup_mock_esp32`) |
| **Frontend TypeScript + Build** | `cd frontend && npx tsc --noEmit && npm run build` | **PASSED** (exit `0`) | `✓ built in 2.43s`, `2191` modules transformed |

---

## 4. Provisional Calibration Thresholds (Require Physical Bench Tuning)

| Parameter | Provisional Default | Physical Calibration Procedure |
|---|---|---|
| `hall_pulses_per_rev` | `1` PPR | Verify magnet count & clean ISR edge trigger at low speed (`20–40 RPM`) with oscilloscope/serial log |
| `min_safe_rpm` / `max_safe_rpm` | `20.0` / `180.0` RPM | Measure unloaded breakaway duty cycle (`min`) and continuous rated belt speed (`max`) |
| `max_safe_temp_c` | `65.0` °C | Measure steady-state 12V DC motor housing temperature under nominal belt load |
| `max_safe_vibration_rms` | `1.80` m/s² | Record baseline unloaded RMS at nominal speed (set limit `~2.0×–2.5×` unloaded baseline) |
| `TEMP_MISMATCH` Δ threshold | `8.0` °C | Tune according to physical placement delta between `DS18B20 #1` and `DS18B20 #2` |
| `demo_speed_reduction_factor` | `0.65` (`[0.30, 0.90]`) | Choose safe audible speed reduction that stays cleanly above stall speed |

---

## 5. Physical Hardware Bench Preparation & Execution Guide

1. **Configure root `.env` (gitignored):** Ensure local `.env` sets `MONGO_URI`, `MONGO_DB_NAME=conveyorguard`, `AUTH_ENFORCE_API=true`, unique `AUTH_USERNAME`/`AUTH_PASSWORD`/`AUTH_SECRET_KEY`, `OPERATOR_SESSION_TOKEN`, `COMMAND_HMAC_SECRET`, and `BUZZER_ACTIVE_HIGH=true`. Never commit actual secrets.
2. **Configure `firmware/ConveyorGuard/secrets.h` (gitignored):** Copy [secrets.example.h](file:///Users/anamikchangole/EDI%20TEch/ConveyorGuard-AI/firmware/ConveyorGuard/secrets.example.h) to `firmware/ConveyorGuard/secrets.h` and set `CONVEYORGUARD_AUTH_TOKEN` and `CONVEYORGUARD_HMAC_SECRET` to match `.env` verbatim.
3. **Arduino Board & Libraries:** `esp32` board core (`3.3.12`), `OneWire` (`2.3.8`), `DallasTemperature` (`4.0.6`), plus built-in `Wire`, `Preferences`, and `mbedtls`.
4. **Upload Firmware:** In Arduino IDE or via `arduino-cli upload --fqbn esp32:esp32:esp32 -p /dev/cu.<port> firmware/ConveyorGuard/ConveyorGuard.ino` at `115200` baud (keep motor 12V supply disconnected during flash).
5. **Start Backend & Frontend Locally:**
   - Terminal 1: `.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000`
   - Terminal 2: `cd frontend && npm run dev`
6. **Connect & Verify Sensors Without Motor Power:**
   - Open the web UI, sign in, open **Motor Control**, scan & connect `/dev/cu.*`.
   - Confirm `MPU6500` (`WHO_AM_I 0x70`), `DS18B20_1`, `DS18B20_2`, `A3144`, `motor_current: null`, LEDs (`18/19/23`), and buzzer (`GPIO 13`) telemetry in **Overview** & **Sensor Health**. Manually wave a magnet past A3144 to verify pulse counting & `hall_operation_established`.
7. **Power BTS7960 Rail & Test Four Scenarios:**
   - Verify emergency physical 12V power cutoff switch is within arm's reach BEFORE arming.
   - Arm hardware in **Scenario Simulator -> Hardware Demo Mode**.
   - Execute in order: `NORMAL` (verify continuous run & Stop) -> `MECHANICAL_FAULT` -> `SENSOR_FAULT` (DS18B20 #2) -> `CYBERATTACK`.
   - After each abnormal scenario latches at `4s`, perform BOTH **Stop Simulation** AND **Resolve Incident** (test both orders) and verify motor remains stopped until explicit **Start Motor**.

---

## 6. Remaining Limitations & Coverage Gaps

- **No Physical Hardware Actuation Executed Here:** Live BTS7960 PWM torque response, real mechanical vibration spectrum, physical A3144 pulse jitter, and real DS18B20 thermal rise curves have not been executed against live powered hardware in this audit; all 14 pytest cases validate ESP32 interactions using mocked serial transport.
- **Standalone C++ Host Execution of `comms_protocol.h`:** While shared fixed HMAC vectors were verified in Python against the exact C++ mbedtls layout (`cmdId:cmd:seq:deviceId:ttlMs:bootEpoch:espDeadlineMs`) and compiled via `arduino-cli`, live runtime verification on silicon occurs during initial USB serial bench connection.
- **Unverified Physical Stop on Cold Boot:** Until at least 2 valid A3144 Hall pulses occur in a session, zero measured RPM reports `Output Disabled · 0 Measured (Hall Unverified)` rather than claiming a verified physical stop.
