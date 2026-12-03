# pie — Homelab NixOS Flake & Image Builder

NixOS flake for building and deploying homelab systems (ThinkPad X13s, `bufflehead` storage/media server, and Raspberry Pi fleet) with standard NixOS tools (`nixos-rebuild`), plus a shareable **ThinkPad X13s** NixOS installer ISO and Kiwix ZIM helper scripts.

Originally based on [plmercereau/nixos-pi-zero-2](https://github.com/plmercereau/nixos-pi-zero-2).

## Repository Setup

Enable the tracked git hooks once per clone:

```sh
git config core.hooksPath .githooks
```

The pre-commit hook automatically scrubs staged `.nix` wireless SSID/PSK values to avoid committing secrets.

## Hosts & Outputs

| Target | Arch | Role | Config |
| :--- | :--- | :--- | :--- |
| **`arty`** | `aarch64-linux` | Lenovo ThinkPad X13s (Snapdragon 8cx Gen 3 / SC8280XP) | `arty.nix` + `nixos-hardware` PR #1751 |
| **`x13s-iso`** | `aarch64-linux` | Shareable minimal NixOS installer ISO for ThinkPad X13s (Linux 6.18 LTS, SC8280XP DTB/firmware, TPM2 timeout fix, breathing red-dot sleep LED; no personal setup) | `x13s-iso.nix` |
| **`bufflehead`** | `x86_64-linux` | Storage/media server (Kiwix, OPDS, Immich, `btrfs`) | `bufflehead.nix` + Determinate Nix |
| **`zero2w`** (`nemo`) | `aarch64-linux` | Raspberry Pi Zero 2 W | `zero2w.nix` |
| **`zeroCool2w`** | `aarch64-linux` | Raspberry Pi Zero 2 W (`192.168.12.130`) | `zeroCool2w.nix` |
| **`pi3Bplus`** (`nintendo`) | `aarch64-linux` | Raspberry Pi 3B+ | `pi3Bplus.nix` |
| **`pi4B`** (`porthole`) | `aarch64-linux` | Raspberry Pi 4B 7" Touch Kiosk (`192.168.12.138` wired via `zits` `br0` / `192.168.12.139` Wi-Fi) | `pi4B.nix` |

## Deploying with `nixos-rebuild`

Colmena was retired in favor of standard `nixos-rebuild` (builds locally on the deployer and pushes to the target host):

```sh
nixos-rebuild switch --flake .#arty --target-host rjpc@192.168.12.131 --use-remote-sudo
nixos-rebuild switch --flake .#bufflehead --target-host rjpc@192.168.12.122 --use-remote-sudo
nixos-rebuild switch --flake .#pi4B --target-host rjpc@192.168.12.139 --use-remote-sudo
nixos-rebuild switch --flake .#zeroCool2w --target-host rjpc@192.168.12.130 --use-remote-sudo
```

## Building the ThinkPad X13s Installer ISO

Build a clean, shareable `aarch64-linux` NixOS minimal installer ISO for the Lenovo ThinkPad X13s (requires `aarch64-linux` host or `binfmt` emulation on `x86_64-linux`):

```sh
nix build .#x13s-iso
```

The resulting ISO is in `result/iso/`.

## Building Raspberry Pi SD Images

1. Update `<pi>.nix` (use `nmtui` on first login if Wi-Fi isn't pre-configured, and ensure an admin user with SSH/password is set).
2. Build the SD image:
   ```sh
   nix build -L .#nixosConfigurations.zero2w.config.system.build.sdImage
   ```
3. Flash to an SD card:
   ```sh
   DEVICE=/dev/<disk>
   sudo dd if=result/sd-image/<pi>.img of=$DEVICE bs=1M conv=fsync status=progress
   ```

## Kiwix ZIM Scripts

Helper scripts for maintaining offline documentation on `bufflehead`:
- `build-nixos-manual-zim.sh` — Builds a local NixOS manual ZIM archive.
- `build-expo-docs-zim.sh` — Builds a local Expo docs ZIM archive.
- `kiwix-sync.sh` / `kiwix-update.sh` — Syncs and updates ZIM libraries on `bufflehead`.

## Homelab Notes

### `yang.home.arpa` (Windows AI Host — `192.168.12.69`)
- **Ollama (`D:\ollama\start-ollama.bat`)**: Keep `OLLAMA_KEEP_ALIVE=-1` (keep models resident indefinitely) — the 2nd RX 7600 XT (`Bus 6`) is on a PCIe x1 slot, so cold-loading 30B models (`homelab-gemma4:latest`) takes ~20–30s if evicted.
- HTTPS on `https://yang.home.arpa` (ports 80/443 → Open WebUI on `:3000`) is served by Caddy via the **`CaddyReverseProxy`** Windows Scheduled Task (`D:\caddy\start-caddy.bat`).
- Windows Task Scheduler defaults to a 72-hour execution limit (`PT72H`), which will silently terminate Caddy (`LastTaskResult: 267014`). `ExecutionTimeLimit` is set to `PT0S` (unlimited) with automatic restarts enabled (`RestartCount = 3`, `RestartInterval = PT1M`).
- If `https://yang.home.arpa` times out while `:3000` / `:11434` are still reachable, check or restart the task:
  ```powershell
  Get-ScheduledTask -TaskName CaddyReverseProxy
  Start-ScheduledTask -TaskName CaddyReverseProxy
  ```

### Shared OpenCode Config (`opencode.jsonc`)
- [`opencode.jsonc`](./opencode.jsonc) is the single source of truth for OpenCode across homelab machines, using LAN hostnames (`yang.home.arpa:11434`, `zits.home.arpa:11434`, `bufflehead.home.arpa:8085`).
- **`arty`** deploys it automatically via `arty.nix` (`/etc/xdg/opencode/opencode.jsonc` → `~/.config/opencode/opencode.jsonc`).
- **`zits`** (and other machines like macOS) symlink `~/.config/opencode/opencode.jsonc` directly to this repo:
  ```sh
  ln -sfn ~/git/personal/pie/opencode.jsonc ~/.config/opencode/opencode.jsonc
  ```

### `porthole` (Pi 4B 7" Touch Kiosk — `192.168.12.138`)
- Runs NixOS 27.05 on the **6.12 LTS kernel** (generic 6.18 ARM64 kernel exceeds 64 MB and overflows Pi 4 U-Boot FDT memory).
- Wired Gigabit via `zits`'s `br0` bridge (`enp13s0f2u1u1` + `enp10s0`). Uses `/mnt/usb` (`PORTHOLE_ROOT`, 114 GB USB 3.2) for Chromium cache & backups.
- Deploy with `nixos-rebuild boot` (avoid `switch` over Wi-Fi):
  ```sh
  nixos-rebuild boot --flake ~/git/personal/pie#pi4B --target-host rjpc@192.168.12.138 --sudo
  ssh rjpc@192.168.12.138 'sudo systemctl reboot'
  ```

### `bufflehead` Live TV (Threadfin Proxy)
- `podman-threadfin.service` runs on port `34400` (`/var/lib/jellyfin/iptv` mounted at `/iptv:ro`) with **`"buffer": "vlc"`** in `/var/lib/threadfin/conf/settings.json` (VLC handles upstream Wurl/FAST `#EXT-X-DISCONTINUITY` ad breaks that stall `ffmpeg -c copy` at ~90s).
- Jellyfin Live TV points to `http://192.168.12.93:34400/m3u/threadfin.m3u` and `http://192.168.12.93:34400/xmltv/threadfin.xml`.
- On `porthole`, keep `jellyfin-desktop.conf` `"userWebClient": "http://bufflehead.home.arpa:8096"` (avoid `https://watch.home.arpa` to prevent QtWebEngine Mixed Content image blocking).
