import React, { useState } from "react";
import { View, Text, TouchableOpacity, StyleSheet, ActivityIndicator } from "react-native";
import { COLORS } from "../theme";

const CATEGORY_ORDER = [
  { id: "cyberpunk", title: "⚡ CYBERPUNK & NEON" },
  { id: "calm", title: "🌙 CALM & AMBIENT" },
  { id: "seasonal", title: "🎄 SEASONAL & CLASSIC" },
];

export default function ScenePicker({
  scenes = [],
  activeSceneId = "",
  busyKey = "",
  syncMode = "complementary",
  onToggleSyncMode = null,
  onSelectScene,
  compact = false,
}) {
  const [expandedCat, setExpandedCat] = useState(compact ? "cyberpunk" : "all");

  if (!scenes.length) return null;

  const grouped = CATEGORY_ORDER.map((cat) => ({
    ...cat,
    items: scenes.filter((s) => s.category === cat.id),
  })).filter((g) => g.items.length > 0);

  return (
    <View style={styles.wrap}>
      <View style={styles.topBar}>
        <Text style={styles.heading}>LIGHT SHOWS &amp; SCENES</Text>
        <View style={styles.topRight}>
          {onToggleSyncMode ? (
            <TouchableOpacity style={styles.syncPill} onPress={onToggleSyncMode} activeOpacity={0.75}>
              <Text style={styles.syncText}>
                {syncMode === "mirror" ? "🔗 Mirror Sync" : "🔀 Alternating"}
              </Text>
            </TouchableOpacity>
          ) : null}
          {compact ? (
            <View style={styles.catTabs}>
              {CATEGORY_ORDER.map((c) => (
                <TouchableOpacity
                  key={c.id}
                  style={[styles.catTab, expandedCat === c.id && styles.catTabActive]}
                  onPress={() => setExpandedCat(c.id)}
                >
                  <Text style={[styles.catTabText, expandedCat === c.id && styles.catTabTextActive]}>
                    {c.id === "cyberpunk" ? "Cyber" : c.id === "calm" ? "Calm" : "Classic"}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          ) : null}
        </View>
      </View>

      {grouped
        .filter((g) => !compact || expandedCat === "all" || g.id === expandedCat)
        .map((group) => (
          <View key={group.id} style={styles.groupBlock}>
            {!compact ? <Text style={styles.catTitle}>{group.title}</Text> : null}
            <View style={styles.chipGrid}>
              {group.items.map((sc) => {
                const isActive = activeSceneId === sc.id;
                const isBusy = busyKey === `scene_${sc.id}`;
                const swatches = sc.swatches || [];
                return (
                  <TouchableOpacity
                    key={sc.id}
                    style={[
                      styles.chip,
                      isActive && styles.chipActive,
                      !!busyKey && styles.chipDisabled,
                    ]}
                    disabled={!!busyKey}
                    activeOpacity={0.75}
                    onPress={() => onSelectScene(sc)}
                  >
                    {isBusy ? (
                      <ActivityIndicator size="small" color={COLORS.accent} />
                    ) : (
                      <>
                        <View style={styles.chipTop}>
                          <Text style={styles.chipEmoji}>{sc.emoji}</Text>
                          <Text style={[styles.chipName, isActive && styles.chipNameActive]} numberOfLines={1}>
                            {sc.name}
                          </Text>
                        </View>
                        {swatches.length > 0 ? (
                          <View style={styles.dotsRow}>
                            {swatches.slice(0, 4).map((hx, idx) => (
                              <View key={idx} style={[styles.dot, { backgroundColor: hx }]} />
                            ))}
                          </View>
                        ) : null}
                      </>
                    )}
                  </TouchableOpacity>
                );
              })}
            </View>
          </View>
        ))}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: 9 },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    flexWrap: "wrap",
    gap: 8,
  },
  heading: {
    fontSize: 11,
    fontWeight: "800",
    color: COLORS.muted,
    letterSpacing: 0.7,
  },
  topRight: { flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" },
  syncPill: {
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.accent,
  },
  syncText: { color: COLORS.accent, fontSize: 11.5, fontWeight: "700" },
  catTabs: { flexDirection: "row", gap: 5 },
  catTab: {
    paddingHorizontal: 9,
    paddingVertical: 4,
    borderRadius: 999,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  catTabActive: { backgroundColor: COLORS.panel2, borderColor: COLORS.accent },
  catTabText: { color: COLORS.muted, fontSize: 11, fontWeight: "700" },
  catTabTextActive: { color: COLORS.accent },
  groupBlock: { gap: 6 },
  catTitle: {
    fontSize: 10.5,
    fontWeight: "700",
    color: COLORS.dim,
    letterSpacing: 0.6,
  },
  chipGrid: { flexDirection: "row", flexWrap: "wrap", gap: 7 },
  chip: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 11,
    paddingHorizontal: 10,
    paddingVertical: 8,
    minWidth: 108,
    gap: 5,
  },
  chipActive: {
    backgroundColor: COLORS.greenBg,
    borderColor: COLORS.greenBorder,
  },
  chipDisabled: { opacity: 0.58 },
  chipTop: { flexDirection: "row", alignItems: "center", gap: 5 },
  chipEmoji: { fontSize: 13 },
  chipName: { color: COLORS.text, fontSize: 12.5, fontWeight: "700" },
  chipNameActive: { color: COLORS.greenText },
  dotsRow: { flexDirection: "row", gap: 4, paddingLeft: 2 },
  dot: {
    width: 9,
    height: 9,
    borderRadius: 5,
    borderWidth: 1,
    borderColor: "rgba(255,255,255,0.28)",
  },
});
