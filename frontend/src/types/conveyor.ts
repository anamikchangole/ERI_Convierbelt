export type NavTab =
  | 'overview'
  | 'live'
  | 'sensorLog'
  | 'sensors'
  | 'mechanical'
  | 'cybersecurity'
  | 'xai'
  | 'simulator'
  | 'incidents'
  | 'reports'
  | 'settings';

export interface TelemetryPayload {
  device_id: string;
  sequence: number;
  uptime_ms: number;
  commanded_rpm: number;
  actual_rpm: number;
  temperature: number;
  temperature_1?: number | null;
  temperature_2?: number | null;
  temperature_difference?: number | null;
  temperature_1_status?: string;
  temperature_2_status?: string;
  motor_current?: number | null;
  motor_voltage?: number | null;
  motor_power?: number | null;
  mpu_who_am_i?: string;
  mpu_accel_range_g?: number;
  mpu_accel_config_reg?: string;
  mpu_pwr_mgmt_1_reg?: string;
  mpu_config_valid?: boolean;
  mpu_reset_detected?: boolean;
  mpu_reset_count?: number;
  mpu_cal_status?: string;
  mpu_gravity_baseline?: number;
  vibration_rms: number;
  vibration_status?: string;
  acceleration_x: number;
  acceleration_y: number;
  acceleration_z: number;
  accel_magnitude?: number;
  raw_accel_x?: number;
  raw_accel_y?: number;
  raw_accel_z?: number;
  pwm_duty: number;
  calculated_pwm_duty?: number;
  applied_pwm_duty?: number;
  pwm_initialized?: boolean;
  r_en_state?: boolean;
  l_en_state?: boolean;
  motor_start_requested?: boolean;
  motor_start_accepted?: boolean;
  motor_shutdown_reason?: string;
  last_ack_cmd_id?: string;
  last_ack_status?: string;
  last_ack_detail?: string;
  hall_pulse_count?: number;
  motor_status: string;
  system_state?: string;
  operating_mode?: 'STANDALONE' | 'WEBSITE_CONTROLLED' | string;
  standalone_enabled?: boolean;
  standalone_target_rpm?: number;
  armed?: boolean;
  drive_output_mode?: string;
  ledc_actual_freq_hz?: number;
  ledc_read_duty_raw?: number;
  lpwm_state?: boolean;
  hall_pin_state?: boolean;
  hall_last_pulse_age_ms?: number;
  last_run_hall_delta?: number;
  last_run_max_rpm?: number;
  last_run_peak_vib?: number;
  last_diag_conclusion?: string;
  sensor_health: Record<string, string>;
  fault_latched: boolean;
  genuine_fault_active?: boolean;
  fault_reason?: string;
  heartbeat_age_ms?: number;
  offline_incidents_pending?: number;
  offline_incidents_total?: number;
  offline_storage_ready?: boolean;
}

export interface HardwareDemoStatus {
  active: boolean;
  mode: 'NONE' | 'HARDWARE_DEMO';
  scenario: string;
  subtype: string;
  scenario_run_id: string | null;
  demo_state: string;
  target_rpm: number;
  duration_ms: number;
  elapsed_ms: number;
  remaining_ms: number;
  incident_resolved: boolean;
  simulation_stopped: boolean;
  active_incident_id: string | null;
  recovery_ready: boolean;
  last_recovery_error: string | null;
  last_ack: Record<string, any> | null;
  simulated_evidence: Record<string, any> | null;
  rejected_command: Record<string, any> | null;
  hardware_connected: boolean;
  wifi_connected?: boolean;
  wifi_scenario?: string;
  heartbeat_fresh: boolean;
  hardware_armed: boolean;
  operating_mode?: string;
}

export interface SensorDiagnostic {
  sensor_uid: string;
  sensor_type: string;
  parameter: string;
  status: 'HEALTHY' | 'FAULT' | 'SUSPECTED';
  fault_subtype: string | null;
  current_value: number | null;
  last_valid_reading: number | null;
  diagnostic_evidence: string;
  conclusive_distinction: boolean;
  distinction_note: string;
}

export interface ShapFeature {
  feature: string;
  display_name: string;
  shap_value: number;
  abs_shap: number;
  direction: 'POSITIVE' | 'NEGATIVE';
  actual_value: number;
  expected_min: number;
  expected_max: number;
  within_expected_range: boolean;
}

export interface LiveState {
  timestamp: string;
  device_id: string;
  source_mode: 'HARDWARE' | 'SIMULATION';
  operational_state: 'NORMAL' | 'MECHANICAL_FAULT' | 'SENSOR_FAULT' | 'CYBERATTACK' | 'COMM_FAILURE';
  system_state?: string;
  operating_mode?: 'STANDALONE' | 'WEBSITE_CONTROLLED' | string;
  standalone_enabled?: boolean;
  hardware_armed?: boolean;
  genuine_fault_active?: boolean;
  scenario_active?: boolean;
  scenario_name?: string | null;
  scenario_run_id?: string | null;
  simulated_evidence?: Record<string, any> | null;
  hardware_demo?: HardwareDemoStatus;
  command_acknowledgement?: Record<string, any> | null;
  motor_startup_diagnostics?: {
    operating_mode?: string;
    standalone_enabled?: boolean;
    standalone_target_rpm?: number;
    hardware_armed: boolean;
    motor_start_requested: boolean;
    motor_start_accepted: boolean;
    pwm_initialized: boolean;
    drive_output_mode?: string;
    ledc_actual_freq_hz?: number;
    ledc_read_duty_raw?: number;
    lpwm_state?: boolean;
    diag_active?: boolean;
    target_rpm: number;
    calculated_pwm_duty: number;
    applied_pwm_duty: number;
    r_en_state: boolean;
    l_en_state: boolean;
    hall_pulse_count: number;
    hall_pin_state?: boolean;
    hall_last_pulse_age_ms?: number;
    last_run_hall_delta?: number;
    last_run_max_rpm?: number;
    last_run_peak_vib?: number;
    last_diag_conclusion?: string;
    actual_rpm: number;
    last_ack_cmd_id?: string | null;
    last_ack_status?: string | null;
    last_ack_detail?: string | null;
    motor_shutdown_reason: string;
    last_startup_diagnostic?: Record<string, any> | null;
    last_output_diagnostic?: Record<string, any> | null;
  };
  db_persisted?: boolean;
  db_error?: string | null;
  telemetry: TelemetryPayload;
  rpm_deviation: number;
  indicators: {
    green_run: boolean;
    red_stop: boolean;
    yellow_alert: boolean;
    buzzer: boolean;
  };
  sensor_report: {
    overall_healthy: boolean;
    fault_count: number;
    sensors: SensorDiagnostic[];
    primary_fault: SensorDiagnostic | null;
  };
  mechanical_diagnosis: {
    fault_detected: boolean;
    fault_subtype: string;
    affected_component: string;
    severity: string;
    corroborating_signals: string[];
    evidence_summary: string;
    recommended_action: string;
  };
  security_verdict: {
    detected: boolean;
    attack_type: string;
    classification: string;
    severity: string;
    blocked: boolean;
    description: string;
    evidence: Record<string, unknown>;
  };
  ai_prediction: {
    predicted_label: string;
    predicted_category: string;
    confidence: number;
    probabilities: Record<string, number>;
    anomaly_score: number;
    is_unknown_anomaly: boolean;
    model_version: string;
  };
  shap_explanation: {
    predicted_label: string;
    affected_component: string;
    confidence: number;
    base_value: number;
    top_features: ShapFeature[];
    human_explanation: string;
    recommended_action: string;
  };
  deterministic_evidence: Record<string, unknown>;
  active_incident: {
    incident_id: string;
    category: string;
    probable_subtype: string;
    severity: string;
    event_count: number;
    is_new: boolean;
  } | null;
  last_synced_incident?: {
    incident_id: string;
    offline_incident_id: string;
    category: string;
    probable_subtype: string;
    severity: string;
    synced_at: string;
  } | null;
  total_incidents: number;
  detection_latency_ms: number;
  hardware_connection: {
    connected: boolean;
    wifi_connected?: boolean;
    port: string | null;
    baud_rate: number;
    rx_packets: number;
    last_rx_age_sec: number | null;
    last_error: string | null;
  };
  stop_confirmation: {
    stop_command_issued: boolean;
    motor_output_disabled?: boolean;
    zero_measured_rpm?: boolean;
    hall_sensor_verified?: boolean;
    verified_physical_stop?: boolean;
    physical_stop_confirmed: boolean;
  };
}

export interface IncidentItem {
  incident_id: string;
  device_id: string;
  timestamp: string;
  updated_at?: string;
  source_mode: string;
  category: string;
  probable_subtype: string;
  affected_component: string;
  severity: string;
  is_active: boolean;
  event_count: number;
  protective_action: string;
  detection_latency_ms: number;
  stop_command_issued: boolean;
  motor_stop_confirmed: boolean;
  recommended_action: string;
  resolution_status: string;
  scenario_run_id?: string | null;
  simulated_evidence?: Record<string, any> | null;
  offline_recorded?: boolean;
  offline_incident_id?: string | null;
  synced_at?: string | null;
  recorded_boot_epoch?: number | null;
  recorded_uptime_ms?: number | null;
  timestamp_source?: string | null;
  operating_mode?: string | null;
  ai_prediction?: Record<string, any>;
  shap_explanation?: Record<string, any>;
  deterministic_evidence?: Record<string, any>;
  security_evidence?: Record<string, any>;
  readings_before?: Record<string, any>;
  readings_during?: Record<string, any>;
}

export interface ChartPoint {
  time: string;
  commanded_rpm: number;
  actual_rpm: number;
  temperature: number;
  temperature_1?: number | null;
  temperature_2?: number | null;
  vibration_rms: number;
  acceleration_x: number;
  acceleration_y: number;
  acceleration_z: number;
  comm_latency_ms: number;
}
