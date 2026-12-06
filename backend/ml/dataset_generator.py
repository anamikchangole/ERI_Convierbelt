from pathlib import Path
from typing import List, Dict, Any
import numpy as np
import pandas as pd

from backend.config import settings
from backend.ml.features import FEATURE_NAMES, extract_feature_vector


def generate_synthetic_dataset(
    runs_per_class: int = 18,
    samples_per_run: int = 15,
    seed: int = 42,
    output_path: Path | None = None,
) -> pd.DataFrame:
    """Generate realistic labelled multi-run synthetic dataset with overlapping
    fault signatures and run_id grouping to prevent train/test leakage.
    """
    rng = np.random.default_rng(seed)
    rows: List[Dict[str, Any]] = []
    run_counter = 0

    classes = [
        "Normal",
        "Mechanical Overload",
        "Motor Stall",
        "Bearing / Imbalance Vibration",
        "Motor Overheating",
        "Mechanical Friction",
        "Sensor Fault",
        "Cyberattack",
    ]

    for label in classes:
        for _ in range(runs_per_class):
            run_counter += 1
            run_id = f"RUN-{run_counter:04d}"
            base_cmd_rpm = float(rng.uniform(70.0, 145.0))
            base_voltage = float(rng.uniform(11.6, 12.4))
            base_temp = float(rng.uniform(27.0, 39.0))
            # Introduce realistic run-level severity jitter so classes overlap naturally
            severity = float(rng.uniform(0.65, 1.35))

            for step in range(samples_per_run):
                prog = (step + 1) / samples_per_run
                sh = {"INA226": "HEALTHY", "MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"}
                comm_verified = 1.0
                temp_roc = float(rng.normal(0.01, 0.03))

                if label == "Normal":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.95, 1.01)) + float(rng.normal(0, 1.5))
                    cur = 0.45 + 0.004 * cmd_rpm + float(rng.normal(0, 0.08))
                    volt = base_voltage + float(rng.normal(0, 0.06))
                    pwr = volt * cur + float(rng.normal(0, 0.15))
                    temp = base_temp + 3.0 * prog + float(rng.normal(0, 0.4))
                    vib = 0.08 + 0.0012 * act_rpm + abs(float(rng.normal(0, 0.05)))
                    ax = float(rng.normal(0.0, 0.10))
                    ay = float(rng.normal(0.0, 0.10))
                    az = 9.81 + float(rng.normal(0.0, 0.08))

                elif label == "Mechanical Overload":
                    cmd_rpm = base_cmd_rpm
                    drop = min(0.55, 0.18 + 0.24 * prog * severity)
                    act_rpm = max(12.0, cmd_rpm * (1.0 - drop) + float(rng.normal(0, 3.0)))
                    cur = (1.35 + 1.1 * prog * severity) + float(rng.normal(0, 0.14))
                    volt = base_voltage - 0.35 * severity + float(rng.normal(0, 0.08))
                    pwr = volt * cur + float(rng.normal(0, 0.2))
                    temp = base_temp + 8.0 * prog * severity + float(rng.normal(0, 0.6))
                    temp_roc = 0.18 * severity + float(rng.normal(0, 0.04))
                    vib = 0.28 + 0.45 * prog * severity + abs(float(rng.normal(0, 0.08)))
                    ax = float(rng.normal(0.0, 0.22))
                    ay = float(rng.normal(0.0, 0.22))
                    az = 9.81 + float(rng.normal(0.0, 0.20))

                elif label == "Motor Stall":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = float(rng.uniform(0.0, 4.5))
                    cur = 2.65 + 0.85 * severity + float(rng.normal(0, 0.18))
                    volt = base_voltage - 0.7 * severity + float(rng.normal(0, 0.1))
                    pwr = volt * cur + float(rng.normal(0, 0.25))
                    temp = base_temp + 12.0 * prog * severity + float(rng.normal(0, 0.7))
                    temp_roc = 0.32 * severity + float(rng.normal(0, 0.05))
                    vib = 0.45 + 0.65 * severity + abs(float(rng.normal(0, 0.15)))
                    ax = float(rng.normal(0.0, 0.35))
                    ay = float(rng.normal(0.0, 0.35))
                    az = 9.81 + float(rng.normal(0.0, 0.30))

                elif label == "Bearing / Imbalance Vibration":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.88, 0.98)) + float(rng.normal(0, 2.0))
                    cur = 0.65 + 0.005 * cmd_rpm + 0.25 * severity + float(rng.normal(0, 0.10))
                    volt = base_voltage + float(rng.normal(0, 0.07))
                    pwr = volt * cur + float(rng.normal(0, 0.15))
                    temp = base_temp + 6.0 * prog + float(rng.normal(0, 0.5))
                    vib = 0.85 + 0.85 * severity * (0.6 + 0.4 * prog) + abs(float(rng.normal(0, 0.12)))
                    ax = float(rng.normal(0.45 * severity, 0.35))
                    ay = float(rng.normal(-0.40 * severity, 0.35))
                    az = 9.81 + float(rng.normal(0.0, 0.35))

                elif label == "Motor Overheating":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.85, 0.96)) + float(rng.normal(0, 2.0))
                    cur = 1.05 + 0.55 * severity + float(rng.normal(0, 0.12))
                    volt = base_voltage - 0.15 + float(rng.normal(0, 0.06))
                    pwr = volt * cur + float(rng.normal(0, 0.18))
                    temp = 54.0 + 16.0 * prog * severity + float(rng.normal(0, 0.9))
                    temp_roc = 0.40 * severity + float(rng.normal(0, 0.06))
                    vib = 0.20 + 0.15 * severity + abs(float(rng.normal(0, 0.06)))
                    ax = float(rng.normal(0.0, 0.14))
                    ay = float(rng.normal(0.0, 0.14))
                    az = 9.81 + float(rng.normal(0.0, 0.12))

                elif label == "Mechanical Friction":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.76, 0.90)) + float(rng.normal(0, 2.2))
                    cur = 1.25 + 0.65 * severity + float(rng.normal(0, 0.12))
                    volt = base_voltage - 0.2 + float(rng.normal(0, 0.06))
                    pwr = volt * cur + float(rng.normal(0, 0.18))
                    temp = base_temp + 14.0 * prog * severity + float(rng.normal(0, 0.7))
                    temp_roc = 0.25 * severity + float(rng.normal(0, 0.04))
                    vib = 0.25 + 0.20 * severity + abs(float(rng.normal(0, 0.07)))
                    ax = float(rng.normal(0.0, 0.16))
                    ay = float(rng.normal(0.0, 0.16))
                    az = 9.81 + float(rng.normal(0.0, 0.15))

                elif label == "Sensor Fault":
                    cmd_rpm = base_cmd_rpm
                    subtype = step % 4
                    act_rpm = cmd_rpm * 0.97 + float(rng.normal(0, 1.5))
                    cur = 0.45 + 0.004 * cmd_rpm + float(rng.normal(0, 0.06))
                    volt = base_voltage
                    pwr = volt * cur
                    temp = base_temp + 2.0
                    vib = 0.15 + abs(float(rng.normal(0, 0.04)))
                    ax, ay, az = float(rng.normal(0, 0.08)), float(rng.normal(0, 0.08)), 9.81
                    if subtype == 0:
                        sh["DS18B20"] = "DISCONNECTED"
                        temp = float(rng.choice([85.0, -127.0, 128.0]))
                        temp_roc = float(rng.uniform(2.0, 8.0))
                    elif subtype == 1:
                        sh["INA226"] = "INVALID_DATA"
                        pwr = volt * cur + float(rng.uniform(6.0, 18.0))
                    elif subtype == 2:
                        sh["MPU6050"] = "DISCONNECTED"
                        ax, ay, az, vib = 0.0, 0.0, 0.0, 0.0
                    else:
                        sh["A3144"] = "STALE"
                        act_rpm = 0.0

                else:  # Cyberattack
                    cmd_rpm = base_cmd_rpm
                    comm_verified = 0.0
                    attack_kind = step % 3
                    if attack_kind == 0:  # FDI power/RPM spoof
                        act_rpm = cmd_rpm * 0.98
                        cur = 0.85
                        volt = base_voltage
                        pwr = volt * cur + float(rng.uniform(8.0, 22.0))
                    elif attack_kind == 1:  # Unauthorized overspeed / manipulation
                        cmd_rpm = float(rng.uniform(185.0, 250.0))
                        act_rpm = float(rng.uniform(0.0, 140.0))
                        cur = float(rng.uniform(0.5, 2.2))
                        volt = base_voltage
                        pwr = volt * cur
                    else:  # Replay / stopped mismatch
                        cmd_rpm = 0.0
                        act_rpm = float(rng.uniform(50.0, 120.0))
                        cur = float(rng.uniform(0.1, 0.3))
                        volt = base_voltage
                        pwr = volt * cur
                    temp = base_temp + float(rng.normal(0, 0.5))
                    vib = 0.16 + abs(float(rng.normal(0, 0.05)))
                    ax, ay, az = float(rng.normal(0, 0.1)), float(rng.normal(0, 0.1)), 9.81

                pwm = int(np.clip((cmd_rpm / 180.0) * 100.0, 0, 100))
                telemetry = {
                    "commanded_rpm": round(cmd_rpm, 2),
                    "actual_rpm": round(max(0.0, act_rpm), 2),
                    "motor_current": round(max(0.0, cur), 3),
                    "motor_voltage": round(max(0.0, volt), 2),
                    "motor_power": round(max(0.0, pwr), 2),
                    "temperature": round(temp, 2),
                    "vibration_rms": round(max(0.0, vib), 3),
                    "acceleration_x": round(ax, 3),
                    "acceleration_y": round(ay, 3),
                    "acceleration_z": round(az, 3),
                    "pwm_duty": pwm,
                    "sensor_health": sh,
                }
                feats = extract_feature_vector(telemetry, temp_roc=temp_roc, comm_verified=comm_verified)
                feats["run_id"] = run_id
                feats["label"] = label
                feats["data_origin"] = "synthetic"
                rows.append(feats)

    df = pd.DataFrame(rows)
    out = output_path or (settings.datasets_dir / "synthetic_conveyor_dataset.csv")
    df.to_csv(out, index=False)
    return df


def append_hardware_observation(
    feature_dict: Dict[str, float],
    label: str,
    run_id: str,
) -> Path:
    """Persist real ESP32 labelled observations separately from synthetic data."""
    hw_path = settings.datasets_dir / "hardware_observations.csv"
    row = {k: feature_dict[k] for k in FEATURE_NAMES}
    row["run_id"] = run_id
    row["label"] = label
    row["data_origin"] = "hardware"
    df_new = pd.DataFrame([row])
    if hw_path.exists():
        df_new.to_csv(hw_path, mode="a", header=False, index=False)
    else:
        df_new.to_csv(hw_path, index=False)
    return hw_path
