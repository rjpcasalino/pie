import React, { useState, useEffect } from "react";
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  TextInput,
  Linking,
  Platform,
  RefreshControl,
} from "react-native";
import { COLORS, fmtAge } from "../theme";
import { HUB_PRESETS } from "../api/config";
import { useRadar } from "../context/RadarContext";

export default function MeshScreen() {
  const {
    hubUrl,
    setHubUrl,
    pollMs,
    setPollMs,
    stats,
    isRefreshing,
    refresh,
    showToast,
  } = useRadar();
  const [urlDraft, setUrlDraft] = useState(hubUrl);

  useEffect(() => {
    setUrlDraft(hubUrl);
  }, [hubUrl]);

  const nodes = (stats && stats.nodes) || [];
  const adapters = (stats && stats.adapters) || [];

  const onSaveUrl = async () => {
    await setHubUrl(urlDraft);
    showToast(`Hub URL set to "${urlDraft || "(same origin)"}"`);
    refresh(true);
  };

  const openPath = (path) => {
    const clean = (hubUrl || "").replace(/\/+$/, "");
    const target = `${clean}${path}`;
    if (Platform.OS === "web" && typeof window !== "undefined") {
      window.open(target, "_blank");
    } else {
      Linking.openURL(target);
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
      <View style={styles.section}>
        <Text style={styles.secTitle}>📡 MESH NODES ({nodes.length})</Text>
        {nodes.map((n) => (
          <View key={n.node} style={styles.nodeCard}>
            <View style={styles.nodeTop}>
              <Text style={styles.nodeName}>
                {n.node} <Text style={styles.nodeLoc}>· {n.location}</Text>
              </Text>
              <View style={[styles.statusBadge, n.online ? styles.badgeOk : styles.badgeWarn]}>
                <Text style={[styles.statusText, { color: n.online ? COLORS.greenText : COLORS.amberText }]}>
                  {n.online ? "ONLINE" : "OFFLINE"}
                </Text>
              </View>
            </View>
            <Text style={styles.nodeMeta}>
              Role: {n.role} · Adapter: {n.adapter} · Scanning: {n.scanning ? "yes" : "paused"}
            </Text>
            <Text style={styles.nodeMeta}>
              BLE packets: {n.ble_packets || 0} · Active shows: {n.active_effects_count || 0} · Last heartbeat:{" "}
              {fmtAge(n.last_seen)}
            </Text>
            {n.api_url ? <Text style={styles.mono}>{n.api_url}</Text> : null}
          </View>
        ))}
      </View>

      {adapters.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.secTitle}>🔌 HUB RADIOS (bt.home.arpa)</Text>
          {adapters.map((a) => (
            <View key={a.hci} style={styles.nodeCard}>
              <View style={styles.nodeTop}>
                <Text style={styles.nodeName}>
                  {a.hci} · {a.role}
                </Text>
                <Text style={{ color: a.up ? COLORS.greenText : COLORS.amberText, fontWeight: "700", fontSize: 12 }}>
                  {a.up ? "UP" : "STANDBY"}
                </Text>
              </View>
              <Text style={styles.nodeMeta}>
                {a.chip} ({a.bt_ver}) {a.vidpid ? `· USB ${a.vidpid}` : ""}
              </Text>
              {a.addr ? <Text style={styles.mono}>{a.addr}</Text> : null}
            </View>
          ))}
        </View>
      ) : null}

      <View style={styles.section}>
        <Text style={styles.secTitle}>⚙ HUB CONNECTION (WEB &amp; EXPO GO)</Text>
        <Text style={styles.helpText}>
          Hosted on bt.home.arpa? Leave blank for same-origin. On iPhone/Android via Expo Go, use{" "}
          <Text style={styles.monoInline}>http://bt.home.arpa:8080</Text> (no CA profile needed).
        </Text>
        <View style={styles.inputRow}>
          <TextInput
            style={styles.input}
            value={urlDraft}
            onChangeText={setUrlDraft}
            placeholder="(same origin) or http://bt.home.arpa:8080"
            placeholderTextColor={COLORS.dim}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <TouchableOpacity style={styles.primaryBtn} onPress={onSaveUrl}>
            <Text style={styles.primaryBtnText}>Apply</Text>
          </TouchableOpacity>
        </View>
        <View style={styles.presetRow}>
          {HUB_PRESETS.map((p) => (
            <TouchableOpacity
              key={p.label}
              style={[styles.presetChip, hubUrl === p.url && styles.presetActive]}
              onPress={async () => {
                setUrlDraft(p.url);
                await setHubUrl(p.url);
                showToast(`Switched hub to ${p.label}`);
              }}
            >
              <Text style={styles.presetText}>{p.label}</Text>
            </TouchableOpacity>
          ))}
        </View>

        <Text style={[styles.secTitle, { marginTop: 8 }]}>AUTO-REFRESH INTERVAL</Text>
        <View style={styles.presetRow}>
          {[2000, 4000, 10000].map((ms) => (
            <TouchableOpacity
              key={ms}
              style={[styles.presetChip, pollMs === ms && styles.presetActive]}
              onPress={() => setPollMs(ms)}
            >
              <Text style={styles.presetText}>{ms / 1000}s</Text>
            </TouchableOpacity>
          ))}
        </View>
      </View>

      <View style={styles.section}>
        <Text style={styles.secTitle}>📤 EXPORTS &amp; TOOLS</Text>
        <View style={styles.presetRow}>
          <TouchableOpacity style={styles.secBtn} onPress={() => openPath("/api/export.csv")}>
            <Text style={styles.secBtnText}>Export CSV</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.secBtn} onPress={() => openPath("/api/devices")}>
            <Text style={styles.secBtnText}>Raw JSON</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.secBtn} onPress={() => openPath("/legacy")}>
            <Text style={styles.secBtnText}>Classic Table UI</Text>
          </TouchableOpacity>
        </View>
        <Text style={styles.helpText}>
          Built with Expo + React Native Web ({Platform.OS}). Same codebase runs on https://bt.home.arpa and natively on iOS/Android via Expo Go.
        </Text>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  content: {
    padding: 16,
    gap: 14,
    maxWidth: 920,
    width: "100%",
    alignSelf: "center",
    paddingBottom: 28,
  },
  section: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 15,
    gap: 10,
  },
  secTitle: { color: COLORS.muted, fontSize: 11.5, fontWeight: "700", letterSpacing: 0.7 },
  nodeCard: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    padding: 12,
    gap: 4,
  },
  nodeTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  nodeName: { color: COLORS.text, fontSize: 14.5, fontWeight: "700" },
  nodeLoc: { color: COLORS.muted, fontWeight: "500" },
  statusBadge: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: 999, borderWidth: 1 },
  badgeOk: { backgroundColor: COLORS.greenBg, borderColor: COLORS.greenBorder },
  badgeWarn: { backgroundColor: COLORS.amberBg, borderColor: COLORS.amberBorder },
  statusText: { fontSize: 10.5, fontWeight: "800" },
  nodeMeta: { color: COLORS.muted, fontSize: 12.5 },
  mono: { color: COLORS.accent, fontSize: 11.5, fontFamily: "monospace" },
  monoInline: { color: COLORS.accent, fontFamily: "monospace" },
  helpText: { color: COLORS.muted, fontSize: 12.5, lineHeight: 18 },
  inputRow: { flexDirection: "row", gap: 8 },
  input: {
    flex: 1,
    minHeight: 42,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    color: COLORS.text,
    fontSize: 13.5,
  },
  primaryBtn: {
    minHeight: 42,
    paddingHorizontal: 16,
    borderRadius: 10,
    backgroundColor: COLORS.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  primaryBtnText: { color: "#0b1020", fontWeight: "800", fontSize: 13 },
  presetRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  presetChip: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 999,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  presetActive: { backgroundColor: COLORS.accentBg, borderColor: COLORS.accentBorder },
  presetText: { color: COLORS.text, fontSize: 12, fontWeight: "600" },
  secBtn: {
    minHeight: 40,
    paddingHorizontal: 14,
    borderRadius: 10,
    backgroundColor: COLORS.panel2,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: "center",
    justifyContent: "center",
  },
  secBtnText: { color: COLORS.text, fontWeight: "700", fontSize: 13 },
});
