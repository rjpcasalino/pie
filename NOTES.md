# Homenet Operational Notes

Host-specific quirks and operational reminders for systems managed or paired with `pie`.

## `bufflehead` (`192.168.12.122`) — Live TV & Networking
- **Ethernet priority:** `eno1` (`192.168.12.122`, metric `100`) is prioritized over `wlp0s20f3` (`192.168.12.93`, metric `500`), with `net.ipv4.ip_nonlocal_bind = 1` enabled.
- **Threadfin (`podman-threadfin.service`, `:34400`):** Mounts `/var/lib/jellyfin/iptv` at `/iptv:ro`. In `/var/lib/threadfin/conf/settings.json`, keep:
  - `"bindIpAddress": "192.168.12.122"`
  - `"httpThreadfinDomain": "192.168.12.122:34400"`
  - `"buffer": "vlc"` (handles upstream Wurl/FAST `#EXT-X-DISCONTINUITY` ad breaks that stall `ffmpeg -c copy` at ~90s).
- **Jellyfin Live TV:** Points to `http://192.168.12.122:34400/m3u/threadfin.m3u` and `http://192.168.12.122:34400/xmltv/threadfin.xml`.

## `porthole` (`192.168.12.138` wired / `192.168.12.139` Wi-Fi) — Pi 4B Touch Kiosk
- Runs NixOS 27.05 on the **6.12 LTS kernel** (generic 6.18 ARM64 kernel exceeds 64 MB and overflows Pi 4 U-Boot FDT memory).
- Wired Gigabit via `zits`'s `br0` bridge (`enp13s0f2u1u1` + `enp10s0`). Uses `/mnt/usb` (`PORTHOLE_ROOT`, 114 GB USB 3.2) for Chromium cache & backups.
- Keep `jellyfin-desktop.conf` `"userWebClient": "http://bufflehead.home.arpa:8096"` (avoid `https://watch.home.arpa` to prevent QtWebEngine Mixed Content image blocking).
- Prefer `nixos-rebuild boot` + reboot over `switch` for kernel/system updates:
  ```sh
  nixos-rebuild boot --flake ~/git/personal/pie#pi4B --target-host rjpc@192.168.12.138 --sudo
  ssh rjpc@192.168.12.138 'sudo systemctl reboot'
  ```

## `yang.home.arpa` (`192.168.12.69`) — Windows AI Host
- **Ollama (`D:\ollama\start-ollama.bat`):** Keep `OLLAMA_KEEP_ALIVE=-1` — the 2nd RX 7600 XT (`Bus 6`) is on a PCIe x1 slot, so cold-loading 30B models (`__KEEP_OLLAMA_MODEL_HOMENET_GEMMA4__`) takes ~20–30s if evicted.
- **Caddy HTTPS (`https://yang.home.arpa` → `:3000`):** Runs via the **`CaddyReverseProxy`** Windows Scheduled Task (`D:\caddy\start-caddy.bat`) with `ExecutionTimeLimit = PT0S` (overrides Windows's default 72h limit). If it ever times out:
  ```powershell
  Get-ScheduledTask -TaskName CaddyReverseProxy
  Start-ScheduledTask -TaskName CaddyReverseProxy
  ```
- **Glances (`:61208`):** Runs from `D:\glances\venv` via the `GlancesWebServer` startup Scheduled Task.

## Shared OpenCode Config (`opencode.jsonc`)
- [`opencode.jsonc`](./opencode.jsonc) is the single source of truth across homenet machines (`yang.home.arpa:11434`, `zits.home.arpa:11434`, `bufflehead.home.arpa:8085`).
- **`arty`** deploys it automatically via `arty.nix`; on **`zits`** (or macOS), symlink it:
  ```sh
  ln -sfn ~/git/personal/pie/opencode.jsonc ~/.config/opencode/opencode.jsonc
  ```
