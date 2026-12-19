import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { getDefaultHubUrl } from "../api/config";
import * as api from "../api/radarApi";

const RadarContext = createContext(null);

const HUB_URL_KEY = "bt_radar_hub_url_v1";
const POLL_MS_KEY = "bt_radar_poll_ms_v1";

export function RadarProvider({ children }) {
  const [hubUrl, setHubUrlState] = useState(getDefaultHubUrl());
  const [pollMs, setPollMsState] = useState(4000);
  const [stats, setStats] = useState(null);
  const [devices, setDevices] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [selectedMac, setSelectedMac] = useState(null);
  const [hatchStates, setHatchStates] = useState({});
  const toastTimer = useRef(null);

  const showToast = useCallback((msg) => {
    setToast(msg);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 6500);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const savedUrl = await AsyncStorage.getItem(HUB_URL_KEY);
        if (savedUrl !== null) setHubUrlState(savedUrl);
        const savedPoll = await AsyncStorage.getItem(POLL_MS_KEY);
        if (savedPoll) setPollMsState(Math.max(2000, parseInt(savedPoll, 10) || 4000));
      } catch {
        // ignore storage errors
      }
    })();
  }, []);

  const setHubUrl = useCallback(async (url) => {
    const clean = (url || "").trim().replace(/\/+$/, "");
    setHubUrlState(clean);
    await AsyncStorage.setItem(HUB_URL_KEY, clean).catch(() => {});
  }, []);

  const setPollMs = useCallback(async (ms) => {
    const clamped = Math.max(2000, Math.min(30000, ms));
    setPollMsState(clamped);
    await AsyncStorage.setItem(POLL_MS_KEY, String(clamped)).catch(() => {});
  }, []);

  const refresh = useCallback(
    async (manual = false) => {
      if (manual) setIsRefreshing(true);
      try {
        const [st, devs] = await Promise.all([
          api.fetchStats(hubUrl),
          api.fetchDevices(hubUrl, 500),
        ]);
        setStats(st);
        setDevices(Array.isArray(devs) ? devs : []);
        setError(st && st._cached ? "Showing cached data (hub unreachable)" : "");
      } catch (e) {
        setError(e.message || String(e));
      } finally {
        setIsLoading(false);
        if (manual) setIsRefreshing(false);
      }
    },
    [hubUrl]
  );

  useEffect(() => {
    refresh(false);
    const id = setInterval(() => refresh(false), pollMs);
    return () => clearInterval(id);
  }, [refresh, pollMs]);

  const sendCommand = useCallback(
    async (mac, action, params = {}) => {
      const res = await api.sendDeviceCommand(hubUrl, mac, action, params);
      if (action === "hatch_read" && res.ok && res.state) {
        setHatchStates((prev) => ({ ...prev, [mac.toUpperCase()]: res.state }));
      }
      if (
        action === "silabs_light_xmas_start" ||
        action === "silabs_light_xmas_stop" ||
        action === "silabs_light_warm_white"
      ) {
        refresh(false);
      }
      return res;
    },
    [hubUrl, refresh]
  );

  const allFancyLinkWarmWhite = useCallback(async () => {
    const lights = devices.filter((d) => d.controllable_profile === "silabs_light");
    if (!lights.length) {
      showToast("No FancyLink lights found in mesh.");
      return { ok: false, count: 0 };
    }
    showToast(`Setting ${lights.length} FancyLink light(s) to Warm White (2700K)...`);
    const results = await Promise.all(
      lights.map((d) =>
        api
          .sendDeviceCommand(hubUrl, d.mac, "silabs_light_warm_white", {
            kelvin: 2700,
            brightness: 100,
          })
          .catch((e) => ({ ok: false, error: e.message }))
      )
    );
    const okCount = results.filter((r) => r.ok).length;
    showToast(
      `Warm White (2700K) set on ${okCount}/${lights.length} lights (BLE released for Alexa).`
    );
    await refresh(false);
    return { ok: okCount === lights.length, okCount, total: lights.length };
  }, [devices, hubUrl, refresh, showToast]);

  const allFancyLinkXmas = useCallback(async () => {
    const lights = devices.filter((d) => d.controllable_profile === "silabs_light");
    if (!lights.length) {
      showToast("No FancyLink lights found in mesh.");
      return { ok: false, count: 0 };
    }
    showToast(`Starting synced Xmas cycle on ${lights.length} FancyLink light(s)...`);
    const results = await Promise.all(
      lights.map((d, idx) =>
        api
          .sendDeviceCommand(hubUrl, d.mac, "silabs_light_xmas_start", {
            interval: 2.5,
            transition: 10,
            phase: idx % 2,
          })
          .catch((e) => ({ ok: false, error: e.message }))
      )
    );
    const okCount = results.filter((r) => r.ok).length;
    showToast(`Synced Xmas cycle active on ${okCount}/${lights.length} FancyLink lights.`);
    await refresh(false);
    return { ok: okCount === lights.length, okCount, total: lights.length };
  }, [devices, hubUrl, refresh, showToast]);

  const runBatchProbe = useCallback(async () => {
    showToast("Probing strongest nearby connectable BLE devices...");
    try {
      const res = await api.probeBatch(hubUrl, 6);
      const list = res.probed || [];
      const okN = list.filter((p) => p.ok).length;
      showToast(`Auto-identify finished: ${okN}/${list.length} responded.`);
      await refresh(false);
      return res;
    } catch (e) {
      showToast(`Auto-identify error: ${e.message}`);
      return { ok: false, error: e.message };
    }
  }, [hubUrl, refresh, showToast]);

  const value = {
    hubUrl,
    setHubUrl,
    pollMs,
    setPollMs,
    stats,
    devices,
    isLoading,
    isRefreshing,
    error,
    toast,
    showToast,
    refresh,
    selectedMac,
    setSelectedMac,
    hatchStates,
    sendCommand,
    allFancyLinkWarmWhite,
    allFancyLinkXmas,
    runBatchProbe,
    fetchDeviceDetail: (mac) => api.fetchDeviceDetail(hubUrl, mac),
    updateDeviceMeta: async (mac, meta) => {
      const res = await api.updateDeviceMeta(hubUrl, mac, meta);
      await refresh(false);
      return res;
    },
    probeDevice: async (mac) => {
      const res = await api.probeDevice(hubUrl, mac);
      await refresh(false);
      return res;
    },
    gattRead: (mac, uuid) => api.gattRead(hubUrl, mac, uuid),
    gattWrite: (mac, uuid, hex, response) =>
      api.gattWrite(hubUrl, mac, uuid, hex, response),
  };

  return <RadarContext.Provider value={value}>{children}</RadarContext.Provider>;
}

export function useRadar() {
  const ctx = useContext(RadarContext);
  if (!ctx) throw new Error("useRadar must be used inside RadarProvider");
  return ctx;
}
