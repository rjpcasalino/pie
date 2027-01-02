{ config, pkgs, lib, forever-toons, forever-tunes, ... }:

{
  imports = [
    ./bh-hardware-configuration.nix
  ];

  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  boot.kernelPackages = pkgs.linuxPackages_latest;
  boot.kernelModules = [ "tcp_bbr" ];
  boot.kernel.sysctl = {
    "net.core.default_qdisc" = "fq";
    "net.ipv4.tcp_congestion_control" = "bbr";
    "net.ipv4.tcp_mtu_probing" = 1;
    "net.ipv4.tcp_reordering" = 12;
  };
  nix.settings = {
    connect-timeout = 5;
    stalled-download-timeout = 30;
    download-attempts = 3;
  };

  networking.hostName = "bufflehead";
  networking.wireless = {
    enable = true;
    userControlled = true;
    iwd.enable = false;
    scanOnLowSignal = true;
    secretsFile = "/etc/wpa_supplicant/wireless.env";
    networks = {
      "12AngryPeople" = {
        pskRaw = "ext:PSK";
      };
    };
  };

  networking.useDHCP = false;
  # Primary 2.5GbE USB NIC (Realtek RTL8156, 5c:85:7e:36:e6:48 -> eth25g0)
  networking.interfaces.eth25g0 = {
    useDHCP = false;
    ipv4.addresses = [
      {
        address = "192.168.12.122";
        prefixLength = 24;
      }
    ];
    ipv4.routes = [
      {
        address = "192.168.14.0";
        prefixLength = 24;
        via = "192.168.12.72";
      }
    ];
    ipv6.addresses = [
      {
        address = "2001:470:b:68e::122";
        prefixLength = 64;
      }
    ];
  };
  networking.defaultGateway = {
    address = "192.168.12.1";
    interface = "eth25g0";
  };
  networking.defaultGateway6 = {
    address = "fe80::ce28:aaff:fee7:afe0";
    interface = "eth25g0";
  };
  # Automatic fallbacks (onboard 1GbE + Wi-Fi) if USB 2.5GbE dongle is ever removed
  networking.interfaces.eno1.useDHCP = true;
  networking.interfaces.wlp0s20f3.useDHCP = true;
  networking.dhcpcd.extraConfig = ''
    interface eno1
      metric 300
    interface wlp0s20f3
      metric 500
  '';
  networking.dhcpcd.runHook = ''
    if [ "$interface" = "eno1" ] && { [ "$reason" = "BOUND" ] || [ "$reason" = "REBOOT" ] || [ "$reason" = "RENEW" ] || [ "$reason" = "REBIND" ]; }; then
      ${pkgs.iproute2}/bin/ip route replace 192.168.14.0/24 via 192.168.12.72 dev eno1 metric 300
    fi
  '';
  networking.nameservers = [ "192.168.12.80" "127.0.0.1" ];
  networking.enableIPv6 = true;
  # RFC 10076 + RFC 6724 address selection policy (LAN stays IPv6-first, WAN prefers fast IPv4 over 6in4)
  environment.etc."gai.conf".text = ''
    precedence ::1/128              120
    precedence fdc4:4ce2:f2f0::/48  115
    precedence 2001:470:b:68e::/64  110
    precedence ::ffff:0:0/96        100
    precedence ::/0                  40
    precedence 2002::/16              5
    precedence 2001::/32              5
    precedence fc00::/7               3
  '';
  networking.firewall.allowedTCPPorts = [ 53 80 443 2283 7211 8081 8085 8086 8097 8098 34400 ];
  networking.firewall.allowedUDPPorts = [ 53 5353 ];
  networking.firewall.enable = true;
  security.pki.certificateFiles = [ ./certs/rock-ca.crt ];
  services.gpm.enable = false;

  ## AVAHI MDNS / BONJOUR SERVICE (Allows LAN devices to resolve bufflehead.local without rock DNS)
  services.avahi = {
    enable = true;
    nssmdns4 = true;
    openFirewall = true;
    settings.publish = {
      "disable-publishing" = false;
      "disable-user-service-publishing" = false;
      "publish-addresses" = true;
      "publish-domain" = true;
      "publish-workstation" = true;
    };
  };


  i18n.defaultLocale = "en_US.UTF-8";

  console = {
    earlySetup = true;
    font = "${pkgs.terminus_font}/share/consolefonts/ter-v18n.psf.gz";
    packages = with pkgs; [ terminus_font ];
    keyMap = "us";
  };

  fonts.packages = with pkgs; [
    noto-fonts
  ];

  time.timeZone = "America/Los_Angeles";

  nixpkgs.hostPlatform = "x86_64-linux";
  nixpkgs.overlays = [
    (self: super: {
      mpv-unwrapped = super.mpv-unwrapped.override {
        libbluray = super.libbluray.override {
          withAACS = true;
          withBDplus = true;
        };
      };
    })
  ];
  nixpkgs.config.packageOverrides = pkgs: {
    vaapiIntel = pkgs.intel-vaapi-driver.override { enableHybridCodec = true; };
  };
  nixpkgs.config.allowUnfree = true;

  nix = {
    settings = {
      auto-optimise-store = true;
      trusted-users = [ "@wheel" ];
    };
    extraOptions = ''
      experimental-features = nix-command flakes
    '';
  };

  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver # LIBVA_DRIVER_NAME=iHD
      vaapiIntel # LIBVA_DRIVER_NAME=i965 (older but works better for Firefox/Chromium)
      libva-vdpau-driver
      libvdpau-va-gl
    ];
  };

  hardware.bluetooth = {
    enable = true;
    powerOnBoot = true;
    settings = {
      General = {
        Name = "Bufflehead";
        ControllerMode = "dual";
        JustWorksRepairing = "never";
        FastConnectable = false;
        Experimental = true;
      };
      Policy = { AutoEnable = true; };
      LE = { EnableAdvMonInterleaveScan = "1"; };
    };
  };

  hardware.enableAllFirmware = true;
  hardware.enableRedistributableFirmware = true;

  services.xserver = {
    enable = true;
    xkb.layout = "us";
    autorun = false;
    exportConfiguration = true;
    displayManager.startx.enable = true;
    windowManager.cwm.enable = true;
    videoDrivers = [ "modesetting" ];
  };

  ## MY BOOK 14.6TB BTRFS POOL
  fileSystems."/mnt/mybook" = {
    device = "/dev/disk/by-uuid/23e182bf-65d2-48c4-92b0-cda956920019";
    fsType = "btrfs";
    options = [ "compress=zstd" "noatime" "nofail" ];
  };

  ## SMART & BTRFS HEALTH MONITORING (/mnt/mybook + D4 SSD NVMe + local disks)
  services.smartd = {
    enable = true;
    autodetect = true;
    # Weekly short self-test (Sun 03:00), temp warn at 50C / crit at 55C, skip sleeping drives,
    # and mark autodetected USB/cold disks removable so unplugging a cold backup drive never spams open() errors
    defaults.monitored = "-d removable -a -o on -S on -n standby,q -s S/../../7/03 -W 4,50,55";
    devices = [
      {
        device = "/dev/disk/by-id/usb-TM_D4_SSD_20261022169D-0:0";
        options = "-d sntasmedia -a -W 5,65,75";
      }
      {
        device = "/dev/disk/by-id/usb-TM_D4_SSD_20261022169D-0:1";
        options = "-d sntasmedia -a -W 5,65,75";
      }
      {
        device = "/dev/disk/by-id/usb-TM_D4_SSD_20261022169D-0:2";
        options = "-d sntasmedia -a -W 5,65,75";
      }
    ];
  };
  services.btrfs.autoScrub = {
    enable = true;
    interval = "monthly";
    fileSystems = [ "/mnt/mybook" "/mnt/nvme-apps" "/mnt/nvme-dvr" ];
  };

  ## MINIDLNA
  services.minidlna = {
    enable = true;
    openFirewall = true;
    settings.media_dir = [ "/mnt/mybook/media" "/mnt/nvme-dvr" "/mnt/nvme-apps/photos" ];
    settings.inotify = "yes";
  };
  systemd.services.minidlna = {
    after = [ "mnt-mybook.mount" "mnt-nvme\\x2dapps.mount" "mnt-nvme\\x2ddvr.mount" ];
    wants = [ "mnt-mybook.mount" "mnt-nvme\\x2dapps.mount" "mnt-nvme\\x2ddvr.mount" ];
  };

  ## JELLYFIN MEDIA & LIVE OTA TV SERVER (Intel Quick Sync VAAPI)
  services.jellyfin = {
    enable = true;
    openFirewall = true;
  };
  users.users.jellyfin.extraGroups = [ "video" "render" "users" ];
  fileSystems."/var/cache/jellyfin/transcodes" = {
    device = "tmpfs";
    fsType = "tmpfs";
    options = [ "size=8G" "mode=0750" "uid=jellyfin" "gid=jellyfin" ];
  };
  systemd.services.jellyfin = {
    after = [ "mnt-mybook.mount" "mnt-nvme\\x2ddvr.mount" "var-cache-jellyfin-transcodes.mount" ];
    wants = [ "mnt-mybook.mount" "mnt-nvme\\x2ddvr.mount" "var-cache-jellyfin-transcodes.mount" ];
    environment.LIBVA_DRIVER_NAME = "iHD";
  };
  systemd.services.jellyfin-iptv-epg = {
    description = "Refresh Jellyfin curated IPTV M3U & rolling 48h XMLTV EPG";
    serviceConfig = {
      Type = "oneshot";
      User = "jellyfin";
      ExecStart = "${pkgs.python3}/bin/python3 /var/lib/jellyfin/iptv/update-iptv.py";
      ExecStartPost = "+${pkgs.bash}/bin/bash -c 'install -d -m 0755 /var/lib/iptv-public && install -m 0644 /var/lib/jellyfin/iptv/channels.m3u /var/lib/jellyfin/iptv/epg.xml /var/lib/iptv-public/'";
    };
  };
  systemd.timers.jellyfin-iptv-epg = {
    description = "Roll Jellyfin IPTV XMLTV guide every 6 hours";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "6h";
      Persistent = true;
    };
  };

  systemd.services.jellyfin-subtitles = {
    description = "Download missing English subtitles for all Jellyfin TV & Movies";
    serviceConfig = {
      Type = "oneshot";
      User = "rjpc";
      ExecStart = "${pkgs.python3Packages.subliminal}/bin/subliminal download -l en /mnt/mybook/media/TV /mnt/mybook/media/Movies /mnt/nvme-dvr/TV /mnt/nvme-dvr/Movies";
    };
  };
  systemd.timers.jellyfin-subtitles = {
    description = "Fetch missing English subtitles daily";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "03:30";
      Persistent = true;
    };
  };

  ## FOREVER TOONS — 24/7 CLASSIC CARTOON BROADCAST, VAULT & MeTV TOONS DVR (:8097 -> https://toons.home.arpa)
  systemd.services.forever-toons = {
    description = "Forever Toons 24/7 Virtual Cartoon Channel, Vault & MeTV Toons DVR";
    after = [ "network-online.target" "mnt-mybook.mount" "mnt-nvme\\x2ddvr.mount" ];
    wants = [ "network-online.target" "mnt-mybook.mount" "mnt-nvme\\x2ddvr.mount" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      LIBVA_DRIVER_NAME = "iHD";
      TOONS_PORT = "8097";
      TOONS_DATA_DIR = "/var/lib/forever-toons";
      TOONS_HLS_DIR = "/run/forever-toons/hls";
      TOONS_VAULT_DIR = "/mnt/nvme-dvr/Toons";
      TOONS_SCAN_DIRS = "/mnt/mybook/media/TV/Looney Tunes (1930),/mnt/mybook/media/TV/Tiny Toon Adventures (1990),/mnt/mybook/media/TV/Rocko's Modern Life (1993),/mnt/mybook/media/TV/Jonny Quest (1964),/mnt/mybook/media/TV/The Real Adventures of Jonny Quest (1996),/mnt/mybook/media/TV/Robotech (1985),/mnt/mybook/media/TV/Macross Plus (1994),/mnt/nvme-dvr/Toons,/mnt/mybook/media/Toons";
      TOONS_FFMPEG = "${pkgs.jellyfin-ffmpeg}/bin/ffmpeg";
      TOONS_FFPROBE = "${pkgs.jellyfin-ffmpeg}/bin/ffprobe";
      TOONS_VISION_URL = "http://yang.home.arpa:11434";
      TOONS_VISION_MODEL = "gemma4:31b";
      TOONS_FONT = "${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans-Bold.ttf";
    };
    serviceConfig = {
      Type = "simple";
      User = "rjpc";
      Group = "users";
      SupplementaryGroups = [ "video" "render" ];
      StateDirectory = "forever-toons";
      RuntimeDirectory = "forever-toons";
      ExecStart = "${pkgs.python3}/bin/python3 ${forever-toons}/server/forever_toons.py";
      Restart = "always";
      RestartSec = 3;
    };
  };

  ## FOREVER TUNES — 24/7 OWNED-MUSIC RADIO, UPnP/DLNA MEDIA SERVER & MARANTZ HEOS (:8098 -> https://tunes.home.arpa)
  systemd.services.forever-tunes = {
    description = "Forever Tunes 24/7 Owned-Music Radio, UPnP/DLNA Server & Marantz HEOS Controller";
    after = [ "network-online.target" "mnt-mybook.mount" ];
    wants = [ "network-online.target" "mnt-mybook.mount" ];
    wantedBy = [ "multi-user.target" ];
    path = with pkgs; [ android-tools openssh coreutils ];
    environment = {
      PYTHONUNBUFFERED = "1";
      TUNES_PORT = "8098";
      TUNES_ADB_HOME = "/var/lib/tv-control/adb";
      TUNES_ALEXA_PORT = "8099";
      TUNES_HOST_IP = "192.168.12.122";
      TUNES_BASE_URL = "http://192.168.12.122:8098";
      TUNES_MUSIC_DIR = "/mnt/mybook/media/Music";
      TUNES_DATA_DIR = "/var/lib/forever-tunes";
      TUNES_FFMPEG = "${pkgs.jellyfin-ffmpeg}/bin/ffmpeg";
      TUNES_FFPROBE = "${pkgs.jellyfin-ffmpeg}/bin/ffprobe";
      TUNES_MARANTZ_IP = "192.168.12.2";
    };
    serviceConfig = {
      Type = "simple";
      User = "rjpc";
      Group = "users";
      StateDirectory = "forever-tunes";
      EnvironmentFile = "-/var/lib/forever-tunes/alexa.env";
      ExecStart = "${pkgs.python3}/bin/python3 ${forever-tunes}/server/forever_tunes.py";
      Restart = "always";
      RestartSec = 3;
    };
  };

  ## FOREVER TUNES CLOUDFLARE TUNNEL — HTTPS endpoint for Alexa AudioPlayer Skill (127.0.0.1:8099 ONLY)
  systemd.services.forever-tunes-tunnel = let
    tunnelScript = pkgs.writeShellScript "forever-tunes-tunnel" ''
      set -euo pipefail
      ENV_FILE="/var/lib/forever-tunes/cf-tunnel.env"
      URL_FILE="/var/lib/forever-tunes/public_url.txt"
      if [ -f "$ENV_FILE" ]; then
        # shellcheck disable=SC1090
        source "$ENV_FILE"
        if [ -n "''${PUBLIC_URL:-}" ]; then
          printf '%s\n' "$PUBLIC_URL" > "$URL_FILE"
        fi
        if [ -n "''${TUNNEL_TOKEN:-}" ]; then
          exec ${pkgs.cloudflared}/bin/cloudflared tunnel --no-autoupdate run --token "$TUNNEL_TOKEN"
        fi
      fi
      # Zero-config Quick Tunnel fallback (captures https://<id>.trycloudflare.com into public_url.txt)
      rm -f "$URL_FILE"
      exec ${pkgs.cloudflared}/bin/cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8099 2>&1 \
        | while IFS= read -r line; do
            printf '%s\n' "$line"
            if [[ "$line" =~ (https://[a-z0-9-]+\.trycloudflare\.com) ]]; then
              printf '%s\n' "''${BASH_REMATCH[1]}" > "$URL_FILE"
            fi
          done
    '';
  in {
    description = "Cloudflare Tunnel for Forever Tunes Alexa AudioPlayer Skill (localhost:8099 only)";
    after = [ "network-online.target" "forever-tunes.service" ];
    wants = [ "network-online.target" "forever-tunes.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "simple";
      User = "rjpc";
      Group = "users";
      StateDirectory = "forever-tunes";
      ExecStart = "${tunnelScript}";
      Restart = "always";
      RestartSec = 5;
    };
  };

  ## KIWIX OFFLINE KNOWLEDGE SERVER
  services.kiwix-serve = {
    enable = true;
    port = 8085;
    openFirewall = true;
    libraryPath = "/mnt/wdblack/kiwix/library.xml";
    extraArgs = [ "-M" ];
  };
  systemd.services.kiwix-serve = {
    after = [ "mnt-wdblack.mount" ];
    wants = [ "mnt-wdblack.mount" ];
  };

  ## OPDS READING ROOM SERVER (KOReader / Kindle)
  systemd.services.opds-server = {
    description = "Bufflehead OPDS 1.2 Reading Room Server";
    after = [ "network.target" "mnt-wdblack.mount" ];
    wants = [ "mnt-wdblack.mount" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 /home/rjpc/.local/bin/opds-server.py";
      Restart = "on-failure";
      RestartSec = 5;
      User = "rjpc";
    };
  };

  ## KIWIX AUTOMATIC UPDATE SERVICE & TIMER
  systemd.services.kiwix-update = {
    description = "Synchronize Kiwix ZIM Knowledge Bases with Upstream";
    after = [ "network-online.target" "mnt-wdblack.mount" ];
    wants = [ "network-online.target" "mnt-wdblack.mount" ];
    path = with pkgs; [ bash curl kiwix-tools gnugrep coreutils systemd gawk ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "/opt/kiwix/kiwix-update.sh";
      User = "root";
    };
  };

  systemd.timers.kiwix-update = {
    description = "Weekly Kiwix Knowledge Base Synchronization Timer";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "Sun *-*-* 03:00:00";
      Persistent = true;
    };
  };

  ## IMMICH PHOTO MANAGEMENT SERVER
  services.postgresql.package = pkgs.postgresql_16;
  services.immich = {
    enable = true;
    host = "0.0.0.0";
    port = 2283;
    mediaLocation = "/mnt/wdblack/immich";
    openFirewall = true;
    machine-learning.enable = false;
  };
  systemd.services.immich-server = {
    after = [ "mnt-wdblack.mount" ];
    wants = [ "mnt-wdblack.mount" ];
    environment.IMMICH_MACHINE_LEARNING_URL = lib.mkForce "http://yang.home.arpa:3003";
  };

  ## PLUG-AND-INGEST SD/MICROSD CAMERA CARD DROP-BOX + PERSISTENT 2.5GbE USB NIC NAME + WD MY BOOK USB MASS-STORAGE CAP
  services.udev.extraRules = ''
    SUBSYSTEM=="net", ACTION=="add", ATTR{address}=="5c:85:7e:36:e6:48", NAME="eth25g0"
    ACTION=="add|change", SUBSYSTEM=="block", KERNEL=="sd[a-z]", ATTRS{idVendor}=="1058", ATTRS{idProduct}=="25ee", ATTR{queue/max_sectors_kb}="240"
    SUBSYSTEM=="block", KERNEL=="mmcblk[0-9]p[0-9]*", ACTION=="add", TAG+="systemd", ENV{SYSTEMD_WANTS}+="sdcard-ingest@%k.service"
  '';

  systemd.services."sdcard-ingest@" = {
    description = "Auto-Ingest Camera SD/microSD Card (%I) into Immich and /mnt/mybook Archive";
    after = [ "immich-server.service" "postgresql.service" "mnt-mybook.mount" ];
    wants = [ "immich-server.service" ];
    path = with pkgs; [ bash coreutils curl util-linux python3 sudo config.services.postgresql.package ];
    serviceConfig = {
      Type = "oneshot";
      User = "root";
      ExecStart = "${pkgs.python3}/bin/python3 /etc/immich-sdcard-ingest.py %I";
    };
  };

  environment.etc."immich-sdcard-ingest.py" = {
    mode = "0755";
    text = ''
      #!/usr/bin/env python3
      import concurrent.futures
      import datetime
      import hashlib
      import json
      import os
      import secrets
      import shutil
      import subprocess
      import sys
      import time
      import urllib.request

      IMMICH_URL = "http://127.0.0.1:2283"
      STATE_DIR = "/var/lib/immich-ingest"
      KEY_FILE = os.path.join(STATE_DIR, "api.key")
      CACHE_FILE = os.path.join(STATE_DIR, "uploaded-cache.json")
      LOG_FILE = os.path.join(STATE_DIR, "ingest.log")
      ARCHIVE_ROOT = "/mnt/mybook/archive/sdcard-imports"
      ALBUM_NAME = "Camera SD Imports"
      MEDIA_EXTS = {
          ".jpg", ".jpeg", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf",
          ".rw2", ".pef", ".raf", ".heic", ".heif", ".png", ".mp4", ".mov",
          ".m4v", ".avi", ".mts", ".m2ts", ".3gp", ".wav"
      }

      def log(msg):
          ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
          line = f"[{ts}] {msg}"
          print(line, flush=True)
          try:
              os.makedirs(STATE_DIR, exist_ok=True)
              with open(LOG_FILE, "a") as f:
                  f.write(line + "\n")
          except Exception:
              pass

      def ensure_api_key():
          os.makedirs(STATE_DIR, exist_ok=True)
          os.chmod(STATE_DIR, 0o700)
          if os.path.exists(KEY_FILE):
              token = open(KEY_FILE).read().strip()
              if token:
                  try:
                      req = urllib.request.Request(f"{IMMICH_URL}/api/users/me", headers={"x-api-key": token})
                      with urllib.request.urlopen(req, timeout=5) as resp:
                          if resp.status == 200:
                              return token
                  except Exception:
                      pass
          token = secrets.token_urlsafe(32).replace("-", "").replace("_", "")
          digest_hex = hashlib.sha256(token.encode()).hexdigest()
          sql = (
              "DELETE FROM api_key WHERE name='bufflehead-sdcard-ingest'; "
              "INSERT INTO api_key (name, key, \"userId\", permissions) "
              f"SELECT 'bufflehead-sdcard-ingest', decode('{digest_hex}', 'hex'), id, '{{all}}' "
              "FROM \"user\" WHERE \"isAdmin\" = true ORDER BY \"createdAt\" ASC LIMIT 1;"
          )
          subprocess.run(["sudo", "-u", "postgres", "psql", "-d", "immich", "-tAc", sql], check=True)
          with open(KEY_FILE, "w") as f:
              f.write(token + "\n")
          os.chmod(KEY_FILE, 0o600)
          return token

      def ensure_album(token):
          req = urllib.request.Request(f"{IMMICH_URL}/api/albums", headers={"x-api-key": token})
          with urllib.request.urlopen(req, timeout=10) as resp:
              albums = json.loads(resp.read().decode())
          for a in albums:
              if a.get("albumName") == ALBUM_NAME:
                  return a["id"]
          body = json.dumps({
              "albumName": ALBUM_NAME,
              "description": "Automatically ingested from SD/microSD cards inserted into bufflehead"
          }).encode()
          req = urllib.request.Request(
              f"{IMMICH_URL}/api/albums",
              data=body,
              headers={"x-api-key": token, "Content-Type": "application/json"},
              method="POST"
          )
          with urllib.request.urlopen(req, timeout=10) as resp:
              return json.loads(resp.read().decode())["id"]

      def add_to_album(token, album_id, asset_ids):
          if not asset_ids:
              return
          for i in range(0, len(asset_ids), 100):
              chunk = asset_ids[i:i + 100]
              body = json.dumps({"ids": chunk}).encode()
              req = urllib.request.Request(
                  f"{IMMICH_URL}/api/albums/{album_id}/assets",
                  data=body,
                  headers={"x-api-key": token, "Content-Type": "application/json"},
                  method="PUT"
              )
              try:
                  urllib.request.urlopen(req, timeout=15).read()
              except Exception as e:
                  log(f"WARN: album add error: {e}")

      def main():
          part = sys.argv[1] if len(sys.argv) > 1 else "mmcblk0p1"
          part = os.path.basename(part)
          dev = f"/dev/{part}"
          if not os.path.exists(dev):
              log(f"Device {dev} does not exist; exiting.")
              return 0

          for _ in range(15):
              try:
                  urllib.request.urlopen(f"{IMMICH_URL}/api/server/ping", timeout=3).read()
                  break
              except Exception:
                  time.sleep(2)

          uuid = subprocess.run(
              ["blkid", "-s", "UUID", "-o", "value", dev],
              capture_output=True, text=True
          ).stdout.strip() or part

          mnt = f"/run/sdcard-ingest/{part}"
          os.makedirs(mnt, exist_ok=True)
          mounted = False
          try:
              subprocess.run(["mount", "-o", "ro", dev, mnt], check=True)
              mounted = True
              log(f"Mounted {dev} (UUID={uuid}) read-only at {mnt}")

              media_files = []
              for root, dirs, files in os.walk(mnt):
                  dirs[:] = [d for d in dirs if not d.startswith(".") and d != "System Volume Information"]
                  for fn in sorted(files):
                      if fn.startswith(".") or fn.startswith("._"):
                          continue
                      ext = os.path.splitext(fn)[1].lower()
                      if ext in MEDIA_EXTS:
                          full = os.path.join(root, fn)
                          rel = os.path.relpath(full, mnt)
                          media_files.append((full, rel))

              log(f"Discovered {len(media_files)} media files on {dev} (UUID={uuid})")
              if not media_files:
                  return 0

              # 1. Archival copy to /mnt/mybook/archive/sdcard-imports/<UUID>/
              archived_new = 0
              if os.path.ismount("/mnt/mybook"):
                  card_archive = os.path.join(ARCHIVE_ROOT, uuid)
                  for full, rel in media_files:
                      dst = os.path.join(card_archive, rel)
                      st = os.stat(full)
                      if not os.path.exists(dst) or os.path.getsize(dst) != st.st_size:
                          os.makedirs(os.path.dirname(dst), exist_ok=True)
                          shutil.copy2(full, dst)
                          archived_new += 1
                  subprocess.run(["chown", "-R", "rjpc:users", card_archive], check=False)
                  log(f"Archive sync to {card_archive} complete ({archived_new} new files copied)")

              # 2. Immich upload
              token = ensure_api_key()
              album_id = ensure_album(token)
              cache = {}
              if os.path.exists(CACHE_FILE):
                  try:
                      cache = json.load(open(CACHE_FILE))
                  except Exception:
                      cache = {}

              to_upload = []
              cached_skip = 0
              for full, rel in media_files:
                  st = os.stat(full)
                  ck = f"{uuid}:{rel}:{st.st_size}:{int(st.st_mtime)}"
                  if ck in cache:
                      cached_skip += 1
                  else:
                      to_upload.append((full, rel, st, ck))

              log(f"Immich ingest: {len(to_upload)} to process, {cached_skip} already in local cache")

              def upload_one(item):
                  full, rel, st, ck = item
                  h = hashlib.sha1()
                  with open(full, "rb") as f:
                      while chunk := f.read(1048576):
                          h.update(chunk)
                  sha1 = h.hexdigest()
                  mtime_iso = datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                  dev_asset_id = f"sdcard-{uuid}-{rel}-{st.st_size}"
                  cmd = [
                      "curl", "-sS", "-X", "POST", f"{IMMICH_URL}/api/assets",
                      "-H", f"x-api-key: {token}",
                      "-H", f"x-immich-checksum: {sha1}",
                      "-F", f"assetData=@{full}",
                      "-F", f"deviceAssetId={dev_asset_id}",
                      "-F", "deviceId=bufflehead-sdcard-ingest",
                      "-F", f"fileCreatedAt={mtime_iso}",
                      "-F", f"fileModifiedAt={mtime_iso}",
                  ]
                  res = subprocess.run(cmd, capture_output=True, text=True)
                  if res.returncode != 0:
                      return (ck, None, f"curl error: {res.stderr}")
                  try:
                      data = json.loads(res.stdout)
                      return (ck, data.get("id"), data.get("status", "unknown"))
                  except Exception:
                      return (ck, None, f"bad json: {res.stdout[:120]}")

              created = 0
              duplicates = 0
              errors = 0
              asset_ids = []
              with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                  for idx, (ck, aid, status) in enumerate(ex.map(upload_one, to_upload), 1):
                      if aid:
                          cache[ck] = aid
                          asset_ids.append(aid)
                          if status == "created":
                              created += 1
                          else:
                              duplicates += 1
                      else:
                          errors += 1
                          log(f"WARN: failed {ck}: {status}")
                      if idx % 50 == 0 or idx == len(to_upload):
                          log(f"Progress: {idx}/{len(to_upload)} (created={created}, duplicate={duplicates}, errors={errors})")

              with open(CACHE_FILE, "w") as f:
                  json.dump(cache, f)

              add_to_album(token, album_id, asset_ids)
              log(f"DONE {dev} (UUID={uuid}): total={len(media_files)}, archived_new={archived_new}, immich_created={created}, immich_duplicate={duplicates}, cached_skip={cached_skip}, errors={errors}")
          finally:
              if mounted:
                  subprocess.run(["umount", mnt], check=False)
                  log(f"Unmounted {mnt} cleanly (card is safe to remove)")
          return 0

      if __name__ == "__main__":
          sys.exit(main())
    '';
  };

  ## IMMICH FOLIO — OFF-THE-SHELF LAN PUBLIC PHOTO GALLERY (replaces custom /lan script)
  virtualisation.podman.enable = true;
  virtualisation.oci-containers = {
    backend = "podman";
    containers.immich-folio = {
      image = "ghcr.io/ralksta/immich-folio:0.23";
      autoStart = true;
      extraOptions = [ "--network=host" ];
      environmentFiles = [ "/var/lib/immich-folio/secrets.env" ];
      volumes = [ "/var/lib/immich-folio/content:/app/content:rw" ];
    };
    containers.threadfin = {
      image = "docker.io/fyb3roptik/threadfin:latest";
      autoStart = true;
      extraOptions = [ "--network=host" ];
      environment = {
        TZ = "America/Los_Angeles";
        THREADFIN_PORT = "34400";
        THREADFIN_BIND_IP_ADDRESS = "192.168.12.122";
      };
      volumes = [
        "/var/lib/threadfin/conf:/home/threadfin/conf:rw"
        "/var/lib/threadfin/tmp:/tmp/threadfin:rw"
        "/var/lib/jellyfin/iptv:/iptv:ro"
      ];
    };
  };
  systemd.tmpfiles.rules = [
    "d /var/lib/threadfin 0755 root root -"
    "d /var/lib/threadfin/conf 0777 root root -"
    "d /var/lib/threadfin/tmp 0777 root root -"
  ];

  # Keep Threadfin stream buffers in RAM (saves SSD wear, faster zapping)
  fileSystems."/var/lib/threadfin/tmp" = {
    device = "tmpfs";
    fsType = "tmpfs";
    options = [ "size=1G" "mode=0777" ];
  };
  systemd.services.podman-immich-folio = {
    after = [ "immich-server.service" "network-online.target" ];
    wants = [ "immich-server.service" ];
  };
  systemd.services.podman-threadfin = {
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
  };

  # Reap orphaned VLC processes inside the threadfin container when no :34400 clients are connected
  systemd.services.threadfin-vlc-reaper = {
    description = "Reap stale VLC processes in Threadfin when no clients are connected";
    path = [ pkgs.iproute2 pkgs.podman ];
    serviceConfig.Type = "oneshot";
    script = ''
      if [ -z "$(ss -Htn state established '( sport = :34400 )')" ]; then
        if podman exec threadfin pgrep -x vlc >/dev/null 2>&1; then
          echo "No active :34400 clients; killing orphaned threadfin vlc processes"
          podman exec threadfin pkill -9 -x vlc || true
        fi
      fi
    '';
  };
  systemd.timers.threadfin-vlc-reaper = {
    description = "Periodically reap orphaned Threadfin VLC processes";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "5m";
      OnUnitActiveSec = "5m";
      Unit = "threadfin-vlc-reaper.service";
    };
  };
  boot.kernel.sysctl."net.ipv4.ip_nonlocal_bind" = 1;

  ## VAULTWARDEN PASSWORD MANAGER
  services.vaultwarden = {
    enable = true;
    config = {
      ROCKET_ADDRESS = "127.0.0.1";
      ROCKET_PORT = 8222;
      DOMAIN = "https://vault.home.arpa";
      SIGNUPS_ALLOWED = false;
      INVITATIONS_ALLOWED = true;
      SHOW_PASSWORD_HINT = false;
    };
  };

  ## VAULTWARDEN NIGHTLY BACKUP SERVICE & TIMER
  systemd.services.vaultwarden-backup = {
    description = "Backup Vaultwarden SQLite Database and Data to Rock Vault";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    path = with pkgs; [ bash coreutils gnutar gzip iputils openssh sqlite.bin ];
    serviceConfig = {
      Type = "oneshot";
      User = "root";
      ExecStart = pkgs.writeShellScript "vaultwarden-backup.sh" ''
        set -euo pipefail
        DATA_DIR="/var/lib/bitwarden_rs"
        if [ -d "/var/lib/vaultwarden" ]; then
          DATA_DIR="/var/lib/vaultwarden"
        fi
        BACKUP_DIR="/var/backup/vaultwarden"
        mkdir -p "$BACKUP_DIR"
        chmod 700 "$BACKUP_DIR"

        # 1. Atomic SQLite online backup
        if [ -f "$DATA_DIR/db.sqlite3" ]; then
          sqlite3 "$DATA_DIR/db.sqlite3" ".backup '$BACKUP_DIR/db.sqlite3'"
        fi

        # 2. Archive RSA keys and attachments
        if [ -d "$DATA_DIR" ]; then
          tar -czf "$BACKUP_DIR/vaultwarden-data.tar.gz" \
            -C "$DATA_DIR" \
            --exclude='*.sqlite3*' \
            . 2>/dev/null || true
        fi

        # 3. Synchronize to rock.home.arpa:/vault/vaultwarden/ (encrypted softraid0)
        if ping -c 1 -W 2 192.168.12.80 >/dev/null 2>&1; then
          ssh -i /root/.ssh/id_ed25519 -o StrictHostKeyChecking=no root@192.168.12.80 "mkdir -p /vault/vaultwarden && chmod 700 /vault/vaultwarden"
          scp -i /root/.ssh/id_ed25519 -o StrictHostKeyChecking=no "$BACKUP_DIR"/* root@192.168.12.80:/vault/vaultwarden/
        fi
      '';
    };
  };

  systemd.timers.vaultwarden-backup = {
    description = "Nightly Vaultwarden Backup Timer";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 04:00:00";
      Persistent = true;
    };
  };

  ## CADDY SECURE REVERSE PROXY (:443)
  services.caddy = {
    enable = true;
    extraConfig = ''
      kiwix.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8085
      }

      http://photos.home.arpa, http://immich.home.arpa, http://192.168.12.122, http://bufflehead.local, http://photos.local {
        redir /lan http://{host}:7211/ 302
        redir /lan/ http://{host}:7211/ 302
        handle_path /iptv/* {
          root * /var/lib/iptv-public
          file_server
        }
        handle {
          reverse_proxy 127.0.0.1:2283
        }
      }

      https://photos.home.arpa, https://immich.home.arpa, https://192.168.12.122, https://bufflehead.local {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        redir /lan http://{host}:7211/ 302
        redir /lan/ http://{host}:7211/ 302
        handle {
          reverse_proxy 127.0.0.1:2283
        }
      }

      gallery.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:7211
      }

      tv.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy http://192.168.12.92:9981
      }

      watch.home.arpa, jellyfin.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8096
      }

      toons.home.arpa, toon.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8097 {
          flush_interval -1
        }
      }

      tunes.home.arpa, fm.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8098 {
          flush_interval -1
        }
      }

      vault.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8222
      }

      http://127.0.0.1:61215 {
        root * /var/lib/fleet-net-speed
        file_server
      }

      home.home.arpa, dash.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        handle_path /net/* {
          root * /var/lib/fleet-net-speed
          file_server
        }
        handle /net {
          redir /net/ 308
        }
        handle_path /tv/* {
          reverse_proxy 127.0.0.1:61216
        }
        handle /tv {
          redir /tv/ 308
        }
        handle /sessions* {
          reverse_proxy 127.0.0.1:61216
        }
        handle /steward {
          redir /steward/ 308
        }
        handle /steward/* {
          reverse_proxy 127.0.0.1:61216
        }
        handle /ssh {
          redir /ssh/ 308
        }
        handle_path /ssh/* {
          reverse_proxy 127.0.0.1:7681
        }
        handle {
          reverse_proxy 127.0.0.1:8082
        }
      }

      jenkins.home.arpa, ci.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8092
      }

      status.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:3001
      }

      git.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:3002
      }

      sql.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:5050
      }

      ssh.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:7681
      }
    '';
  };

  ## PGADMIN 4 — POSTGRESQL WEB UI (https://sql.home.arpa, replaces rock-sql)
  services.pgadmin = {
    enable = true;
    port = 5050;
    openFirewall = false;
    initialEmail = "ryan@rjpc.net";
    initialPasswordFile = "/etc/pgadmin-initial-password";
    settings = {
      DEFAULT_SERVER = "127.0.0.1";
    };
  };

  ## FORGEJO — SELF-HOSTED GIT FORGE (https://git.home.arpa, replaces rock-gitweb)
  services.forgejo = {
    enable = true;
    database.type = "sqlite3";
    lfs.enable = true;
    settings = {
      DEFAULT.APP_NAME = "12AngryPeople Git";
      server = {
        DOMAIN = "git.home.arpa";
        ROOT_URL = "https://git.home.arpa/";
        HTTP_ADDR = "127.0.0.1";
        HTTP_PORT = 3002;
        SSH_DOMAIN = "git.home.arpa";
      };
      service = {
        DISABLE_REGISTRATION = true;
      };
      repository = {
        ENABLE_PUSH_CREATE_USER = true;
        ENABLE_PUSH_CREATE_ORG = true;
        DEFAULT_PUSH_CREATE_PRIVATE = true;
      };
      actions = {
        ENABLED = true;
        DEFAULT_ACTIONS_URL = "https://data.forgejo.org";
      };
    };
  };

  ## JENKINS — AGENT PIPELINES & JOB AUDITOR (https://jenkins.home.arpa, controller on NVMe + yang-gpu agent)
  services.jenkins = {
    enable = true;
    home = "/mnt/nvme-apps/jenkins";
    listenAddress = "127.0.0.1";
    port = 8092;
    withCLI = true;
    packages = with pkgs; [ git openssh curl jq python3 bash coreutils ];
    extraJavaOptions = [
      "-Xms256m"
      "-Xmx1024m"
      "-Djava.awt.headless=true"
      "-Djenkins.install.runSetupWizard=false"
      "-Dhudson.model.DirectoryBrowserSupport.CSP="
    ];
  };
  systemd.services.jenkins = {
    after = [ "mnt-nvme\\x2dapps.mount" ];
    wants = [ "mnt-nvme\\x2dapps.mount" ];
    serviceConfig.ExecStartPre = let
      initGroovy = pkgs.writeText "01-homenet-security.groovy" ''
        import jenkins.model.*
        import hudson.security.*

        def instance = Jenkins.get()
        def passFile = new File("/var/lib/jenkins-secrets/admin-pass")
        if (passFile.exists()) {
          def pass = passFile.text.trim()
          def hudsonRealm = instance.getSecurityRealm()
          if (!(hudsonRealm instanceof HudsonPrivateSecurityRealm)) {
            hudsonRealm = new HudsonPrivateSecurityRealm(false)
            instance.setSecurityRealm(hudsonRealm)
          }
          if (hudsonRealm.getUser("rjpc") == null) {
            hudsonRealm.createAccount("rjpc", pass)
          }
          def strategy = new FullControlOnceLoggedInAuthorizationStrategy()
          strategy.setAllowAnonymousRead(false)
          instance.setAuthorizationStrategy(strategy)
        }
        def jlc = JenkinsLocationConfiguration.get()
        if (jlc != null) {
          jlc.setUrl("https://jenkins.home.arpa/")
          jlc.setAdminAddress("rjpc@home.arpa")
          jlc.save()
        }
        instance.save()
      '';
    in [
      "+${pkgs.writeShellScript "jenkins-bootstrap-init" ''
        set -euo pipefail
        mkdir -p /var/lib/jenkins-secrets /mnt/nvme-apps/jenkins/init.groovy.d
        if [ ! -s /var/lib/jenkins-secrets/admin-pass ]; then
          ${pkgs.openssl}/bin/openssl rand -base64 18 | tr -d '/+=\n' | head -c 20 > /var/lib/jenkins-secrets/admin-pass
          printf '\n' >> /var/lib/jenkins-secrets/admin-pass
        fi
        chown -R jenkins:jenkins /var/lib/jenkins-secrets /mnt/nvme-apps/jenkins
        chmod 0700 /var/lib/jenkins-secrets
        chmod 0600 /var/lib/jenkins-secrets/admin-pass
        cp -f ${initGroovy} /mnt/nvme-apps/jenkins/init.groovy.d/01-homenet-security.groovy
        chown jenkins:jenkins /mnt/nvme-apps/jenkins/init.groovy.d/01-homenet-security.groovy
      ''}"
    ];
  };

  ## HOMEPAGE — HOMENET SINGLE-PANE DASHBOARD (https://home.home.arpa)
  services.homepage-dashboard = {
    enable = true;
    listenPort = 8082;
    openFirewall = false;
    allowedHosts = "home.home.arpa,dash.home.arpa,bufflehead.home.arpa,bufflehead.local,192.168.12.122:8082,localhost:8082";
    environmentFiles = [ "/var/lib/homepage-dashboard/secrets.env" ];
    settings = {
      title = "12AngryPeople Homenet";
      theme = "dark";
      color = "slate";
      headerStyle = "clean";
      layout = {
        "Core Infrastructure" = { style = "row"; columns = 3; };
        "Home Services & Media" = { style = "row"; columns = 3; };
        "TVs & Audio" = { style = "row"; columns = 3; };
        "AI & Compute" = { style = "row"; columns = 3; };
        "Observability & Tools" = { style = "row"; columns = 3; };
        "1AngryPerson (Secondary ISP)" = { style = "row"; columns = 2; };
        "LAN Fleet Health" = { style = "row"; columns = 2; };
      };
    };
    widgets = [
      {
        resources = {
          label = "bufflehead";
          cpu = true;
          memory = true;
          expanded = true;
          disk = [ "/" "/mnt/mybook" ];
        };
      }
      {
        # Note: /mnt/wdblack is the bind mount of /mnt/nvme-apps (D4 SSD Bay 2, 1TB Optimus 5100);
        # GNU df deduplicates same-device mounts to the shorter path, so Homepage fsSize() keys it as /mnt/wdblack.
        # /mnt/nvme-dvr is D4 SSD Bay 3 (1TB Lexar NQ780) for Forever Toons DVR, Live TV DVR & fast ripped media.
        resources = {
          label = "D4 SSD (NVMe)";
          expanded = true;
          disk = [ "/mnt/wdblack" "/mnt/nvme-dvr" "/mnt/nvme-fast" ];
        };
      }
      {
        datetime = {
          text_size = "lg";
          format = {
            dateStyle = "medium";
            timeStyle = "short";
          };
        };
      }
    ];
    services = [
      {
        "Core Infrastructure" = [
          {
            "AdGuard Home (rock)" = {
              icon = "adguard-home.png";
              href = "https://rock.home.arpa";
              description = "Primary DNS & Ad Blocking (656k+ rules)";
              widget = {
                type = "adguard";
                url = "https://rock.home.arpa";
                username = "{{HOMEPAGE_VAR_ADGUARD_USER}}";
                password = "{{HOMEPAGE_VAR_ADGUARD_PASS}}";
              };
            };
          }
          {
            "Uptime Kuma" = {
              icon = "uptime-kuma.png";
              href = "https://status.home.arpa";
              description = "Fleet Uptime, Ping & Service Monitors";
            };
          }
          {
            "Vaultwarden" = {
              icon = "vaultwarden.png";
              href = "https://vault.home.arpa";
              description = "Self-Hosted Password Manager";
            };
          }
        ];
      }
      {
        "Home Services & Media" = [
          {
            "Immich Photos" = {
              icon = "immich.png";
              href = "https://photos.home.arpa";
              description = "Family Photo Library + YANG GPU ML";
              widget = {
                type = "immich";
                url = "http://127.0.0.1:2283";
                key = "{{HOMEPAGE_VAR_IMMICH_API_KEY}}";
                version = 2;
              };
            };
          }
          {
            "Kiwix Offline Wiki" = {
              icon = "kiwix.png";
              href = "https://kiwix.home.arpa";
              description = "Wikipedia, ArchWiki & NixOS Manuals";
            };
          }
          {
            "LAN Photo Gallery (Folio)" = {
              icon = "immich.png";
              href = "http://192.168.12.122:7211";
              description = "Immich Folio Public Gallery + OPDS (:8086)";
            };
          }
          {
            "OTA TV & DVR (Tvheadend)" = {
              icon = "tvheadend.png";
              href = "https://tv.home.arpa";
              description = "Live ATSC Broadcast TV on nintendo (:9981)";
            };
          }
          {
            "Forever Toons (Ch 99.1)" = {
              icon = "jellyfin.png";
              href = "https://toons.home.arpa";
              description = "24/7 Classic Cartoons Vault & MeTV Toons DVR";
            };
          }
          {
            "Forever Tunes (24/7 Radio)" = {
              icon = "mdi-radio-#38bdf8";
              href = "https://tunes.home.arpa";
              description = "Owned Music Radio · Marantz NR1510 HEOS & DLNA";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:8098/api/summary";
                refreshInterval = 15000;
                mappings = [
                  { field = "station"; label = "Station"; format = "text"; }
                  { field = "playing"; label = "Now Playing"; format = "text"; }
                  { field = "tracks"; label = "Tracks"; format = "number"; }
                  { field = "listeners"; label = "Listeners"; format = "number"; }
                ];
              };
            };
          }
          {
            "Jellyfin (Movies, TV & Live OTA)" = {
              icon = "jellyfin.png";
              href = "https://watch.home.arpa";
              description = "Media & Live TV Server (Fire TV: :8096, Quick Sync)";
            };
          }
        ];
      }
      {
        "TVs & Audio" = [
          {
            "Fire TV Omni (Living Room)" = {
              icon = "mdi-television-#38bdf8";
              href = "https://dash.home.arpa/tv/?id=firetv";
              target = "_self";
              description = "192.168.12.15 · Click for remote, HDMI & screen peek";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/tvs/firetv";
                refreshInterval = 15000;
                mappings = [
                  { field = "power"; label = "Power"; format = "text"; }
                  { field = "app"; label = "App"; format = "text"; }
                  { field = "playing"; label = "Playing"; format = "text"; }
                  { field = "volume"; label = "Vol"; format = "text"; }
                ];
              };
            };
          }
          {
            "Samsung Q60 55\" (Bonus Room)" = {
              icon = "mdi-television-classic-#fb923c";
              href = "https://dash.home.arpa/tv/?id=samsung_q60";
              target = "_self";
              description = "192.168.14.80 via rexII · Click for WoL, apps & remote";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/tvs/samsung_q60";
                refreshInterval = 15000;
                mappings = [
                  { field = "power"; label = "Power"; format = "text"; }
                  { field = "app"; label = "App"; format = "text"; }
                  { field = "playing"; label = "Playing"; format = "text"; }
                  { field = "paired"; label = "Remote"; format = "text"; }
                ];
              };
            };
          }
          {
            "Samsung M7 32\" (Smart Monitor)" = {
              icon = "mdi-monitor-#a78bfa";
              href = "https://dash.home.arpa/tv/?id=samsung_m7";
              target = "_self";
              description = "192.168.12.44 · Click for WoL, apps & remote";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/tvs/samsung_m7";
                refreshInterval = 15000;
                mappings = [
                  { field = "power"; label = "Power"; format = "text"; }
                  { field = "app"; label = "App"; format = "text"; }
                  { field = "playing"; label = "Playing"; format = "text"; }
                  { field = "paired"; label = "Remote"; format = "text"; }
                ];
              };
            };
          }
          {
            "Porthole 7\" TV (Pi Kiosk)" = {
              icon = "mdi-tablet-#4ade80";
              href = "https://dash.home.arpa/tv/?id=porthole";
              target = "_self";
              description = "192.168.12.138 · Click to switch mode, tune or record";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/tvs/porthole";
                refreshInterval = 15000;
                mappings = [
                  { field = "power"; label = "Status"; format = "text"; }
                  { field = "mode"; label = "Mode"; format = "text"; }
                  { field = "playing"; label = "Playing"; format = "text"; }
                  { field = "recording"; label = "DVR"; format = "text"; }
                ];
              };
            };
          }
          {
            "Marantz NR1510 (zits AVR)" = {
              icon = "mdi-amplifier-#fbbf24";
              href = "https://dash.home.arpa/tv/?id=marantz";
              target = "_self";
              description = "192.168.12.2 (Wired) · Click for Forever Tunes, volume & input";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/tvs/marantz";
                refreshInterval = 15000;
                mappings = [
                  { field = "power"; label = "Power"; format = "text"; }
                  { field = "input"; label = "Input"; format = "text"; }
                  { field = "playing"; label = "Playing"; format = "text"; }
                  { field = "volume"; label = "Volume"; format = "text"; }
                ];
              };
            };
          }
        ];
      }
      {
        "AI & Compute" = [
          {
            "Open WebUI (YANG)" = {
              icon = "open-webui.png";
              href = "https://yang.home.arpa";
              description = "Dual RX 7600 XT (32 GB) + zits Ollama";
            };
          }
          {
            "zits Ollama API" = {
              icon = "ollama.png";
              href = "http://192.168.12.58:11434/api/tags";
              description = "RX 7900 XT (20 GB) + /vms KVM Lab";
            };
          }
          {
            "Antigravity Sessions" = {
              icon = "mdi-robot-outline";
              href = "https://dash.home.arpa/sessions/";
              target = "_self";
              description = "Cross-node AGY sessions (zits & arty) — click to browse & resume";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/sessions/api";
                refreshInterval = 30000;
                mappings = [
                  { field = "summary.zits"; label = "zits"; }
                  { field = "summary.arty"; label = "arty"; }
                  { field = "summary.nodes_status"; label = "Fleet"; }
                ];
              };
            };
          }
          {
            "Homenet Steward (Git PRs)" = {
              icon = "mdi-source-pull-#a78bfa";
              href = "https://dash.home.arpa/steward/";
              description = "Agent Job & Trajectory Auditor (click for turns, Jenkins & Actions)";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61216/api/steward";
                refreshInterval = 30000;
                mappings = [
                  { field = "open_label"; label = "Review Queue"; }
                  { field = "latest_pr"; label = "Latest PR"; }
                  { field = "repos_summary"; label = "Git Fleet"; }
                ];
              };
            };
          }
          {
            "Root CA Download" = {
              icon = "letsencrypt.png";
              href = "http://rock.home.arpa/ca.crt";
              description = "Rock Home Lab CA Certificate";
            };
          }
        ];
      }
      {
        "Observability & Tools" = [
          {
            "pgAdmin 4 (SQL)" = {
              icon = "pgadmin.png";
              href = "https://sql.home.arpa";
              description = "PostgreSQL UI for rock (replaces rock-sql)";
            };
          }
          {
            "rock-analytics API" = {
              icon = "grafana.png";
              href = "http://192.168.12.80:8081/api/dns/hourly";
              description = "Hourly DNS & Tracker Trends";
            };
          }
          {
            "Forgejo Git & Actions" = {
              icon = "forgejo.png";
              href = "https://git.home.arpa";
              description = "Private Homenet Git Forge & Actions CI";
            };
          }
          {
            "Jenkins CI (Pipelines)" = {
              icon = "jenkins.png";
              href = "https://jenkins.home.arpa";
              description = "Homenet Steward Job Pipelines, Params & Build History";
            };
          }
          {
            "BT & Zigbee Smart Home" = {
              icon = "mdi-bluetooth-#38bdf8";
              href = "https://bt.home.arpa";
              description = "Local BLE 5.0 & Zigbee 3.0 Lights, Scenes & Mesh Radar";
            };
          }
          {
            "Fleet Speed (IPv4 / IPv6)" = {
              icon = "mdi-speedometer-#38bdf8";
              href = "https://dash.home.arpa/net/";
              description = "RFC 10076 Dual-Stack Speeds & Preferred Link (click for fleet breakdown)";
              widget = {
                type = "customapi";
                url = "http://127.0.0.1:61215/latest.json";
                refreshInterval = 60000;
                mappings = [
                  { field = "ipv4_mbps"; label = "IPv4 WAN"; format = "number"; suffix = " Mbps"; }
                  { field = "ipv6_mbps"; label = "IPv6 WAN"; format = "number"; suffix = " Mbps"; }
                  { field = "wan_pref"; label = "WAN Pref"; format = "text"; }
                  { field = "lan_pref"; label = "LAN Pref"; format = "text"; }
                ];
              };
            };
          }
        ];
      }
      {
        "LAN Fleet Health" = [
          {
            "bufflehead (NUC8)" = {
              icon = "mdi-server-network-#38bdf8";
              href = "/ssh/?arg=bufflehead";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://127.0.0.1:61208";
                version = 5;
                metric = "info";
              };
            };
          }
          {
            "zits (Workstation)" = {
              icon = "nixos.png";
              href = "/ssh/?arg=zits";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://zits.home.arpa:61208";
                version = 5;
                metric = "info";
              };
            };
          }
          {
            "porthole (Pi 4B)" = {
              icon = "mdi-television-classic-#a78bfa";
              href = "/ssh/?arg=porthole";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.138:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "YANG (AI Host)" = {
              icon = "mdi-brain-#f472b6";
              href = "/ssh/?arg=yang";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.69:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "rexII (OrangePi Zero2)" = {
              icon = "mdi-router-wireless-#fb923c";
              href = "/ssh/?arg=rexii";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.72:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "rock (OpenBSD)" = {
              icon = "si-openbsd-#F2CA30";
              href = "/ssh/?arg=rock";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.80:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "nintendo (TV Pi)" = {
              icon = "mdi-antenna-#4ade80";
              href = "/ssh/?arg=nintendo";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.92:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "glance (E-Ink Pi)" = {
              icon = "mdi-tablet-dashboard-#e2e8f0";
              href = "/ssh/?arg=glance";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://glance.home.arpa:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "bt (BT Radar Pi)" = {
              icon = "mdi-bluetooth-#38bdf8";
              href = "/ssh/?arg=bt";
              target = "_self";
              widget = {
                type = "glances";
                url = "http://192.168.12.103:61208";
                version = 4;
                metric = "info";
              };
            };
          }
        ];
      }
      {
        "1AngryPerson (Secondary ISP)" = [
          {
            "arcade (Dual-Homed Bridge)" = {
              icon = "mdi-bridge-#38bdf8";
              href = "/ssh/?arg=arcade";
              target = "_self";
              description = "OrangePi Zero2 · 192.168.12.178 ↔ 192.168.8.143";
              widget = {
                type = "glances";
                url = "http://192.168.12.178:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "rex (1AngryPerson Node)" = {
              icon = "mdi-raspberry-pi-#f43f5e";
              href = "/ssh/?arg=rex";
              target = "_self";
              description = "Pi 3B · 192.168.12.150 · 1AngryPerson & BT Satellite";
              widget = {
                type = "glances";
                url = "http://192.168.12.150:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "Congressional Record (EPUB3)" = {
              icon = "mdi-book-open-page-variant-#fbbf24";
              href = "http://192.168.12.178:8088/";
              description = "Daily GovInfo EPUB3 Archive & OPDS (/opds)";
            };
          }
          {
            "GL.iNet Beryl AX (Repeater)" = {
              icon = "mdi-router-wireless-#a78bfa";
              href = "http://192.168.8.1";
              description = "2.4 GHz Repeater → Xfinity 10.0.0.1 (SSH -L via arcade)";
            };
          }
        ];
      }
    ];
    bookmarks = [
      {
        "Network Hardware" = [
          { "ASUS ZenWiFi BT10 Gateway" = [{ abbr = "GW"; href = "http://192.168.12.1"; }]; }
          { "OpenWrt Bridge (bridge)" = [{ abbr = "BR"; href = "http://192.168.12.212"; }]; }
          { "Brother Printer" = [{ abbr = "PR"; href = "http://192.168.12.107"; }]; }
        ];
      }
    ];
    customCSS = ''
      #homenet-ssh-panel {
        position: fixed;
        right: 24px;
        bottom: 24px;
        width: 780px;
        height: 480px;
        min-width: 360px;
        min-height: 240px;
        max-width: 96vw;
        max-height: 92vh;
        background: #0f172a;
        border: 1px solid #334155;
        border-radius: 10px;
        box-shadow: 0 20px 50px rgba(0, 0, 0, 0.65);
        z-index: 9999;
        display: flex;
        flex-direction: column;
        overflow: hidden;
        resize: both;
      }
      #homenet-ssh-panel.minimized {
        height: 38px !important;
        min-height: 38px;
        width: 280px !important;
        resize: none;
      }
      #homenet-ssh-panel.minimized iframe {
        display: none;
      }
      #homenet-ssh-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 8px 12px;
        background: #1e293b;
        color: #e2e8f0;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 13px;
        font-weight: 600;
        cursor: move;
        user-select: none;
        border-bottom: 1px solid #334155;
      }
      #homenet-ssh-controls {
        display: flex;
        gap: 6px;
      }
      #homenet-ssh-controls button {
        background: #334155;
        color: #e2e8f0;
        border: none;
        border-radius: 5px;
        width: 24px;
        height: 22px;
        cursor: pointer;
        font-size: 13px;
        line-height: 1;
      }
      #homenet-ssh-controls button:hover {
        background: #475569;
      }
      #homenet-ssh-frame {
        flex: 1;
        width: 100%;
        border: none;
        background: #000;
      }
      #homenet-tv-panel {
        position: fixed;
        right: 24px;
        bottom: 24px;
        width: 440px;
        height: 680px;
        max-width: calc(100vw - 32px);
        max-height: calc(100vh - 32px);
        min-width: 340px;
        min-height: 420px;
        background: #0f172a;
        border: 1px solid #38bdf8;
        border-radius: 10px;
        box-shadow: 0 20px 55px rgba(0, 0, 0, 0.78);
        z-index: 99999;
        display: flex;
        flex-direction: column;
        overflow: hidden;
        resize: both;
      }
      #homenet-tv-panel.minimized {
        height: 36px !important;
        min-height: 36px !important;
        resize: none;
      }
      #homenet-tv-panel.minimized #homenet-tv-frame {
        display: none;
      }
      #homenet-tv-header {
        height: 36px;
        background: #1e293b;
        color: #e2e8f0;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0 10px 0 12px;
        cursor: move;
        user-select: none;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 13px;
        border-bottom: 1px solid #334155;
      }
      #homenet-tv-controls button {
        background: transparent;
        border: none;
        color: #cbd5e1;
        cursor: pointer;
        font-size: 15px;
        padding: 2px 7px;
        border-radius: 4px;
      }
      #homenet-tv-controls button:hover {
        background: #334155;
        color: #fff;
      }
      #homenet-tv-frame {
        flex: 1;
        width: 100%;
        border: none;
        background: #0f172a;
      }
    '';
    customJS = ''
      (function () {
        if (window.__homenetSshPanelInit) return;
        window.__homenetSshPanelInit = true;

        function openTerminal(url) {
          const parsed = new URL(url, window.location.href);
          const host = parsed.searchParams.get("arg") || "bufflehead";
          let panel = document.getElementById("homenet-ssh-panel");
          if (!panel) {
            panel = document.createElement("div");
            panel.id = "homenet-ssh-panel";
            panel.innerHTML =
              '<div id="homenet-ssh-header">' +
              '  <span id="homenet-ssh-title"></span>' +
              '  <div id="homenet-ssh-controls">' +
              '    <button id="homenet-ssh-min" title="Minimize / Restore">_</button>' +
              '    <button id="homenet-ssh-pop" title="Open in new tab">↗</button>' +
              '    <button id="homenet-ssh-close" title="Close">×</button>' +
              '  </div>' +
              '</div>' +
              '<iframe id="homenet-ssh-frame" allow="clipboard-read; clipboard-write"></iframe>';
            document.body.appendChild(panel);

            const header = document.getElementById("homenet-ssh-header");
            let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
            header.addEventListener("mousedown", (e) => {
              if (e.target.tagName === "BUTTON") return;
              dragging = true;
              const r = panel.getBoundingClientRect();
              panel.style.left = r.left + "px";
              panel.style.top = r.top + "px";
              panel.style.right = "auto";
              panel.style.bottom = "auto";
              sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
              document.getElementById("homenet-ssh-frame").style.pointerEvents = "none";
            });
            window.addEventListener("mousemove", (e) => {
              if (!dragging) return;
              panel.style.left = Math.max(0, ox + (e.clientX - sx)) + "px";
              panel.style.top = Math.max(0, oy + (e.clientY - sy)) + "px";
            });
            window.addEventListener("mouseup", () => {
              if (!dragging) return;
              dragging = false;
              const fr = document.getElementById("homenet-ssh-frame");
              if (fr) fr.style.pointerEvents = "auto";
            });

            document.getElementById("homenet-ssh-min").onclick = () => {
              panel.classList.toggle("minimized");
            };
            document.getElementById("homenet-ssh-close").onclick = () => {
              panel.remove();
            };
          }
          panel.classList.remove("minimized");
          const frameUrl = normalizeSshSrc(url);
          document.getElementById("homenet-ssh-title").textContent = "SSH · " + host;
          document.getElementById("homenet-ssh-pop").onclick = () => window.open("https://ssh.home.arpa/?arg=" + encodeURIComponent(host), "_blank_force");
          document.getElementById("homenet-ssh-frame").src = frameUrl;
        }

        function openTvPanel(url) {
          const parsed = new URL(url, window.location.href);
          const labels = {
            firetv: "Fire TV Omni",
            samsung_q60: "Samsung Q60 55\"",
            samsung_m7: "Samsung M7 32\"",
            porthole: "Porthole 7\" TV",
            marantz: "Marantz NR1510"
          };
          const id = parsed.searchParams.get("id") || "firetv";
          let panel = document.getElementById("homenet-tv-panel");
          if (!panel) {
            panel = document.createElement("div");
            panel.id = "homenet-tv-panel";
            panel.innerHTML =
              '<div id="homenet-tv-header">' +
              '  <span id="homenet-tv-title"></span>' +
              '  <div id="homenet-tv-controls">' +
              '    <button id="homenet-tv-min" title="Minimize / Restore">_</button>' +
              '    <button id="homenet-tv-pop" title="Open in new tab">↗</button>' +
              '    <button id="homenet-tv-close" title="Close">×</button>' +
              '  </div>' +
              '</div>' +
              '<iframe id="homenet-tv-frame"></iframe>';
            document.body.appendChild(panel);

            const header = document.getElementById("homenet-tv-header");
            let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
            header.addEventListener("mousedown", (e) => {
              if (e.target.tagName === "BUTTON") return;
              dragging = true;
              const r = panel.getBoundingClientRect();
              panel.style.left = r.left + "px";
              panel.style.top = r.top + "px";
              panel.style.right = "auto";
              panel.style.bottom = "auto";
              sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
              document.getElementById("homenet-tv-frame").style.pointerEvents = "none";
            });
            window.addEventListener("mousemove", (e) => {
              if (!dragging) return;
              panel.style.left = Math.max(0, ox + (e.clientX - sx)) + "px";
              panel.style.top = Math.max(0, oy + (e.clientY - sy)) + "px";
            });
            window.addEventListener("mouseup", () => {
              if (!dragging) return;
              dragging = false;
              const fr = document.getElementById("homenet-tv-frame");
              if (fr) fr.style.pointerEvents = "auto";
            });

            document.getElementById("homenet-tv-min").onclick = () => {
              panel.classList.toggle("minimized");
            };
            document.getElementById("homenet-tv-close").onclick = () => {
              panel.remove();
            };
          }
          panel.classList.remove("minimized");
          const isSess = parsed.pathname.startsWith("/sessions");
          document.getElementById("homenet-tv-title").textContent = isSess
            ? "Antigravity Sessions · zits & arty"
            : ("TV · " + (labels[id] || id));
          document.getElementById("homenet-tv-pop").onclick = () => window.open(url, "_blank_force");
          document.getElementById("homenet-tv-frame").src = url;
        }

        function isSshUrl(rawUrl) {
          try {
            const p = new URL(rawUrl, window.location.href);
            return p.hostname === "ssh.home.arpa" || p.pathname === "/ssh" || p.pathname.startsWith("/ssh/");
          } catch (_) {
            return false;
          }
        }

        function isTvOrSessUrl(rawUrl) {
          try {
            const p = new URL(rawUrl, window.location.href);
            if (!["dash.home.arpa", "home.home.arpa", window.location.hostname].includes(p.hostname)) return false;
            return p.pathname === "/tv" || p.pathname.startsWith("/tv/") || p.pathname.startsWith("/sessions");
          } catch (_) {
            return false;
          }
        }

        function normalizeSshSrc(rawUrl) {
          const p = new URL(rawUrl, window.location.href);
          const host = p.searchParams.get("arg") || "bufflehead";
          if (["dash.home.arpa", "home.home.arpa"].includes(window.location.hostname)) {
            return window.location.origin + "/ssh/?arg=" + encodeURIComponent(host);
          }
          return "https://ssh.home.arpa/?arg=" + encodeURIComponent(host);
        }

        function rewriteFloatingAnchors(root) {
          if (!root || !root.querySelectorAll) return;
          root.querySelectorAll("a[href]").forEach((a) => {
            if (isSshUrl(a.href) || isTvOrSessUrl(a.href)) {
              a.setAttribute("target", "_self");
              a.dataset.floatingPanel = "1";
            }
          });
        }

        if (document.body) rewriteFloatingAnchors(document);
        const mo = new MutationObserver((muts) => {
          for (const m of muts) {
            for (const n of m.addedNodes) {
              if (n.nodeType === 1) rewriteFloatingAnchors(n);
            }
          }
        });
        mo.observe(document.documentElement, { childList: true, subtree: true });

        const origOpen = window.open;
        window.open = function (url, target, features) {
          if (url && target !== "_blank_force") {
            if (isSshUrl(url)) {
              openTerminal(url);
              return null;
            }
            if (isTvOrSessUrl(url)) {
              openTvPanel(url);
              return null;
            }
          }
          return origOpen.call(window, url, target === "_blank_force" ? "_blank" : target, features);
        };

        document.addEventListener("click", (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
          const el = e.target && e.target.nodeType === 1 ? e.target : (e.target && e.target.parentElement);
          const a = el && el.closest ? el.closest("a[href]") : null;
          if (!a) return;
          if (isSshUrl(a.href)) {
            e.preventDefault();
            e.stopPropagation();
            openTerminal(a.href);
          } else if (isTvOrSessUrl(a.href)) {
            e.preventDefault();
            e.stopPropagation();
            openTvPanel(a.href);
          }
        }, true);
      })();
    '';
  };

  # Automatically restart Homepage whenever its declarative YAML/JS/CSS files change on nixos-rebuild switch
  systemd.services.homepage-dashboard.restartTriggers = [
    config.environment.etc."homepage-dashboard/services.yaml".source
    config.environment.etc."homepage-dashboard/settings.yaml".source
    config.environment.etc."homepage-dashboard/widgets.yaml".source
    config.environment.etc."homepage-dashboard/custom.js".source
    config.environment.etc."homepage-dashboard/custom.css".source
  ];

  # TV & AVR Live Status + Remote Control Service (https://dash.home.arpa/tv/)
  systemd.services.tv-control = let
    tvPython = pkgs.python3.withPackages (ps: [ ps.websockets ]);
  in {
    description = "Homenet TV & AVR Control Service (dash.home.arpa/tv/)";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    path = with pkgs; [ android-tools openssh curl coreutils ];
    environment = {
      TVCTL_HOST = "127.0.0.1";
      TVCTL_PORT = "61216";
      TVCTL_STATE_DIR = "/var/lib/tv-control";
    };
    serviceConfig = {
      Type = "simple";
      User = "rjpc";
      Group = "users";
      StateDirectory = "tv-control";
      StateDirectoryMode = "0700";
      EnvironmentFile = "-/var/lib/tv-control/secrets.env";
      ExecStart = "${tvPython}/bin/python3 ${./tv-control}/tv_control.py";
      Restart = "always";
      RestartSec = 3;
    };
  };

  # Browser-based SSH terminal (https://ssh.home.arpa/?arg=<host>)
  systemd.services.ttyd-ssh = let
    sshJump = pkgs.writeShellScript "ssh-jump" ''
      set -euo pipefail
      host="''${1:-bufflehead}"
      case "$host" in
        bufflehead) exec ${pkgs.bashInteractive}/bin/bash -l ;;
        zits)       target="rjpc@zits.home.arpa" ;;
        porthole)   target="rjpc@porthole.home.arpa" ;;
        yang)       target="rjpc@yang.home.arpa" ;;
        rex)        target="vrfc@192.168.12.150" ;;
        rexii)      target="root@rexii.home.arpa" ;;
        rock)       target="rjpc@rock.home.arpa" ;;
        nintendo)   target="vrc@nintendo.home.arpa" ;;
        glance)     target="rjpc@glance.home.arpa" ;;
        bt)         target="rjpc@bt.home.arpa" ;;
        arcade)     target="root@192.168.12.178" ;;
        *)
          echo "Unknown host: $host"
          echo "Allowed: bufflehead, zits, porthole, yang, rex, rexii, rock, nintendo, glance, bt, arcade"
          sleep 5
          exit 1
          ;;
      esac
      echo "Connecting to $target..."
      exec ${pkgs.openssh}/bin/ssh -o StrictHostKeyChecking=accept-new "$target"
    '';
  in {
    description = "ttyd Web SSH Terminal (ssh.home.arpa)";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      User = "rjpc";
      Group = "users";
      ExecStart = "${pkgs.ttyd}/bin/ttyd -i 127.0.0.1 -p 7681 -I /var/lib/ttyd-ssh/index.html -W -a -t fontSize=14 -t 'titleFixed=Homenet SSH' ${sshJump}";
      Restart = "always";
      RestartSec = 3;
    };
  };

  ## GLANCES — LIGHTWEIGHT SYSTEM TELEMETRY API & WEB UI (:61208)
  services.glances = {
    enable = true;
    openFirewall = true;
  };

  ## UPTIME KUMA — HOMENET UPTIME & ALERTING (https://status.home.arpa)
  services.uptime-kuma = {
    enable = true;
    settings = {
      HOST = "127.0.0.1";
      PORT = "3001";
    };
  };
  ##
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      PermitRootLogin = "no";
      KbdInteractiveAuthentication = false;
    };
  };

  users.users.rjpc = {
    isNormalUser = true;
    extraGroups = [
      "adbusers"
      "audio"
      "cdrom"
      "lp"
      "lxd"
      "sound"
      "wheel"
    ];
    openssh.authorizedKeys.keys = [ "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJNo24kFmOht87GEejqv4uWquucROWu4Fw8v8JaElomJ rjpc@zits" "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDRD43YeRHIv/H4S8Hj9bw0uoGRo0W9mCMMOZvtHPBLi rjpc@air" "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMM2gabh4hExixOKrLfrG029dA5TiKyr4SZB5BsJB65o rjpc@YF21" ];
    packages = with pkgs; [ ];
  };

  security.sudo = {
    enable = true;
    wheelNeedsPassword = false;
  };

  environment.systemPackages = with pkgs; [
    vim
    wget
    mpv-unwrapped
    nixpkgs-fmt
    fastfetch
    (pkgs.writeShellScriptBin "v6-watchdog" ''
      export PATH="${pkgs.lib.makeBinPath [ pkgs.curl pkgs.openssh pkgs.coreutils ]}:$PATH"
      exec ${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py "$@"
    '')
    (pkgs.writeShellScriptBin "v6-check" ''
      export PATH="${pkgs.lib.makeBinPath [ pkgs.curl pkgs.openssh pkgs.coreutils ]}:$PATH"
      exec ${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py check "$@"
    '')
    (pkgs.writeShellScriptBin "v6-reject" ''
      export PATH="${pkgs.lib.makeBinPath [ pkgs.curl pkgs.openssh pkgs.coreutils ]}:$PATH"
      exec ${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py reject "$@"
    '')
    (pkgs.writeShellScriptBin "v6-allow" ''
      export PATH="${pkgs.lib.makeBinPath [ pkgs.curl pkgs.openssh pkgs.coreutils ]}:$PATH"
      exec ${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py allow "$@"
    '')
    (pkgs.writeShellScriptBin "v6-status" ''
      export PATH="${pkgs.lib.makeBinPath [ pkgs.curl pkgs.openssh pkgs.coreutils ]}:$PATH"
      exec ${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py status "$@"
    '')
    kiwix-tools
    python3
    qrencode
    (pkgs.writeShellScriptBin "sdcard-ingest" ''
      PART="''${1:-mmcblk0p1}"
      PART="''${PART#/dev/}"
      echo "Starting sdcard-ingest@''${PART}.service..."
      sudo systemctl start "sdcard-ingest@''${PART}.service"
      sudo tail -n 20 /var/lib/immich-ingest/ingest.log
    '')
    (pkgs.writeShellScriptBin "forever-toons-scan-advisories" ''
      exec ${pkgs.python3}/bin/python3 ${forever-toons}/server/scan_gun_play.py \
        --db /var/lib/forever-toons/vault.db \
        --advisories-dir /var/lib/forever-toons/advisories \
        --ollama "''${TOONS_VISION_URL:-http://yang.home.arpa:11434}" \
        --model "''${TOONS_VISION_MODEL:-gemma4:31b}" \
        --ffmpeg "${pkgs.jellyfin-ffmpeg}/bin/ffmpeg" \
        --ffprobe "${pkgs.jellyfin-ffmpeg}/bin/ffprobe" \
        "$@"
    '')
  ];

  # Secondary LAN DNS Resolver (failover for rock.home.arpa)
  services.unbound = {
    enable = true;
    settings = {
      server = {
        interface = [ "0.0.0.0" "::0" ];
        port = 53;
        access-control = [
          "127.0.0.0/8 allow"
          "192.168.12.0/24 allow"
          "192.168.14.0/24 allow"
          "192.168.8.0/24 allow"
          "::1 allow"
          "2001:470:b:68e::/64 allow"
          "fdc4:4ce2:f2f0::/48 allow"
          "fe80::/10 allow"
        ];
        private-domain = [ "home.arpa" ];
        local-zone = [
          ''"home.arpa." static''
          ''"remocollob.com." always_nxdomain''
        ];
        local-data = [
          ''"rock.home.arpa. IN A 192.168.12.80"''
          ''"bridge.home.arpa. IN A 192.168.12.212"''
          ''"zits.home.arpa. IN A 192.168.12.58"''
          ''"bufflehead.home.arpa. IN A 192.168.12.122"''
          ''"home.home.arpa. IN A 192.168.12.122"''
          ''"dash.home.arpa. IN A 192.168.12.122"''
          ''"ssh.home.arpa. IN A 192.168.12.122"''
          ''"status.home.arpa. IN A 192.168.12.122"''
          ''"git.home.arpa. IN A 192.168.12.122"''
          ''"jenkins.home.arpa. IN A 192.168.12.122"''
          ''"ci.home.arpa. IN A 192.168.12.122"''
          ''"sql.home.arpa. IN A 192.168.12.122"''
          ''"kiwix.home.arpa. IN A 192.168.12.122"''
          ''"photos.home.arpa. IN A 192.168.12.122"''
          ''"immich.home.arpa. IN A 192.168.12.122"''
          ''"gallery.home.arpa. IN A 192.168.12.122"''
          ''"tv.home.arpa. IN A 192.168.12.122"''
          ''"watch.home.arpa. IN A 192.168.12.122"''
          ''"jellyfin.home.arpa. IN A 192.168.12.122"''
          ''"toons.home.arpa. IN A 192.168.12.122"''
          ''"toon.home.arpa. IN A 192.168.12.122"''
          ''"tunes.home.arpa. IN A 192.168.12.122"''
          ''"fm.home.arpa. IN A 192.168.12.122"''
          ''"vault.home.arpa. IN A 192.168.12.122"''
          ''"peloton.home.arpa. IN A 192.168.12.91"''
          ''"yang.home.arpa. IN A 192.168.12.69"''
          ''"zerocool.home.arpa. IN A 192.168.12.130"''
          ''"rex.home.arpa. IN A 192.168.12.150"''
          ''"rexii.home.arpa. IN A 192.168.12.72"''
          ''"nintendo.home.arpa. IN A 192.168.12.92"''
          ''"arty.home.arpa. IN A 192.168.12.131"''
          ''"porco.home.arpa. IN A 192.168.12.113"''
          ''"firetv.home.arpa. IN A 192.168.12.15"''
          ''"bonus-tv.home.arpa. IN A 192.168.12.118"''
          ''"rock.home.arpa. IN AAAA 2001:470:b:68e::80"''
          ''"zits.home.arpa. IN AAAA 2001:470:b:68e::58"''
          ''"bufflehead.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"home.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"dash.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"ssh.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"status.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"kiwix.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"photos.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"immich.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"gallery.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"tv.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"watch.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"jellyfin.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"toons.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"toon.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"tunes.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"fm.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"vault.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"git.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"jenkins.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"ci.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"sql.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"nintendo.home.arpa. IN AAAA 2001:470:b:68e::92"''
          ''"porthole.home.arpa. IN A 192.168.12.138"''
          ''"porthole.home.arpa. IN AAAA 2001:470:b:68e::138"''
          ''"rexii.home.arpa. IN AAAA 2001:470:b:68e::72"''
          ''"glance.home.arpa. IN A 192.168.12.217"''
          ''"glance.home.arpa. IN AAAA 2001:470:b:68e::217"''
          ''"bt.home.arpa. IN A 192.168.12.103"''
          ''"bt.home.arpa. IN AAAA 2001:470:b:68e::103"''
          ''"arcade.home.arpa. IN A 192.168.12.178"''
          ''"arcade.home.arpa. IN AAAA 2001:470:b:68e::178"''
        ];
        tls-cert-bundle = "/etc/ssl/certs/ca-bundle.crt";
      };
      forward-zone = [
        {
          name = ".";
          forward-tls-upstream = true;
          forward-addr = [
            "1.1.1.3@853#family.cloudflare-dns.com"
            "1.0.0.3@853#family.cloudflare-dns.com"
          ];
        }
      ];
    };
  };

  ## LAN UNIX MAIL RELAY (OpenSMTPD -> zits.home.arpa:25)
  services.opensmtpd = {
    enable = true;
    setSendmail = true;
    serverConfiguration = ''
      listen on lo
      action "to_zits" relay host smtp://192.168.12.58:25
      action "local" mbox
      match from local for domain { "zits", "zits.home.arpa" } action "to_zits"
      match from local for local action "local"
    '';
  };

  ## HE.NET IPv6 TUNNEL DDNS AUTO-UPDATER (every 5m, credentials in /etc/he-ddns.env)
  systemd.services.he-ipv6-ddns = {
    description = "Update Hurricane Electric 6in4 tunnel endpoint when public IPv4 changes";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      Type = "oneshot";
      EnvironmentFile = "/etc/he-ddns.env";
    };
    script = ''
      IP=$(${pkgs.curl}/bin/curl -4 -sf --max-time 10 https://ifconfig.co | tr -d '[:space:]')
      [ -n "$IP" ] || exit 0
      PREV=$(cat /var/tmp/he-ddns.ip 2>/dev/null || true)
      if [ "$IP" != "$PREV" ]; then
        if ${pkgs.iputils}/bin/ping -6 -c 1 -W 3 2606:4700:4700::1111 >/dev/null 2>&1; then
          RES="skipped (router DDNS already updated; IPv6 up)"
        else
          RES=$(${pkgs.curl}/bin/curl -4 -sf --max-time 15 "https://''${HE_USER}:''${HE_UPDATE_KEY}@ipv4.tunnelbroker.net/nic/update?hostname=''${HE_TUNNEL_ID}")
        fi
        echo "IPv4 change ($PREV -> $IP): $RES"
        echo "$IP" > /var/tmp/he-ddns.ip
        {
          echo "From: root@bufflehead.home.arpa"
          echo "To: rjpc@zits.home.arpa"
          echo "Subject: [bufflehead] Public IPv4 changed: ''${PREV:-none} -> $IP"
          echo ""
          echo "Quantum Fiber public IPv4 rotated on $(date)."
          echo "Previous IP: ''${PREV:-none}"
          echo "New IP:      $IP"
          echo "HE.net DDNS: $RES"
        } | /run/wrappers/bin/sendmail -t || true
      fi
    '';
  };
  systemd.timers.he-ipv6-ddns = {
    description = "Check public IPv4 for HE.net 6in4 tunnel every 1 minute";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "1m";
      OnUnitActiveSec = "1m";
      Unit = "he-ipv6-ddns.service";
    };
  };

  ## ASUS ROUTER IPv6 MSS/MTU CLAMPING, ICMPv6 PTB, CLEAN DEFAULT DNS + SMART IPV6_FAST_REJECT (every 5m, survives router reboots)
  systemd.services.asus-ipv6-rules = {
    description = "Sync ASUS router IPv6 MSS/MTU, ICMPv6 PTB, clean DNS, and IPV6_FAST_REJECT chain";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    path = with pkgs; [ coreutils curl openssh python3 ];
    serviceConfig = {
      Type = "oneshot";
      User = "rjpc";
      Group = "users";
      StateDirectory = "ipv6-watchdog";
      StateDirectoryMode = "0755";
      ExecStart = "${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py sync";
    };
  };
  systemd.timers.asus-ipv6-rules = {
    description = "Re-assert ASUS router IPv6 MSS clamping and IPV6_FAST_REJECT chain every 5 minutes";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "5m";
      Unit = "asus-ipv6-rules.service";
    };
  };

  ## SMART DUAL-STACK IPv6 PATH WATCHDOG (auto-quarantine degraded /128 for 24h, auto-heal on recovery)
  systemd.services.ipv6-watchdog = {
    description = "Probe dual-stack bulk mirrors (IPv4 vs IPv6) and manage 24h auto-healing IPV6_FAST_REJECT rules";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    path = with pkgs; [ coreutils curl openssh python3 ];
    serviceConfig = {
      Type = "oneshot";
      User = "rjpc";
      Group = "users";
      StateDirectory = "ipv6-watchdog";
      StateDirectoryMode = "0755";
      ExecStart = "${pkgs.python3}/bin/python3 ${./ipv6-watchdog}/ipv6_watchdog.py probe";
    };
  };
  systemd.timers.ipv6-watchdog = {
    description = "Periodic Smart IPv6 Path Watchdog (every 30 minutes)";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3m";
      OnUnitActiveSec = "30m";
      Unit = "ipv6-watchdog.service";
    };
  };

  ## OFFICE BLUETOOTH SATELLITE (bufflehead -> bt.home.arpa) + OFFICE FANCYLINK XMAS SHOW
  services.btSatellite = {
    enable = true;
    node = "bufflehead";
    location = "Office";
    memoryMax = "256M";
    seedEffects = {
      "DC:8E:95:83:27:BF" = {
        effect = "xmas";
        interval = 2.5;
        transition = 10;
        phase = 1;
      };
    };
  };

  ## FLEET IPv4 / IPv6 SPEED & RFC 10076 PREFERENCE MONITOR (https://dash.home.arpa/net/)
  systemd.services.fleet-net-speed = let
    script = pkgs.writeText "fleet-net-speed.py" ''
      import datetime
      import html
      import json
      import os
      import socket
      import subprocess
      import tempfile

      OUT_DIR = "/var/lib/fleet-net-speed"
      TEST_HOST = "dl.google.com"
      TEST_URL = "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
      RANGE_FAST = "0-26214399"  # 25 MiB for x86 hosts
      RANGE_PI = "0-10485759"    # 10 MiB for Raspberry Pis
      CURL_FMT = "%{http_code}|%{size_download}|%{time_starttransfer}|%{time_total}|%{time_connect}"
      SSH_OPTS = [
          "-o", "BatchMode=yes",
          "-o", "ConnectTimeout=4",
          "-o", "StrictHostKeyChecking=accept-new",
      ]

      def make_linux_probe(byte_range):
          return (
              f'v4=$(curl -4 -s --max-time 10 -r {byte_range} -o /dev/null -w "{CURL_FMT}" "{TEST_URL}" 2>/dev/null || echo "0|0|0|0|0"); '
              f'v6=$(curl -6 -s --max-time 10 -r {byte_range} -o /dev/null -w "{CURL_FMT}" "{TEST_URL}" 2>/dev/null || echo "0|0|0|0|0"); '
              f'wan=$(getent ahosts {TEST_HOST} 2>/dev/null | head -n1 | cut -d" " -f1); '
              'lan=$(getent ahosts dash.home.arpa 2>/dev/null | head -n1 | cut -d" " -f1); '
              'printf "%s\n%s\n%s\n%s\n" "$v4" "$v6" "$wan" "$lan"'
          )

      LINUX_PROBE_FAST = make_linux_probe(RANGE_FAST)
      LINUX_PROBE_PI = make_linux_probe(RANGE_PI)

      ROCK_PROBE = (
          f'v4=$(curl -4 -s --max-time 10 -r {RANGE_PI} -o /dev/null -w "{CURL_FMT}" "{TEST_URL}" 2>/dev/null || echo "0|0|0|0|0"); '
          f'v6=$(curl -6 -s --max-time 10 -r {RANGE_PI} -o /dev/null -w "{CURL_FMT}" "{TEST_URL}" 2>/dev/null || echo "0|0|0|0|0"); '
          f"wan=$(python3 -c \"import socket; print(socket.getaddrinfo('{TEST_HOST}',443)[0][4][0])\" 2>/dev/null || true); "
          "lan=$(python3 -c \"import socket; print(socket.getaddrinfo('dash.home.arpa',443)[0][4][0])\" 2>/dev/null || true); "
          'printf "%s\n%s\n%s\n%s\n" "$v4" "$v6" "$wan" "$lan"'
      )

      YANG_PS = (
          f'curl.exe -4 -s --max-time 10 -r {RANGE_FAST} -o NUL -w "{CURL_FMT}`n" {TEST_URL}; '
          f'curl.exe -6 -s --max-time 10 -r {RANGE_FAST} -o NUL -w "{CURL_FMT}`n" {TEST_URL}; '
          'D:\\open-webui\\venv\\Scripts\\python.exe -c "import socket; '
          'print(socket.getaddrinfo(chr(100)+chr(108)+chr(46)+chr(103)+chr(111)+chr(111)+chr(103)+chr(108)+chr(101)+chr(46)+chr(99)+chr(111)+chr(109),443)[0][4][0]); '
          'print(socket.getaddrinfo(chr(100)+chr(97)+chr(115)+chr(104)+chr(46)+chr(104)+chr(111)+chr(109)+chr(101)+chr(46)+chr(97)+chr(114)+chr(112)+chr(97),443)[0][4][0])"'
      )
      YANG_PROBE = "ssh -o BatchMode=yes -o ConnectTimeout=4 yang " + repr(YANG_PS)

      HOSTS = [
          {"name": "bufflehead", "role": "Server (Wired)",      "mode": "local"},
          {"name": "zits",       "role": "Workstation (Wired)", "mode": "ssh", "target": "rjpc@192.168.12.58",  "probe": LINUX_PROBE_FAST},
          {"name": "yang",       "role": "AI Host (Windows)",   "mode": "ssh", "target": "rjpc@192.168.12.58",  "probe": YANG_PROBE},
          {"name": "rock",       "role": "DNS / Sentinel (OpenBSD)", "mode": "ssh", "target": "rjpc@192.168.12.80",  "probe": ROCK_PROBE},
          {"name": "porthole",   "role": "Desk Kiosk (Pi 4B)",  "mode": "ssh", "target": "rjpc@192.168.12.138", "probe": LINUX_PROBE_PI},
          {"name": "bt",         "role": "BT Radar (Pi 3B)",    "mode": "ssh", "target": "rjpc@192.168.12.103", "probe": LINUX_PROBE_PI},
      ]

      def parse_metric(line):
          parts = (line or "").strip().split("|")
          if len(parts) < 5:
              return 0.0, 0.0
          try:
              code = int(parts[0])
              size_b = float(parts[1])
              ttfb = float(parts[2])
              tot = float(parts[3])
              conn = float(parts[4])
              if code not in (200, 206) or size_b < 500_000:
                  return 0.0, round(conn * 1000.0, 1)
              xfer_s = max(0.05, tot - ttfb) if tot > ttfb + 0.02 else max(0.05, tot)
              mbps = round(size_b * 8.0 / xfer_s / 1_000_000.0, 1)
              rtt_ms = round(conn * 1000.0, 1)
              return mbps, rtt_ms
          except Exception:
              return 0.0, 0.0

      def ip_family(ip_str):
          s = (ip_str or "").strip()
          if not s:
              return "—"
          return "IPv6" if ":" in s else "IPv4"

      def probe_host(spec):
          base = {
              "name": spec["name"],
              "role": spec["role"],
              "status": "offline",
              "ipv4_mbps": 0.0,
              "ipv6_mbps": 0.0,
              "ipv4_rtt_ms": 0.0,
              "ipv6_rtt_ms": 0.0,
              "wan_pref": "—",
              "lan_pref": "—",
              "wan_ip": "",
              "lan_ip": "",
          }
          try:
              if spec["mode"] == "local":
                  r4 = subprocess.run(["curl", "-4", "-s", "--max-time", "10", "-r", RANGE_FAST, "-o", "/dev/null", "-w", CURL_FMT, TEST_URL], capture_output=True, text=True, timeout=14)
                  r6 = subprocess.run(["curl", "-6", "-s", "--max-time", "10", "-r", RANGE_FAST, "-o", "/dev/null", "-w", CURL_FMT, TEST_URL], capture_output=True, text=True, timeout=14)
                  v4_mbps, v4_rtt = parse_metric(r4.stdout)
                  v6_mbps, v6_rtt = parse_metric(r6.stdout)
                  try:
                      wan_ip = socket.getaddrinfo(TEST_HOST, 443)[0][4][0]
                  except Exception:
                      wan_ip = ""
                  try:
                      lan_ip = socket.getaddrinfo("dash.home.arpa", 443)[0][4][0]
                  except Exception:
                      lan_ip = ""
                  base.update({
                      "status": "online",
                      "ipv4_mbps": v4_mbps,
                      "ipv6_mbps": v6_mbps,
                      "ipv4_rtt_ms": v4_rtt,
                      "ipv6_rtt_ms": v6_rtt,
                      "wan_pref": ip_family(wan_ip),
                      "lan_pref": ip_family(lan_ip),
                      "wan_ip": wan_ip,
                      "lan_ip": lan_ip,
                  })
                  return base
              cmd = ["ssh", *SSH_OPTS, spec["target"], spec["probe"]]
              res = subprocess.run(cmd, capture_output=True, text=True, timeout=28)
              if res.returncode != 0 and not res.stdout.strip():
                  return base
              lines = [ln.strip() for ln in res.stdout.replace("\r", "").splitlines() if ln.strip() != ""]
              if len(lines) < 2:
                  return base
              v4_mbps, v4_rtt = parse_metric(lines[0])
              v6_mbps, v6_rtt = parse_metric(lines[1])
              wan_ip = lines[2] if len(lines) > 2 else ""
              lan_ip = lines[3] if len(lines) > 3 else ""
              base.update({
                  "status": "online",
                  "ipv4_mbps": v4_mbps,
                  "ipv6_mbps": v6_mbps,
                  "ipv4_rtt_ms": v4_rtt,
                  "ipv6_rtt_ms": v6_rtt,
                  "wan_pref": ip_family(wan_ip),
                  "lan_pref": ip_family(lan_ip),
                  "wan_ip": wan_ip,
                  "lan_ip": lan_ip,
              })
          except Exception:
              pass
          return base

      def render_html(data):
          max_mbps = max(
              [1.0] + [max(h["ipv4_mbps"], h["ipv6_mbps"]) for h in data["hosts"]]
          )
          rows = []
          for h in data["hosts"]:
              online = h["status"] == "online"
              status_cls = "ok" if online else "down"
              status_txt = "ONLINE" if online else "OFFLINE"
              v4_w = min(100, round(h["ipv4_mbps"] / max_mbps * 100, 1))
              v6_w = min(100, round(h["ipv6_mbps"] / max_mbps * 100, 1))
              ratio = (
                  f"{h['ipv4_mbps'] / h['ipv6_mbps']:.1f}×"
                  if online and h["ipv6_mbps"] > 0.1
                  else ("IPv4 only" if online and h["ipv4_mbps"] > 0 else "—")
              )
              wan_cls = "v4" if h["wan_pref"] == "IPv4" else ("v6" if h["wan_pref"] == "IPv6" else "na")
              lan_cls = "v6" if h["lan_pref"] == "IPv6" else ("v4" if h["lan_pref"] == "IPv4" else "na")
              rows.append(f"""
                <tr>
                  <td>
                    <div class="host">{html.escape(h["name"])}</div>
                    <div class="role">{html.escape(h["role"])}</div>
                  </td>
                  <td><span class="pill {status_cls}">{status_txt}</span></td>
                  <td>
                    <div class="metric"><strong>{h["ipv4_mbps"]:.1f}</strong> Mbps <span class="rtt">({h["ipv4_rtt_ms"]:.0f} ms)</span></div>
                    <div class="bar"><div class="fill v4" style="width:{v4_w}%"></div></div>
                  </td>
                  <td>
                    <div class="metric"><strong>{h["ipv6_mbps"]:.1f}</strong> Mbps <span class="rtt">({h["ipv6_rtt_ms"]:.0f} ms)</span></div>
                    <div class="bar"><div class="fill v6" style="width:{v6_w}%"></div></div>
                  </td>
                  <td class="ratio">{ratio}</td>
                  <td><span class="pill {wan_cls}" title="{html.escape(h["wan_ip"])}">{h["wan_pref"]}</span></td>
                  <td><span class="pill {lan_cls}" title="{html.escape(h["lan_ip"])}">{h["lan_pref"]}</span></td>
                </tr>
              """)
          return f"""<!doctype html>
      <html lang="en">
      <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width,initial-scale=1" />
        <meta http-equiv="refresh" content="120" />
        <title>Homenet Fleet Speed · IPv4 vs IPv6</title>
        <style>
          body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0b1120; color:#e2e8f0; padding:28px; }}
          .wrap {{ max-width:1100px; margin:0 auto; }}
          .top {{ display:flex; justify-content:space-between; align-items:flex-end; gap:16px; flex-wrap:wrap; margin-bottom:20px; }}
          h1 {{ margin:0; font-size:1.5rem; color:#f8fafc; }}
          .sub {{ color:#94a3b8; font-size:0.9rem; margin-top:4px; }}
          a.back {{ color:#38bdf8; text-decoration:none; font-size:0.9rem; border:1px solid #1e293b; background:#0f172a; padding:8px 14px; border-radius:8px; }}
          a.back:hover {{ border-color:#38bdf8; }}
          .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin-bottom:22px; }}
          .card {{ background:#111827; border:1px solid #1f2937; border-radius:10px; padding:14px 16px; }}
          .card .lbl {{ color:#94a3b8; font-size:0.78rem; text-transform:uppercase; letter-spacing:.05em; }}
          .card .val {{ font-size:1.55rem; font-weight:700; margin-top:4px; }}
          .v4txt {{ color:#38bdf8; }} .v6txt {{ color:#a78bfa; }} .oktxt {{ color:#4ade80; }}
          table {{ width:100%; border-collapse:collapse; background:#111827; border:1px solid #1f2937; border-radius:12px; overflow:hidden; }}
          th, td {{ padding:12px 14px; text-align:left; border-bottom:1px solid #1e293b; }}
          th {{ background:#0f172a; color:#94a3b8; font-size:0.78rem; text-transform:uppercase; letter-spacing:.05em; }}
          tr:last-child td {{ border-bottom:none; }}
          .host {{ font-weight:600; color:#f8fafc; }}
          .role {{ font-size:0.78rem; color:#94a3b8; }}
          .metric {{ font-size:0.9rem; margin-bottom:5px; }}
          .rtt {{ color:#94a3b8; font-size:0.8rem; }}
          .bar {{ height:6px; background:#1e293b; border-radius:4px; overflow:hidden; min-width:120px; }}
          .fill.v4 {{ height:100%; background:#38bdf8; }}
          .fill.v6 {{ height:100%; background:#a78bfa; }}
          .ratio {{ font-weight:600; color:#cbd5e1; }}
          .pill {{ display:inline-block; padding:3px 9px; border-radius:999px; font-size:0.75rem; font-weight:600; }}
          .pill.ok {{ background:#052e16; color:#4ade80; border:1px solid #166534; }}
          .pill.down {{ background:#450a0a; color:#f87171; border:1px solid #991b1b; }}
          .pill.v4 {{ background:#082f49; color:#38bdf8; border:1px solid #0369a1; }}
          .pill.v6 {{ background:#2e1065; color:#c4b5fd; border:1px solid #6d28d9; }}
          .pill.na {{ background:#1e293b; color:#94a3b8; }}
          .pill.warn {{ background:#422006; color:#fbbf24; border:1px solid #92400e; }}
          h2 {{ margin:26px 0 8px 0; font-size:1.15rem; color:#f8fafc; }}
          .sub2 {{ color:#94a3b8; font-size:0.84rem; margin-bottom:12px; }}
          .foot {{ color:#64748b; font-size:0.8rem; margin-top:14px; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; }}
        </style>
      </head>
      <body>
        <div class="wrap">
          <div class="top">
            <div>
              <h1>12AngryPeople Fleet · IPv4 vs IPv6 Speeds</h1>
              <div class="sub">RFC 10076 / RFC 6724 policy: local LAN prefers IPv6 (ULA + 2001:470:b:68e::/64); WAN prefers native IPv4 over HE 6in4 tunnel.</div>
            </div>
            <a class="back" href="https://dash.home.arpa">← Back to Dash</a>
          </div>
          <div class="cards">
            <div class="card"><div class="lbl">IPv4 WAN (bufflehead)</div><div class="val v4txt">{data["ipv4_mbps"]} Mbps</div></div>
            <div class="card"><div class="lbl">IPv6 WAN (HE 6in4)</div><div class="val v6txt">{data["ipv6_mbps"]} Mbps</div></div>
            <div class="card"><div class="lbl">WAN Default Pref</div><div class="val oktxt">{html.escape(data["wan_pref"])}</div></div>
            <div class="card"><div class="lbl">LAN Default Pref</div><div class="val v6txt">{html.escape(data["lan_pref"])}</div></div>
          </div>
          <table>
            <thead>
              <tr>
                <th>Host</th>
                <th>Status</th>
                <th>IPv4 Download (RTT)</th>
                <th>IPv6 Download (RTT)</th>
                <th>IPv4 / IPv6</th>
                <th>WAN Pref</th>
                <th>LAN Pref</th>
              </tr>
            </thead>
            <tbody>
              {"".join(rows)}
            </tbody>
          </table>
          {render_watchdog_section(data.get("watchdog"))}
          <div class="foot">
            <span>Updated: {html.escape(data["updated"])} • Target: dl.google.com (25 MiB x86 / 10 MiB Pi, pure transfer rate, refreshes every 15m)</span>
            <span><a style="color:#64748b" href="latest.json">latest.json</a></span>
          </div>
        </div>
      </body>
      </html>
      """

      def atomic_write(path, content):
          fd, tmp = tempfile.mkstemp(dir=OUT_DIR, prefix=".tmp-")
          try:
              with os.fdopen(fd, "w") as f:
                  f.write(content)
              os.chmod(tmp, 0o644)
              os.replace(tmp, path)
          finally:
              if os.path.exists(tmp):
                  os.unlink(tmp)

      def load_watchdog():
          p = "/var/lib/ipv6-watchdog/state.json"
          try:
              with open(p) as f:
                  return json.load(f)
          except Exception:
              return None

      def render_watchdog_section(wd):
          if not wd:
              return ""
          now = int(datetime.datetime.now().timestamp())
          mrows = []
          for m in wd.get("mirrors") or []:
              st = m.get("status", "unknown")
              if st == "healthy":
                  cls, lbl = "ok", "IPv6 Healthy"
              elif st == "pinned":
                  cls, lbl = "v4", "Pinned IPv4"
              elif st == "quarantined":
                  rem_h = max(0.0, (m.get("expires_at", 0) - now) / 3600.0)
                  cls, lbl = "warn", f"IPv4 Failover ({rem_h:.1f}h)"
              elif st == "degraded":
                  cls, lbl = "down", "Degraded (1/2)"
              else:
                  cls, lbl = "na", st.replace("_", " ").title()
              v4_txt = f"{m['v4_mbps']:.1f} Mbps" if m.get("v4_mbps", 0) > 0 else (f"{m['v4_rtt_ms']:.0f} ms" if m.get("v4_rtt_ms", 0) > 0 else "—")
              v6_txt = f"{m['v6_mbps']:.1f} Mbps" if m.get("v6_mbps", 0) > 0 else (f"{m['v6_rtt_ms']:.0f} ms" if m.get("v6_rtt_ms", 0) > 0 else "—")
              v6_ip = (m.get("v6_ips") or [""])[0]
              mrows.append(f"""
                <tr>
                  <td><div class="host">{html.escape(m.get("host",""))}</div><div class="role">{html.escape(m.get("role",""))}</div></td>
                  <td><span class="pill {cls}">{html.escape(lbl)}</span></td>
                  <td>{html.escape(v4_txt)}</td>
                  <td>{html.escape(v6_txt)}</td>
                  <td class="rtt">{html.escape(v6_ip or "—")}</td>
                  <td class="rtt">{html.escape(m.get("reason",""))}</td>
                </tr>
              """)
          cnt = wd.get("active_reject_count", 0)
          upd = wd.get("updated", "—")
          return f"""
          <h2>Smart IPv6 Watchdog · Bulk Mirrors &amp; Active Fast-Rejects ({cnt} active)</h2>
          <div class="sub2">Auto-quarantines degraded dual-stack /128s on ASUS IPV6_FAST_REJECT for 24h (instant IPv4 failover) and auto-heals on recovery. Last probe: {html.escape(upd)}</div>
          <table>
            <thead>
              <tr>
                <th>Mirror</th>
                <th>Status</th>
                <th>IPv4</th>
                <th>IPv6</th>
                <th>IPv6 /128</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {"".join(mrows)}
            </tbody>
          </table>
          """

      def main():
          os.makedirs(OUT_DIR, exist_ok=True)
          results = [probe_host(h) for h in HOSTS]
          bh = results[0]
          wd = load_watchdog()
          data = {
              "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z"),
              "ipv4_mbps": round(bh["ipv4_mbps"]),
              "ipv6_mbps": round(bh["ipv6_mbps"]),
              "wan_pref": bh["wan_pref"],
              "lan_pref": bh["lan_pref"],
              "hosts": results,
              "watchdog": wd,
          }
          atomic_write(os.path.join(OUT_DIR, "latest.json"), json.dumps(data, indent=2) + "\n")
          atomic_write(os.path.join(OUT_DIR, "index.html"), render_html(data))

      if __name__ == "__main__":
          main()
    '';
  in {
    description = "Measure homenet fleet IPv4 vs IPv6 speeds and RFC 10076 link preference";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    path = with pkgs; [ bash coreutils curl gawk glibc.bin openssh python3 ];
    serviceConfig = {
      Type = "oneshot";
      User = "rjpc";
      Group = "users";
      UMask = "0022";
      StateDirectory = "fleet-net-speed";
      StateDirectoryMode = "0755";
      ExecStart = "${pkgs.python3}/bin/python3 ${script}";
    };
  };
  systemd.timers.fleet-net-speed = {
    description = "Periodic Homenet Fleet IPv4/IPv6 Speed Benchmark";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "1m";
      OnUnitActiveSec = "15m";
      Unit = "fleet-net-speed.service";
    };
  };

  system.stateVersion = "22.11"; # Did you read the comment? Yes.
}
