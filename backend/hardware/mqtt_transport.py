import json
import ssl
from typing import Any, Callable, Dict, Optional

import paho.mqtt.client as mqtt

from backend.config import settings


class MqttTlsTransport:
    """Optional MQTT-over-TLS communication architecture for future wireless ESP32 deployment.
    Inactive unless MQTT_ENABLED=true in configuration.
    """

    def __init__(self, on_telemetry: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.on_telemetry = on_telemetry
        self._client: Optional[mqtt.Client] = None
        self.connected: bool = False
        self.last_error: Optional[str] = None

    def connect(self) -> bool:
        if not settings.mqtt_enabled:
            return False
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="conveyorguard-backend")
            if settings.mqtt_tls_ca_cert:
                client.tls_set(
                    ca_certs=settings.mqtt_tls_ca_cert,
                    certfile=settings.mqtt_client_cert or None,
                    keyfile=settings.mqtt_client_key or None,
                    tls_version=ssl.PROTOCOL_TLS_CLIENT,
                )
            client.on_connect = self._on_connect
            client.on_message = self._on_message
            client.on_disconnect = self._on_disconnect
            client.connect_async(settings.mqtt_broker_host, settings.mqtt_broker_port, keepalive=30)
            client.loop_start()
            self._client = client
            return True
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties=None):
        self.connected = (reason_code == 0)
        if self.connected:
            client.subscribe(f"{settings.mqtt_topic_prefix}/telemetry", qos=1)

    def _on_disconnect(self, _client, _userdata, _flags, _reason_code, _properties=None):
        self.connected = False

    def _on_message(self, _client, _userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
            if self.on_telemetry:
                self.on_telemetry(payload)
        except Exception:
            pass

    def publish_command(self, payload: Dict[str, Any]) -> bool:
        if not self._client or not self.connected:
            return False
        topic = f"{settings.mqtt_topic_prefix}/commands"
        info = self._client.publish(topic, json.dumps(payload), qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def disconnect(self) -> None:
        if self._client:
            self._client.loop_stop()
            self._client.disconnect()
            self.connected = False
