{ pkgs, config, lib, ... }:
let
  cfgShell = config.shell;
  bash = "${pkgs.bashInteractive}${pkgs.bashInteractive.shellPath}";
  zsh = "${pkgs.zsh}${pkgs.zsh.shellPath}";
in
{
  users.users.rjpc.shell = lib.mkMerge [ (lib.mkIf (cfgShell == "bash") bash) (lib.mkIf (cfgShell == "zsh") zsh) ];
  networking.hostName = config.hostname;

  # Headless Pi Zero 2 W: reclaim GPU RAM and disable X11/LightDM
  sdImage.extraFirmwareConfig.gpu_mem = 16;
  services.xserver.enable = false;
  services.xserver.displayManager.lightdm.enable = false;
  services.xserver.windowManager.cwm.enable = false;
  environment.systemPackages = with pkgs; [
    busybox
    static-web-server
  ];
  services.atftpd.enable = true;
}
