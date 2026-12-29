export const COLORS = {
  bg: "#0b1020",
  panel: "#131b31",
  panel2: "#192340",
  panelDeep: "#080d1a",
  border: "#253358",
  text: "#e6edf7",
  muted: "#94a3b8",
  dim: "#64748b",
  accent: "#38bdf8",
  accentBg: "rgba(56, 189, 248, 0.14)",
  accentBorder: "rgba(56, 189, 248, 0.35)",
  green: "#22c55e",
  greenText: "#86efac",
  greenBg: "rgba(34, 197, 94, 0.15)",
  greenBorder: "rgba(34, 197, 94, 0.4)",
  amber: "#f59e0b",
  amberText: "#fde68a",
  amberBg: "rgba(245, 158, 11, 0.18)",
  amberBorder: "rgba(245, 158, 11, 0.45)",
  red: "#ef4444",
  redText: "#fca5a5",
  redBg: "rgba(239, 68, 68, 0.15)",
  redBorder: "rgba(239, 68, 68, 0.4)",
  purple: "#a78bfa",
  purpleBg: "rgba(167, 139, 250, 0.16)",
  purpleBorder: "rgba(167, 139, 250, 0.38)",
};

export function rssiColor(r) {
  if (r == null) return COLORS.dim;
  if (r >= -55) return COLORS.green;
  if (r >= -70) return COLORS.accent;
  if (r >= -84) return COLORS.amber;
  return COLORS.red;
}

export function rssiPct(r) {
  if (r == null) return 5;
  return Math.max(5, Math.min(100, Math.round((r + 100) * 1.65)));
}

export function fmtAge(ts) {
  if (!ts) return "--";
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function fmtTime(ts) {
  if (!ts) return "--";
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return "--";
  }
}

export function ctrlLabel(d) {
  const p = (d && d.controllable_profile) || "";
  if (p === "switchbot") return "SwitchBot";
  if (p === "govee") return "Govee Light";
  if (p === "silabs_light") return "FancyLink Light";
  if (p === "powerview_shade") return "PowerView Shade";
  if (p === "hatch") return "Hatch Rest";
  if (p === "immediate_alert") return "Beep Alert";
  if (p === "gatt_writable") return `GATT Writable (${d.writable_count || "?"})`;
  return "";
}

export function summarizeDetails(d) {
  const det = (d && d.details) || {};
  const parts = [];
  if (d.device_type) parts.push(d.device_type);
  if (det.shade) {
    const sh = det.shade;
    if (sh.position_pct !== undefined) {
      parts.push(
        sh.is_opening
          ? `Opening (${Math.round(sh.position_pct)}%)`
          : sh.is_closing
          ? `Closing (${Math.round(sh.position_pct)}%)`
          : `${Math.round(sh.position_pct)}% Open`
      );
    }
    if (sh.has_tilt && sh.tilt_pct !== undefined) parts.push(`Tilt ${sh.tilt_pct}%`);
    if (sh.battery_pct !== undefined) parts.push(`Bat ${sh.battery_pct}%`);
  }
  if (det.probe && det.probe.model && !parts.includes(det.probe.model)) {
    parts.push(det.probe.model);
  }
  if (det.probe && det.probe.firmware) parts.push(`FW ${det.probe.firmware}`);
  if (det.sensor) {
    const s = det.sensor;
    if (s.temp_f !== undefined) parts.push(`${s.temp_f}°F`);
    if (s.humidity_pct !== undefined) parts.push(`${s.humidity_pct}% RH`);
    if (s.battery_pct !== undefined) parts.push(`Bat ${s.battery_pct}%`);
  }
  if (det.probe && det.probe.battery_pct !== undefined) {
    parts.push(`Bat ${det.probe.battery_pct}%`);
  }
  if (det.tracker_state) parts.push(det.tracker_state);
  if (det.activity) parts.push(det.activity);
  if (det.cod && det.cod.description) parts.push(det.cod.description);
  if (!parts.length && det.services && det.services.length) {
    parts.push(det.services.slice(0, 3).join(", "));
  }
  return parts.join(" · ");
}

export const HATCH_SOUNDS = [
  { id: 0, label: "Off" },
  { id: 3, label: "Pink Noise" },
  { id: 5, label: "Ocean" },
  { id: 7, label: "Rain" },
  { id: 6, label: "Wind" },
  { id: 2, label: "Stream" },
  { id: 4, label: "Dryer" },
  { id: 9, label: "Birds" },
  { id: 10, label: "Crickets" },
  { id: 11, label: "Brahms" },
  { id: 13, label: "Twinkle" },
  { id: 14, label: "Rock-a-bye" },
];

export const LIGHT_SWATCHES = [
  { name: "Warm White", hex: "#ffd4a3", mode: "warm_white", kelvin: 2700 },
  { name: "Soft White", hex: "#ffe4c4", mode: "temp", kelvin: 3000 },
  { name: "Daylight", hex: "#f0f7ff", mode: "temp", kelvin: 5500 },
  { name: "Xmas Red", hex: "#ff1000", mode: "color" },
  { name: "Emerald", hex: "#00e640", mode: "color" },
  { name: "Gold", hex: "#ffaa00", mode: "color" },
  { name: "Ocean Blue", hex: "#1d6bff", mode: "color" },
  { name: "Violet", hex: "#9b30ff", mode: "color" },
];
