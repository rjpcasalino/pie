{ lib, modulesPath, pkgs, config, ... }: {
  imports = [
    ./sd-image.nix
  ];

  nixpkgs.hostPlatform = "aarch64-linux";
  nix.settings.trusted-users = [ "@wheel" ];
  system.stateVersion = "24.05";

  zramSwap = {
    enable = true;
    algorithm = "zstd";
  };

  # Reduce SD card wear across all Pi nodes
  boot.tmp.useTmpfs = lib.mkDefault true;
  services.journald.settings.Journal = {
    Storage = lib.mkDefault "volatile";
    RuntimeMaxUse = lib.mkDefault "30M";
  };

  sdImage = {
    # bzip2 compression takes loads of time with emulation, skip it. Enable this if you're low on space.
    compressImage = false;
    # TODO:
    # allow any name
    imageName = "pie.img";

    extraFirmwareConfig = {
      # Give up VRAM for more Free System Memory
      # - Disable camera which automatically reserves 128MB VRAM
      start_x = 0;
      # TODO:
      # check specs on pi4 and pi3Plus
      # - Reduce allocation of VRAM to 16MB minimum for headless Pis (set per-node)
      #   Pi 4 allocates GPU memory dynamically; Pi 3/Zero 2 W headless nodes set gpu_mem = 16.

      # Configure display to 800x600 so it fits on most screens
      # * See: https://elinux.org/RPi_Configuration
      # this is for zeroes
      # hdmi_group = 2;
      # hdmi_mode = 8;
    };
  };

  # Keep this to make sure wifi works
  hardware.enableRedistributableFirmware = lib.mkDefault false;
  hardware.firmware = lib.mkDefault [ pkgs.raspberrypiWirelessFirmware ];
  hardware.graphics = {
    enable = lib.mkDefault true;
    enable32Bit = false; # aarch64 only
  };

  boot = {
    # Prevent sd-image-aarch64's console=ttyAMA0 from writing INFO printk lines
    # into the Raspberry Pi Broadcom UART Bluetooth chip during HCI init.
    consoleLogLevel = 1;
    # Use 6.12 LTS kernel so Raspberry Pi U-Boot doesn't overflow FDT/initrd memory
    # (generic 6.18 ARM64 kernel Image is 68 MB and causes U-Boot to abort extlinux and fall through to PXE/Ethernet)
    kernelPackages = lib.mkDefault pkgs.linuxPackages_6_12;
    kernelModules = lib.mkDefault [ "vc4" "v3d" ];
    initrd.availableKernelModules = [ "xhci_pci" "usbhid" "usb_storage" ];
    loader = {
      grub.enable = false;
      generic-extlinux-compatible.enable = true;
    };
  };
  services.xserver = {
    enable = lib.mkDefault true;
    layout = "us";
    autorun = true;
    exportConfiguration = true;
    desktopManager.xfce.enable = false;
    displayManager.startx.enable = false;
    displayManager.autoLogin.enable = lib.mkDefault true;
    displayManager.autoLogin.user = "rjpc";
    displayManager.lightdm = {
      enable = lib.mkDefault true;
      background = pkgs.nixos-artwork.wallpapers.nineish-dark-gray.gnomeFilePath;
      greeters.gtk.indicators = [
        "~host"
        "~spacer"
        "~clock"
        "~spacer"
        "~session"
        "~power"
      ];
      greeters.gtk.clock-format = "%A %F %I:%M %p";
    };
    windowManager.cwm.enable = lib.mkDefault true;
  };

  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      PermitRootLogin = "no";
      KbdInteractiveAuthentication = false;
    };
  };

  # NTP time sync.
  services.timesyncd.enable = true;

  users.users.rjpc = {
    isNormalUser = true;
    home = "/home/rjpc";
    # FIXME:
    # shell is set in pi file
    description = "Ryan J.P. Casalino";
    hashedPassword = "$y$j9T$sGr6gwgrau81kZnyzeqFq1$vzXrHa208anPwSWdR40fZ49l7Keb9A.i1Mw.sDM5rA6";
    extraGroups = [ "wheel" "networkmanager" ];
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJNo24kFmOht87GEejqv4uWquucROWu4Fw8v8JaElomJ rjpc@zits"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDRD43YeRHIv/H4S8Hj9bw0uoGRo0W9mCMMOZvtHPBLi rjpc@air"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMM2gabh4hExixOKrLfrG029dA5TiKyr4SZB5BsJB65o rjpc@YF21"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJhDimONMUYjMRVQmGKFcJDNIh4+ZE3m5vYoV8hv+CkE rjpc@bufflehead"
    ];
  };

  security.sudo = {
    enable = true;
    wheelNeedsPassword = false;
  };
  services.getty.autologinUser = "rjpc";

  networking = {
    # Use NetworkManager for wifi — credentials managed at runtime via nmcli:
    #   nmcli device wifi connect <SSID> password <PSK>
    networkmanager.enable = true;
    firewall.allowedTCPPorts = [ 80 443 ];
    # TFTP
    firewall.allowedUDPPortRanges = [
      {
        from = 69;
        to = 150;
      }
    ];
  };

  # RFC 10076 + RFC 6724 address selection policy:
  # - Loopback & local LAN IPv6 (known-local ULA + LAN GUA) stay IPv6-preferred
  # - Fast native IPv4 preferred over HE 6in4 WAN IPv6 tunnel
  # - Legacy 6to4 & Teredo demoted per RFC 10076
  # - Full IPv6 remains 100% active for LAN, IPv6-only sites, and explicit -6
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
}
