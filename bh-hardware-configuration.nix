{ config, lib, pkgs, modulesPath, ... }:

{
  imports =
    [ (modulesPath + "/installer/scan/not-detected.nix")
    ];

  boot.initrd.availableKernelModules = [ "xhci_pci" "ahci" "usbhid" "sd_mod" "rtsx_pci_sdmmc" ];
  boot.initrd.kernelModules = [ ];
  boot.kernelModules = [ "kvm-intel" ];
  boot.extraModulePackages = [ ];

  fileSystems."/" =
    { device = "/dev/disk/by-uuid/ed45d893-bc39-487b-9c37-b958db4839d6";
      fsType = "ext4";
    };

  fileSystems."/boot" =
    { device = "/dev/disk/by-uuid/EA2C-372D";
      fsType = "vfat";
    };
  
  ## TERRAMASTER D4 SSD (10Gbps UASP NVMe Enclosure)
  # Bay 1: WD Blue SN550 500GB (ext4 scratch / fast flash)
  fileSystems."/mnt/nvme-fast" =
    { device = "/dev/disk/by-uuid/adbbcd29-3589-4387-95ac-091ac8fbb58b";
      fsType = "ext4";
      options = [ "noatime" "nofail" ];
    };

  # Bay 2: SanDisk Optimus 5100 1TB (Btrfs zstd — Immich, Kiwix, OPDS, Photos, Backups)
  fileSystems."/mnt/nvme-apps" =
    { device = "/dev/disk/by-uuid/4da9c429-4a07-49ab-8675-cbabd25e41d1";
      fsType = "btrfs";
      options = [ "compress=zstd" "noatime" "nofail" ];
    };

  # Bay 3: Lexar NQ780 1TB (Btrfs zstd — Forever Toons DVR, Jellyfin Live TV DVR, & Fast Ripped Media)
  fileSystems."/mnt/nvme-dvr" =
    { device = "/dev/disk/by-uuid/1258263f-71fc-403d-960c-d086c9155885";
      fsType = "btrfs";
      options = [ "compress=zstd" "noatime" "nofail" ];
    };

  # Backwards-compatible bind mount for Immich external libraries, Kiwix, and OPDS paths
  fileSystems."/mnt/wdblack" =
    { device = "/mnt/nvme-apps";
      fsType = "none";
      options = [ "bind" "nofail" ];
      depends = [ "/mnt/nvme-apps" ];
    };

  swapDevices =
    [ { device = "/dev/disk/by-uuid/a5275c42-6cdb-4ea9-bba6-d241424860d2"; }
    ];

  networking.useDHCP = lib.mkDefault true;

  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
  powerManagement.cpuFreqGovernor = lib.mkDefault "powersave";
  hardware.cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;
}
