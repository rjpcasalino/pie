import React, { useEffect, useState, useCallback, useRef } from "react";
import {
  Modal,
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  TextInput,
  ActivityIndicator,
  SafeAreaView,
} from "react-native";
import { COLORS, ctrlLabel, fmtAge, fmtTime, rssiColor } from "../theme";
import { useRadar } from "../context/RadarContext";
import DeviceControls from "./DeviceControls";

export default function DeviceDetailModal() {
  const {
    selectedMac,
    setSelectedMac,
    fetchDeviceDetail,
    updateDeviceMeta,
    probeDevice,
    gattRead,
    gattWrite,
    showToast,
  } = useRadar();

  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [label, setLabel] = useState("");
  const [probing, setProbing] = useState(false);
  const [gattMsg, setGattMsg] = useState(null);
  const [hexInputs, setHexInputs] = useState({});
  const [showRaw, setShowRaw] = useState(false);
  const loadedMacRef = useRef(null);

  const load = useCallback(
    async (syncLabel = false) => {
      if (!selectedMac) return;
      setLoading(true);
      try {
        const data = await fetchDeviceDetail(selectedMac);
        setDetail(data);
        if (syncLabel || loadedMacRef.current !== selectedMac) {
          loadedMacRef.current = selectedMac;
          setLabel((data && data.device && data.device.label) || "");
        }
      } catch (e) {
        showToast(`Failed to load device: ${e.message}`);
      } finally {
        setLoading(false);
      }
    },
    [selectedMac, fetchDeviceDetail, showToast]
  );

  useEffect(() => {
    setGattMsg(null);
    setShowRaw(false);
    if (selectedMac) {
      load(true);
    } else {
      loadedMacRef.current = null;
      setDetail(null);
    }
    // Intentionally depend ONLY on selectedMac so background 4s poll ticks never reset the user's TextInput cursor/text!
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedMac]);

  if (!selectedMac) return null;

  const d = detail && detail.device;
  const history = (detail && detail.history) || [];
  const svcs = d && d.details && d.details.probe && d.details.probe.gatt && d.details.probe.gatt.services;

  const onSaveLabel = async () => {
    await updateDeviceMeta(selectedMac, { label: label.trim(), pinned: !!label.trim() });
    showToast("Saved device label.");
    load(true);
  };

  const onTogglePin = async () => {
    if (!d) return;
    await updateDeviceMeta(selectedMac, { pinned: !d.pinned });
    load();
  };

  const onHide = async () => {
    await updateDeviceMeta(selectedMac, { hidden: true });
    setSelectedMac(null);
    showToast("Device hidden.");
  };

  const onProbe = async () => {
    setProbing(true);
    try {
      const res = await probeDevice(selectedMac);
      showToast(
        res.ok
          ? `Probe OK${res.routed_node ? ` via ${res.routed_node}` : ""}`
          : `Probe failed: ${res.gatt_error || res.error || "no response"}`
      );
      await load();
    } catch (e) {
      showToast(`Probe error: ${e.message}`);
    } finally {
      setProbing(false);
    }
  };

  const onGattRead = async (uuid) => {
    setGattMsg({ ok: true, text: `Reading ${uuid}...` });
    try {
      const res = await gattRead(selectedMac, uuid);
      setGattMsg({ ok: !!res.ok, text: JSON.stringify(res, null, 2) });
    } catch (e) {
      setGattMsg({ ok: false, text: e.message });
    }
  };

  const onGattWrite = async (uuid, response) => {
    const hex = (hexInputs[uuid] || "").trim();
    if (!hex) return;
    setGattMsg({ ok: true, text: `Writing 0x${hex}...` });
    try {
      const res = await gattWrite(selectedMac, uuid, hex, response);
      setGattMsg({ ok: !!res.ok, text: JSON.stringify(res, null, 2) });
    } catch (e) {
      setGattMsg({ ok: false, text: e.message });
    }
  };

  return (
    <Modal
      visible={!!selectedMac}
      animationType="slide"
      presentationStyle="pageSheet"
      onRequestClose={() => setSelectedMac(null)}
    >
      <SafeAreaView style={styles.safe}>
        <View style={styles.topBar}>
          <View style={{ flex: 1 }}>
            <Text style={styles.title} numberOfLines={1}>
              {(d && (d.label || d.name || d.device_type || d.mac)) || selectedMac}
            </Text>
            <Text style={styles.sub} numberOfLines={1}>
              {selectedMac}
              {d ? ` · ${d.transport} · ${d.addr_type}` : ""}
              {d && ctrlLabel(d) ? ` · ⚡ ${ctrlLabel(d)}` : ""}
            </Text>
          </View>
          <TouchableOpacity style={styles.closeBtn} onPress={() => setSelectedMac(null)}>
            <Text style={styles.closeText}>✕</Text>
          </TouchableOpacity>
        </View>

        {loading && !d ? (
          <View style={styles.center}>
            <ActivityIndicator size="large" color={COLORS.accent} />
          </View>
        ) : d ? (
          <ScrollView style={styles.scroll} contentContainerStyle={styles.content}>
            {d.controllable_profile && d.controllable_profile !== "gatt_writable" ? (
              <View style={styles.section}>
                <Text style={styles.secTitle}>⚡ QUICK CONTROLS ({ctrlLabel(d)})</Text>
                <DeviceControls device={d} />
              </View>
            ) : null}

            <View style={styles.section}>
              <Text style={styles.secTitle}>LABEL &amp; TRACKING</Text>
              <View style={styles.inputRow}>
                <TextInput
                  style={styles.input}
                  value={label}
                  onChangeText={setLabel}
                  placeholder="Friendly name (e.g. Office Stick Light)"
                  placeholderTextColor={COLORS.dim}
                />
                <TouchableOpacity style={styles.primaryBtn} onPress={onSaveLabel}>
                  <Text style={styles.primaryBtnText}>Save</Text>
                </TouchableOpacity>
              </View>
              <View style={styles.actionRow}>
                <TouchableOpacity style={styles.secBtn} onPress={onTogglePin}>
                  <Text style={styles.secBtnText}>{d.pinned ? "Unpin" : "★ Pin"}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.secBtn} onPress={onHide}>
                  <Text style={styles.secBtnText}>Hide Device</Text>
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.primaryBtn, probing && { opacity: 0.6 }]}
                  onPress={onProbe}
                  disabled={probing}
                >
                  {probing ? (
                    <ActivityIndicator size="small" color="#0b1020" />
                  ) : (
                    <Text style={styles.primaryBtnText}>Run GATT / SDP Probe</Text>
                  )}
                </TouchableOpacity>
              </View>
              {d.details && d.details.probe && d.details.probe.gatt_error ? (
                <Text style={styles.errText}>Last probe: {d.details.probe.gatt_error}</Text>
              ) : null}
            </View>

            <View style={styles.section}>
              <Text style={styles.secTitle}>TELEMETRY &amp; MESH SIGNAL</Text>
              <View style={styles.kvGrid}>
                <KV k="Vendor" v={d.vendor || "Unknown"} />
                <KV k="Category" v={`${d.category}${d.device_type ? ` · ${d.device_type}` : ""}`} />
                <KV
                  k="Nearest Node"
                  v={`📡 ${(d.active_effect && d.active_effect.node) || d.best_node || "bt"}`}
                />
                <KV
                  k="RSSI"
                  v={`${d.rssi_last ?? "--"} dBm (${d.proximity || "?"}) · min ${d.rssi_min ?? "--"} / max ${d.rssi_max ?? "--"}`}
                />
                <KV k="Sightings" v={String(d.sightings || 0)} />
                <KV k="Last Seen" v={`${fmtAge(d.last_seen)} (${fmtTime(d.last_seen)})`} />
              </View>
              {d.nodes && Object.keys(d.nodes).length > 0 ? (
                <View style={styles.nodeRow}>
                  {Object.entries(d.nodes).map(([n, info]) => (
                    <View key={n} style={styles.nodePill}>
                      <Text style={styles.nodePillText}>
                        📡 {n}: {info.rssi} dBm
                      </Text>
                    </View>
                  ))}
                </View>
              ) : null}
            </View>

            {history.length > 1 ? (
              <View style={styles.section}>
                <Text style={styles.secTitle}>RSSI TREND ({history.length} SAMPLES)</Text>
                <View style={styles.sparkRow}>
                  {history.slice(-40).map((pt, idx) => {
                    const norm = Math.max(8, Math.min(100, Math.round(((pt.rssi + 100) / 70) * 100)));
                    return (
                      <View
                        key={idx}
                        style={[
                          styles.sparkBar,
                          { height: `${norm}%`, backgroundColor: rssiColor(pt.rssi) },
                        ]}
                      />
                    );
                  })}
                </View>
              </View>
            ) : null}

            {svcs && svcs.length > 0 ? (
              <View style={styles.section}>
                <Text style={styles.secTitle}>GATT EXPLORER ({svcs.length} SERVICES)</Text>
                {gattMsg ? (
                  <View style={styles.codeBox}>
                    <Text style={[styles.codeText, { color: gattMsg.ok ? COLORS.greenText : COLORS.redText }]}>
                      {gattMsg.text}
                    </Text>
                  </View>
                ) : null}
                {svcs.map((s) => (
                  <View key={s.uuid} style={styles.svcCard}>
                    <Text style={styles.svcTitle}>{s.desc || "Service"}</Text>
                    <Text style={styles.monoDim}>{s.uuid}</Text>
                    {(s.chars || []).map((ch) => {
                      const props = ch.props || [];
                      const canRead = props.includes("read");
                      const canWrite = props.includes("write") || props.includes("write-without-response");
                      const resp = props.includes("write") && !props.includes("write-without-response");
                      const val = ch.value
                        ? `${ch.value.text ? `"${ch.value.text}" · ` : ""}0x${ch.value.hex}`
                        : "";
                      return (
                        <View key={ch.uuid} style={styles.charRow}>
                          <Text style={styles.charName}>{ch.desc || "Characteristic"}</Text>
                          <Text style={styles.monoDim}>{ch.uuid}</Text>
                          <Text style={styles.propsText}>{props.join(" · ")}</Text>
                          {val ? <Text style={styles.valText}>Last: {val}</Text> : null}
                          {canRead || canWrite ? (
                            <View style={styles.gattActions}>
                              {canRead ? (
                                <TouchableOpacity style={styles.secBtn} onPress={() => onGattRead(ch.uuid)}>
                                  <Text style={styles.secBtnText}>Read</Text>
                                </TouchableOpacity>
                              ) : null}
                              {canWrite ? (
                                <>
                                  <TextInput
                                    style={styles.hexInput}
                                    value={hexInputs[ch.uuid] || ""}
                                    onChangeText={(t) => setHexInputs((p) => ({ ...p, [ch.uuid]: t }))}
                                    placeholder="Hex (e.g. 570100)"
                                    placeholderTextColor={COLORS.dim}
                                    autoCapitalize="none"
                                  />
                                  <TouchableOpacity
                                    style={styles.primaryBtn}
                                    onPress={() => onGattWrite(ch.uuid, resp)}
                                  >
                                    <Text style={styles.primaryBtnText}>Write</Text>
                                  </TouchableOpacity>
                                </>
                              ) : null}
                            </View>
                          ) : null}
                        </View>
                      );
                    })}
                  </View>
                ))}
              </View>
            ) : null}

            <View style={styles.section}>
              <TouchableOpacity style={styles.secBtn} onPress={() => setShowRaw((v) => !v)}>
                <Text style={styles.secBtnText}>
                  {showRaw ? "Hide Raw Metadata" : "Show Raw Decoded Metadata"}
                </Text>
              </TouchableOpacity>
              {showRaw ? (
                <View style={[styles.codeBox, { marginTop: 8 }]}>
                  <Text style={styles.codeText}>{JSON.stringify(d.details || {}, null, 2)}</Text>
                </View>
              ) : null}
            </View>
          </ScrollView>
        ) : null}
      </SafeAreaView>
    </Modal>
  );
}

function KV({ k, v }) {
  return (
    <View style={styles.kvItem}>
      <Text style={styles.kvKey}>{k}</Text>
      <Text style={styles.kvVal}>{v}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.bg },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 16,
    paddingVertical: 14,
    backgroundColor: COLORS.panel,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
    gap: 12,
  },
  title: { color: COLORS.text, fontSize: 18, fontWeight: "700" },
  sub: { color: COLORS.muted, fontSize: 12, marginTop: 2 },
  closeBtn: {
    width: 38,
    height: 38,
    borderRadius: 19,
    backgroundColor: COLORS.panel2,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: "center",
    justifyContent: "center",
  },
  closeText: { color: COLORS.text, fontSize: 16, fontWeight: "700" },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  scroll: { flex: 1 },
  content: { padding: 16, gap: 14, maxWidth: 860, width: "100%", alignSelf: "center", paddingBottom: 40 },
  section: {
    backgroundColor: COLORS.panel,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 14,
    padding: 14,
    gap: 10,
  },
  secTitle: { fontSize: 11.5, fontWeight: "700", color: COLORS.muted, letterSpacing: 0.7 },
  inputRow: { flexDirection: "row", gap: 8 },
  actionRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  input: {
    flex: 1,
    minHeight: 42,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    color: COLORS.text,
    fontSize: 14,
  },
  hexInput: {
    flex: 1,
    minWidth: 120,
    minHeight: 38,
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    color: COLORS.text,
    fontSize: 12.5,
    fontFamily: "monospace",
  },
  primaryBtn: {
    minHeight: 40,
    paddingHorizontal: 14,
    borderRadius: 10,
    backgroundColor: COLORS.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  primaryBtnText: { color: "#0b1020", fontWeight: "700", fontSize: 13 },
  secBtn: {
    minHeight: 40,
    paddingHorizontal: 13,
    borderRadius: 10,
    backgroundColor: COLORS.panel2,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: "center",
    justifyContent: "center",
  },
  secBtnText: { color: COLORS.text, fontWeight: "600", fontSize: 13 },
  errText: { color: COLORS.redText, fontSize: 12 },
  kvGrid: { gap: 8 },
  kvItem: { flexDirection: "row", justifyContent: "space-between", gap: 12 },
  kvKey: { color: COLORS.muted, fontSize: 13 },
  kvVal: { color: COLORS.text, fontSize: 13, fontWeight: "600", flexShrink: 1, textAlign: "right" },
  nodeRow: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 4 },
  nodePill: {
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    backgroundColor: COLORS.panel2,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  nodePillText: { color: COLORS.accent, fontSize: 12, fontWeight: "600" },
  sparkRow: {
    height: 68,
    flexDirection: "row",
    alignItems: "flex-end",
    gap: 3,
    backgroundColor: COLORS.panelDeep,
    borderRadius: 10,
    padding: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  sparkBar: { flex: 1, borderRadius: 2, minWidth: 3 },
  svcCard: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    padding: 11,
    gap: 6,
  },
  svcTitle: { color: COLORS.accent, fontWeight: "700", fontSize: 13 },
  charRow: {
    borderTopWidth: 1,
    borderTopColor: "rgba(37,51,88,0.6)",
    paddingTop: 8,
    marginTop: 4,
    gap: 3,
  },
  charName: { color: COLORS.text, fontWeight: "600", fontSize: 13 },
  monoDim: { color: COLORS.dim, fontSize: 11, fontFamily: "monospace" },
  propsText: { color: COLORS.purple, fontSize: 11.5, fontWeight: "600" },
  valText: { color: COLORS.greenText, fontSize: 12, fontFamily: "monospace" },
  gattActions: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 6 },
  codeBox: {
    backgroundColor: COLORS.panelDeep,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    padding: 10,
  },
  codeText: { color: COLORS.muted, fontSize: 11.5, fontFamily: "monospace" },
});
