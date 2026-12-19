import React from "react";
import { View, Text, StyleSheet } from "react-native";
import { StatusBar } from "expo-status-bar";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { NavigationContainer, DarkTheme } from "@react-navigation/native";
import { createBottomTabNavigator } from "@react-navigation/bottom-tabs";

import { COLORS } from "./src/theme";
import { RadarProvider, useRadar } from "./src/context/RadarContext";
import RadarScreen from "./src/screens/RadarScreen";
import ControlsScreen from "./src/screens/ControlsScreen";
import DevicesScreen from "./src/screens/DevicesScreen";
import MeshScreen from "./src/screens/MeshScreen";
import DeviceDetailModal from "./src/components/DeviceDetailModal";

const Tab = createBottomTabNavigator();

const RadarNavTheme = {
  ...DarkTheme,
  colors: {
    ...DarkTheme.colors,
    primary: COLORS.accent,
    background: COLORS.bg,
    card: COLORS.panel,
    text: COLORS.text,
    border: COLORS.border,
    notification: COLORS.green,
  },
};

function ToastBar() {
  const { toast } = useRadar();
  if (!toast) return null;
  return (
    <View style={styles.toastWrap} pointerEvents="none">
      <View style={styles.toastBox}>
        <Text style={styles.toastText}>{toast}</Text>
      </View>
    </View>
  );
}

function AppShell() {
  return (
    <View style={styles.root}>
      <StatusBar style="light" />
      <NavigationContainer theme={RadarNavTheme}>
        <Tab.Navigator
          screenOptions={({ route }) => ({
            headerStyle: {
              backgroundColor: COLORS.panel,
              borderBottomColor: COLORS.border,
              borderBottomWidth: 1,
            },
            headerTintColor: COLORS.text,
            headerTitleStyle: { fontWeight: "800", fontSize: 17 },
            tabBarShowLabel: false,
            tabBarStyle: {
              height: 68,
              backgroundColor: COLORS.panel,
              borderTopColor: COLORS.border,
              borderTopWidth: 1,
              paddingTop: 4,
              paddingBottom: 6,
            },
            tabBarIcon: ({ focused }) => {
              const symbols = {
                Radar: "◎",
                Controls: "⚡",
                Devices: "☰",
                Mesh: "⚙",
              };
              const color = focused ? COLORS.accent : COLORS.muted;
              return (
                <View style={styles.tabItem}>
                  <Text style={[styles.tabSym, { color }]}>{symbols[route.name]}</Text>
                  <Text style={[styles.tabLbl, { color, fontWeight: focused ? "800" : "500" }]}>
                    {route.name}
                  </Text>
                </View>
              );
            },
          })}
        >
          <Tab.Screen name="Radar" component={RadarScreen} options={{ title: "BT Radar" }} />
          <Tab.Screen name="Controls" component={ControlsScreen} options={{ title: "Smart Controls" }} />
          <Tab.Screen name="Devices" component={DevicesScreen} options={{ title: "BLE & Classic Scanner" }} />
          <Tab.Screen name="Mesh" component={MeshScreen} options={{ title: "Mesh & Settings" }} />
        </Tab.Navigator>
      </NavigationContainer>
      <ToastBar />
      <DeviceDetailModal />
    </View>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <RadarProvider>
        <AppShell />
      </RadarProvider>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  tabItem: {
    alignItems: "center",
    justifyContent: "center",
    minWidth: 72,
    paddingTop: 4,
  },
  tabSym: { fontSize: 21, lineHeight: 25 },
  tabLbl: { fontSize: 11.5, marginTop: 2 },
  toastWrap: {
    position: "absolute",
    top: 64,
    left: 16,
    right: 16,
    alignItems: "center",
    zIndex: 999,
  },
  toastBox: {
    maxWidth: 640,
    backgroundColor: "#0f2942",
    borderColor: COLORS.accentBorder,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 10,
  },
  toastText: { color: "#e0f2fe", fontSize: 13, fontWeight: "600", textAlign: "center" },
});
