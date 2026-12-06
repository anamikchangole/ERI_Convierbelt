import { useEffect, useRef, useState } from 'react';
import { api } from '../services/api';
import { ChartPoint, LiveState } from '../types/conveyor';

export function useLiveStream(maxBuffer = 180) {
  const [liveState, setLiveState] = useState<LiveState | null>(null);
  const [history, setHistory] = useState<ChartPoint[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [simStatus, setSimStatus] = useState<any>(null);
  const [mlMetadata, setMlMetadata] = useState<any>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const maxBufRef = useRef(maxBuffer);
  maxBufRef.current = maxBuffer;

  const lastSyncedTsRef = useRef<string | null>(null);

  const mapRowToPoint = (r: any): ChartPoint => ({
    time: new Date(r.timestamp).toLocaleTimeString([], {
      hour12: false,
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    }),
    commanded_rpm: r.commanded_rpm ?? 0,
    actual_rpm: r.actual_rpm ?? 0,
    motor_current: r.motor_current ?? 0,
    motor_voltage: r.motor_voltage ?? 0,
    motor_power: r.motor_power ?? 0,
    temperature: r.temperature ?? 0,
    vibration_rms: r.vibration_rms ?? 0,
    acceleration_x: r.acceleration_x ?? 0,
    acceleration_y: r.acceleration_y ?? 0,
    acceleration_z: r.acceleration_z ?? 9.81,
    comm_latency_ms: r.comm_latency_ms ?? 0,
  });

  const hydrateHistoryFromDb = async () => {
    try {
      const hRes = await api.getTelemetryHistory(1440, maxBufRef.current);
      if (Array.isArray(hRes.items) && hRes.items.length > 0) {
        setHistory(hRes.items.map(mapRowToPoint));
      } else {
        setHistory([]);
      }
    } catch {
      // ignore
    }
  };

  const appendPoint = (state: LiveState) => {
    const t = state.telemetry;
    const pt: ChartPoint = {
      time: new Date(state.timestamp).toLocaleTimeString([], {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      }),
      commanded_rpm: t.commanded_rpm ?? 0,
      actual_rpm: t.actual_rpm ?? 0,
      motor_current: t.motor_current ?? 0,
      motor_voltage: t.motor_voltage ?? 0,
      motor_power: t.motor_power ?? 0,
      temperature: t.temperature ?? 0,
      vibration_rms: t.vibration_rms ?? 0,
      acceleration_x: t.acceleration_x ?? 0,
      acceleration_y: t.acceleration_y ?? 0,
      acceleration_z: t.acceleration_z ?? 9.81,
      comm_latency_ms: state.detection_latency_ms ?? 0,
    };
    lastSyncedTsRef.current = state.timestamp;
    setHistory((prev) => [...prev.slice(-(maxBufRef.current - 1)), pt]);
  };

  const refreshState = async () => {
    try {
      const res = await api.getState();
      if (res.live && res.live.telemetry) {
        const tsChanged = res.live.timestamp !== lastSyncedTsRef.current;
        setLiveState(res.live);
        if (tsChanged) {
          lastSyncedTsRef.current = res.live.timestamp;
          await hydrateHistoryFromDb();
        }
      } else {
        lastSyncedTsRef.current = null;
        setLiveState(null);
        setHistory([]);
      }
      if (res.simulation) setSimStatus(res.simulation);
      if (res.ml_metadata) setMlMetadata(res.ml_metadata);
    } catch {
      // backend might be booting
    }
  };

  useEffect(() => {
    refreshState();
    let timer: number | undefined;
    let unmounted = false;

    const connectWs = () => {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const wsUrl = `${proto}://${window.location.host}/ws/live`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        if (!unmounted) setWsConnected(true);
      };

      ws.onmessage = (ev) => {
        try {
          const data: any = JSON.parse(ev.data);
          if (data?.type === 'reset') {
            lastSyncedTsRef.current = null;
            setLiveState(null);
            setHistory([]);
            refreshState();
            return;
          }
          setLiveState(data as LiveState);
          appendPoint(data as LiveState);
        } catch {
          // ignore
        }
      };

      ws.onclose = () => {
        if (!unmounted) {
          setWsConnected(false);
          timer = window.setTimeout(connectWs, 2500);
        }
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connectWs();
    const simPoll = window.setInterval(refreshState, 4000);

    return () => {
      unmounted = true;
      if (timer) clearTimeout(timer);
      clearInterval(simPoll);
      wsRef.current?.close();
    };
  }, []);

  return {
    liveState,
    history,
    wsConnected,
    simStatus,
    mlMetadata,
    refreshState,
    setLiveState,
  };
}
