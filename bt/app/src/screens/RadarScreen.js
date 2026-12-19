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
import { COLORS, ctrlLabel, fmtAge, rssiColor, rssiPct } from "../theme";
import { useRadar } from "../context/RadarContext";
import ScenePicker from "../components/ScenePicker";

export default function RadarScreen({ navigation }) {
  const { width } = useWindowDimensions();
  const isWide = width >= 820;
  const {
    stats,
    devices,
    scenes,
    syncMode,
    toggleSyncMode,
    isLoading,
    isRefreshing,
    error,
    refresh,
    setSelectedMac,
    allFancyLinkScene,
    allFancyLinkWarmWhite,
    flashNotify,
  } = useRadar();
  const [bulkBusy, setBulkBusy] = useState("");

  if (isLoading && !stats) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color={COLORS.accent} />
        <Text style={styles.loadingText}>Connecting to BT Radar mesh...</Text>
      </View>
    );
  }

  const nodes = (stats && stats.nodes) || [];
  const lights = devices.filter((d) => d.controllable_profile === "silabs_light");
  const now = Date.now() / 1000;
  const nearbyActive = devices
    .filter((d) => !d.hidden && ((now - (d.last_seen || 0)) <= 120 || d.active_effect))
    .slice(0, 8);

  const activeAllScene = (() => {
    const running = lights
      .map((l) => l.active_effect && (l.active_effect.scene || l.active_effect.effect))
      .filter(Boolean);
    return running.length ? running[0] : "";
  })();

  const runBulk = async (mode, extra = {}) => {
    setBulkBusy(mode);
    try {
      if (mode === "warm") await allFancyLinkWarmWhite();
      else if (mode === "off") await allFancyLinkScene("off");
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
      {/* Hero Header */}
      <View style={styles.hero}>
        <View style={styles.heroTop}>
          <View style={styles.liveBadge}>
            <View style={styles.liveDot} />
            <Text style={styles.liveText}>BT RADAR MESH</Text>
          </View>
          <Text style={styles.hostTag}>bt.home.arpa</Text>
        </View>
        <Text style={styles.heroTitle}>Multi-Floor Bluetooth Radar</Text>
        <Text style={styles.heroSub}>
          Unified BLE 5.1 &amp; Classic BR/EDR telemetry + direct smart-home control.
        </Text>

        {error ? (
          <View style={styles.errBanner}>
            <Text style={styles.errText}>⚠ {error}</Text>
          </View>
        ) : null}

        {/* Mesh Nodes Strip */}
        <View style={styles.nodesWrap}>
          {nodes.map((n) => (
            <View
              key={n.node}
              style={[styles.nodeChip, n.online ? styles.nodeOk : styles.nodeOff]}
            >
              <Text style={styles.nodeChipTitle}>
                📡 {n.node} <Text style={styles.nodeLoc}>({n.location})</Text>
              </Text>
              <Text style={styles.nodeChipSub}>
                {n.online
                  ? n.active_effects_count
                    ? `✨ ${n.active_effects_count} light show`
                    : n.scanning
                    ? `scanning · ${n.ble_packets} pkts`
                    : "paused"
                  : "offline"}
              </Text>
            </View>
          ))}
        </View>
      </View>

      {/* Stat Cards */}
      <View style={[styles.statGrid, isWide && styles.statGridWide]}>
        {[
          { k: "Active (<2m)", v: (stats && stats.active_2m) || 0, accent: COLORS.green },
          { k: "Controllable", v: (stats && stats.controllable_total) || 0, accent: COLORS.greenText },
          { k: "Seen 24h", v: (stats && stats.total_24h) || 0, accent: COLORS.accent },
          { k: "Trackers", v: (stats && stats.trackers_24h) || 0, accent: COLORS.amber },
        ].map((st) => (
          <View key={st.k} style={[styles.statCard, isWide && styles.statCardWide]}>
            <Text style={styles.statK}>{st.k}</Text>
            <Text style={[styles.statV, { color: st.accent }]}>{st.v}</Text>
          </View>
        ))}
      </View>

      {/* FancyLink Quick Lighting Card */}
      {lights.length > 0 ? (
        <View style={styles.card}>
          <View style={styles.cardHead}>
            <Text style={styles.cardTitle}>💡 FancyLink Lights ({lights.length})</Text>
            <TouchableOpacity onPress={() => navigation.navigate("Controls")}>
              <Text style={styles.link}>All Controls →</Text>
            </TouchableOpacity>
          </View>
          <View style={styles.bulkRow}>
            <TouchableOpacity
              style={[styles.bulkBtn, styles.bulkWarm, !!bulkBusy && { opacity: 0.6 }]}
              disabled={!!bulkBusy}
              onPress={() => runBulk("warm")}
            >
              {bulkBusy === "warm" ? (
                <ActivityIndicator size="small" color="#0b1020" />
              ) : (
                <Text style={styles.bulkWarmText}>☀️ Warm White</Text>
              )}
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.bulkBtn, styles.bulkCyber, !!bulkBusy && { opacity: 0.6 }]}
              disabled={!!bulkBusy}
              onPress={() => runBulk("scene_cyberpunk")}
            >
              {bulkBusy === "scene_cyberpunk" ? (
                <ActivityIndicator size="small" color="#38bdf8" />
              ) : (
                <Text style={styles.bulkCyberText}>⚡ Cyberpunk</Text>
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
                <Text style={styles.bulkSubText}>🔔 Flash</Text>
              )}
            </TouchableOpacity>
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

          <ScenePicker
            scenes={scenes}
            activeSceneId={activeAllScene}
            busyKey={bulkBusy}
            syncMode={syncMode}
            onToggleSyncMode={toggleSyncMode}
            compact={true}
            onSelectScene={(sc) =>
              runBulk(
                `scene_${sc.id}`,
                sc.default_duration_min ? { duration_min: sc.default_duration_min } : {}
              )
            }
          />

          <View style={styles.lightList}>
            {lights.map((l) => {
              const eff = l.active_effect;
              const nodeName = (eff && eff.node) || l.best_node || "bt";
              const effId = eff && (eff.scene || eff.effect);
              const effEmoji = (eff && eff.emoji) || "✨";
              const effName = (eff && eff.scene_name) || effId || "";
              return (
                <TouchableOpacity
                  key={l.mac}
                  style={styles.lightRow}
                  onPress={() => setSelectedMac(l.mac)}
                >
                  {eff && eff.current_hex ? (
                    <View style={[styles.colorBadge, { backgroundColor: eff.current_hex }]} />
                  ) : null}
                  <View style={{ flex: 1 }}>
                    <Text style={styles.lightName}>
                      {l.label || l.name || "FancyLink Light"}{" "}
                      <Text style={styles.lightNode}>· 📡 {nodeName}</Text>
                    </Text>
                    <Text style={styles.lightMeta}>
                      {effId
                        ? `${effEmoji} ${effName} · ${eff.current_color || "Running"} · ${eff.steps || 0} steps`
                        : "Ready · Tap for Warm White / Scenes / Live Readback"}
                    </Text>
                  </View>
                  <Text style={styles.chev}>›</Text>
                </TouchableOpacity>
              );
            })}
          </View>
        </View>
      ) : null}

      {/* Top Nearby Active Devices */}
      <View style={styles.card}>
        <View style={styles.cardHead}>
          <Text style={styles.cardTitle}>Strongest Nearby Devices</Text>
          <TouchableOpacity onPress={() => navigation.navigate("Devices")}>
            <Text style={styles.link}>Browse All ({devices.length}) →</Text>
          </TouchableOpacity>
        </View>
        {nearbyActive.length === 0 ? (
          <Text style={styles.emptyText}>No active BLE devices in the last 2 minutes.</Text>
        ) : (
          nearbyActive.map((d) => {
            const c = rssiColor(d.rssi_last);
            const cl = ctrlLabel(d);
            return (
              <TouchableOpacity
                key={d.mac}
                style={styles.devRow}
                onPress={() => setSelectedMac(d.mac)}
              >
                <View style={styles.sigCol}>
                  <Text style={[styles.rssiText, { color: c }]}>
                    {d.rssi_last != null ? `${d.rssi_last}` : "--"}
                  </Text>
                  <View style={styles.barTrack}>
                    <View style={[styles.barFill, { width: `${rssiPct(d.rssi_last)}%`, backgroundColor: c }]} />
                  </View>
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.devName} numberOfLines={1}>
                    {d.label || d.name || d.vendor || d.mac}
                  </Text>
                  <Text style={styles.devSub} numberOfLines={1}>
                    📡 {(d.active_effect && d.active_effect.node) || d.best_node || "bt"} · {d.category}
                    {cl ? ` · ⚡ ${cl}` : ""} · {fmtAge(d.last_seen)}
                  </Text>
                </View>
                <Text style={styles.chev}>›</Text>
              </TouchableOpacity>
            );
          })
        )}
      </View>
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
  center: { flex: 1, backgroundColor: COLORS.bg, alignItems: "center", justifyContent: "center", gap: 10 },
  loadingText: { color: COLORS.muted, fontSize: 14 },
  hero: {
    backgroundColor: COLORS.panel,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 16,
    gap: 8,
  },
  heroTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  liveBadge: { flexDirection: "row", alignItems: "center", gap: 7 },
  liveDot: { width: 9, height: 9, borderRadius: 5, backgroundColor: COLORS.green },
  liveText: { color: COLORS.accent, fontWeight: "800", fontSize: 12, letterSpacing: 0.8 },
  hostTag: { color: COLORS.dim, fontSize: 12, fontFamily: "monospace" },
  heroTitle: { color: COLORS.text, fontSize: 22, fontWeight: "800" },
  heroSub: { color: COLORS.muted, fontSize: 13.5, lineHeight: 19 },
  errBanner: {
    backgroundColor: COLORS.redBg,
    borderColor: COLORS.redBorder,
    borderWidth: 1,
    borderRadius: 10,
    padding: 10,
    marginTop: 4,
  },
  errText: { color: COLORS.redText, fontSize: 12.5 },
  nodesWrap: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 6 },
  nodeChip: {
    borderRadius: 12,
    borderWidth: 1,
    paddingHorizontal: 11,
    paddingVertical: 7,
    backgroundColor: COLORS.panelDeep,
    minWidth: 140,
    flexGrow: 1,
  },
  nodeOk: { borderColor: COLORS.greenBorder },
  nodeOff: { borderColor: COLORS.amberBorder },
  nodeChipTitle: { color: COLORS.text, fontSize: 13, fontWeight: "700" },
  nodeLoc: { color: COLORS.muted, fontWeight: "500" },
  nodeChipSub: { color: COLORS.greenText, fontSize: 11.5, marginTop: 2 },
  statGrid: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  statGridWide: { flexWrap: "nowrap" },
  statCard: {
    width: "48%",
    flexGrow: 1,
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 14,
    padding: 14,
  },
  statCardWide: { width: "24%" },
  statK: { color: COLORS.muted, fontSize: 11.5, fontWeight: "700", textTransform: "uppercase" },
  statV: { fontSize: 26, fontWeight: "800", marginTop: 4 },
  card: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 12,
  },
  cardHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  cardTitle: { color: COLORS.text, fontSize: 16, fontWeight: "700" },
  link: { color: COLORS.accent, fontSize: 13, fontWeight: "700" },
  bulkRow: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  bulkBtn: {
    flex: 1,
    minWidth: 112,
    minHeight: 42,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 10,
    borderWidth: 1,
  },
  bulkWarm: { backgroundColor: COLORS.amber, borderColor: COLORS.amber },
  bulkWarmText: { color: "#0b1020", fontWeight: "800", fontSize: 13 },
  bulkCyber: { backgroundColor: "#0c2442", borderColor: COLORS.accent },
  bulkCyberText: { color: COLORS.accent, fontWeight: "800", fontSize: 13 },
  bulkFlash: { backgroundColor: COLORS.panel2, borderColor: COLORS.border },
  bulkOff: { backgroundColor: COLORS.panelDeep, borderColor: COLORS.border },
  bulkSubText: { color: COLORS.text, fontWeight: "700", fontSize: 13 },
  colorBadge: {
    width: 14,
    height: 14,
    borderRadius: 7,
    borderWidth: 1,
    borderColor: "rgba(255,255,255,0.4)",
  },
  lightList: { gap: 8 },
  lightRow: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    padding: 12,
    gap: 10,
  },
  lightName: { color: COLORS.text, fontWeight: "700", fontSize: 14 },
  lightNode: { color: COLORS.accent, fontWeight: "600", fontSize: 12.5 },
  lightMeta: { color: COLORS.muted, fontSize: 12, marginTop: 2 },
  devRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingVertical: 9,
    borderTopWidth: 1,
    borderTopColor: "rgba(37,51,88,0.55)",
  },
  sigCol: { width: 52, alignItems: "center", gap: 4 },
  rssiText: { fontSize: 13, fontWeight: "800", fontFamily: "monospace" },
  barTrack: { width: 46, height: 5, borderRadius: 3, backgroundColor: "#1e293b", overflow: "hidden" },
  barFill: { height: "100%", borderRadius: 3 },
  devName: { color: COLORS.text, fontWeight: "700", fontSize: 14 },
  devSub: { color: COLORS.muted, fontSize: 12, marginTop: 2 },
  chev: { color: COLORS.dim, fontSize: 22, fontWeight: "600" },
  emptyText: { color: COLORS.muted, fontSize: 13, textAlign: "center", paddingVertical: 14 },
});
