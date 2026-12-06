import csv
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from jinja2 import Template
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from backend.config import settings
from backend.database.models import Incident, ReportRecord


HTML_REPORT_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>ConveyorGuard AI Incident Report — {{ incident.incident_id }}</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Inter', sans-serif; background: #0a101f; color: #e2e8f0; margin: 0; padding: 32px; }
  .container { max-width: 960px; margin: 0 auto; background: #111a2e; border: 1px solid #1e293b; padding: 32px; }
  h1, h2 { color: #f8fafc; margin-top: 0; }
  h2 { border-bottom: 1px solid #1e293b; padding-bottom: 8px; margin-top: 28px; font-size: 16px; text-transform: uppercase; letter-spacing: 0.06em; color: #38bdf8; }
  .badge { display: inline-block; padding: 3px 10px; font-size: 12px; font-weight: 600; border: 1px solid; }
  .CRITICAL { background: rgba(239,68,68,0.15); color: #f87171; border-color: #ef4444; }
  .HIGH { background: rgba(245,158,11,0.15); color: #fbbf24; border-color: #f59e0b; }
  .MEDIUM { background: rgba(59,130,246,0.15); color: #60a5fa; border-color: #3b82f6; }
  .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
  .kv { background: #0a101f; border: 1px solid #1e293b; padding: 10px 14px; }
  .k { font-size: 11px; color: #94a3b8; text-transform: uppercase; }
  .v { font-size: 14px; font-weight: 600; margin-top: 4px; color: #f1f5f9; }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }
  th, td { border: 1px solid #1e293b; padding: 8px 10px; text-align: left; }
  th { background: #0a101f; color: #94a3b8; font-weight: 600; }
  .note { background: #0a101f; border-left: 3px solid #06b6d4; padding: 12px; margin-top: 10px; font-size: 13px; }
</style>
</head>
<body>
<div class="container">
  <div style="display:flex; justify-content:space-between; align-items:center;">
    <div>
      <div style="font-size:12px; color:#38bdf8; letter-spacing:0.08em;">CONVEYORGUARD AI — INDUSTRIAL INCIDENT REPORT</div>
      <h1>{{ incident.incident_id }} — {{ incident.probable_subtype }}</h1>
    </div>
    <span class="badge {{ incident.severity }}">{{ incident.severity }}</span>
  </div>

  <h2>1. Incident Summary &amp; Machine Information</h2>
  <div class="grid">
    <div class="kv"><div class="k">Device ID</div><div class="v">{{ incident.device_id }}</div></div>
    <div class="kv"><div class="k">Operating Mode</div><div class="v">{{ incident.source_mode }}</div></div>
    <div class="kv"><div class="k">Timestamp (UTC)</div><div class="v">{{ incident.timestamp }}</div></div>
    <div class="kv"><div class="k">Category / Subtype</div><div class="v">{{ incident.category }} / {{ incident.probable_subtype }}</div></div>
    <div class="kv"><div class="k">Affected Component</div><div class="v">{{ incident.affected_component }}</div></div>
    <div class="kv"><div class="k">Resolution Status</div><div class="v">{{ incident.resolution_status }} (Grouped Events: {{ incident.event_count }})</div></div>
    {% if incident.scenario_run_id %}<div class="kv"><div class="k">Scenario Run ID</div><div class="v">{{ incident.scenario_run_id }}</div></div>{% endif %}
  </div>

  <h2>2. Sensor Telemetry (Before vs During Incident)</h2>
  <table>
    <thead><tr><th>Parameter</th><th>Before Incident</th><th>During Incident</th></tr></thead>
    <tbody>
      {% for key, val in during.items() %}
      <tr><td>{{ key }}</td><td>{{ before.get(key, '-') }}</td><td>{{ val }}</td></tr>
      {% endfor %}
    </tbody>
  </table>

  <h2>3. Fault Classification &amp; Deterministic Evidence</h2>
  <div class="note">
    <strong>Protective Action:</strong> {{ incident.protective_action }}<br/>
    <strong>Detection Latency:</strong> {{ incident.detection_latency_ms }} ms |
    <strong>Stop Command Issued:</strong> {{ incident.stop_command_issued }} |
    <strong>Motor Stop Confirmed (0 RPM):</strong> {{ incident.motor_stop_confirmed }}
  </div>
  <pre style="background:#0a101f; border:1px solid #1e293b; padding:12px; overflow:auto; font-size:12px;">{{ det_json }}</pre>
  {% if sim_json != "{}" and sim_json != "null" %}
  <div class="note"><strong>Simulated / Hardware Demo Evidence (Separately Labelled):</strong></div>
  <pre style="background:#0a101f; border:1px solid #1e293b; padding:12px; overflow:auto; font-size:12px;">{{ sim_json }}</pre>
  {% endif %}

  <h2>4. Explainable AI (SHAP) Analysis</h2>
  <div class="note">
    <strong>AI Prediction:</strong> {{ ai_pred.get('predicted_label', 'N/A') }} ({{ (ai_pred.get('confidence', 0) * 100)|round(1) }}%) |
    <strong>Isolation Forest Anomaly Score:</strong> {{ ai_pred.get('anomaly_score', 'N/A') }}<br/>
    <strong>Human Explanation:</strong> {{ shap_exp.get('human_explanation', 'N/A') }}
  </div>
  <table>
    <thead><tr><th>Feature</th><th>Actual Value</th><th>Expected Range</th><th>SHAP Contribution</th></tr></thead>
    <tbody>
      {% for f in shap_exp.get('top_features', []) %}
      <tr>
        <td>{{ f.display_name }}</td>
        <td>{{ f.actual_value }}</td>
        <td>[{{ f.expected_min }}, {{ f.expected_max }}]</td>
        <td>{{ f.shap_value }} ({{ f.direction }})</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>

  <h2>5. Recommended Corrective Action</h2>
  <div class="note">{{ incident.recommended_action }}</div>
</div>
</body>
</html>
"""


class ReportGenerator:
    """Generates PDF (ReportLab + Matplotlib), HTML (Jinja2), JSON, and CSV reports."""

    def __init__(self, output_dir: Optional[Path] = None):
        self.output_dir = output_dir or settings.generated_reports_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _render_charts(self, incident: Incident) -> Dict[str, Path]:
        charts: Dict[str, Path] = {}
        ts_tag = uuid.uuid4().hex[:8]

        # 1. Trend history chart (RPM, Temperature, Vibration)
        trend: List[Dict[str, Any]] = incident.trend_history_json or []
        if trend:
            fig, axes = plt.subplots(2, 1, figsize=(7.2, 4.0), dpi=150, sharex=True)
            fig.patch.set_facecolor("#0f172a")
            xs = list(range(len(trend)))

            ax1, ax2 = axes
            for ax in axes:
                ax.set_facecolor("#0a101f")
                ax.tick_params(colors="#cbd5e1", labelsize=8)
                for spine in ax.spines.values():
                    spine.set_color("#334155")

            ax1.plot(xs, [r.get("actual_rpm") if r.get("actual_rpm") is not None else 0 for r in trend], color="#06b6d4", label="Actual RPM", lw=1.6)
            ax1.plot(xs, [r.get("commanded_rpm") if r.get("commanded_rpm") is not None else 0 for r in trend], color="#94a3b8", linestyle="--", label="Cmd RPM", lw=1.2)
            ax1.set_ylabel("RPM", color="#cbd5e1", fontsize=8)
            ax1.legend(loc="upper left", fontsize=7, facecolor="#0f172a", labelcolor="#e2e8f0")
            ax1.set_title("Pre-Incident & Fault Telemetry Trend", color="#f8fafc", fontsize=9)

            ax2.plot(xs, [r.get("temperature") if r.get("temperature") is not None else 0 for r in trend], color="#f59e0b", label="Temp (°C)", lw=1.5)
            ax2.plot(xs, [r.get("vibration_rms") if r.get("vibration_rms") is not None else 0 for r in trend], color="#ef4444", label="Vibration RMS", lw=1.5)
            ax2.set_ylabel("°C / m/s²", color="#cbd5e1", fontsize=8)
            ax2.set_xlabel("Sample Index", color="#cbd5e1", fontsize=8)
            ax2.legend(loc="upper left", fontsize=7, facecolor="#0f172a", labelcolor="#e2e8f0")

            plt.tight_layout()
            trend_path = self.output_dir / f"_tmp_trend_{ts_tag}.png"
            fig.savefig(trend_path, facecolor=fig.get_facecolor())
            plt.close(fig)
            charts["trend"] = trend_path

        # 2. SHAP Feature Contribution Bar Chart
        shap_exp = incident.shap_explanation_json or {}
        top_feats = shap_exp.get("top_features", [])[:7]
        if top_feats:
            fig, ax = plt.subplots(figsize=(7.2, 2.8), dpi=150)
            fig.patch.set_facecolor("#0f172a")
            ax.set_facecolor("#0a101f")
            names = [f["display_name"] for f in reversed(top_feats)]
            vals = [f["shap_value"] for f in reversed(top_feats)]
            bar_colors = ["#ef4444" if v >= 0 else "#3b82f6" for v in vals]
            ax.barh(names, vals, color=bar_colors, height=0.6)
            ax.axvline(0, color="#64748b", linewidth=0.8)
            ax.set_title("SHAP Local Feature Contributions", color="#f8fafc", fontsize=9)
            ax.set_xlabel("SHAP Value (Impact on Predicted Class)", color="#cbd5e1", fontsize=8)
            ax.tick_params(colors="#cbd5e1", labelsize=7.5)
            for spine in ax.spines.values():
                spine.set_color("#334155")
            plt.tight_layout()
            shap_path = self.output_dir / f"_tmp_shap_{ts_tag}.png"
            fig.savefig(shap_path, facecolor=fig.get_facecolor())
            plt.close(fig)
            charts["shap"] = shap_path

        return charts

    def generate(self, incident: Incident, fmt: str = "PDF") -> Dict[str, Any]:
        fmt = fmt.upper()
        report_id = f"RPT-{incident.incident_id}-{uuid.uuid4().hex[:6].upper()}"
        timestamp_str = incident.timestamp.isoformat() if incident.timestamp else datetime.now(timezone.utc).isoformat()

        before = incident.readings_before_json or {}
        during = incident.readings_during_json or {}
        det_ev = incident.deterministic_evidence_json or {}
        sim_ev = incident.simulated_evidence_json or {}
        sec_ev = incident.security_evidence_json or {}
        ai_pred = incident.ai_prediction_json or {}
        shap_exp = incident.shap_explanation_json or {}

        if fmt == "JSON":
            out_path = self.output_dir / f"{report_id}.json"
            payload = {
                "report_id": report_id,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "incident": {
                    "incident_id": incident.incident_id,
                    "device_id": incident.device_id,
                    "timestamp": timestamp_str,
                    "source_mode": incident.source_mode,
                    "scenario_run_id": incident.scenario_run_id,
                    "category": incident.category,
                    "probable_subtype": incident.probable_subtype,
                    "affected_component": incident.affected_component,
                    "severity": incident.severity,
                    "event_count": incident.event_count,
                    "resolution_status": incident.resolution_status,
                    "protective_action": incident.protective_action,
                    "detection_latency_ms": incident.detection_latency_ms,
                    "stop_command_issued": incident.stop_command_issued,
                    "motor_stop_confirmed": incident.motor_stop_confirmed,
                    "recommended_action": incident.recommended_action,
                },
                "readings_before": before,
                "readings_during": during,
                "deterministic_evidence": det_ev,
                "simulated_evidence": sim_ev,
                "security_evidence": sec_ev,
                "ai_prediction": ai_pred,
                "shap_explanation": shap_exp,
                "trend_history": incident.trend_history_json or [],
            }
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        elif fmt == "HTML":
            out_path = self.output_dir / f"{report_id}.html"
            rendered = Template(HTML_REPORT_TEMPLATE).render(
                incident=incident,
                before=before,
                during=during,
                det_json=json.dumps(det_ev, indent=2),
                sim_json=json.dumps(sim_ev, indent=2),
                ai_pred=ai_pred,
                shap_exp=shap_exp,
            )
            out_path.write_text(rendered, encoding="utf-8")

        elif fmt == "CSV":
            out_path = self.output_dir / f"{report_id}.csv"
            trend = incident.trend_history_json or [during]
            keys = sorted({k for row in trend for k in row.keys()})
            with open(out_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys)
                writer.writeheader()
                writer.writerows(trend)

        else:  # PDF
            out_path = self.output_dir / f"{report_id}.pdf"
            charts = self._render_charts(incident)
            try:
                self._build_pdf(out_path, report_id, incident, before, during, det_ev, sec_ev, ai_pred, shap_exp, charts)
            finally:
                for p in charts.values():
                    if p.exists():
                        p.unlink(missing_ok=True)

        size = out_path.stat().st_size if out_path.exists() else 0
        return {
            "report_id": report_id,
            "incident_id": incident.incident_id,
            "format": fmt,
            "file_path": str(out_path),
            "file_name": out_path.name,
            "file_size_bytes": size,
        }

    def _build_pdf(
        self,
        out_path: Path,
        report_id: str,
        incident: Incident,
        before: Dict[str, Any],
        during: Dict[str, Any],
        det_ev: Dict[str, Any],
        sec_ev: Dict[str, Any],
        ai_pred: Dict[str, Any],
        shap_exp: Dict[str, Any],
        charts: Dict[str, Path],
    ) -> None:
        doc = SimpleDocTemplate(
            str(out_path),
            pagesize=A4,
            leftMargin=16 * mm,
            rightMargin=16 * mm,
            topMargin=16 * mm,
            bottomMargin=16 * mm,
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle("TitleCG", parent=styles["Heading1"], fontSize=16, textColor=colors.HexColor("#0f172a"), spaceAfter=4)
        h2_style = ParagraphStyle("H2CG", parent=styles["Heading2"], fontSize=11, textColor=colors.HexColor("#0369a1"), spaceBefore=10, spaceAfter=4)
        body_style = ParagraphStyle("BodyCG", parent=styles["Normal"], fontSize=9, leading=12, textColor=colors.HexColor("#1e293b"))

        story: List[Any] = []
        story.append(Paragraph(f"ConveyorGuard AI — Incident Report ({report_id})", title_style))
        story.append(Paragraph(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')} | Mode: {incident.source_mode}", body_style))
        story.append(Spacer(1, 6))

        # 1 & 2. Incident Summary + Machine Information
        story.append(Paragraph("1. Incident Summary & 2. Machine Information", h2_style))
        summary_data = [
            ["Incident ID", incident.incident_id, "Device ID", incident.device_id],
            ["Category", incident.category, "Probable Subtype", incident.probable_subtype],
            ["Affected Component", incident.affected_component, "Severity", incident.severity],
            ["Timestamp (UTC)", str(incident.timestamp), "Resolution Status", f"{incident.resolution_status} (Events: {incident.event_count})"],
        ]
        t_sum = Table(summary_data, colWidths=[34 * mm, 55 * mm, 34 * mm, 55 * mm])
        t_sum.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e2e8f0")),
            ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#e2e8f0")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(t_sum)

        # 3. Sensor Telemetry
        story.append(Paragraph("3. Sensor Telemetry (Before vs During Incident)", h2_style))
        tel_rows = [["Parameter", "Before Incident", "During Incident"]]
        for k in [
            "commanded_rpm",
            "actual_rpm",
            "temperature",
            "temperature_1",
            "temperature_2",
            "temperature_difference",
            "vibration_rms",
            "pwm_duty",
            "motor_status",
        ]:
            if k in during or k in before:
                b_val = before.get(k)
                d_val = during.get(k)
                tel_rows.append([k, "N/A" if b_val is None else str(b_val), "N/A" if d_val is None else str(d_val)])
        t_tel = Table(tel_rows, colWidths=[58 * mm, 60 * mm, 60 * mm])
        t_tel.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(t_tel)

        # 4 & 5. Fault Classification & Diagnostic Evidence
        story.append(Paragraph("4. Fault Classification & 5. Diagnostic / Security Evidence", h2_style))
        story.append(Paragraph(f"<b>Deterministic Rules Evidence:</b> {json.dumps(det_ev)}", body_style))
        if getattr(incident, "simulated_evidence_json", None):
            story.append(Paragraph(f"<b>Simulated / Hardware Demo Evidence:</b> {json.dumps(incident.simulated_evidence_json)}", body_style))
        if sec_ev:
            story.append(Paragraph(f"<b>Cybersecurity IDS Evidence:</b> {json.dumps(sec_ev)}", body_style))

        # 6. Graphs and Charts
        if charts:
            story.append(Paragraph("6. Telemetry Trend & SHAP Attribution Charts", h2_style))
            if "trend" in charts:
                story.append(Image(str(charts["trend"]), width=174 * mm, height=96 * mm))
                story.append(Spacer(1, 4))
            if "shap" in charts:
                story.append(Image(str(charts["shap"]), width=174 * mm, height=68 * mm))

        # 7. Explainable AI Analysis
        story.append(Paragraph("7. Explainable AI (SHAP) Analysis", h2_style))
        story.append(Paragraph(
            f"<b>Random Forest Prediction:</b> {ai_pred.get('predicted_label', 'N/A')} "
            f"({ai_pred.get('confidence', 0) * 100:.1f}% confidence) | "
            f"<b>Isolation Forest Score:</b> {ai_pred.get('anomaly_score', 'N/A')} "
            f"(Unknown Anomaly: {ai_pred.get('is_unknown_anomaly', False)})",
            body_style,
        ))
        story.append(Paragraph(f"<b>SHAP Summary:</b> {shap_exp.get('human_explanation', 'N/A')}", body_style))

        top_feats = shap_exp.get("top_features", [])[:6]
        if top_feats:
            shap_rows = [["Feature", "Actual", "Expected Range", "SHAP Contribution"]]
            for f in top_feats:
                shap_rows.append([
                    f["display_name"],
                    str(f["actual_value"]),
                    f"[{f['expected_min']}, {f['expected_max']}]",
                    f"{f['shap_value']:+.4f} ({f['direction']})",
                ])
            t_shap = Table(shap_rows, colWidths=[62 * mm, 26 * mm, 42 * mm, 48 * mm])
            t_shap.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(Spacer(1, 4))
            story.append(t_shap)

        # 8. Protective Response
        story.append(Paragraph("8. Protective Response", h2_style))
        story.append(Paragraph(
            f"<b>Action:</b> {incident.protective_action} | "
            f"<b>Detection Latency:</b> {incident.detection_latency_ms:.2f} ms | "
            f"<b>Stop Command Issued:</b> {incident.stop_command_issued} | "
            f"<b>Physical Stop Confirmed:</b> {incident.motor_stop_confirmed}",
            body_style,
        ))

        # 9. Recommended Corrective Action
        story.append(Paragraph("9. Recommended Corrective Action", h2_style))
        story.append(Paragraph(incident.recommended_action, body_style))

        doc.build(story)
