# pie — Homenet NixOS Flake & Image Builder

NixOS flake for building and deploying homenet systems (`bufflehead`, ThinkPad X13s `arty`, and Raspberry Pi fleet) with standard `nixos-rebuild`, plus a shareable ThinkPad X13s installer ISO and Kiwix ZIM scripts. Originally based on [plmercereau/nixos-pi-zero-2](https://github.com/plmercereau/nixos-pi-zero-2).

See **[NOTES.md](./NOTES.md)** for host-specific operational notes (Threadfin, `porthole`, `yang`, and shared OpenCode config).

## Setup

Enable the pre-commit hook once per clone (scrubs staged `.nix` Wi-Fi SSID/PSK values):

```sh
git config core.hooksPath .githooks
```

## Hosts & Outputs

| Target | Arch | IP | Role | Config |
| :--- | :--- | :--- | :--- | :--- |
| **`bufflehead`** | `x86_64-linux` | `192.168.12.122` | Storage, media, Kiwix, Immich, Jellyfin, Homepage, Glances | `bufflehead.nix` |
| **`arty`** | `aarch64-linux` | `192.168.12.131` | Lenovo ThinkPad X13s (SC8280XP) | `arty.nix` |
| **`pi4B`** (`porthole`) | `aarch64-linux` | `192.168.12.138` | Raspberry Pi 4B 7" Touch Kiosk (wired via `zits` `br0`) | `pi4B.nix` |
| **`zeroCool2w`** | `aarch64-linux` | `192.168.12.130` | Raspberry Pi Zero 2 W | `zeroCool2w.nix` |
| **`zero2w`** (`nemo`) | `aarch64-linux` | DHCP | Raspberry Pi Zero 2 W | `zero2w.nix` |
| **`pi3Bplus`** (`nintendo`) | `aarch64-linux` | DHCP | Raspberry Pi 3B+ | `pi3Bplus.nix` |
| **`x13s-iso`** | `aarch64-linux` | — | Minimal ThinkPad X13s NixOS installer ISO | `x13s-iso.nix` |

## Deploying (`nixos-rebuild`)

Builds locally on the deployer and pushes to the target host:

```sh
nixos-rebuild switch --flake .#bufflehead --target-host rjpc@192.168.12.122 --sudo
nixos-rebuild switch --flake .#arty       --target-host rjpc@192.168.12.131 --sudo
nixos-rebuild boot   --flake .#pi4B       --target-host rjpc@192.168.12.138 --sudo
nixos-rebuild switch --flake .#zeroCool2w --target-host rjpc@192.168.12.130 --sudo
```

### Managing `arty` Locally

On `arty`, `/etc/nixos` is symlinked to `~/git/personal/pie` so local rebuilds and remote deploys from `zits` share a single source of truth:

```sh
# Standard local rebuild (reuses the cached cross-compiled kernel for fast config changes)
arty   # or: nixos-rebuild switch --flake /etc/nixos#arty --sudo

# Standalone native aarch64 kernel rebuild (if updating flake.lock / kernel while away from zits)
arty-native   # or: nixos-rebuild switch --flake /etc/nixos#arty-native --sudo
```

## Building Images

- **ThinkPad X13s ISO** (output in `result/iso/`):
  ```sh
  nix build .#x13s-iso
  ```
- **Raspberry Pi SD Image:**
  ```sh
  nix build -L .#nixosConfigurations.zero2w.config.system.build.sdImage
  sudo dd if=result/sd-image/<pi>.img of=/dev/<disk> bs=1M conv=fsync status=progress
  ```

## Kiwix ZIM Scripts

- `kiwix-sync.sh` / `kiwix-update.sh` — Sync and update upstream ZIM libraries on `bufflehead`.
- `build-nixos-manual-zim.sh`, `build-nix-docs-zims.sh`, `build-determinate-nix-zim.sh`, `build-expo-docs-zim.sh` — Custom offline ZIM builders.
