{ config, pkgs, lib, ... }:

{
  imports = [
    ./bh-hardware-configuration.nix
  ];

  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  boot.kernelPackages = pkgs.linuxPackages_latest;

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
  networking.interfaces.eno1.useDHCP = true;
  networking.interfaces.wlp0s20f3.useDHCP = true;
  networking.dhcpcd.extraConfig = ''
    interface eno1
      metric 100
    interface wlp0s20f3
      metric 500
  '';
  networking.dhcpcd.runHook = ''
    if [ "$interface" = "eno1" ] && { [ "$reason" = "BOUND" ] || [ "$reason" = "REBOOT" ] || [ "$reason" = "RENEW" ] || [ "$reason" = "REBIND" ]; }; then
      ${pkgs.iproute2}/bin/ip route replace 192.168.14.0/24 via 192.168.12.72 dev eno1
    fi
  '';
  networking.nameservers = [ "192.168.12.80" "127.0.0.1" ];
  networking.enableIPv6 = true;
  networking.firewall.allowedTCPPorts = [ 53 80 443 2283 7211 8081 8085 8086 8097 34400 ];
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

  ## SMART & BTRFS HEALTH MONITORING (/mnt/mybook + local disks)
  services.smartd = {
    enable = true;
    autodetect = true;
    # Weekly short self-test (Sun 03:00), temp warn at 50C / crit at 55C, skip sleeping drives
    defaults.monitored = "-a -o on -S on -n standby,q -s S/../../7/03 -W 4,50,55";
  };
  services.btrfs.autoScrub = {
    enable = true;
    interval = "monthly";
    fileSystems = [ "/mnt/mybook" ];
  };

  ## MINIDLNA
  services.minidlna = {
    enable = true;
    openFirewall = true;
    settings.media_dir = [ "/mnt/sdc1" "/mnt/sdd1" "/mnt/sdb1" "/mnt/wdblack" "/mnt/mybook/media" ];
    settings.inotify = "yes";
  };
  systemd.services.minidlna = {
    after = [ "mnt-sdb1.mount" "mnt-sdc1.mount" "mnt-sdd1.mount" "mnt-wdblack.mount" "mnt-mybook.mount" ];
    wants = [ "mnt-sdb1.mount" "mnt-sdc1.mount" "mnt-sdd1.mount" "mnt-wdblack.mount" "mnt-mybook.mount" ];
  };

  ## JELLYFIN MEDIA & LIVE OTA TV SERVER (Intel Quick Sync VAAPI)
  services.jellyfin = {
    enable = true;
    openFirewall = true;
  };
  users.users.jellyfin.extraGroups = [ "video" "render" ];
  fileSystems."/var/cache/jellyfin/transcodes" = {
    device = "tmpfs";
    fsType = "tmpfs";
    options = [ "size=8G" "mode=0750" "uid=jellyfin" "gid=jellyfin" ];
  };
  systemd.services.jellyfin = {
    after = [ "mnt-mybook.mount" "mnt-sdc1.mount" "mnt-wdblack.mount" "var-cache-jellyfin-transcodes.mount" ];
    wants = [ "mnt-mybook.mount" "mnt-sdc1.mount" "mnt-wdblack.mount" "var-cache-jellyfin-transcodes.mount" ];
    environment.LIBVA_DRIVER_NAME = "iHD";
  };
  systemd.services.jellyfin-iptv-epg = {
    description = "Refresh Jellyfin curated IPTV M3U & rolling 48h XMLTV EPG";
    serviceConfig = {
      Type = "oneshot";
      User = "jellyfin";
      ExecStart = "${pkgs.python3}/bin/python3 /var/lib/jellyfin/iptv/update-iptv.py";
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
      ExecStart = "${pkgs.python3Packages.subliminal}/bin/subliminal download -l en /mnt/mybook/media/TV /mnt/mybook/media/Movies";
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
    after = [ "network-online.target" "mnt-mybook.mount" ];
    wants = [ "network-online.target" "mnt-mybook.mount" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      LIBVA_DRIVER_NAME = "iHD";
      TOONS_PORT = "8097";
      TOONS_DATA_DIR = "/var/lib/forever-toons";
      TOONS_HLS_DIR = "/run/forever-toons/hls";
      TOONS_VAULT_DIR = "/mnt/mybook/media/Toons";
      TOONS_FFMPEG = "${pkgs.jellyfin-ffmpeg}/bin/ffmpeg";
      TOONS_FFPROBE = "${pkgs.jellyfin-ffmpeg}/bin/ffprobe";
    };
    serviceConfig = {
      Type = "simple";
      User = "rjpc";
      Group = "users";
      SupplementaryGroups = [ "video" "render" ];
      StateDirectory = "forever-toons";
      RuntimeDirectory = "forever-toons";
      ExecStart = "${pkgs.python3}/bin/python3 ${./toons}/forever_toons.py";
      Restart = "always";
      RestartSec = 3;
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

  ## PLUG-AND-INGEST SD/MICROSD CAMERA CARD DROP-BOX (UDEV + SYSTEMD -> IMMICH + MYBOOK)
  services.udev.extraRules = ''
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

      vault.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8222
      }

      home.home.arpa, dash.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8082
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

      ha.home.arpa {
        tls /etc/ssl/ca/wildcard.fullchain.crt /etc/ssl/ca/wildcard.key
        reverse_proxy 127.0.0.1:8123
      }
    '';
  };

  ## HOME ASSISTANT — LOCAL SMART HOME HUB (https://ha.home.arpa)
  services.home-assistant = {
    enable = true;
    configWritable = true;
    extraComponents = [
      "default_config"
      "alexa_devices"
      "lutron_caseta"
      "switchbot"
      "heos"
      "rachio"
      "brother"
      "esphome"
      "met"
      "isal"
    ];
    config = {
      default_config = {};
      http = {
        server_host = "127.0.0.1";
        server_port = 8123;
        use_x_forwarded_for = true;
        trusted_proxies = [ "127.0.0.1" "::1" ];
      };
    };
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
    };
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
        "AI & Compute" = { style = "row"; columns = 3; };
        "Observability & Tools" = { style = "row"; columns = 3; };
        "1AngryPerson (Secondary ISP)" = { style = "row"; columns = 3; };
        "LAN Fleet Health" = { style = "row"; columns = 2; };
      };
    };
    widgets = [
      {
        resources = {
          label = "bufflehead";
          cpu = true;
          memory = true;
          disk = [ "/" "/mnt/wdblack" "/mnt/mybook" ];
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
            "Jellyfin (Movies, TV & Live OTA)" = {
              icon = "jellyfin.png";
              href = "https://watch.home.arpa";
              description = "Media & Live TV Server (Fire TV: :8096, Quick Sync)";
            };
          }
          {
            "Home Assistant" = {
              icon = "home-assistant.png";
              href = "https://ha.home.arpa";
              description = "Local Smart Home Hub (Lutron, SwitchBot, HEOS, Plugs)";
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
            "Forgejo Git" = {
              icon = "forgejo.png";
              href = "https://git.home.arpa";
              description = "Private Homenet Git Forge (replaces rock-gitweb)";
            };
          }
          {
            "BT Radar (Bluetooth)" = {
              icon = "mdi-bluetooth-#38bdf8";
              href = "https://bt.home.arpa";
              description = "Dual-Radio BLE 5.0 & Classic BR/EDR Scanner (Pi 3B)";
            };
          }
        ];
      }
      {
        "LAN Fleet Health" = [
          {
            "bufflehead (NUC8)" = {
              icon = "mdi-server-network-#38bdf8";
              href = "https://ssh.home.arpa/?arg=bufflehead";
              widget = {
                type = "glances";
                url = "http://127.0.0.1:61208";
                version = 4;
                metric = "info";
              };
            };
          }
          {
            "zits (Workstation)" = {
              icon = "nixos.png";
              href = "https://ssh.home.arpa/?arg=zits";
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
              href = "https://ssh.home.arpa/?arg=porthole";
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
              href = "https://ssh.home.arpa/?arg=yang";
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
              href = "https://ssh.home.arpa/?arg=rexii";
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
              href = "https://ssh.home.arpa/?arg=rock";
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
              href = "https://ssh.home.arpa/?arg=nintendo";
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
              href = "https://ssh.home.arpa/?arg=glance";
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
              href = "https://ssh.home.arpa/?arg=bt";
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
              href = "https://ssh.home.arpa/?arg=arcade";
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
          document.getElementById("homenet-ssh-title").textContent = "SSH · " + host;
          document.getElementById("homenet-ssh-pop").onclick = () => window.open(url, "_blank");
          document.getElementById("homenet-ssh-frame").src = url;
        }

        document.addEventListener("click", (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
          const a = e.target.closest && e.target.closest("a[href]");
          if (!a) return;
          if (a.href.startsWith("https://ssh.home.arpa")) {
            e.preventDefault();
            e.stopPropagation();
            openTerminal(a.href);
          }
        }, true);
      })();
    '';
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
        rexii)      target="root@rexii.home.arpa" ;;
        rock)       target="rjpc@rock.home.arpa" ;;
        nintendo)   target="vrc@nintendo.home.arpa" ;;
        glance)     target="rjpc@glance.home.arpa" ;;
        bt)         target="rjpc@bt.home.arpa" ;;
        arcade)     target="root@192.168.12.178" ;;
        *)
          echo "Unknown host: $host"
          echo "Allowed: bufflehead, zits, porthole, yang, rexii, rock, nintendo, glance, bt, arcade"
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
          "::1 allow"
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
          ''"vault.home.arpa. IN A 192.168.12.122"''
          ''"peloton.home.arpa. IN A 192.168.12.91"''
          ''"yang.home.arpa. IN A 192.168.12.69"''
          ''"zerocool.home.arpa. IN A 192.168.12.130"''
          ''"rex.home.arpa. IN A 192.168.12.103"''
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
          ''"vault.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"git.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"sql.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"ha.home.arpa. IN A 192.168.12.122"''
          ''"ha.home.arpa. IN AAAA 2001:470:b:68e::122"''
          ''"nintendo.home.arpa. IN AAAA 2001:470:b:68e::92"''
          ''"porthole.home.arpa. IN A 192.168.12.138"''
          ''"porthole.home.arpa. IN AAAA 2001:470:b:68e::138"''
          ''"rexii.home.arpa. IN AAAA 2001:470:b:68e::72"''
          ''"glance.home.arpa. IN A 192.168.12.217"''
          ''"glance.home.arpa. IN AAAA 2001:470:b:68e::217"''
          ''"bt.home.arpa. IN A 192.168.12.103"''
          ''"bt.home.arpa. IN AAAA 2001:470:b:68e::103"''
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
  networking.interfaces.eno1.ipv6.addresses = [
    {
      address = "2001:470:b:68e::122";
      prefixLength = 64;
    }
  ];
  networking.defaultGateway6 = {
    address = "fe80::ce28:aaff:fee7:afe0";
    interface = "eno1";
  };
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

  ## ASUS ROUTER IPv6 MSS/MTU CLAMPING, ICMPv6 PTB, CLEAN DEFAULT DNS + FLAKEHUB FAST-FAILOVER (every 5m, survives router reboots)
  systemd.services.asus-ipv6-rules = {
    description = "Ensure ASUS router IPv6 MSS/MTU, ICMPv6 PTB, clean upstream DNS, and FlakeHub fast-reject rules exist";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      Type = "oneshot";
      User = "rjpc";
    };
    script = ''
      ${pkgs.openssh}/bin/ssh -o BatchMode=yes -o ConnectTimeout=5 rjpc@192.168.12.1 '
        ip6tables -t mangle -C FORWARD -o v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400 2>/dev/null || \
          ip6tables -t mangle -I FORWARD 1 -o v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400
        ip6tables -t mangle -C FORWARD -i v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400 2>/dev/null || \
          ip6tables -t mangle -I FORWARD 1 -i v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400
        ip6tables -C FORWARD -p icmpv6 --icmpv6-type packet-too-big -j ACCEPT 2>/dev/null || \
          ip6tables -I FORWARD 1 -p icmpv6 --icmpv6-type packet-too-big -j ACCEPT
        ip6tables -C FORWARD -d 2606:c220:6000::1 -j REJECT --reject-with icmp6-addr-unreachable 2>/dev/null || \
          ip6tables -I FORWARD 1 -d 2606:c220:6000::1 -j REJECT --reject-with icmp6-addr-unreachable

        NEED_DNSMASQ_RESTART=0
        if [ -f /etc/dnsmasq.conf ] && grep -q "^ra-param=br0,10,600$" /etc/dnsmasq.conf; then
          sed -i "s/^ra-param=br0,10,600$/ra-param=br0,mtu:1460,10,600/" /etc/dnsmasq.conf
          NEED_DNSMASQ_RESTART=1
        fi
        if [ -f /tmp/resolv.dnsmasq ] && grep -qE "205\.171\.|2001:470:b:68e::80" /tmp/resolv.dnsmasq; then
          printf "server=1.1.1.1\nserver=1.0.0.1\nserver=2606:4700:4700::1111\nserver=2606:4700:4700::1001\n" > /tmp/resolv.dnsmasq
          NEED_DNSMASQ_RESTART=1
        fi
        if [ "$NEED_DNSMASQ_RESTART" = "1" ]; then
          killall dnsmasq 2>/dev/null || true
          sleep 1
          dnsmasq --log-async
        fi
      '
    '';
  };
  systemd.timers.asus-ipv6-rules = {
    description = "Re-assert ASUS router IPv6 MSS clamping and FlakeHub fast-reject every 5 minutes";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "5m";
      Unit = "asus-ipv6-rules.service";
    };
  };

  ## OFFICE BLUETOOTH SATELLITE (bufflehead -> bt.home.arpa) + OFFICE FANCYLINK XMAS SHOW
  services.btSatellite = {
    enable = true;
    node = "bufflehead";
    location = "Office";
    memoryMax = "128M";
    seedEffects = {
      "DC:8E:95:83:27:BF" = {
        effect = "xmas";
        interval = 2.5;
        transition = 10;
        phase = 1;
      };
    };
  };

  system.stateVersion = "22.11"; # Did you read the comment? Yes.
}
