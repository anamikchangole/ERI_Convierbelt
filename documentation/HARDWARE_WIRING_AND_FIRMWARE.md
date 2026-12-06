# ConveyorGuard AI — Hardware Wiring, Calibration & Firmware Guide

> **Safety Notice:** This is an academic prototype, not a safety-certified industrial control system. Always fuse the external 12V motor power supply, keep hands clear of moving rollers, and never deliberately stall the motor or damage bearings during testing.

## 1. Exact ESP32 DevKit V1 (ESP32-WROOM-32) GPIO Mapping

| Component | Signal | ESP32 GPIO | Notes |
|---|---|---|---|
| DS18B20 | DATA | GPIO4 | Add 4.7 kΩ pull-up resistor between DATA and 3.3V |
| MPU6050 | SDA | GPIO21 | Shared I2C bus (default addr `0x68`) |
| MPU6050 | SCL | GPIO22 | Shared I2C bus |
| INA226 | SDA | GPIO21 | Shared I2C bus (default addr `0x40`) |
| INA226 | SCL | GPIO22 | Shared I2C bus |
| A3144 Hall | OUT | GPIO32 | Interrupt-capable input; 10 kΩ pull-up to 3.3V |
| BTS7960 | RPWM | GPIO25 | 20 kHz PWM forward drive |
| BTS7960 | LPWM | GPIO26 | Held at 0 for unidirectional safety |
| BTS7960 | R_EN | GPIO27 | Driver forward enable |
| BTS7960 | L_EN | GPIO14 | Driver reverse enable |
| Green LED | RUN | GPIO18 | Through 220 Ω–330 Ω resistor to GND |
| Red LED | STOP | GPIO19 | Through 220 Ω–330 Ω resistor to GND |
| Yellow LED | ALERT | GPIO23 | Through 220 Ω–330 Ω resistor to GND |
| 5V Active Buzzer | Base Ctrl | GPIO33 | Via 1 kΩ base resistor to BC547 NPN transistor |

## 2. Power Architecture

- **ESP32 & Logic:** Powered from MacBook USB data cable (5V USB -> ESP32 onboard regulator -> 3.3V logic).
- **Motor Power:** Separate fused 12V DC supply connected to BTS7960 `B+`/`B-` through the INA226 current shunt (`VIN+` -> `VIN-`).
- **Common Ground:** Connect 12V negative (`GND`) to ESP32 `GND` so PWM and I2C/Hall logic references match.

## 3. Arduino IDE / CLI Firmware Upload Instructions

Install the required Arduino libraries (Library Manager or `arduino-cli lib install`):

- `OneWire`
- `DallasTemperature`
- `Adafruit MPU6050`
- `Adafruit Unified Sensor`
- `INA226` by Rob Tillaart

1. Open `firmware/ConveyorGuard/ConveyorGuard.ino` in Arduino IDE 2.x.
2. Select Board: **ESP32 Dev Module** (ESP32 Arduino Core 2.x or 3.x supported).
3. Review `firmware/ConveyorGuard/config.h`:
   - Set `DEFAULT_INA226_SHUNT_OHMS` to your actual shunt resistor (commonly `0.100f` or `0.002f` — inspect your INA226 board marking such as `R100`).
   - Set `DEFAULT_INA226_MAX_CURRENT_A` and protection limits as needed.
   - Alternatively, adjust INA226 shunt calibration anytime from the Dashboard **Settings** tab (synced live via `SET_CALIBRATION`).
4. Select the macOS port (`/dev/cu.usbserial*`, `/dev/cu.SLAB_USBtoUART*`, `/dev/cu.wchusbserial*`, or `/dev/cu.usbmodem*`) and click **Upload**.

## 4. Autonomous Protection Behaviour

- Motor outputs remain **disabled** on boot, sensor init failure, communication heartbeat timeout (>5s while running), or latched fault.
- If a fault trips, the ESP32 latches `FAULT_LATCHED`, turns OFF Green RUN, turns ON Red STOP + Yellow ALERT + Buzzer, and refuses `START_MOTOR` until an authorized `RESET_FAULT` is followed by a separate `START_MOTOR`.
- Local ESP32 protection operates independently even if the Python FastAPI backend or React UI disconnects.

## 5. Optional MQTT-over-TLS Deployment

For future wireless ESP32 operation, set `MQTT_ENABLED=true` and provide `MQTT_BROKER_HOST`, `MQTT_BROKER_PORT=8883`, and TLS certificate paths in `.env`. The backend `MqttTlsTransport` (`backend/hardware/mqtt_transport.py`) connects asynchronously and routes incoming telemetry directly into `SafetyEngine`.
