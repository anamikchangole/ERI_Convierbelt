export type NavTab =
  | 'overview'
  | 'live'
  | 'control'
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
  motor_current: number;
  motor_voltage: number;
  motor_power: number;
  temperature: number;
  vibration_rms: number;
  acceleration_x: number;
  acceleration_y: number;
  acceleration_z: number;
  pwm_duty: number;
  motor_status: string;
  sensor_health: Record<string, string>;
  fault_latched: boolean;
  fault_reason?: string;
  heartbeat_age_ms?: number;
  shunt_ohms?: number;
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
  total_incidents: number;
  detection_latency_ms: number;
  hardware_connection: {
    connected: boolean;
    port: string | null;
    baud_rate: number;
    rx_packets: number;
    last_rx_age_sec: number | null;
    last_error: string | null;
  };
  stop_confirmation: {
    stop_command_issued: boolean;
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
  motor_current: number;
  motor_voltage: number;
  motor_power: number;
  temperature: number;
  vibration_rms: number;
  acceleration_x: number;
  acceleration_y: number;
  acceleration_z: number;
  comm_latency_ms: number;
}
