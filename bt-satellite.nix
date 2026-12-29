{ config, lib, pkgs, ... }:

let
  cfg = config.services.btSatellite;
  py = pkgs.python3.withPackages (ps:
    [ ps.bleak ]
    ++ lib.optionals (cfg.zigbeePort != null) [
      ps.zigpy
      ps.zigpy-znp
      ps.zha-quirks
    ]
  );
  btSatelliteSrc = pkgs.runCommand "bt-satellite-src" { } ''
    mkdir -p $out
    cp ${./bt/bt_satellite.py} $out/bt_satellite.py
    cp ${./bt/powerview.py} $out/powerview.py
    cp ${./bt/scenes.py} $out/scenes.py
    cp ${./bt/zigbee_bridge.py} $out/zigbee_bridge.py
  '';
  seedScript = pkgs.writeShellScript "bt-satellite-seed" ''
    mkdir -p /var/lib/bt-satellite
    ${lib.optionalString (cfg.seedEffects != null) ''
      if [ ! -f /var/lib/bt-satellite/effects.json ]; then
        cat > /var/lib/bt-satellite/effects.json <<'EOF'
${builtins.toJSON cfg.seedEffects}
EOF
      fi
    ''}
    # Self-heal Raspberry Pi Broadcom UART Bluetooth if console printk corrupted HCI init
    if [ -d "/sys/class/bluetooth/${cfg.adapter}" ] && ${pkgs.bluez}/bin/hciconfig "${cfg.adapter}" 2>/dev/null | ${pkgs.gnugrep}/bin/grep -q "00:00:00:00:00:00"; then
      ${pkgs.util-linux}/bin/dmesg -n 1 || true
      ${pkgs.kmod}/bin/modprobe -r hci_uart 2>/dev/null || true
      ${pkgs.coreutils}/bin/sleep 1
      ${pkgs.kmod}/bin/modprobe hci_uart 2>/dev/null || true
      ${pkgs.coreutils}/bin/sleep 3
    fi
    ${pkgs.coreutils}/bin/sleep 2
  '';
in
{
  options.services.btSatellite = {
    enable = lib.mkEnableOption "Bluetooth Radar BLE satellite agent";

    node = lib.mkOption {
      type = lib.types.str;
      default = config.networking.hostName;
      description = "Node name advertised to the bt.home.arpa hub.";
    };

    location = lib.mkOption {
      type = lib.types.str;
      default = "Remote";
      description = "Human-readable room or floor label.";
    };

    adapter = lib.mkOption {
      type = lib.types.str;
      default = "hci0";
      description = "BlueZ HCI adapter name.";
    };

    hubUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://bt.home.arpa:8080";
      description = "Base URL of the central Bluetooth Radar hub.";
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8081;
      description = "Local dual-stack control/proxy API port.";
    };

    memoryMax = lib.mkOption {
      type = lib.types.str;
      default = "96M";
      description = "Systemd MemoryMax cgroup cap for the satellite process.";
    };

    seedEffects = lib.mkOption {
      type = lib.types.nullOr (lib.types.attrsOf lib.types.anything);
      default = null;
      description = "Optional initial effects.json payload seeded once if missing.";
    };

    zigbeePort = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Optional serial device path for a TI Z-Stack Zigbee 3.0 coordinator (e.g. SONOFF ZBDongle-P).";
    };

    zigbeeChannel = lib.mkOption {
      type = lib.types.int;
      default = 25;
      description = "Zigbee 2.4 GHz radio channel (11-26; default 25 avoids Wi-Fi 1/6/11).";
    };
  };

  config = lib.mkIf cfg.enable {
    hardware.bluetooth = {
      enable = lib.mkDefault true;
      powerOnBoot = lib.mkDefault true;
      settings = {
        General = {
          Experimental = lib.mkDefault true;
          ControllerMode = lib.mkDefault "dual";
          JustWorksRepairing = lib.mkDefault "never";
          FastConnectable = lib.mkDefault false;
        };
        Policy = {
          AutoEnable = lib.mkDefault true;
        };
      };
    };

    networking.extraHosts = ''
      2001:470:b:68e::103 bt.home.arpa
      192.168.12.103 bt.home.arpa
    '';

    networking.firewall.allowedTCPPorts = [ cfg.port ];

    systemd.services.bt-satellite = {
      description = "Bluetooth Radar Satellite Agent (${cfg.location} -> bt.home.arpa)";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-online.target" "bluetooth.service" ];
      wants = [ "network-online.target" "bluetooth.service" ];
      path = with pkgs; [ bluez coreutils ];
      environment = {
        PYTHONUNBUFFERED = "1";
        BT_TIMEZONE = "America/Los_Angeles";
      };
      serviceConfig = {
        ExecStartPre = "${seedScript}";
        ExecStart = "${py}/bin/python3 ${btSatelliteSrc}/bt_satellite.py --node ${lib.escapeShellArg cfg.node} --location ${lib.escapeShellArg cfg.location} --adapter ${lib.escapeShellArg cfg.adapter} --hub ${lib.escapeShellArg cfg.hubUrl} --port ${toString cfg.port} --data-dir /var/lib/bt-satellite${lib.optionalString (cfg.zigbeePort != null) " --zigbee-port ${lib.escapeShellArg cfg.zigbeePort} --zigbee-channel ${toString cfg.zigbeeChannel}"}";
        Restart = "always";
        RestartSec = 5;
        LimitNOFILE = 65536;
        MemoryMax = cfg.memoryMax;
      };
    };
  };
}
