import AsyncStorage from "@react-native-async-storage/async-storage";

async function req(baseUrl, path, options = {}) {
  const cleanBase = (baseUrl || "").replace(/\/+$/, "");
  const url = `${cleanBase}${path}`;
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { ok: res.ok, raw: text };
  }
  if (!res.ok) {
    throw new Error(data.error || `${res.status} ${res.statusText}`);
  }
  return data;
}

export async function fetchStats(baseUrl) {
  try {
    const data = await req(baseUrl, "/api/stats");
    AsyncStorage.setItem("bt_radar_stats_cache", JSON.stringify(data)).catch(() => {});
    return data;
  } catch (e) {
    const cached = await AsyncStorage.getItem("bt_radar_stats_cache").catch(() => null);
    if (cached) return { ...JSON.parse(cached), _cached: true };
    throw e;
  }
}

export async function fetchDevices(baseUrl, limit = 500) {
  try {
    const data = await req(baseUrl, `/api/devices?limit=${limit}`);
    AsyncStorage.setItem("bt_radar_devices_cache", JSON.stringify(data)).catch(() => {});
    return data;
  } catch (e) {
    const cached = await AsyncStorage.getItem("bt_radar_devices_cache").catch(() => null);
    if (cached) return JSON.parse(cached);
    throw e;
  }
}

export const fetchDeviceDetail = (baseUrl, mac) =>
  req(baseUrl, `/api/device/${encodeURIComponent(mac)}`);

export const updateDeviceMeta = (baseUrl, mac, meta) =>
  req(baseUrl, `/api/device/${encodeURIComponent(mac)}/meta`, {
    method: "POST",
    body: JSON.stringify(meta),
  });

export const probeDevice = (baseUrl, mac) =>
  req(baseUrl, `/api/probe/${encodeURIComponent(mac)}`, {
    method: "POST",
    body: JSON.stringify({}),
  });

export const probeBatch = (baseUrl, limit = 6) =>
  req(baseUrl, "/api/probe-batch", {
    method: "POST",
    body: JSON.stringify({ limit }),
  });

export const sendDeviceCommand = (baseUrl, mac, action, params = {}) =>
  req(baseUrl, `/api/command/${encodeURIComponent(mac)}`, {
    method: "POST",
    body: JSON.stringify({ action, ...params }),
  });

export const gattRead = (baseUrl, mac, uuid) =>
  req(baseUrl, `/api/gatt/${encodeURIComponent(mac)}/read`, {
    method: "POST",
    body: JSON.stringify({ uuid }),
  });

export const gattWrite = (baseUrl, mac, uuid, hex, response = false) =>
  req(baseUrl, `/api/gatt/${encodeURIComponent(mac)}/write`, {
    method: "POST",
    body: JSON.stringify({ uuid, hex, response }),
  });

export const fetchScenes = (baseUrl) => req(baseUrl, "/api/scenes");

export const runAllLightsScene = (baseUrl, body) =>
  req(baseUrl, "/api/scene/all", {
    method: "POST",
    body: JSON.stringify(body),
  });

export const sendNotifyFlash = (baseUrl, body = {}) =>
  req(baseUrl, "/api/notify", {
    method: "POST",
    body: JSON.stringify(body),
  });

export const fetchSchedules = (baseUrl) => req(baseUrl, "/api/schedules");

export const updateSchedules = (baseUrl, body) =>
  req(baseUrl, "/api/schedules", {
    method: "POST",
    body: JSON.stringify(body),
  });

export const fetchZigbeeStatus = (baseUrl) => req(baseUrl, "/api/zigbee/status");

export const zigbeePermitJoin = (baseUrl, seconds = 120) =>
  req(baseUrl, "/api/zigbee/permit-join", {
    method: "POST",
    body: JSON.stringify({ seconds }),
  });

export const zigbeeRemoveDevice = (baseUrl, ieee) =>
  req(baseUrl, "/api/zigbee/remove", {
    method: "POST",
    body: JSON.stringify({ ieee }),
  });

export const fetchShadesConfig = (baseUrl) => req(baseUrl, "/api/shades/config");

export const updateShadesConfig = (baseUrl, home_key) =>
  req(baseUrl, "/api/shades/config", {
    method: "POST",
    body: JSON.stringify({ home_key }),
  });

export const runAllShadesCommand = (baseUrl, body) =>
  req(baseUrl, "/api/shades/all", {
    method: "POST",
    body: JSON.stringify(body),
  });
