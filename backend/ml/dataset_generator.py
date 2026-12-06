import math
from pathlib import Path
from typing import List, Dict, Any
import numpy as np
import pandas as pd

from backend.config import settings
from backend.ml.features import FEATURE_NAMES, extract_feature_vector


def generate_synthetic_dataset(
    runs_per_class: int = 40,
    samples_per_run: int = 20,
    seed: int = 42,
    output_path: Path | None = None,
) -> pd.DataFrame:
    """Generate realistic labelled multi-run synthetic dataset with physical
    signatures aligned to the 3-sensor conveyor twin and run_id grouping.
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
        for run_idx in range(runs_per_class):
            run_counter += 1
            run_id = f"RUN-{run_counter:04d}"
            base_cmd_rpm = float(rng.uniform(45.0, 155.0))
            base_temp = float(rng.uniform(26.0, 38.0))
            severity = float(rng.uniform(0.75, 1.30))
            is_idle_normal = label == "Normal" and (run_idx % 5 == 0)
            z_sign = -1.0 if (run_idx % 2 == 1) else 1.0
            mount_ax = float(rng.normal(0.0, 0.7))
            mount_ay = float(rng.normal(0.0, 0.35))
            mount_az = z_sign * math.sqrt(max(9.81 * 9.81 - mount_ax * mount_ax - mount_ay * mount_ay, 80.0))

            for step in range(samples_per_run):
                prog = (step + 1) / samples_per_run
                sh = {"MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"}
                comm_verified = 1.0
                temp_roc = float(rng.normal(0.01, 0.025))
                pwm_override = None

                if label == "Normal":
                    if is_idle_normal:
                        cmd_rpm = 0.0
                        act_rpm = 0.0
                        temp = base_temp + float(rng.normal(0, 0.3))
                        vib = abs(float(rng.normal(0.02, 0.01)))
                        ax = mount_ax + float(rng.normal(0.0, 0.02))
                        ay = mount_ay + float(rng.normal(0.0, 0.02))
                        az = mount_az + float(rng.normal(0.0, 0.03))
                    else:
                        cmd_rpm = base_cmd_rpm
                        act_rpm = cmd_rpm * float(rng.uniform(0.955, 1.005)) + float(rng.normal(0, 1.2))
                        temp = base_temp + 3.0 * prog + float(rng.normal(0, 0.4))
                        vib = 0.06 + 0.0010 * act_rpm + abs(float(rng.normal(0, 0.03)))
                        ax = mount_ax + float(rng.normal(0.0, 0.07))
                        ay = mount_ay + float(rng.normal(0.0, 0.07))
                        az = mount_az + float(rng.normal(0.0, 0.06))

                elif label == "Mechanical Overload":
                    cmd_rpm = base_cmd_rpm
                    drop = min(0.58, 0.24 + 0.24 * prog * severity)
                    act_rpm = max(12.0, cmd_rpm * (1.0 - drop) + float(rng.normal(0, 2.5)))
                    temp = base_temp + 7.5 * prog * severity + float(rng.normal(0, 0.5))
                    temp_roc = 0.14 * severity + float(rng.normal(0, 0.03))
                    vib = 0.55 + 0.35 * prog * severity + abs(float(rng.normal(0, 0.06)))
                    ax = mount_ax + float(rng.normal(0.0, 0.20))
                    ay = mount_ay + float(rng.normal(0.0, 0.20))
                    az = mount_az + float(rng.normal(0.0, 0.18))

                elif label == "Motor Stall":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = float(rng.uniform(0.0, 4.0))
                    temp = base_temp + 14.0 * prog * severity + float(rng.normal(0, 0.8))
                    temp_roc = 0.25 * severity + float(rng.normal(0, 0.05))
                    vib = 0.42 + 0.55 * severity + abs(float(rng.normal(0, 0.12)))
                    ax = mount_ax + float(rng.normal(0.0, 0.30))
                    ay = mount_ay + float(rng.normal(0.0, 0.30))
                    az = mount_az + float(rng.normal(0.0, 0.25))

                elif label == "Bearing / Imbalance Vibration":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.88, 0.98)) + float(rng.normal(0, 1.8))
                    temp = base_temp + 6.0 * prog + float(rng.normal(0, 0.5))
                    vib = 1.05 + 0.75 * severity * (0.65 + 0.35 * prog) + abs(float(rng.normal(0, 0.10)))
                    ax = mount_ax + float(rng.normal(0.55 * severity, 0.28))
                    ay = mount_ay + float(rng.normal(-0.50 * severity, 0.28))
                    az = mount_az + float(rng.normal(0.0, 0.32))

                elif label == "Motor Overheating":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.85, 0.96)) + float(rng.normal(0, 1.8))
                    temp = 58.0 + 15.0 * prog * severity + float(rng.normal(0, 0.8))
                    temp_roc = 0.42 * severity + float(rng.normal(0, 0.05))
                    vib = 0.22 + 0.22 * severity + abs(float(rng.normal(0, 0.05)))
                    ax = mount_ax + float(rng.normal(0.0, 0.12))
                    ay = mount_ay + float(rng.normal(0.0, 0.12))
                    az = mount_az + float(rng.normal(0.0, 0.10))

                elif label == "Mechanical Friction":
                    cmd_rpm = base_cmd_rpm
                    act_rpm = cmd_rpm * float(rng.uniform(0.76, 0.89)) + float(rng.normal(0, 1.8))
                    temp = base_temp + 14.0 + 10.0 * prog * severity + float(rng.normal(0, 0.6))
                    temp_roc = 0.24 * severity + float(rng.normal(0, 0.03))
                    vib = 0.22 + 0.14 * severity + abs(float(rng.normal(0, 0.04)))
                    ax = mount_ax + float(rng.normal(0.0, 0.12))
                    ay = mount_ay + float(rng.normal(0.0, 0.12))
                    az = mount_az + float(rng.normal(0.0, 0.10))

                elif label == "Sensor Fault":
                    cmd_rpm = base_cmd_rpm
                    subtype = (run_idx + step) % 3
                    act_rpm = cmd_rpm * 0.97 + float(rng.normal(0, 1.5))
                    temp = base_temp + 2.0
                    vib = 0.15 + abs(float(rng.normal(0, 0.04)))
                    ax, ay, az = mount_ax + float(rng.normal(0, 0.08)), mount_ay + float(rng.normal(0, 0.08)), mount_az
                    if subtype == 0:
                        sh["DS18B20"] = "DISCONNECTED"
                        temp = float(rng.choice([85.0, -127.0, 128.0]))
                        temp_roc = float(rng.uniform(2.0, 8.0))
                    elif subtype == 1:
                        sh["MPU6050"] = "DISCONNECTED"
                        ax, ay, az, vib = 0.0, 0.0, 0.0, 0.0
                    else:
                        sh["A3144"] = "STALE"
                        act_rpm = 0.0

                else:  # Cyberattack
                    cmd_rpm = base_cmd_rpm
                    comm_verified = 0.0
                    attack_kind = (run_idx + step) % 3
                    if attack_kind == 0:  # FDI spoofed RPM while PWM=0
                        cmd_rpm = 0.0
                        pwm_override = 0
                        act_rpm = float(rng.uniform(60.0, 140.0))
                    elif attack_kind == 1:  # Unauthorized overspeed / manipulation
                        cmd_rpm = float(rng.uniform(185.0, 250.0))
                        act_rpm = float(rng.uniform(0.0, 140.0))
                    else:  # Replay / stopped mismatch
                        cmd_rpm = 0.0
                        act_rpm = float(rng.uniform(50.0, 120.0))
                    temp = base_temp + float(rng.normal(0, 0.5))
                    vib = 0.16 + abs(float(rng.normal(0, 0.05)))
                    ax, ay, az = mount_ax + float(rng.normal(0, 0.1)), mount_ay + float(rng.normal(0, 0.1)), mount_az

                pwm = pwm_override if pwm_override is not None else int(np.clip((cmd_rpm / 180.0) * 100.0, 0, 100))
                telemetry = {
                    "commanded_rpm": round(cmd_rpm, 2),
                    "actual_rpm": round(max(0.0, act_rpm), 2),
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
