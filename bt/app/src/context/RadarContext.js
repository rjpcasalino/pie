import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { getDefaultHubUrl } from "../api/config";
import * as api from "../api/radarApi";

const RadarContext = createContext(null);

const HUB_URL_KEY = "bt_radar_hub_url_v1";
const POLL_MS_KEY = "bt_radar_poll_ms_v1";
const SYNC_MODE_KEY = "bt_radar_sync_mode_v1";

const FALLBACK_SCENES = [
  { id: "cyberpunk", name: "Cyberpunk 2077", emoji: "⚡", category: "cyberpunk", swatches: ["#00f0ff", "#ff00aa", "#7b2cbf", "#ff2a85"] },
  { id: "bladerunner", name: "Blade Runner", emoji: "🌧️", category: "cyberpunk", swatches: ["#ff7b00", "#00b4d8", "#d95d00", "#006d77"] },
  { id: "synthwave", name: "Synthwave", emoji: "🌆", category: "cyberpunk", swatches: ["#ff5e00", "#ff007f", "#9d4edd", "#00bbf9"] },
  { id: "matrix", name: "Matrix Rain", emoji: "💚", category: "cyberpunk", swatches: ["#00ff41", "#008f11", "#39ff14", "#003b00"] },
  { id: "alert", name: "Cyber Alert", emoji: "🚨", category: "cyberpunk", swatches: ["#ff0022", "#990011", "#00d4ff", "#ff1e2d"] },
  { id: "fireplace", name: "Fireplace", emoji: "🔥", category: "calm", swatches: ["#ff5400", "#ff8500", "#ffb703", "#cc3300"] },
  { id: "aurora", name: "Aurora Borealis", emoji: "🌌", category: "calm", swatches: ["#00d9a5", "#00b4d8", "#7c3aed", "#10b981"] },
  { id: "sunset", name: "Sunset Glow", emoji: "🌅", category: "calm", swatches: ["#ff8c42", "#ff5e78", "#ffb56b", "#9b5de5"] },
  { id: "zen", name: "Zen Breathe", emoji: "🧘", category: "calm", swatches: ["#ffd4a3", "#ffb973", "#ffe1bd", "#ffa857"] },
  { id: "circadian", name: "Circadian Day", emoji: "☀️", category: "calm", swatches: ["#fff4e0", "#ffe0b2", "#ffb76b", "#ff8c42"] },
  { id: "sleep_fade", name: "Sleep Fade", emoji: "🌙", category: "calm", swatches: ["#ffbe76", "#ff9f43", "#e67e22", "#6c3a14"], default_duration_min: 15 },
  { id: "xmas", name: "Xmas Classic", emoji: "🎄", category: "seasonal", swatches: ["#ef4444", "#10b981", "#f59e0b", "#bae6fd"] },
  { id: "rainbow", name: "Rainbow Prism", emoji: "🌈", category: "seasonal", swatches: ["#ff2a2a", "#ffb700", "#00e676", "#2979ff"] },
];

export function RadarProvider({ children }) {
  const [hubUrl, setHubUrlState] = useState(getDefaultHubUrl());
  const [pollMs, setPollMsState] = useState(4000);
  const [syncMode, setSyncModeState] = useState("complementary");
  const [stats, setStats] = useState(null);
  const [devices, setDevices] = useState([]);
  const [scenes, setScenes] = useState(FALLBACK_SCENES);
  const [schedules, setSchedules] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [selectedMac, setSelectedMac] = useState(null);
  const [hatchStates, setHatchStates] = useState({});
  const [lightStates, setLightStates] = useState({});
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
        const savedSync = await AsyncStorage.getItem(SYNC_MODE_KEY);
        if (savedSync === "mirror" || savedSync === "complementary") setSyncModeState(savedSync);
      } catch {
        // ignore storage errors
      }
    })();
  }, []);

  const toggleSyncMode = useCallback(async () => {
    setSyncModeState((prev) => {
      const next = prev === "mirror" ? "complementary" : "mirror";
      AsyncStorage.setItem(SYNC_MODE_KEY, next).catch(() => {});
      return next;
    });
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
    api.fetchScenes(hubUrl).then((d) => {
      if (d && Array.isArray(d.scenes) && d.scenes.length) setScenes(d.scenes);
    }).catch(() => {});
    api.fetchSchedules(hubUrl).then((d) => {
      if (d && Array.isArray(d.schedules)) setSchedules(d.schedules);
    }).catch(() => {});
    const id = setInterval(() => refresh(false), pollMs);
    return () => clearInterval(id);
  }, [refresh, pollMs, hubUrl]);

  const sendCommand = useCallback(
    async (mac, action, params = {}) => {
      const res = await api.sendDeviceCommand(hubUrl, mac, action, params);
      if (action === "hatch_read" && res.ok && res.state) {
        setHatchStates((prev) => ({ ...prev, [mac.toUpperCase()]: res.state }));
      }
      if (action === "silabs_light_read" && res.ok && res.state) {
        setLightStates((prev) => ({ ...prev, [mac.toUpperCase()]: res.state }));
      }
      if (
        action === "silabs_light_xmas_start" ||
        action === "silabs_light_xmas_stop" ||
        action === "silabs_light_scene_start" ||
        action === "silabs_light_scene_stop" ||
        action === "silabs_light_warm_white" ||
        action === "silabs_light_off" ||
        action.startsWith("powerview_")
      ) {
        refresh(false);
      }
      return res;
    },
    [hubUrl, refresh]
  );

  const savePowerViewKey = useCallback(
    async (homeKey) => {
      try {
        const res = await api.updateShadesConfig(hubUrl, homeKey);
        showToast(
          res.powerview && res.powerview.configured
            ? `🔑 PowerView HomeKey saved (${res.powerview.masked_key}). Shades unlocked!`
            : "PowerView HomeKey cleared."
        );
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`HomeKey error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, showToast]
  );

  const allShadesCommand = useCallback(
    async (action, extra = {}) => {
      const labelMap = {
        powerview_open: "▲ Opening all shades",
        powerview_close: "▼ Closing all shades",
        powerview_stop: "⏹ Stopping all shades",
        powerview_position: `🪟 Setting all shades to ${extra.position ?? 50}%`,
        powerview_tilt: `🪟 Tilting all shades to ${extra.tilt ?? 50}%`,
      };
      showToast(`${labelMap[action] || action}...`);
      try {
        const res = await api.runAllShadesCommand(hubUrl, { action, ...extra });
        showToast(
          res.ok
            ? `🪟 Shades: ${res.ok_count ?? 0}/${res.total ?? 0} responded.`
            : `Shades partial/failed (${res.ok_count ?? 0}/${res.total ?? 0}): ${res.error || "check HomeKey"}`
        );
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`Shades error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, showToast]
  );

  const allFancyLinkScene = useCallback(
    async (sceneId, extra = {}) => {
      const mode = extra.sync_mode || syncMode;
      const labelMap = {
        warm_white: "☀️ Warm White (2700K)",
        off: "🌙 All Off",
        stop: "⏹ Stop Light Shows",
      };
      const scObj = scenes.find((s) => s.id === sceneId);
      const nice = scObj ? `${scObj.emoji} ${scObj.name}` : labelMap[sceneId] || sceneId;
      showToast(`Applying ${nice} to all FancyLink lights...`);
      try {
        const res = await api.runAllLightsScene(hubUrl, {
          scene: sceneId,
          sync_mode: mode,
          ...extra,
        });
        const suffix =
          sceneId === "warm_white" || sceneId === "stop" || sceneId === "off"
            ? " (BLE released for Alexa)"
            : ` (${mode === "mirror" ? "mirror sync" : "alternating"})`;
        showToast(`${nice}: ${res.ok_count ?? 0}/${res.total ?? 0} lights updated${suffix}.`);
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`Scene error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, scenes, showToast, syncMode]
  );

  const allFancyLinkWarmWhite = useCallback(
    () => allFancyLinkScene("warm_white", { kelvin: 2700, brightness: 100 }),
    [allFancyLinkScene]
  );

  const allFancyLinkXmas = useCallback(
    () => allFancyLinkScene("xmas"),
    [allFancyLinkScene]
  );

  const flashNotify = useCallback(
    async (opts = { color: "cyan", count: 2, mac: "all" }) => {
      showToast(`⚡ Flashing notification (${opts.color || "cyan"})...`);
      try {
        const res = await api.sendNotifyFlash(hubUrl, opts);
        showToast(
          res.ok
            ? `⚡ Flash alert delivered (${res.ok_count}/${res.total} lights).`
            : `Flash alert partial/failed (${res.ok_count || 0}/${res.total || 0}).`
        );
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`Flash error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, showToast]
  );

  const toggleSchedule = useCallback(
    async (id, enabled) => {
      try {
        const res = await api.updateSchedules(hubUrl, { id, enabled });
        if (res && Array.isArray(res.schedules)) {
          setSchedules(res.schedules);
        }
        showToast(`Schedule ${enabled ? "enabled" : "disabled"}.`);
        return res;
      } catch (e) {
        showToast(`Schedule update failed: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, showToast]
  );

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

  const permitZigbeeJoin = useCallback(
    async (seconds = 120) => {
      try {
        const res = await api.zigbeePermitJoin(hubUrl, seconds);
        showToast(
          res.ok
            ? seconds > 0
              ? `📡 Zigbee pairing open for ${seconds}s — power-cycle bulb 5× ON/OFF to pair.`
              : "Zigbee pairing closed."
            : `Zigbee pairing error: ${res.error || "unknown"}`
        );
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`Zigbee error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, showToast]
  );

  const removeZigbeeDevice = useCallback(
    async (ieee) => {
      try {
        const res = await api.zigbeeRemoveDevice(hubUrl, ieee);
        showToast(res.ok ? `Removed Zigbee device ${ieee}.` : `Remove failed: ${res.error || "unknown"}`);
        await refresh(false);
        return res;
      } catch (e) {
        showToast(`Remove error: ${e.message}`);
        return { ok: false, error: e.message };
      }
    },
    [hubUrl, refresh, showToast]
  );

  const value = {
    hubUrl,
    setHubUrl,
    pollMs,
    setPollMs,
    stats,
    zigbee: (stats && stats.zigbee) || null,
    powerview: (stats && stats.powerview) || null,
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
    lightStates,
    scenes,
    schedules,
    syncMode,
    toggleSyncMode,
    sendCommand,
    allFancyLinkScene,
    allFancyLinkWarmWhite,
    allFancyLinkXmas,
    flashNotify,
    toggleSchedule,
    permitZigbeeJoin,
    removeZigbeeDevice,
    savePowerViewKey,
    allShadesCommand,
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
