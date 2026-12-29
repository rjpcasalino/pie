import React, { useState } from "react";
import {
  View,
  Text,
  TextInput,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  RefreshControl,
  ActivityIndicator,
  useWindowDimensions,
} from "react-native";
import { COLORS, ctrlLabel, fmtAge, rssiColor } from "../theme";
import { useRadar } from "../context/RadarContext";
import DeviceControls from "../components/DeviceControls";
import ScenePicker from "../components/ScenePicker";

export default function ControlsScreen() {
  const { width } = useWindowDimensions();
  const isWide = width >= 880;
  const {
    devices,
    zigbee,
    powerview,
    scenes,
    schedules,
    syncMode,
    toggleSyncMode,
    isRefreshing,
    refresh,
    setSelectedMac,
    allFancyLinkScene,
    allFancyLinkWarmWhite,
    flashNotify,
    toggleSchedule,
    permitZigbeeJoin,
    removeZigbeeDevice,
    savePowerViewKey,
    allShadesCommand,
  } = useRadar();
  const [bulkBusy, setBulkBusy] = useState("");
  const [shadeBulkBusy, setShadeBulkBusy] = useState("");
  const [showKeyEditor, setShowKeyEditor] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [keySaving, setKeySaving] = useState(false);
  const [zbBusy, setZbBusy] = useState(false);

  const isShade = (d) =>
    d.controllable_profile === "powerview_shade" ||
    (d.vendor || "").includes("Hunter Douglas") ||
    (d.name || "").toUpperCase().startsWith("ARI:");

  const controllable = devices.filter(
    (d) => !d.hidden && d.controllable_profile && d.controllable_profile !== "gatt_writable" && !isShade(d)
  );
  // Deterministic order (pinned -> profile -> label/name -> MAC) so cards NEVER jump when RSSI fluctuates
  const rank = { silabs_light: 0, hatch: 1, switchbot: 2, govee: 3, immediate_alert: 4 };
  const stableKey = (d) => `${(d.label || d.name || "").toLowerCase()}\u0000${(d.mac || "").toUpperCase()}`;
  controllable.sort(
    (a, b) =>
      (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) ||
      (rank[a.controllable_profile] ?? 9) - (rank[b.controllable_profile] ?? 9) ||
      stableKey(a).localeCompare(stableKey(b))
  );

  const shades = devices
    .filter((d) => !d.hidden && isShade(d))
    .map((d) => (d.controllable_profile === "powerview_shade" ? d : { ...d, controllable_profile: "powerview_shade" }))
    .sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || stableKey(a).localeCompare(stableKey(b)));

  const activeAllScene = (() => {
    const running = controllable
      .filter((d) => d.controllable_profile === "silabs_light")
      .map((l) => l.active_effect && (l.active_effect.scene || l.active_effect.effect))
      .filter(Boolean);
    return running.length ? running[0] : "";
  })();

  const runBulk = async (mode, extra = {}) => {
    setBulkBusy(mode);
    try {
      if (mode === "warm") await allFancyLinkWarmWhite();
      else if (mode === "off") await allFancyLinkScene("off");
      else if (mode === "stop") await allFancyLinkScene("stop");
      else if (mode === "flash") await flashNotify({ color: "cyan", count: 2, mac: "all" });
      else if (mode.startsWith("scene_")) await allFancyLinkScene(mode.slice(6), extra);
    } finally {
      setBulkBusy("");
    }
  };

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl refreshing={isRefreshing} onRefresh={() => refresh(true)} tintColor={COLORS.accent} />
      }
    >
      <View style={styles.header}>
        <Text style={styles.title}>⚡ Smart Home Controls</Text>
        <Text style={styles.sub}>
          Direct local BLE &amp; Zigbee 3.0 control across all mesh nodes — no cloud required.
        </Text>
        <View style={styles.bulkRow}>
          <TouchableOpacity
            style={[styles.bulkBtn, styles.bulkWarm, !!bulkBusy && { opacity: 0.6 }]}
            disabled={!!bulkBusy}
            onPress={() => runBulk("warm")}
          >
            {bulkBusy === "warm" ? (
              <ActivityIndicator size="small" color="#0b1020" />
            ) : (
              <Text style={styles.bulkWarmText}>☀️ All Warm White</Text>
            )}
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.bulkBtn, styles.bulkFlash, !!bulkBusy && { opacity: 0.6 }]}
            disabled={!!bulkBusy}
            onPress={() => runBulk("flash")}
          >
            {bulkBusy === "flash" ? (
              <ActivityIndicator size="small" color={COLORS.text} />
            ) : (
              <Text style={styles.bulkSubText}>🔔 Flash Alert</Text>
            )}
          </TouchableOpacity>
          {activeAllScene ? (
            <TouchableOpacity
              style={[styles.bulkBtn, styles.bulkDanger, !!bulkBusy && { opacity: 0.6 }]}
              disabled={!!bulkBusy}
              onPress={() => runBulk("stop")}
            >
              {bulkBusy === "stop" ? (
                <ActivityIndicator size="small" color={COLORS.redText} />
              ) : (
                <Text style={styles.bulkDangerText}>⏹ Stop All Shows</Text>
              )}
            </TouchableOpacity>
          ) : null}
          <TouchableOpacity
            style={[styles.bulkBtn, styles.bulkOff, !!bulkBusy && { opacity: 0.6 }]}
            disabled={!!bulkBusy}
            onPress={() => runBulk("off")}
          >
            {bulkBusy === "off" ? (
              <ActivityIndicator size="small" color={COLORS.text} />
            ) : (
              <Text style={styles.bulkSubText}>🌙 All Off</Text>
            )}
          </TouchableOpacity>
        </View>
        <View style={styles.pickerDivider} />
        <ScenePicker
          scenes={scenes}
          activeSceneId={activeAllScene}
          busyKey={bulkBusy}
          syncMode={syncMode}
          onToggleSyncMode={toggleSyncMode}
          compact={false}
          onSelectScene={(sc) =>
            runBulk(
              `scene_${sc.id}`,
              sc.default_duration_min ? { duration_min: sc.default_duration_min } : {}
            )
          }
        />
      </View>

      {zigbee && zigbee.enabled ? (
        <View style={styles.shadesCard}>
          <View style={styles.schedRow}>
            <Text style={styles.secTitle}>
              🐝 ZIGBEE 3.0 COORDINATOR ({(zigbee.node || "bufflehead").toUpperCase()} · CH {zigbee.channel ?? 25})
            </Text>
            <Text style={[styles.schedBadge, zigbee.online ? styles.schedOn : styles.schedOff]}>
              {zigbee.online
                ? zigbee.permit_join_remaining > 0
                  ? `PAIRING ${zigbee.permit_join_remaining}s`
                  : `ONLINE · ${zigbee.device_count ?? 0} PAIRED`
                : "OFFLINE"}
            </Text>
          </View>
          <Text style={styles.shadesSub}>
            {zigbee.online
              ? "Click Pair, then power-cycle your Zigbee bulb 5× ON/OFF (1–2s apart) until it flashes. Paired bulbs appear in Smart Home Controls automatically."
              : `Coordinator initializing or offline${zigbee.error ? `: ${zigbee.error}` : ""}`}
          </Text>
          <View style={styles.bulkRow}>
            <TouchableOpacity
              style={[
                styles.bulkBtn,
                zigbee.permit_join_remaining > 0 ? styles.bulkDanger : styles.bulkWarm,
                (!zigbee.online || zbBusy) && { opacity: 0.6 },
              ]}
              disabled={!zigbee.online || zbBusy}
              onPress={async () => {
                setZbBusy(true);
                try {
                  await permitZigbeeJoin(zigbee.permit_join_remaining > 0 ? 0 : 120);
                } finally {
                  setZbBusy(false);
                }
              }}
            >
              {zbBusy ? (
                <ActivityIndicator size="small" color="#0b1020" />
              ) : (
                <Text style={zigbee.permit_join_remaining > 0 ? styles.bulkDangerText : styles.bulkWarmText}>
                  {zigbee.permit_join_remaining > 0
                    ? `⏹ Stop Pairing (${zigbee.permit_join_remaining}s)`
                    : "📡 Pair Zigbee Device (120s)"}
                </Text>
              )}
            </TouchableOpacity>
          </View>
        </View>
      ) : null}

      {controllable.length === 0 ? (
        <View style={styles.emptyCard}>
          <Text style={styles.emptyText}>
            No open-protocol controllable devices discovered yet. Wait a few seconds for the mesh scan or tap Auto-Identify in Devices.
          </Text>
        </View>
      ) : (
        <View style={[styles.grid, isWide && styles.gridWide]}>
          {controllable.map((d) => {
            const node = (d.active_effect && d.active_effect.node) || d.best_node || "bt";
            return (
              <View key={d.mac} style={[styles.devCard, isWide && styles.devCardWide]}>
                <TouchableOpacity style={styles.devHead} onPress={() => setSelectedMac(d.mac)}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.devTitle} numberOfLines={1}>
                      {d.label || d.name || d.device_type || d.mac}
                    </Text>
                    <Text style={styles.devMeta} numberOfLines={1}>
                      {d.transport === "Zigbee" ? "🐝 Zigbee" : `⚡ ${ctrlLabel(d)}`} · 📡 {node} ·{" "}
                      <Text style={{ color: rssiColor(d.rssi_last) }}>
                        {d.rssi_last != null ? `${d.rssi_last} dBm` : "--"}
                      </Text>{" "}
                      · {fmtAge(d.last_seen)}
                    </Text>
                    <Text style={styles.macText}>{d.mac}</Text>
                  </View>
                  <Text style={styles.detailsLink}>Details ›</Text>
                </TouchableOpacity>
                <DeviceControls device={d} />
              </View>
            );
          })}
        </View>
      )}

      {schedules.length > 0 ? (
        <View style={styles.shadesCard}>
          <Text style={styles.secTitle}>⏰ DAILY LIGHT SHOW SCHEDULES (LOCAL SEATTLE TIME)</Text>
          <Text style={styles.shadesSub}>
            Tap any schedule to enable or disable automatic daily scene transitions on bt.home.arpa.
          </Text>
          <View style={styles.shadesGrid}>
            {schedules.map((sc) => (
              <TouchableOpacity
                key={sc.id}
                style={[styles.shadeChip, sc.enabled && styles.schedActive]}
                onPress={() => toggleSchedule(sc.id, !sc.enabled)}
              >
                <View style={styles.schedRow}>
                  <Text style={styles.shadeName}>{sc.name}</Text>
                  <Text style={[styles.schedBadge, sc.enabled ? styles.schedOn : styles.schedOff]}>
                    {sc.enabled ? "ON" : "OFF"}
                  </Text>
                </View>
                <Text style={styles.shadeMeta}>
                  🕒 {sc.time} · scene: {sc.scene} · {sc.sync_mode || "complementary"}
                </Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>
      ) : null}

      {shades.length > 0 ? (
        <View style={styles.shadesSection}>
          <View style={styles.shadesHeaderCard}>
            <View style={styles.schedRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.title}>🪟 Hunter Douglas PowerView Shades ({shades.length})</Text>
                <Text style={styles.sub}>
                  Live position, vane tilt &amp; battery via passive BLE advertisements · Direct local GATT motor control.
                </Text>
              </View>
              <TouchableOpacity
                style={[
                  styles.keyBadgeBtn,
                  powerview && powerview.configured ? styles.schedOn : styles.keyBadgeWarn,
                ]}
                onPress={() => setShowKeyEditor((v) => !v)}
              >
                <Text
                  style={[
                    styles.keyBadgeText,
                    { color: powerview && powerview.configured ? COLORS.greenText : COLORS.amberText },
                  ]}
                >
                  {powerview && powerview.configured
                    ? `🔑 KEY ${powerview.masked_key}`
                    : "🔒 SET HOME KEY"}
                </Text>
              </TouchableOpacity>
            </View>

            {showKeyEditor || !(powerview && powerview.configured) ? (
              <View style={styles.keyEditorBox}>
                <Text style={styles.keyHelpText}>
                  {powerview && powerview.configured
                    ? `Active HomeKey: ${powerview.masked_key} (Home ${(powerview.home_ids && powerview.home_ids[0]) || "0xa126"}). Paste a new 32-hex key to replace, or save empty to clear.`
                    : `Shades belong to PowerView Home ${(powerview && powerview.home_ids && powerview.home_ids[0]) || "0xa126"}. Paste your 32-hex HomeKey (or \\xNN format) once to unlock Open / Close / Tilt across all ${shades.length} shades:`}
                </Text>
                <View style={styles.keyInputRow}>
                  <TextInput
                    style={styles.keyInput}
                    value={keyInput}
                    onChangeText={setKeyInput}
                    placeholder="0123456789abcdef0123456789abcdef"
                    placeholderTextColor={COLORS.dim}
                    autoCapitalize="none"
                    autoCorrect={false}
                  />
                  <TouchableOpacity
                    style={[styles.keySaveBtn, keySaving && { opacity: 0.6 }]}
                    disabled={keySaving}
                    onPress={async () => {
                      setKeySaving(true);
                      try {
                        const res = await savePowerViewKey(keyInput);
                        if (res && res.ok) {
                          setKeyInput("");
                          setShowKeyEditor(false);
                        }
                      } finally {
                        setKeySaving(false);
                      }
                    }}
                  >
                    {keySaving ? (
                      <ActivityIndicator size="small" color="#0b1020" />
                    ) : (
                      <Text style={styles.bulkWarmText}>Save Key</Text>
                    )}
                  </TouchableOpacity>
                </View>
              </View>
            ) : null}

            <View style={styles.bulkRow}>
              {[
                { key: "open", label: "▲ Open All Shades", action: "powerview_open", style: styles.bulkWarm, textStyle: styles.bulkWarmText },
                { key: "half", label: "🪟 All 50%", action: "powerview_position", extra: { position: 50 }, style: styles.bulkFlash, textStyle: styles.bulkSubText },
                { key: "stop", label: "⏹ Stop All", action: "powerview_stop", style: styles.bulkDanger, textStyle: styles.bulkDangerText },
                { key: "close", label: "▼ Close All Shades", action: "powerview_close", style: styles.bulkOff, textStyle: styles.bulkSubText },
              ].map((b) => (
                <TouchableOpacity
                  key={b.key}
                  style={[styles.bulkBtn, b.style, !!shadeBulkBusy && { opacity: 0.6 }]}
                  disabled={!!shadeBulkBusy}
                  onPress={async () => {
                    setShadeBulkBusy(b.key);
                    try {
                      await allShadesCommand(b.action, b.extra || {});
                    } finally {
                      setShadeBulkBusy("");
                    }
                  }}
                >
                  {shadeBulkBusy === b.key ? (
                    <ActivityIndicator size="small" color={b.textStyle.color} />
                  ) : (
                    <Text style={b.textStyle}>{b.label}</Text>
                  )}
                </TouchableOpacity>
              ))}
            </View>
          </View>

          <View style={[styles.grid, isWide && styles.gridWide]}>
            {shades.map((s) => {
              const sh = (s.details && s.details.shade) || {};
              const node = s.best_node || "rex";
              return (
                <View key={s.mac} style={[styles.devCard, isWide && styles.devCardWide]}>
                  <TouchableOpacity style={styles.devHead} onPress={() => setSelectedMac(s.mac)}>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.devTitle} numberOfLines={1}>
                        {s.label || s.name || s.mac}
                      </Text>
                      <Text style={styles.devMeta} numberOfLines={1}>
                        🪟 {sh.model_name || s.device_type || "PowerView Shade"} · 📡 {node} ·{" "}
                        <Text style={{ color: rssiColor(s.rssi_last) }}>
                          {s.rssi_last != null ? `${s.rssi_last} dBm` : "--"}
                        </Text>{" "}
                        · {fmtAge(s.last_seen)}
                      </Text>
                      <Text style={styles.macText}>
                        {s.mac}
                        {s.name && s.label ? ` · ${s.name}` : ""}
                      </Text>
                    </View>
                    <Text style={styles.detailsLink}>Rename / Details ›</Text>
                  </TouchableOpacity>
                  <DeviceControls device={s} />
                </View>
              );
            })}
          </View>
        </View>
      ) : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  content: {
    padding: 16,
    gap: 14,
    maxWidth: 1120,
    width: "100%",
    alignSelf: "center",
    paddingBottom: 28,
  },
  header: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 8,
  },
  title: { color: COLORS.text, fontSize: 20, fontWeight: "800" },
  sub: { color: COLORS.muted, fontSize: 13 },
  bulkRow: { flexDirection: "row", flexWrap: "wrap", gap: 10, marginTop: 4 },
  bulkBtn: {
    flex: 1,
    minWidth: 118,
    minHeight: 42,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 10,
    borderWidth: 1,
  },
  bulkWarm: { backgroundColor: COLORS.amber, borderColor: COLORS.amber },
  bulkWarmText: { color: "#0b1020", fontWeight: "800", fontSize: 13 },
  bulkFlash: { backgroundColor: COLORS.panel2, borderColor: COLORS.border },
  bulkOff: { backgroundColor: COLORS.panelDeep, borderColor: COLORS.border },
  bulkSubText: { color: COLORS.text, fontWeight: "700", fontSize: 13 },
  bulkDanger: { backgroundColor: COLORS.redBg, borderColor: COLORS.redBorder },
  bulkDangerText: { color: COLORS.redText, fontWeight: "800", fontSize: 13 },
  pickerDivider: { height: 1, backgroundColor: "rgba(37,51,88,0.65)", marginVertical: 4 },
  schedActive: { borderColor: COLORS.greenBorder, backgroundColor: COLORS.greenBg },
  schedRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8 },
  schedBadge: { fontSize: 11, fontWeight: "800", paddingHorizontal: 7, paddingVertical: 2, borderRadius: 6, overflow: "hidden" },
  schedOn: { color: COLORS.greenText, backgroundColor: "rgba(16,185,129,0.18)" },
  schedOff: { color: COLORS.dim, backgroundColor: "rgba(148,163,184,0.12)" },
  grid: { gap: 14 },
  gridWide: { flexDirection: "row", flexWrap: "wrap", alignItems: "flex-start" },
  devCard: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 12,
  },
  devCardWide: { width: "48.8%", flexGrow: 1 },
  devHead: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  devTitle: { color: COLORS.text, fontSize: 16, fontWeight: "800" },
  devMeta: { color: COLORS.muted, fontSize: 12.5, marginTop: 2 },
  macText: { color: COLORS.dim, fontSize: 11, fontFamily: "monospace", marginTop: 2 },
  detailsLink: { color: COLORS.accent, fontSize: 12.5, fontWeight: "700", paddingTop: 2 },
  emptyCard: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 14,
    padding: 20,
  },
  emptyText: { color: COLORS.muted, fontSize: 13.5, textAlign: "center", lineHeight: 20 },
  shadesCard: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 8,
  },
  secTitle: { color: COLORS.muted, fontSize: 11.5, fontWeight: "700", letterSpacing: 0.7 },
  shadesSub: { color: COLORS.dim, fontSize: 12 },
  shadesGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 4 },
  shadeChip: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 9,
    minWidth: 155,
    flexGrow: 1,
  },
  shadeName: { color: COLORS.text, fontWeight: "700", fontSize: 13.5 },
  shadeMeta: { color: COLORS.muted, fontSize: 11.5, marginTop: 2 },
  shadesSection: { gap: 14 },
  shadesHeaderCard: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 10,
  },
  keyBadgeBtn: {
    paddingHorizontal: 11,
    paddingVertical: 6,
    borderRadius: 9,
    borderWidth: 1,
  },
  keyBadgeWarn: {
    backgroundColor: COLORS.amberBg,
    borderColor: COLORS.amberBorder,
  },
  keyBadgeText: { fontSize: 11.5, fontWeight: "800" },
  keyEditorBox: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    padding: 12,
    gap: 8,
  },
  keyHelpText: { color: COLORS.muted, fontSize: 12, lineHeight: 17 },
  keyInputRow: { flexDirection: "row", flexWrap: "wrap", gap: 8, alignItems: "center" },
  keyInput: {
    flex: 1,
    minWidth: 220,
    minHeight: 40,
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 9,
    paddingHorizontal: 11,
    color: COLORS.text,
    fontFamily: "monospace",
    fontSize: 13,
  },
  keySaveBtn: {
    minHeight: 40,
    paddingHorizontal: 16,
    borderRadius: 9,
    backgroundColor: COLORS.amber,
    alignItems: "center",
    justifyContent: "center",
  },
});
