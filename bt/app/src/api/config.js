import { Platform } from "react-native";

export const DEFAULT_NATIVE_HUB_URL = "http://bt.home.arpa:8080";
export const HUB_PRESETS = [
  { label: "Same Origin (Web)", url: "" },
  { label: "HTTP LAN (Expo Go / iOS)", url: "http://bt.home.arpa:8080" },
  { label: "HTTPS (CA-Trusted)", url: "https://bt.home.arpa" },
  { label: "Direct IPv4", url: "http://192.168.12.103:8080" },
];

export function getDefaultHubUrl() {
  if (Platform.OS === "web" && typeof window !== "undefined") {
    const host = window.location.hostname || "";
    // When running from expo start --web on localhost, talk to bt.home.arpa directly
    if (host === "localhost" || host === "127.0.0.1") {
      return DEFAULT_NATIVE_HUB_URL;
    }
    // Hosted directly on bt.home.arpa (HTTPS :443 or HTTP :8080): use same-origin relative URLs
    return "";
  }
  return DEFAULT_NATIVE_HUB_URL;
}
