{ pkgs, lib, ... }:

let
  # WastelandSYS/systempi realtime terminal dashboard + mainline /sys vcgencmd shim (matching glance.nix)
  systempiPython = pkgs.python3.withPackages (ps: with ps; [
    psutil
  ]);
  vcgencmdShim = pkgs.writeShellScriptBin "vcgencmd" ''
    case "$1" in
      measure_temp)
        t=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo 0)
        awk -v t="$t" 'BEGIN { printf "temp=%.1f\047C\n", t/1000 }'
        ;;
      measure_clock)
        f=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null || echo 1500000)
        echo "frequency(48)=$((f * 1000))"
        ;;
      get_throttled)
        echo "throttled=0x0"
        ;;
      measure_volts)
        echo "volt=1.2000V"
        ;;
      *)
        exit 1
        ;;
    esac
  '';
  systempiBin = pkgs.writeShellScriptBin "systempi" ''
    export PATH="${vcgencmdShim}/bin:$PATH"
    exec ${systempiPython}/bin/python3 ${./glance/systempi.py} "$@"
  '';

  # Patched wvkbd 0.21.1 fixing two upstream Wayland zwp_input_method_v2 protocol bugs under `--auto`:
  #   1. Upstream `im_activate` / `im_deactivate` immediately call `show()` / `hide()` instead of
  #      latching pending state until `zwp_input_method_v2::done`. Because `show()` performs two
  #      nested `wl_display_roundtrip()` calls inside `refresh_available_dimension()`, Wayland
  #      re-entrantly dispatches `im_deactivate()` mid-`show()` before `layer_surface` is assigned—
  #      so `hide()` sees `layer_surface == NULL`, returns early, and leaves the keyboard stuck open!
  #   2. `--auto` didn't default `hidden = true`, causing the keyboard to pop up unconditionally at boot.
  wvkbdFixed = pkgs.wvkbd.overrideAttrs (old: {
    postPatch = (old.postPatch or "") + ''
      ${pkgs.python3.interpreter} - <<'PY'
      from pathlib import Path
      p = Path("main.c")
      s = p.read_text()

      old_im = """void
      im_activate(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
          show();
      }

      void
      im_deactivate(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
          hide();
      }"""
      old_im = "\n".join(ln[6:] if ln.startswith("      ") else ln for ln in old_im.splitlines())

      new_im = """static bool im_pending_active = false;
      static bool im_current_active = false;

      void
      im_activate(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
          im_pending_active = true;
      }

      void
      im_deactivate(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
          im_pending_active = false;
      }"""
      new_im = "\n".join(ln[6:] if ln.startswith("      ") else ln for ln in new_im.splitlines())
      assert old_im in s, "im_activate/im_deactivate block not found in wvkbd main.c"
      s = s.replace(old_im, new_im, 1)

      old_done = """void
      im_done(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
      }"""
      old_done = "\n".join(ln[6:] if ln.startswith("      ") else ln for ln in old_done.splitlines())

      new_done = """void
      im_done(void *data, struct zwp_input_method_v2 *zwp_input_method_v2)
      {
          if (im_pending_active != im_current_active) {
              im_current_active = im_pending_active;
              if (im_current_active)
                  show();
              else
                  hide();
          }
      }"""
      new_done = "\n".join(ln[6:] if ln.startswith("      ") else ln for ln in new_done.splitlines())
      assert old_done in s, "im_done block not found in wvkbd main.c"
      s = s.replace(old_done, new_done, 1)

      assert "im_auto = true;" in s, "im_auto assignment not found"
      s = s.replace("im_auto = true;", "im_auto = true;\n            hidden = true;", 1)
      p.write_text(s)
      PY
    '';
  });

  # Self-healing on-screen keyboard controller for Sway/Waybar/lisgd:
  # - Runs `wvkbdFixed` with BOTH `--hidden --auto` (so tapping any <input>/<textarea> in Chromium
  #   automatically opens the keyboard and blurring closes it!) AND full `signalfd()` manual control
  #   (`KB` button in Waybar -> SIGRTMIN toggle, bottom-edge swipe -> SIGUSR2 show, 2-finger down -> SIGUSR1 hide).
  # - Supervises `wvkbd-mobintl` so if it ever exits, it respawns automatically in <2s.
  toggle-osk = pkgs.writeShellScriptBin "toggle-osk" ''
    export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${WAYLAND_DISPLAY:-}" ]; then
      for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
        case "$sock" in
          *.lock) ;;
          *) [ -S "$sock" ] && { export WAYLAND_DISPLAY="$(basename "$sock")"; break; } ;;
        esac
      done
    fi

    ACTION="''${1:-toggle}"
    if [ "$ACTION" = "daemon" ]; then
      while true; do
        if ! ${pkgs.procps}/bin/pgrep -x wvkbd-mobintl >/dev/null 2>&1; then
          ${wvkbdFixed}/bin/wvkbd-mobintl --hidden --auto -L 200 --wayland-layer top >/dev/null 2>&1 || true
        fi
        sleep 2
      done
    fi

    if ! ${pkgs.procps}/bin/pgrep -x wvkbd-mobintl >/dev/null 2>&1; then
      if [ "$ACTION" = "hide" ]; then
        exit 0
      fi
      nohup ${wvkbdFixed}/bin/wvkbd-mobintl --auto -L 200 --wayland-layer top >/dev/null 2>&1 &
      exit 0
    fi

    case "$ACTION" in
      show)   exec ${pkgs.procps}/bin/pkill -SIGUSR2 -x wvkbd-mobintl ;;
      hide)   exec ${pkgs.procps}/bin/pkill -SIGUSR1 -x wvkbd-mobintl ;;
      toggle) exec ${pkgs.procps}/bin/pkill -SIGRTMIN -x wvkbd-mobintl ;;
    esac
  '';

  # Multi-mode homenet kiosk launcher for Chromium on Wayland
  # Uses persistent Chromium (--remote-debugging-port=9222) with 6 pre-opened/lazy tabs
  # so swiping switches tabs instantly without killing/flashing the browser.
  launch-kiosk = pkgs.writeShellScriptBin "launch-kiosk" ''
    STATE_FILE="/tmp/kiosk-mode"
    MAX_MODE=6
    CUR=$(cat "$STATE_FILE" 2>/dev/null || echo 1)

    case "''${1:-1}" in
      next) MODE=$(( CUR % MAX_MODE + 1 )) ;;
      prev) MODE=$(( (CUR - 2 + MAX_MODE) % MAX_MODE + 1 )) ;;
      [1-6]) MODE="$1" ;;
      *) MODE=1 ;;
    esac

    echo "$MODE" > "$STATE_FILE"

    # All 6 modes = persistent Chromium tabs on Sway workspace 1
    # Mode 2 is porthole-tv (lightweight Go + mpv backend at 127.0.0.1:8097),
    # replacing the ~1.35 GB QtWebEngine jellyfin-desktop process.
    ${pkgs.procps}/bin/pkill -x mpv 2>/dev/null || true
    ${pkgs.sway}/bin/swaymsg "workspace number 1" >/dev/null 2>&1 || true

    # Ensure Rock Home Lab Root CA is trusted in Chromium's NSS cert DB
    mkdir -p "$HOME/.pki/nssdb"
    if [ ! -f "$HOME/.pki/nssdb/cert9.db" ]; then
      ${pkgs.nssTools}/bin/certutil -d "sql:$HOME/.pki/nssdb" -N --empty-password >/dev/null 2>&1 || true
    fi
    if ! ${pkgs.nssTools}/bin/certutil -d "sql:$HOME/.pki/nssdb" -L -n "Rock Home Lab Root CA" >/dev/null 2>&1; then
      ${pkgs.nssTools}/bin/certutil -d "sql:$HOME/.pki/nssdb" -A -t "C,," -n "Rock Home Lab Root CA" -i ${./certs/rock-ca.crt} >/dev/null 2>&1 || true
    fi

    # If Chromium isn't running with CDP yet, start it with only dash.home.arpa
    # (other modes open lazily on demand via CDP to save ~600-800 MB RAM)
    if ! ${pkgs.curl}/bin/curl -sf http://127.0.0.1:9222/json/list >/dev/null 2>&1; then
      ${pkgs.psmisc}/bin/killall -q chromium-browser || true
      ${pkgs.psmisc}/bin/killall -q chromium || true
      sleep 0.5
      if ${pkgs.util-linux}/bin/mountpoint -q /mnt/usb; then
        CACHE_DIR="/mnt/usb/cache/chromium"
        PROFILE_DIR="/mnt/usb/chromium-profile"
        mkdir -p "$CACHE_DIR" "$PROFILE_DIR"
      else
        CACHE_DIR="/tmp/chromium-cache"
        PROFILE_DIR="$HOME/.config/chromium"
      fi
      ${pkgs.chromium}/bin/chromium \
        --no-first-run \
        --disable-session-crashed-bubble \
        --disable-infobars \
        --test-type \
        --touch-events=enabled \
        --autoplay-policy=no-user-gesture-required \
        --ozone-platform=wayland \
        --disable-gpu-compositing \
        --force-device-scale-factor=0.85 \
        --user-data-dir="$PROFILE_DIR" \
        --disk-cache-dir="$CACHE_DIR" \
        --disk-cache-size=536870912 \
        --remote-debugging-port=9222 \
        --alsa-output-device=default \
        "https://dash.home.arpa" &
      exit 0
    fi

    # Match the target URL substring and activate its tab (or open lazily via CDP)
    # Mode 3 (Forever Toons) launches directly in native hardware mpv via porthole-tv
    # instead of Chromium software hls.js (~95% CPU on Pi 4 without GPU compositing)
    if [ "$MODE" = "3" ]; then
      for tid in $(${pkgs.curl}/bin/curl -sf http://127.0.0.1:9222/json/list | ${pkgs.jq}/bin/jq -r '.[] | select(.type=="page" and (.url | contains("toons.home.arpa"))) | .id'); do
        ${pkgs.curl}/bin/curl -sf "http://127.0.0.1:9222/json/close/$tid" >/dev/null 2>&1 || true
      done
      MATCH="127.0.0.1:8097"; URL="http://127.0.0.1:8097"
    else
      case "$MODE" in
        1) MATCH="dash.home.arpa";   URL="https://dash.home.arpa" ;;
        2) MATCH="127.0.0.1:8097";   URL="http://127.0.0.1:8097" ;;
        4) MATCH="tunes.home.arpa";  URL="https://tunes.home.arpa" ;;
        5) MATCH="yang.home.arpa";   URL="https://yang.home.arpa" ;;
        6) MATCH="status.home.arpa"; URL="https://status.home.arpa/status/homenet" ;;
      esac
    fi

    TAB_ID=$(${pkgs.curl}/bin/curl -sf http://127.0.0.1:9222/json/list | ${pkgs.jq}/bin/jq -r --arg m "$MATCH" 'first(.[] | select(.type=="page" and (.url | contains($m))) | .id) // empty')
    if [ -n "$TAB_ID" ]; then
      ${pkgs.curl}/bin/curl -sf "http://127.0.0.1:9222/json/activate/$TAB_ID" >/dev/null 2>&1 || true
    else
      ${pkgs.curl}/bin/curl -sf -X PUT "http://127.0.0.1:9222/json/new?$URL" >/dev/null 2>&1 || true
    fi

    if [ "$MODE" = "3" ]; then
      ${pkgs.curl}/bin/curl -sf -X POST http://127.0.0.1:8097/api/play \
        -H "Content-Type: application/json" \
        -d '{"url":"https://toons.home.arpa/stream.ts","title":"99.1 Forever Toons — Live"}' >/dev/null 2>&1 || true
    fi
  '';
in
{
  # Use 6.12 LTS kernel (<64 MB) so U-Boot doesn't overflow FDT/initrd memory (6.18.64 is 68 MB)
  boot.kernelPackages = lib.mkForce pkgs.linuxPackages_6_12;

  # Mount the 240 GB SATA III USB 3.0 SSD at /mnt/usb to offload writes & save microSD wear
  fileSystems."/mnt/usb" = {
    device = "/dev/disk/by-label/PORTHOLE_ROOT";
    fsType = "ext4";
    options = [ "nofail" "noatime" "discard" ];
  };

  # Bind-mount persistent systemd journal onto the SSD (zero journal wear on microSD)
  fileSystems."/var/log/journal" = {
    device = "/mnt/usb/journal";
    fsType = "none";
    options = [ "bind" "nofail" "x-systemd.requires-mounts-for=/mnt/usb" ];
  };

  services.journald.settings.Journal = {
    SystemMaxUse = "300M";
    RuntimeMaxUse = "64M";
  };

  # Weekly TRIM on the UASP SATA III SSD
  services.fstrim.enable = true;

  networking.hostName = lib.mkForce "porthole";
  powerManagement.cpuFreqGovernor = "performance";
  time.timeZone = lib.mkForce "America/Los_Angeles";

  # Use LAN DNS (rock + bufflehead) so *.home.arpa resolves
  networking.nameservers = lib.mkForce [ "192.168.12.80" "192.168.12.122" ];
  networking.networkmanager.insertNameservers = [ "192.168.12.80" "192.168.12.122" ];

  security.pki.certificateFiles = [ ./certs/rock-ca.crt ];
  users.users.rjpc.extraGroups = [ "input" "video" "render" ];

  # Disable X11 / LightDM defaults inherited from common.nix
  services.xserver.enable = lib.mkForce false;
  services.xserver.displayManager.lightdm.enable = lib.mkForce false;
  services.xserver.windowManager.cwm.enable = lib.mkForce false;

  # Enable sound with PipeWire
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    pulse.enable = true;
  };

  environment.systemPackages = with pkgs; [
    bc
    curl
    fd
    unzip
    wget
    vim
    fastfetch
    iw
    wirelesstools
    vnstat
    iperf3
    nmap
    iproute2
    nettools
    iputils

    # Kiosk, Audio Control & Touch UI
    chromium
    foot
    sway
    psmisc
    pulsemixer # Terminal audio mixer to adjust volume/outputs if needed
    wireplumber # PipeWire session manager
    lisgd # Touchscreen edge-swipe gesture daemon
    wvkbdFixed # Patched Wayland on-screen keyboard (atomic zwp_input_method_v2::done + signalfd)
    waybar # Slim top touch bar for 1-tap mode switching & keyboard toggle
    mpv # Lightweight hardware-accelerated Wayland video player for porthole-tv
    jq # JSON helper for CDP tab switching
    vcgencmdShim
    systempiBin # WastelandSYS/systempi terminal dashboard
    launch-kiosk
    toggle-osk
  ];

  environment.sessionVariables = {
    EDITOR = "vim";
    XDG_CACHE_HOME = "/mnt/usb/cache";
  };

  programs.zsh = {
    enable = true;
    autosuggestions.enable = true;
    syntaxHighlighting.enable = true;
    interactiveShellInit = ''
      bindkey -v
      if [[ "$TERM" == "xterm"* ]] || [[ "$TERM" == "foot" ]]; then
        bindkey "^?" backward-delete-char
      fi
    '';
  };

  programs.git = {
    enable = true;
    package = pkgs.git;
    prompt.enable = true;
  };

  programs.sway = {
    enable = true;
    wrapperFeatures.gtk = true;
  };

  # Minimal Sway Config
  environment.etc."sway/config".text = ''

    output * bg #000000 solid_color
    set $mod Mod4

    # Hotkeys to switch Homenet Kiosk modes
    bindsym $mod+1 exec ${launch-kiosk}/bin/launch-kiosk 1
    bindsym $mod+2 exec ${launch-kiosk}/bin/launch-kiosk 2
    bindsym $mod+3 exec ${launch-kiosk}/bin/launch-kiosk 3
    bindsym $mod+4 exec ${launch-kiosk}/bin/launch-kiosk 4
    bindsym $mod+5 exec ${launch-kiosk}/bin/launch-kiosk 5
    bindsym $mod+6 exec ${launch-kiosk}/bin/launch-kiosk 6

    # Debugging / Shell Shortcuts
    bindsym $mod+Return exec ${pkgs.foot}/bin/foot
    bindsym $mod+k exec ${toggle-osk}/bin/toggle-osk toggle
    bindsym $mod+q exec ${pkgs.psmisc}/bin/killall chromium
    bindsym $mod+Shift+e exec swaymsg exit

    # Use borderless tiled mode (not fullscreen) so wvkbd's exclusive zone pushes Chromium up
    # instead of covering bottom inputs like Open WebUI's chat box
    for_window [app_id="chromium-browser"] border none
    for_window [class="Chromium-browser"] border none
    assign [app_id="mpv"] workspace number 2
    for_window [app_id="mpv"] fullscreen disable, border none
    for_window [app_id="foot"] floating enable, resize set 800 500, move position center
    # Bare-bones Go + mpv Live TV & Jellyfin backend (127.0.0.1:8097)
    exec /home/rjpc/.local/bin/porthole-tv
    # Self-healing on-screen keyboard supervisor (patched wvkbd 0.21.1 --hidden --auto -L 200: auto-opens on browser inputs + manual KB toggle!)
    exec ${toggle-osk}/bin/toggle-osk daemon
    # Slim top touch bar
    exec ${pkgs.waybar}/bin/waybar -c /etc/waybar/config.jsonc -s /etc/waybar/style.css
    # Touchscreen swipes:
    # - 1-finger left/right edge swipe or 2-finger left/right swipe: switch kiosk modes
    # - 1-finger bottom-edge swipe up: show on-screen keyboard
    # - 2-finger swipe down: hide on-screen keyboard
    exec ${pkgs.lisgd}/bin/lisgd -d /dev/input/event0 \
      -g "1,LR,L,*,R,${launch-kiosk}/bin/launch-kiosk prev" \
      -g "1,RL,R,*,R,${launch-kiosk}/bin/launch-kiosk next" \
      -g "2,LR,*,*,R,${launch-kiosk}/bin/launch-kiosk prev" \
      -g "2,RL,*,*,R,${launch-kiosk}/bin/launch-kiosk next" \
      -g "1,DU,B,*,R,${toggle-osk}/bin/toggle-osk show" \
      -g "2,UD,*,*,R,${toggle-osk}/bin/toggle-osk hide"
    # Auto-start Homenet Dashboard on boot straight from Sway
    exec ${launch-kiosk}/bin/launch-kiosk 1
  '';

  # Slim top touch bar for 1-tap mode switching & keyboard toggle
  environment.etc."waybar/config.jsonc".text = ''
    {
      "layer": "top",
      "position": "top",
      "height": 34,
      "spacing": 6,
      "modules-left": [
        "custom/dash",
        "custom/tv",
        "custom/toons",
        "custom/tunes",
        "custom/ai",
        "custom/status"
      ],
      "modules-center": ["clock"],
      "modules-right": ["custom/voldown", "wireplumber", "custom/volup", "custom/term", "custom/osk"],
      "custom/dash": {
        "format": "Dash",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 1"
      },
      "custom/tv": {
        "format": "TV",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 2"
      },
      "custom/toons": {
        "format": "Toons",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 3"
      },
      "custom/tunes": {
        "format": "Tunes",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 4"
      },
      "custom/ai": {
        "format": "AI",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 5"
      },
      "custom/status": {
        "format": "Status",
        "on-click": "${launch-kiosk}/bin/launch-kiosk 6"
      },
      "clock": {
        "format": "{:%a %b %d  %I:%M %p}"
      },
      "custom/voldown": {
        "format": "-",
        "on-click": "${pkgs.wireplumber}/bin/wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"
      },
      "wireplumber": {
        "format": "{volume}%",
        "format-muted": "Mute",
        "on-click": "${pkgs.wireplumber}/bin/wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"
      },
      "custom/volup": {
        "format": "+",
        "on-click": "${pkgs.wireplumber}/bin/wpctl set-volume -l 1.5 @DEFAULT_AUDIO_SINK@ 5%+"
      },
      "custom/term": {
        "format": "Term",
        "on-click": "${pkgs.foot}/bin/foot"
      },
      "custom/osk": {
        "format": "KB",
        "on-click": "${toggle-osk}/bin/toggle-osk toggle"
      }
    }
  '';

  environment.etc."waybar/style.css".text = ''
    * {
      font-family: sans-serif;
      font-size: 14px;
      font-weight: 600;
      border: none;
      border-radius: 6px;
    }
    window#waybar {
      background: #111318;
      color: #e6e9ef;
    }
    #custom-dash, #custom-tv, #custom-toons, #custom-tunes, #custom-ai, #custom-status, #custom-voldown, #wireplumber, #custom-volup, #custom-term, #custom-osk {
      padding: 4px 9px;
      margin: 3px 2px;
      background: #232834;
      color: #e6e9ef;
    }
    #custom-toons {
      background: #3d2e14;
      color: #f5b841;
    }
    #custom-tunes {
      background: #0f2c42;
      color: #38bdf8;
    }
    #custom-osk {
      font-size: 16px;
      padding: 4px 16px;
      background: #2d3b55;
    }
    #clock {
      padding: 4px 10px;
      color: #b8c0d4;
    }
  '';

  # Direct Autologin into Sway via greetd
  services.greetd = {
    enable = true;
    settings = {
      default_session = {
        command = "${pkgs.sway}/bin/sway -c /etc/sway/config";
        user = "rjpc";
      };
    };
  };

  services.libinput.enable = true;

  # SSD offload dirs (journal, caches, Chromium profile, DVR recordings) + legacy mpv.conf
  systemd.tmpfiles.rules = [
    "d /mnt/usb/journal 2755 root systemd-journal -"
    "d /mnt/usb/cache 0755 rjpc users -"
    "d /mnt/usb/cache/chromium 0755 rjpc users -"
    "d /mnt/usb/chromium-profile 0755 rjpc users -"
    "d /mnt/usb/recordings 0755 rjpc users -"
    "d /mnt/usb/backups 0755 rjpc users -"
    "d /home/rjpc/.local/share/jellyfin-desktop 0755 rjpc users -"
    "f+ /home/rjpc/.local/share/jellyfin-desktop/mpv.conf 0644 rjpc users - profile=fast\\nhwdec=no\\nvd-lavc-fast=yes\\nvd-lavc-skiploopfilter=nonref\\ncache=yes\\ndemuxer-max-bytes=150MiB\\ndemuxer-max-back-bytes=50MiB\\nstream-lavf-o=reconnect=1,reconnect_streamed=1,reconnect_delay_max=5\\n"
  ];

  # Rolling 150 GB FIFO cap on /mnt/usb/recordings so manual DVR never overflows the 240 GB SSD
  systemd.services.porthole-dvr-prune = {
    description = "Prune oldest porthole-tv DVR recordings if /mnt/usb/recordings exceeds 150 GB";
    serviceConfig.Type = "oneshot";
    script = ''
      DIR="/mnt/usb/recordings"
      MAX_KB=$((150 * 1024 * 1024))
      [ -d "$DIR" ] || exit 0
      while true; do
        USED_KB=$(${pkgs.coreutils}/bin/du -sk "$DIR" | ${pkgs.gawk}/bin/awk '{print $1}')
        [ "$USED_KB" -le "$MAX_KB" ] && break
        OLDEST=$(${pkgs.findutils}/bin/find "$DIR" -maxdepth 1 -type f -printf '%T@ %p\n' | ${pkgs.coreutils}/bin/sort -n | ${pkgs.coreutils}/bin/head -n1 | ${pkgs.coreutils}/bin/cut -d' ' -f2-)
        [ -n "$OLDEST" ] || break
        echo "Pruning oldest recording ($USED_KB KB > $MAX_KB KB): $OLDEST"
        rm -f "$OLDEST"
      done
    '';
  };
  systemd.timers.porthole-dvr-prune = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "daily";
      Persistent = true;
    };
  };

  # Glances API v4 provided by ./pi-glances.nix for uniform Raspberry Pi model reporting

  # Keep Bluetooth disabled on porthole to avoid 2.4 GHz RF overlap with bufflehead/zerocool
  hardware.bluetooth.enable = false;

  networking.firewall.allowedTCPPorts = [ 80 443 ];

  services.nginx = {
    enable = true;
    recommendedProxySettings = true;
    virtualHosts."_" = {
      default = true;
      locations."/" = {
        proxyPass = "http://127.0.0.1:8080";
      };
    };
  };
}
