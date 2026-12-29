import React, { useState } from "react";
import { View, Text, TouchableOpacity, StyleSheet, ActivityIndicator } from "react-native";
import { COLORS, HATCH_SOUNDS, LIGHT_SWATCHES } from "../theme";
import { useRadar } from "../context/RadarContext";
import ScenePicker from "./ScenePicker";

export default function DeviceControls({ device, compact = false }) {
  const { sendCommand, hatchStates, lightStates, scenes, powerview, showToast } = useRadar();
  const [busy, setBusy] = useState("");
  const [lastOut, setLastOut] = useState(null);
  const [hatchBri, setHatchBri] = useState(40);
  const [hatchColor, setHatchColor] = useState("#ff9944");

  if (!device) return null;
  const profile = device.controllable_profile || "";
  const mac = device.mac;
  if (!profile || profile === "gatt_writable") return null;

  const run = async (action, params = {}, label = action) => {
    setBusy(action);
    try {
      const res = await sendCommand(mac, action, params);
      setLastOut(res);
      if (!res.ok) {
        showToast(`${label} failed: ${res.error || "Unknown error"}`);
      }
    } catch (e) {
      const err = { ok: false, error: e.message || String(e) };
      setLastOut(err);
      showToast(`${label} error: ${err.error}`);
    } finally {
      setBusy("");
    }
  };

  const renderBtn = (label, onPress, variant = "secondary", key = label) => {
    const isBusy = busy === key;
    const vStyle =
      variant === "warm"
        ? styles.btnWarm
        : variant === "emerald"
        ? styles.btnEmerald
        : variant === "primary"
        ? styles.btnPrimary
        : variant === "danger"
        ? styles.btnDanger
        : styles.btnSecondary;
    const tStyle =
      variant === "warm" || variant === "primary"
        ? styles.btnTextDark
        : variant === "emerald"
        ? styles.btnTextEmerald
        : variant === "danger"
        ? styles.btnTextDanger
        : styles.btnTextLight;

    return (
      <TouchableOpacity
        key={key}
        style={[styles.btn, vStyle, busy && styles.btnDisabled]}
        disabled={!!busy}
        onPress={onPress}
        activeOpacity={0.75}
      >
        {isBusy ? (
          <ActivityIndicator size="small" color={tStyle.color} />
        ) : (
          <Text style={[styles.btnText, tStyle]}>{label}</Text>
        )}
      </TouchableOpacity>
    );
  };

  if (profile === "silabs_light") {
    const eff = device.active_effect;
    const activeSceneId = (eff && (eff.scene || eff.effect)) || "";
    const lState = lightStates[mac.toUpperCase()];
    const activeEmoji = (eff && eff.emoji) || "✨";
    const activeName = (eff && eff.scene_name) || activeSceneId || "";
    const activeHex = (eff && eff.current_hex) || COLORS.green;

    return (
      <View style={styles.wrap}>
        {activeSceneId ? (
          <View style={styles.xmasBanner}>
            <View style={[styles.swatchDot, { backgroundColor: activeHex }]} />
            <Text style={styles.xmasBannerText}>
              {activeEmoji} {activeName} ACTIVE · {eff.current_color || "Starting..."}
              {eff.current_brightness != null ? ` · ${eff.current_brightness}%` : ""} · steps: {eff.steps || 0}{" "}
              {eff.connected ? "(connected)" : "(connecting...)"}
            </Text>
          </View>
        ) : null}

        {lState ? (
          <View style={styles.hatchStatus}>
            <View style={[styles.swatchDot, { backgroundColor: lState.color_hex || COLORS.amber }]} />
            <Text style={styles.hatchStatusText}>
              Live: {(lState.power || "?").toUpperCase()} · {lState.brightness_pct ?? 0}% ·{" "}
              {lState.mode === "ct" && lState.kelvin ? `${lState.kelvin}K` : lState.color_hex || lState.mode}
            </Text>
          </View>
        ) : null}

        <View style={styles.row}>
          {renderBtn(
            "☀️ Warm White",
            () => run("silabs_light_warm_white", { kelvin: 2700, brightness: 100 }, "Warm White"),
            "warm",
            "silabs_light_warm_white"
          )}
          {renderBtn("On", () => run("silabs_light_on", {}, "Light On"), "emerald", "silabs_light_on")}
          {renderBtn("Off", () => run("silabs_light_off", {}, "Light Off"), "secondary", "silabs_light_off")}
          {activeSceneId
            ? renderBtn("⏹ Stop Show", () => run("silabs_light_scene_stop", {}, "Stop Show"), "danger", "silabs_light_scene_stop")
            : renderBtn("⚡ Flash", () => run("silabs_light_flash", { color: "cyan", count: 2 }, "Flash"), "primary", "silabs_light_flash")}
          {renderBtn("Read", () => run("silabs_light_read", {}, "Read State"), "secondary", "silabs_light_read")}
        </View>

        <ScenePicker
          scenes={scenes}
          activeSceneId={activeSceneId}
          busyKey={busy}
          compact={true}
          onSelectScene={(sc) =>
            run(
              "silabs_light_scene_start",
              {
                scene: sc.id,
                ...(sc.default_duration_min ? { duration_min: sc.default_duration_min } : {}),
              },
              sc.name
            )
          }
        />

        <Text style={styles.miniLabel}>COLOR &amp; WHITE PRESETS</Text>
        <View style={styles.swatchRow}>
          {LIGHT_SWATCHES.map((sw) => (
            <TouchableOpacity
              key={sw.name}
              style={[styles.swatchChip, busy && styles.btnDisabled]}
              disabled={!!busy}
              onPress={() => {
                if (sw.mode === "warm_white") {
                  run("silabs_light_warm_white", { kelvin: sw.kelvin, brightness: 100 }, sw.name);
                } else if (sw.mode === "temp") {
                  run("silabs_light_temp", { kelvin: sw.kelvin }, sw.name);
                } else {
                  run("silabs_light_color", { color: sw.hex }, sw.name);
                }
              }}
            >
              <View style={[styles.swatchDot, { backgroundColor: sw.hex }]} />
              <Text style={styles.swatchLabel}>{sw.name}</Text>
            </TouchableOpacity>
          ))}
        </View>

        <Text style={styles.miniLabel}>BRIGHTNESS &amp; SLEEP TIMER</Text>
        <View style={styles.row}>
          {[25, 50, 75, 100].map((pct) =>
            renderBtn(
              `${pct}%`,
              () => run("silabs_light_brightness", { brightness: pct }, `Brightness ${pct}%`),
              "secondary",
              `bri_${pct}`
            )
          )}
          {renderBtn(
            "🌙 15m",
            () => run("silabs_light_scene_start", { scene: "sleep_fade", duration_min: 15 }, "Sleep 15m"),
            "secondary",
            "sleep_15"
          )}
          {renderBtn(
            "🌙 30m",
            () => run("silabs_light_scene_start", { scene: "sleep_fade", duration_min: 30 }, "Sleep 30m"),
            "secondary",
            "sleep_30"
          )}
        </View>

        {!compact && (
          <Text style={styles.alexaNote}>
            Silabs DMP (BLE + Zigbee/Alexa): Warm White, Off, or Stop Show releases BLE cleanly so Alexa voice control works without conflict.
          </Text>
        )}

        {lastOut && (
          <View style={styles.outBox}>
            <Text style={[styles.outText, { color: lastOut.ok ? COLORS.greenText : COLORS.redText }]}>
              {lastOut.ok
                ? `OK · ${lastOut.action}${lastOut.routed_node ? ` via ${lastOut.routed_node}` : ""}`
                : `Error: ${lastOut.error || "failed"}`}
            </Text>
          </View>
        )}
      </View>
    );
  }

  if (profile === "hatch") {
    const hState = hatchStates[mac.toUpperCase()];
    return (
      <View style={styles.wrap}>
        {hState && (
          <View style={styles.hatchStatus}>
            <View style={[styles.swatchDot, { backgroundColor: hState.color_hex || COLORS.amber }]} />
            <Text style={styles.hatchStatusText}>
              Power: {(hState.power || "?").toUpperCase()} · {hState.sound || "None"} ({hState.volume_pct ?? 0}%) · Nightlight {hState.brightness_pct ?? 0}%
            </Text>
          </View>
        )}

        <View style={styles.row}>
          {renderBtn("Read State", () => run("hatch_read", {}, "Hatch Read"), "primary", "hatch_read")}
          {renderBtn("Turn On", () => run("hatch_on", {}, "Hatch On"), "emerald", "hatch_on")}
          {renderBtn("Turn Off", () => run("hatch_off", {}, "Hatch Off"), "secondary", "hatch_off")}
        </View>

        <Text style={styles.miniLabel}>NIGHTLIGHT COLOR &amp; BRIGHTNESS ({hatchBri}%)</Text>
        <View style={styles.swatchRow}>
          {[
            { name: "Warm Amber", hex: "#ff9944" },
            { name: "Soft Red", hex: "#ff2a2f" },
            { name: "Warm White", hex: "#ffd9a8" },
            { name: "Ocean", hex: "#2299ff" },
            { name: "Lavender", hex: "#a855f7" },
          ].map((c) => (
            <TouchableOpacity
              key={c.name}
              style={[styles.swatchChip, hatchColor === c.hex && styles.swatchActive]}
              disabled={!!busy}
              onPress={() => {
                setHatchColor(c.hex);
                run("hatch_color", { color: c.hex, brightness: hatchBri }, `Nightlight ${c.name}`);
              }}
            >
              <View style={[styles.swatchDot, { backgroundColor: c.hex }]} />
              <Text style={styles.swatchLabel}>{c.name}</Text>
            </TouchableOpacity>
          ))}
        </View>
        <View style={styles.row}>
          {[0, 20, 40, 70, 100].map((pct) =>
            renderBtn(
              `Bri ${pct}%`,
              () => {
                setHatchBri(pct);
                run("hatch_color", { color: hatchColor, brightness: pct }, `Hatch Bri ${pct}%`);
              },
              "secondary",
              `hbri_${pct}`
            )
          )}
        </View>

        <Text style={styles.miniLabel}>SOUND TRACK</Text>
        <View style={styles.swatchRow}>
          {HATCH_SOUNDS.slice(0, compact ? 6 : 12).map((s) =>
            renderBtn(
              s.label,
              () => run("hatch_sound", { sound: s.id }, `Sound ${s.label}`),
              "secondary",
              `hsnd_${s.id}`
            )
          )}
        </View>

        <Text style={styles.miniLabel}>VOLUME</Text>
        <View style={styles.row}>
          {[15, 25, 40, 60, 80].map((v) =>
            renderBtn(
              `${v}%`,
              () => run("hatch_volume", { volume: v }, `Volume ${v}%`),
              "secondary",
              `hvol_${v}`
            )
          )}
        </View>

        {lastOut && (
          <View style={styles.outBox}>
            <Text style={[styles.outText, { color: lastOut.ok ? COLORS.greenText : COLORS.redText }]}>
              {lastOut.ok
                ? `OK · ${lastOut.action}${lastOut.routed_node ? ` via ${lastOut.routed_node}` : ""}`
                : `Error: ${lastOut.error || "failed"}`}
            </Text>
          </View>
        )}
      </View>
    );
  }

  if (profile === "switchbot") {
    return (
      <View style={styles.wrap}>
        <View style={styles.row}>
          {renderBtn("Press", () => run("switchbot_press", {}, "SwitchBot Press"), "emerald", "switchbot_press")}
          {renderBtn("Turn On", () => run("switchbot_on", {}, "SwitchBot On"), "primary", "switchbot_on")}
          {renderBtn("Turn Off", () => run("switchbot_off", {}, "SwitchBot Off"), "secondary", "switchbot_off")}
        </View>
        {lastOut && (
          <View style={styles.outBox}>
            <Text style={[styles.outText, { color: lastOut.ok ? COLORS.greenText : COLORS.redText }]}>
              {lastOut.ok
                ? `OK · ${lastOut.action}${lastOut.routed_node ? ` via ${lastOut.routed_node}` : ""}`
                : `Error: ${lastOut.error || "failed"}`}
            </Text>
          </View>
        )}
      </View>
    );
  }

  if (profile === "govee") {
    return (
      <View style={styles.wrap}>
        <View style={styles.row}>
          {renderBtn("Turn On", () => run("govee_on", {}, "Govee On"), "emerald", "govee_on")}
          {renderBtn("Turn Off", () => run("govee_off", {}, "Govee Off"), "secondary", "govee_off")}
          {renderBtn("Warm", () => run("govee_color", { color: "#ffd4a3" }, "Govee Warm"), "warm", "govee_warm")}
          {renderBtn("Blue", () => run("govee_color", { color: "#38bdf8" }, "Govee Blue"), "primary", "govee_blue")}
        </View>
        <View style={styles.row}>
          {[25, 50, 75, 100].map((pct) =>
            renderBtn(`${pct}%`, () => run("govee_brightness", { brightness: pct }, `Govee ${pct}%`), "secondary", `gb_${pct}`)
          )}
        </View>
        {lastOut && (
          <View style={styles.outBox}>
            <Text style={[styles.outText, { color: lastOut.ok ? COLORS.greenText : COLORS.redText }]}>
              {lastOut.ok ? `OK · ${lastOut.action}` : `Error: ${lastOut.error || "failed"}`}
            </Text>
          </View>
        )}
      </View>
    );
  }

  if (profile === "powerview_shade") {
    const sh = (device.details && device.details.shade) || {};
    const pos = sh.position_pct != null ? Math.round(sh.position_pct) : null;
    const tilt = sh.tilt_pct != null ? Math.round(sh.tilt_pct) : null;
    const bat =
      sh.battery_pct != null
        ? sh.battery_pct
        : device.details && device.details.probe && device.details.probe.battery_pct != null
        ? device.details.probe.battery_pct
        : null;
    const encrypted = sh.encrypted !== false;
    const keyReady = !encrypted || Boolean(powerview && powerview.configured);
    const statusLabel = sh.is_opening
      ? `▲ OPENING (${pos ?? "--"}%)`
      : sh.is_closing
      ? `▼ CLOSING (${pos ?? "--"}%)`
      : pos === null
      ? "WAITING FOR TELEMETRY"
      : pos <= 1
      ? "CLOSED (0%)"
      : pos >= 99
      ? "OPEN (100%)"
      : `${pos}% OPEN`;

    return (
      <View style={styles.wrap}>
        <View style={styles.shadeStatusCard}>
          <View style={styles.shadeStatusTop}>
            <Text style={styles.shadeStatusMain}>{statusLabel}</Text>
            <Text style={styles.shadeStatusRight}>
              {tilt !== null && sh.has_tilt !== false ? `Tilt ${tilt}% · ` : ""}
              {bat !== null ? `🔋 ${bat}%${sh.battery_charging ? " ⚡" : ""}` : ""}
              {sh.reset_clock ? " · 🕒 Clock Reset" : ""}
            </Text>
          </View>
          <View style={styles.posTrack}>
            <View
              style={[
                styles.posFill,
                {
                  width: `${Math.max(3, Math.min(100, pos ?? 0))}%`,
                  backgroundColor: pos != null && pos > 1 ? COLORS.accent : COLORS.dim,
                },
              ]}
            />
          </View>
        </View>

        {!keyReady ? (
          <Text style={styles.keyNotice}>
            🔒 Encrypted shade (Home {sh.home_id_hex || "0xa126"}) — enter your 32-hex PowerView HomeKey in the Shades header to enable motor movement.
          </Text>
        ) : null}

        <View style={styles.row}>
          {renderBtn("▲ Open", () => run("powerview_open", {}, "Open Shade"), "warm", "powerview_open")}
          {renderBtn("⏹ Stop", () => run("powerview_stop", {}, "Stop Shade"), "danger", "powerview_stop")}
          {renderBtn("▼ Close", () => run("powerview_close", {}, "Close Shade"), "secondary", "powerview_close")}
          {renderBtn("🔔 Beep", () => run("powerview_identify", { beeps: 3 }, "Identify Shade"), "primary", "powerview_identify")}
        </View>

        <Text style={styles.miniLabel}>LIFT POSITION PRESETS</Text>
        <View style={styles.row}>
          {[0, 25, 50, 75, 100].map((pct) =>
            renderBtn(
              pct === 0 ? "0%" : pct === 100 ? "100%" : `${pct}%`,
              () => run("powerview_position", { position: pct }, `Position ${pct}%`),
              pos !== null && Math.abs(pos - pct) <= 3 ? "emerald" : "secondary",
              `pv_pos_${pct}`
            )
          )}
          {renderBtn(
            "🐢 Quiet 50%",
            () => run("powerview_position", { position: 50, velocity: 15 }, "Quiet 50%"),
            "secondary",
            "pv_quiet_50"
          )}
        </View>

        {sh.has_tilt !== false ? (
          <>
            <Text style={styles.miniLabel}>VANE TILT</Text>
            <View style={styles.row}>
              {[
                { label: "Closed 0%", val: 0 },
                { label: "25%", val: 25 },
                { label: "Open Vanes 50%", val: 50 },
                { label: "75%", val: 75 },
                { label: "100%", val: 100 },
              ].map((t) =>
                renderBtn(
                  t.label,
                  () => run("powerview_tilt", { tilt: t.val }, `Tilt ${t.val}%`),
                  tilt !== null && Math.abs(tilt - t.val) <= 3 ? "emerald" : "secondary",
                  `pv_tilt_${t.val}`
                )
              )}
            </View>
          </>
        ) : null}

        {sh.reset_clock && keyReady ? (
          <View style={styles.row}>
            {renderBtn(
              "🕒 Sync Shade Clock",
              () => run("powerview_sync_clock", {}, "Sync Clock"),
              "secondary",
              "powerview_sync_clock"
            )}
          </View>
        ) : null}

        {lastOut && (
          <View style={styles.outBox}>
            <Text style={[styles.outText, { color: lastOut.ok ? COLORS.greenText : COLORS.redText }]}>
              {lastOut.ok
                ? `OK · ${lastOut.action}${lastOut.routed_node ? ` via ${lastOut.routed_node}` : ""}`
                : `Error: ${lastOut.error || "failed"}`}
            </Text>
          </View>
        )}
      </View>
    );
  }

  if (profile === "immediate_alert") {
    return (
      <View style={styles.wrap}>
        <View style={styles.row}>
          {renderBtn("Beep High", () => run("alert_high", {}, "Alert High"), "emerald", "alert_high")}
          {renderBtn("Beep Mild", () => run("alert_mild", {}, "Alert Mild"), "primary", "alert_mild")}
          {renderBtn("Stop Alert", () => run("alert_off", {}, "Alert Off"), "secondary", "alert_off")}
        </View>
      </View>
    );
  }

  return null;
}

const styles = StyleSheet.create({
  wrap: { gap: 10 },
  row: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  swatchRow: { flexDirection: "row", flexWrap: "wrap", gap: 7 },
  miniLabel: {
    fontSize: 11,
    fontWeight: "700",
    color: COLORS.muted,
    letterSpacing: 0.6,
    marginTop: 2,
  },
  btn: {
    minHeight: 40,
    paddingHorizontal: 13,
    paddingVertical: 9,
    borderRadius: 10,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  btnDisabled: { opacity: 0.55 },
  btnWarm: { backgroundColor: COLORS.amber, borderColor: COLORS.amber },
  btnPrimary: { backgroundColor: COLORS.accent, borderColor: COLORS.accent },
  btnEmerald: { backgroundColor: COLORS.greenBg, borderColor: COLORS.greenBorder },
  btnDanger: { backgroundColor: COLORS.redBg, borderColor: COLORS.redBorder },
  btnSecondary: { backgroundColor: COLORS.panel2, borderColor: COLORS.border },
  btnText: { fontSize: 13, fontWeight: "700" },
  btnTextDark: { color: "#0b1020" },
  btnTextEmerald: { color: COLORS.greenText },
  btnTextDanger: { color: COLORS.redText },
  btnTextLight: { color: COLORS.text },
  swatchChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 8,
    borderRadius: 999,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  swatchActive: { borderColor: COLORS.accent },
  swatchDot: {
    width: 12,
    height: 12,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: "rgba(255,255,255,0.35)",
  },
  swatchLabel: { fontSize: 12, color: COLORS.text, fontWeight: "600" },
  xmasBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    backgroundColor: COLORS.greenBg,
    borderColor: COLORS.greenBorder,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  xmasBannerText: { color: COLORS.greenText, fontSize: 12.5, fontWeight: "600", flex: 1 },
  hatchStatus: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    backgroundColor: COLORS.panelDeep,
    borderColor: COLORS.border,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  hatchStatusText: { color: COLORS.text, fontSize: 12.5, flex: 1 },
  alexaNote: { fontSize: 11.5, color: COLORS.muted, lineHeight: 16 },
  shadeStatusCard: {
    backgroundColor: COLORS.panelDeep,
    borderColor: COLORS.border,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
    gap: 7,
  },
  shadeStatusTop: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    flexWrap: "wrap",
    gap: 6,
  },
  shadeStatusMain: { color: COLORS.text, fontSize: 12.5, fontWeight: "800" },
  shadeStatusRight: { color: COLORS.muted, fontSize: 12, fontWeight: "600" },
  posTrack: {
    height: 7,
    borderRadius: 999,
    backgroundColor: "rgba(37, 51, 88, 0.7)",
    overflow: "hidden",
  },
  posFill: {
    height: "100%",
    borderRadius: 999,
  },
  keyNotice: {
    fontSize: 11.5,
    color: COLORS.amberText,
    backgroundColor: COLORS.amberBg,
    borderColor: COLORS.amberBorder,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 7,
    lineHeight: 16,
  },
  outBox: {
    backgroundColor: COLORS.panelDeep,
    borderColor: COLORS.border,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 7,
  },
  outText: { fontSize: 12, fontFamily: "monospace" },
});
