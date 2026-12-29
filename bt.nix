{ pkgs, lib, ... }:
let
  btPython = pkgs.python3.withPackages (ps: with ps; [
    bleak
    zigpy
    zigpy-znp
    zha-quirks
  ]);

  btRadarSrc = pkgs.runCommand "bt-radar-src" { } ''
    mkdir -p $out
    cp ${./bt/bt_radar.py} $out/bt_radar.py
    cp ${./bt/decoders.py} $out/decoders.py
    cp ${./bt/powerview.py} $out/powerview.py
    cp ${./bt/scenes.py} $out/scenes.py
    cp ${./bt/zigbee_bridge.py} $out/zigbee_bridge.py
    cp ${./bt/index.html} $out/index.html
    cp -r ${./bt/web-dist} $out/web-dist
  '';

  btSurveyBin = pkgs.writeShellScriptBin "bt-survey" ''
    exec ${pkgs.python3}/bin/python3 ${./bt/bt_survey.py} "$@"
  '';

  homenetLightsBin = pkgs.writeShellScriptBin "homenet-lights" ''
    exec ${pkgs.python3}/bin/python3 ${./bt/homenet_lights.py} "$@"
  '';
in
{
  networking.hostName = "bt";
  time.timeZone = "America/Los_Angeles";

  # Slim headless Raspberry Pi 3B: strip X11, LightDM, CWM, GPU drivers, ZFS, and docs
  sdImage.extraFirmwareConfig.gpu_mem = 16;
  services.xserver.enable = lib.mkForce false;
  services.displayManager.enable = lib.mkForce false;
  services.displayManager.autoLogin.enable = lib.mkForce false;
  services.xserver.displayManager.lightdm.enable = lib.mkForce false;
  services.xserver.windowManager.cwm.enable = lib.mkForce false;
  hardware.graphics.enable = lib.mkForce false;
  boot.kernelModules = lib.mkForce [ "bluetooth" "btusb" "btrtl" "btbcm" ];
  boot.supportedFilesystems = lib.mkForce [ "ext4" "vfat" ];

  documentation.enable = false;
  documentation.nixos.enable = false;
  documentation.man.enable = false;
  documentation.info.enable = false;
  documentation.doc.enable = false;

  # Trust Rock Home Lab Root CA
  security.pki.certificateFiles = [ ./certs/rock-ca.crt ];

  # Firmware for BOTH USB Bluetooth dongles + Pi Wi-Fi:
  # - ASUS USB-BT500 (0b05:190e, RTL8761BU BT 5.0) -> linux-firmware (rtl_bt/rtl8761bu_fw.bin)
  # - ASUS USB-BT400 (0b05:17cb, BCM20702A0 BT 4.0) -> broadcom-bt-firmware (brcm/BCM20702A1-0b05-17cb.hcd)
  nixpkgs.config.allowUnfreePredicate = pkg: builtins.elem (lib.getName pkg) [
    "broadcom-bt-firmware"
  ];
  hardware.enableRedistributableFirmware = true;
  hardware.firmware = [
    pkgs.raspberrypiWirelessFirmware
    pkgs.linux-firmware
    pkgs.broadcom-bt-firmware
  ];

  # Prevent Pi 3B dwc2 USB autosuspend from dropping the BT or Zigbee USB dongles
  services.udev.extraRules = ''
    ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0b05", ATTR{idProduct}=="190e", TEST=="power/control", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0b05", ATTR{idProduct}=="17cb", TEST=="power/control", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="10c4", ATTR{idProduct}=="ea60", TEST=="power/control", ATTR{power/control}="on"
  '';

  # BlueZ Bluetooth stack with Experimental features (AdvMonitor, RSSI, TX power)
  hardware.bluetooth = {
    enable = true;
    powerOnBoot = true;
    settings = {
      General = {
        Experimental = true;
        ControllerMode = "dual";
        JustWorksRepairing = "never";
        FastConnectable = false;
      };
      Policy = {
        AutoEnable = true;
      };
    };
  };

  # Clean LAN networking: wired eth0 preferred, with 2.4 GHz wlan0 failover (floating 192.168.12.103 when eth0 is unplugged)
  networking.networkmanager.enable = lib.mkForce false;
  networking.wireless = {
    enable = true;
    interfaces = [ "wlan0" ];
    secretsFile = "/etc/wpa_supplicant/wireless.env";
    networks."2.4AngryPeople" = {
      pskRaw = "ext:PSK";
    };
  };
  networking.nameservers = lib.mkForce [ "2001:470:b:68e::80" "192.168.12.80" "192.168.12.122" ];
  networking.dhcpcd.extraConfig = ''
    nohook resolv.conf
    interface eth0
      metric 100
    interface wlan0
      metric 500
  '';
  networking.dhcpcd.runHook = ''
    if [ "$(cat /sys/class/net/eth0/carrier 2>/dev/null || echo 0)" = "1" ]; then
      ${pkgs.iproute2}/bin/ip addr del 192.168.12.103/24 dev wlan0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip -6 addr del 2001:470:b:68e::103/64 dev wlan0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip addr replace 192.168.12.103/24 dev eth0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip -6 addr replace 2001:470:b:68e::103/64 dev eth0 2>/dev/null || true
    elif [ "$(cat /sys/class/net/wlan0/carrier 2>/dev/null || echo 0)" = "1" ]; then
      ${pkgs.iproute2}/bin/ip addr del 192.168.12.103/24 dev eth0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip -6 addr del 2001:470:b:68e::103/64 dev eth0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip addr replace 192.168.12.103/24 dev wlan0 2>/dev/null || true
      ${pkgs.iproute2}/bin/ip -6 addr replace 2001:470:b:68e::103/64 dev wlan0 2>/dev/null || true
    fi
  '';
  networking.useDHCP = false;
  networking.interfaces.eth0 = {
    useDHCP = true;
    ipv6.addresses = [
      {
        address = "2001:470:b:68e::103";
        prefixLength = 64;
      }
    ];
  };
  networking.interfaces.wlan0 = {
    useDHCP = true;
  };

  networking.firewall = {
    enable = true;
    allowedTCPPorts = [ 22 80 443 8080 61208 ];
  };

  # mDNS so bt.local resolves on LAN
  services.avahi = {
    enable = true;
    nssmdns4 = true;
    settings.publish = {
      "disable-publishing" = false;
      "publish-addresses" = true;
    };
  };

  # Dual-radio Bluetooth Radar daemon (BT 5.0 BLE + BT 4.0 Classic BR/EDR + SQLite + Web UI/API)
  systemd.services.bt-radar = {
    description = "Dual-Radio Bluetooth Radar (BLE 5.0 + Classic BR/EDR Scanner & Web UI)";
    after = [ "network-online.target" "bluetooth.service" ];
    wants = [ "network-online.target" "bluetooth.service" ];
    wantedBy = [ "multi-user.target" ];
    path = with pkgs; [ bluez coreutils ];
    environment = {
      PYTHONUNBUFFERED = "1";
      BT_TIMEZONE = "America/Los_Angeles";
      BT_RADAR_DATA_DIR = "/var/lib/bt-radar";
      BT_RADAR_OUI_FILE = "${pkgs.hwdata}/share/hwdata/oui.txt";
      BT_RADAR_HTTP_PORT = "8080";
      BT_RADAR_HTTPS_PORT = "443";
      BT_RADAR_REDIRECT_PORT = "80";
      BT_RADAR_TLS_CERT = "/etc/ssl/ca/wildcard.fullchain.crt";
      BT_RADAR_TLS_KEY = "/etc/ssl/ca/wildcard.key";
      BT_RADAR_ZIGBEE_PORT = "/dev/serial/by-id/usb-ITead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_748c3fb30475f011b474a32f1045c30f-if00-port0";
      BT_RADAR_ZIGBEE_CHANNEL = "11";
    };
    serviceConfig = {
      ExecStartPre = "${pkgs.coreutils}/bin/sleep 3";
      ExecStart = "${btPython}/bin/python3 ${btRadarSrc}/bt_radar.py";
      StateDirectory = "bt-radar";
      PrivateTmp = true;
      Restart = "always";
      RestartSec = 5;
      LimitNOFILE = 65536;
      MemoryMax = "512M";
    };
  };

  # Full Bluetooth CLI & diagnostics toolkit
  environment.systemPackages = with pkgs; [
    bluez
    bluez-tools
    bluetui
    bluewalker
    btSurveyBin
    homenetLightsBin
    hwdata
    sqlite
    jq
    usbutils
    vim
    tmux
    tcpdump
    iw
  ];

  system.stateVersion = lib.mkDefault "25.05";
}
