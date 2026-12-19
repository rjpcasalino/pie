import React, { useState } from "react";
import {
  View,
  Text,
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

export default function ControlsScreen() {
  const { width } = useWindowDimensions();
  const isWide = width >= 880;
  const {
    devices,
    isRefreshing,
    refresh,
    setSelectedMac,
    allFancyLinkWarmWhite,
    allFancyLinkXmas,
  } = useRadar();
  const [bulkBusy, setBulkBusy] = useState("");

  const controllable = devices.filter(
    (d) => !d.hidden && d.controllable_profile && d.controllable_profile !== "gatt_writable"
  );
  // Put FancyLink lights first, then Hatch, SwitchBot, Govee
  const rank = { silabs_light: 0, hatch: 1, switchbot: 2, govee: 3, immediate_alert: 4 };
  controllable.sort(
    (a, b) =>
      (rank[a.controllable_profile] ?? 9) - (rank[b.controllable_profile] ?? 9) ||
      (b.rssi_last ?? -120) - (a.rssi_last ?? -120)
  );

  const shades = devices.filter(
    (d) => !d.hidden && ((d.vendor || "").includes("Hunter Douglas") || (d.name || "").startsWith("ARI:"))
  );

  const runBulk = async (mode) => {
    setBulkBusy(mode);
    try {
      if (mode === "warm") await allFancyLinkWarmWhite();
      else await allFancyLinkXmas();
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
          Direct local BLE control across all mesh nodes — no cloud required.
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
              <Text style={styles.bulkWarmText}>☀️ All FancyLink Warm White</Text>
            )}
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.bulkBtn, styles.bulkXmas, !!bulkBusy && { opacity: 0.6 }]}
            disabled={!!bulkBusy}
            onPress={() => runBulk("xmas")}
          >
            {bulkBusy === "xmas" ? (
              <ActivityIndicator size="small" color={COLORS.greenText} />
            ) : (
              <Text style={styles.bulkXmasText}>🎄 All FancyLink Xmas Sync</Text>
            )}
          </TouchableOpacity>
        </View>
      </View>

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
                      ⚡ {ctrlLabel(d)} · 📡 {node} ·{" "}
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

      {shades.length > 0 ? (
        <View style={styles.shadesCard}>
          <Text style={styles.secTitle}>🪟 HUNTER DOUGLAS POWERVIEW SHADES (TELEMETRY)</Text>
          <Text style={styles.shadesSub}>
            Battery &amp; signal readable over BLE (motor control requires PowerView AES Home Key).
          </Text>
          <View style={styles.shadesGrid}>
            {shades.map((s) => {
              const bat = s.details && s.details.probe && s.details.probe.battery_pct;
              return (
                <TouchableOpacity
                  key={s.mac}
                  style={styles.shadeChip}
                  onPress={() => setSelectedMac(s.mac)}
                >
                  <Text style={styles.shadeName}>{s.label || s.name || s.mac}</Text>
                  <Text style={styles.shadeMeta}>
                    📡 {s.best_node || "nintendo"} · {s.rssi_last ?? "--"} dBm
                    {bat !== undefined ? ` · 🔋 ${bat}%` : ""}
                  </Text>
                </TouchableOpacity>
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
    minWidth: 150,
    minHeight: 44,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 12,
    borderWidth: 1,
  },
  bulkWarm: { backgroundColor: COLORS.amber, borderColor: COLORS.amber },
  bulkWarmText: { color: "#0b1020", fontWeight: "800", fontSize: 13 },
  bulkXmas: { backgroundColor: COLORS.greenBg, borderColor: COLORS.greenBorder },
  bulkXmasText: { color: COLORS.greenText, fontWeight: "800", fontSize: 13 },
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
});
