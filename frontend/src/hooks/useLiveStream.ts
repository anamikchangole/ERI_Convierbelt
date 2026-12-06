import { useEffect, useRef, useState } from 'react';
import { api, getLiveWsUrl } from '../services/api';
import { ChartPoint, HardwareDemoStatus, LiveState } from '../types/conveyor';

export function useLiveStream(maxBuffer = 180) {
  const [liveState, setLiveState] = useState<LiveState | null>(null);
  const [history, setHistory] = useState<ChartPoint[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [simStatus, setSimStatus] = useState<any>(null);
  const [hardwareDemo, setHardwareDemo] = useState<HardwareDemoStatus | null>(null);
  const [mlMetadata, setMlMetadata] = useState<any>(null);
  const [counts, setCounts] = useState<any>({});
  const wsRef = useRef<WebSocket | null>(null);
  const wsConnectedRef = useRef(false);
  const historyHydratedRef = useRef(false);
  const refreshInFlightRef = useRef(false);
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
    temperature: r.temperature ?? 0,
    temperature_1: r.temperature_1 ?? null,
    temperature_2: r.temperature_2 ?? null,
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
      temperature: t.temperature ?? 0,
      temperature_1: t.temperature_1 ?? null,
      temperature_2: t.temperature_2 ?? null,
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
    if (refreshInFlightRef.current) return;
    refreshInFlightRef.current = true;
    try {
      const res = await api.getState();
      if (res.live && res.live.telemetry) {
        const tsChanged = res.live.timestamp !== lastSyncedTsRef.current;
        setLiveState(res.live);
        if (!historyHydratedRef.current) {
          lastSyncedTsRef.current = res.live.timestamp;
          historyHydratedRef.current = true;
          await hydrateHistoryFromDb();
        } else if (tsChanged && !wsConnectedRef.current) {
          appendPoint(res.live as LiveState);
        }
      } else {
        lastSyncedTsRef.current = null;
        historyHydratedRef.current = false;
        setLiveState(null);
        setHistory([]);
      }
      if (res.simulation) setSimStatus(res.simulation);
      if (res.hardware_demo) setHardwareDemo(res.hardware_demo);
      if (res.ml_metadata) setMlMetadata(res.ml_metadata);
      if (res.counts) setCounts(res.counts);
    } catch {
      // backend might be booting
    } finally {
      refreshInFlightRef.current = false;
    }
  };

  useEffect(() => {
    refreshState();
    let timer: number | undefined;
    let pollTimer: number | undefined;
    let unmounted = false;

    const schedulePoll = () => {
      if (unmounted) return;
      const delayMs = wsConnectedRef.current ? 15000 : 4000;
      pollTimer = window.setTimeout(async () => {
        await refreshState();
        schedulePoll();
      }, delayMs);
    };

    const connectWs = () => {
      const wsUrl = getLiveWsUrl();
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        wsConnectedRef.current = true;
        if (!unmounted) setWsConnected(true);
      };

      ws.onmessage = (ev) => {
        try {
          const data: any = JSON.parse(ev.data);
          if (data?.type === 'reset') {
            lastSyncedTsRef.current = null;
            historyHydratedRef.current = false;
            setLiveState(null);
            setHistory([]);
            refreshState();
            return;
          }
          setLiveState(data as LiveState);
          if (data?.hardware_demo) setHardwareDemo(data.hardware_demo as HardwareDemoStatus);
          appendPoint(data as LiveState);
        } catch {
          // ignore
        }
      };

      ws.onclose = () => {
        wsConnectedRef.current = false;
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
    schedulePoll();

    return () => {
      unmounted = true;
      if (timer) clearTimeout(timer);
      if (pollTimer) clearTimeout(pollTimer);
      wsRef.current?.close();
    };
  }, []);

  return {
    liveState,
    history,
    wsConnected,
    simStatus,
    hardwareDemo,
    mlMetadata,
    counts,
    refreshState,
    setLiveState,
  };
}
