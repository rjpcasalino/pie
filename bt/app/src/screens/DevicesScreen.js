import React, { useMemo, useState } from "react";
import {
  View,
  Text,
  StyleSheet,
  FlatList,
  ScrollView,
  TouchableOpacity,
  TextInput,
  RefreshControl,
  ActivityIndicator,
} from "react-native";
import { COLORS, ctrlLabel, fmtAge, rssiColor, rssiPct, summarizeDetails } from "../theme";
import { useRadar } from "../context/RadarContext";

const FILTERS = [
  { key: "active", label: "Active (<2m)" },
  { key: "controllable", label: "⚡ Controllable" },
  { key: "Smart Home", label: "Smart Home" },
  { key: "named", label: "Named" },
  { key: "Tracker", label: "Trackers" },
  { key: "Classic", label: "Classic" },
  { key: "Audio", label: "Audio" },
  { key: "all", label: "All (24h+)" },
];

const SORTS = [
  { key: "rssi", label: "RSSI" },
  { key: "last_seen", label: "Recent" },
  { key: "sightings", label: "Sightings" },
  { key: "name", label: "Name" },
];

export default function DevicesScreen() {
  const { stats, devices, isRefreshing, refresh, setSelectedMac, runBatchProbe } = useRadar();
  const [filter, setFilter] = useState("active");
  const [nodeFilter, setNodeFilter] = useState("");
  const [search, setSearch] = useState("");
  const [hideRpa, setHideRpa] = useState(true);
  const [sortBy, setSortBy] = useState("rssi");
  const [batchBusy, setBatchBusy] = useState(false);

  const nodes = (stats && stats.nodes) || [];

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const now = Date.now() / 1000;
    let list = devices.filter((d) => {
      if (d.hidden) return false;
      if (filter === "active" && now - (d.last_seen || 0) > 120 && !d.active_effect) return false;
      if (filter === "controllable" && !d.controllable_profile) return false;
      if (filter === "named" && !d.name && !d.label) return false;
      if (filter === "Classic" && d.transport !== "Classic" && d.transport !== "Dual") return false;
      if (["Smart Home", "Tracker", "Audio"].includes(filter)) {
        if (filter === "Audio") {
          if (d.category !== "Audio" && d.category !== "TV/Media") return false;
        } else if (d.category !== filter) {
          return false;
        }
      }
      if (
        hideRpa &&
        d.addr_type === "Rotating RPA" &&
        !d.name &&
        !d.label &&
        d.category !== "Tracker" &&
        !d.controllable_profile
      ) {
        return false;
      }
      if (nodeFilter) {
        const nMap = d.nodes || {};
        const effNode = d.active_effect && d.active_effect.node;
        if (!(nodeFilter in nMap) && d.best_node !== nodeFilter && effNode !== nodeFilter) {
          return false;
        }
      }
      if (q) {
        const hay = `${d.mac} ${d.name || ""} ${d.label || ""} ${d.vendor || ""} ${d.device_type || ""} ${d.category || ""} ${d.controllable_profile || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      if (sortBy === "rssi") return (b.rssi_last ?? -999) - (a.rssi_last ?? -999);
      if (sortBy === "last_seen") return (b.last_seen || 0) - (a.last_seen || 0);
      if (sortBy === "sightings") return (b.sightings || 0) - (a.sightings || 0);
      return (a.label || a.name || a.mac).localeCompare(b.label || b.name || b.mac);
    });
    return list;
  }, [devices, filter, nodeFilter, search, hideRpa, sortBy]);

  const onAutoProbe = async () => {
    setBatchBusy(true);
    try {
      await runBatchProbe();
    } finally {
      setBatchBusy(false);
    }
  };

  const renderItem = ({ item: d }) => {
    const c = rssiColor(d.rssi_last);
    const cl = ctrlLabel(d);
    const eff = d.active_effect;
    const node = (eff && eff.node) || d.best_node || "bt";
    const summary = summarizeDetails(d);
    return (
      <TouchableOpacity style={styles.card} onPress={() => setSelectedMac(d.mac)} activeOpacity={0.75}>
        <View style={styles.cardRow}>
          <View style={styles.sigCol}>
            <Text style={[styles.rssi, { color: c }]}>
              {d.rssi_last != null ? `${d.rssi_last}` : "--"}
            </Text>
            <View style={styles.barTrack}>
              <View style={[styles.barFill, { width: `${rssiPct(d.rssi_last)}%`, backgroundColor: c }]} />
            </View>
            <Text style={styles.prox}>{d.proximity || ""}</Text>
          </View>

          <View style={{ flex: 1, gap: 3 }}>
            <Text style={styles.name} numberOfLines={1}>
              {d.pinned ? "★ " : ""}
              {d.label || d.name || d.vendor || d.mac}
            </Text>
            <Text style={styles.mac} numberOfLines={1}>
              {d.mac} · {d.addr_type}
            </Text>
            {summary ? (
              <Text style={styles.summary} numberOfLines={1}>
                {summary}
              </Text>
            ) : null}

            <View style={styles.badgeRow}>
              <View style={styles.badgeNode}>
                <Text style={styles.badgeNodeText}>📡 {node}</Text>
              </View>
              <View style={styles.badgeCat}>
                <Text style={styles.badgeCatText}>{d.category}</Text>
              </View>
              {cl ? (
                <View style={styles.badgeCtrl}>
                  <Text style={styles.badgeCtrlText}>⚡ {cl}</Text>
                </View>
              ) : null}
              {eff && eff.effect === "xmas" ? (
                <View style={styles.badgeCtrl}>
                  <Text style={styles.badgeCtrlText}>🎄 {eff.current_color || "Xmas"}</Text>
                </View>
              ) : null}
            </View>
          </View>

          <View style={styles.rightCol}>
            <Text style={styles.age}>{fmtAge(d.last_seen)}</Text>
            <Text style={styles.sight}>{d.sightings || 0}×</Text>
          </View>
        </View>
      </TouchableOpacity>
    );
  };

  return (
    <View style={styles.container}>
      <View style={styles.toolbar}>
        <View style={styles.searchRow}>
          <TextInput
            style={styles.search}
            value={search}
            onChangeText={setSearch}
            placeholder="Search MAC, name, vendor, type..."
            placeholderTextColor={COLORS.dim}
          />
          <TouchableOpacity
            style={[styles.probeBtn, batchBusy && { opacity: 0.6 }]}
            disabled={batchBusy}
            onPress={onAutoProbe}
          >
            {batchBusy ? (
              <ActivityIndicator size="small" color={COLORS.accent} />
            ) : (
              <Text style={styles.probeBtnText}>Identify</Text>
            )}
          </TouchableOpacity>
        </View>

        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chipStrip}>
          {FILTERS.map((f) => (
            <TouchableOpacity
              key={f.key}
              style={[styles.chip, filter === f.key && styles.chipActive]}
              onPress={() => setFilter(f.key)}
            >
              <Text style={[styles.chipText, filter === f.key && styles.chipTextActive]}>
                {f.label}
              </Text>
            </TouchableOpacity>
          ))}
        </ScrollView>

        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chipStrip}>
          <TouchableOpacity
            style={[styles.chip, !nodeFilter && styles.chipActive]}
            onPress={() => setNodeFilter("")}
          >
            <Text style={[styles.chipText, !nodeFilter && styles.chipTextActive]}>All Nodes</Text>
          </TouchableOpacity>
          {nodes.map((n) => (
            <TouchableOpacity
              key={n.node}
              style={[styles.chip, nodeFilter === n.node && styles.chipActive]}
              onPress={() => setNodeFilter(nodeFilter === n.node ? "" : n.node)}
            >
              <Text style={[styles.chipText, nodeFilter === n.node && styles.chipTextActive]}>
                📡 {n.node}
              </Text>
            </TouchableOpacity>
          ))}
          <TouchableOpacity
            style={[styles.chip, hideRpa && styles.chipActive]}
            onPress={() => setHideRpa((v) => !v)}
          >
            <Text style={[styles.chipText, hideRpa && styles.chipTextActive]}>
              {hideRpa ? "✓ Hide RPAs" : "Show RPAs"}
            </Text>
          </TouchableOpacity>
          {SORTS.map((s) => (
            <TouchableOpacity
              key={s.key}
              style={[styles.chip, sortBy === s.key && styles.chipSort]}
              onPress={() => setSortBy(s.key)}
            >
              <Text style={[styles.chipText, sortBy === s.key && styles.chipTextActive]}>
                Sort: {s.label}
              </Text>
            </TouchableOpacity>
          ))}
        </ScrollView>

        <Text style={styles.countLine}>
          Showing {filtered.length} of {devices.length} devices · Tap any row for GATT Explorer &amp; Controls
        </Text>
      </View>

      <FlatList
        data={filtered}
        keyExtractor={(item) => item.mac}
        renderItem={renderItem}
        contentContainerStyle={styles.listContent}
        refreshControl={
          <RefreshControl refreshing={isRefreshing} onRefresh={() => refresh(true)} tintColor={COLORS.accent} />
        }
        ListEmptyComponent={
          <View style={styles.emptyBox}>
            <Text style={styles.emptyText}>No devices match current filters.</Text>
          </View>
        }
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  toolbar: {
    backgroundColor: COLORS.panel,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
    paddingHorizontal: 14,
    paddingTop: 12,
    paddingBottom: 10,
    gap: 8,
    maxWidth: 1120,
    width: "100%",
    alignSelf: "center",
  },
  searchRow: { flexDirection: "row", gap: 8 },
  search: {
    flex: 1,
    minHeight: 40,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    color: COLORS.text,
    fontSize: 14,
  },
  probeBtn: {
    minHeight: 40,
    paddingHorizontal: 14,
    borderRadius: 10,
    backgroundColor: COLORS.accentBg,
    borderWidth: 1,
    borderColor: COLORS.accentBorder,
    alignItems: "center",
    justifyContent: "center",
  },
  probeBtnText: { color: COLORS.accent, fontWeight: "700", fontSize: 13 },
  chipStrip: { gap: 6, paddingRight: 10 },
  chip: {
    paddingHorizontal: 11,
    paddingVertical: 6,
    borderRadius: 999,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  chipActive: { backgroundColor: COLORS.accentBg, borderColor: COLORS.accentBorder },
  chipSort: { backgroundColor: COLORS.purpleBg, borderColor: COLORS.purpleBorder },
  chipText: { color: COLORS.muted, fontSize: 12, fontWeight: "600" },
  chipTextActive: { color: COLORS.text },
  countLine: { color: COLORS.dim, fontSize: 11.5 },
  listContent: {
    padding: 14,
    gap: 10,
    maxWidth: 1120,
    width: "100%",
    alignSelf: "center",
    paddingBottom: 28,
  },
  card: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 14,
    padding: 12,
  },
  cardRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  sigCol: { width: 54, alignItems: "center", gap: 3 },
  rssi: { fontSize: 14, fontWeight: "800", fontFamily: "monospace" },
  barTrack: { width: 48, height: 5, borderRadius: 3, backgroundColor: "#1e293b", overflow: "hidden" },
  barFill: { height: "100%", borderRadius: 3 },
  prox: { color: COLORS.dim, fontSize: 10 },
  name: { color: COLORS.text, fontWeight: "700", fontSize: 14.5 },
  mac: { color: COLORS.dim, fontSize: 11, fontFamily: "monospace" },
  summary: { color: COLORS.muted, fontSize: 12 },
  badgeRow: { flexDirection: "row", flexWrap: "wrap", gap: 5, marginTop: 3 },
  badgeNode: {
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 999,
    backgroundColor: COLORS.accentBg,
    borderWidth: 1,
    borderColor: COLORS.accentBorder,
  },
  badgeNodeText: { color: COLORS.accent, fontSize: 10.5, fontWeight: "700" },
  badgeCat: {
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 999,
    backgroundColor: COLORS.panel2,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  badgeCatText: { color: COLORS.muted, fontSize: 10.5, fontWeight: "600" },
  badgeCtrl: {
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 999,
    backgroundColor: COLORS.greenBg,
    borderWidth: 1,
    borderColor: COLORS.greenBorder,
  },
  badgeCtrlText: { color: COLORS.greenText, fontSize: 10.5, fontWeight: "700" },
  rightCol: { alignItems: "flex-end", gap: 4 },
  age: { color: COLORS.muted, fontSize: 11.5 },
  sight: { color: COLORS.dim, fontSize: 11, fontFamily: "monospace" },
  emptyBox: { padding: 30, alignItems: "center" },
  emptyText: { color: COLORS.muted, fontSize: 14 },
});
