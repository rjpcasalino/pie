{ pkgs, lib, ... }:
let
  glancePython = pkgs.python3.withPackages (ps: with ps; [
    pillow
    spidev
    gpiod
  ]);
  glanceSrc = pkgs.runCommand "seattle-epaper-glance" { } ''
    mkdir -p $out
    cp ${./glance/glance.py} $out/glance.py
    cp ${./glance/epd2in7_v2.py} $out/epd2in7_v2.py
  '';
in
{
  networking.hostName = "glance";

  # Enable SPI for Waveshare 2.7" e-Paper HAT V2
  hardware.enableRedistributableFirmware = true;
  boot.kernelModules = [ "spi-bcm2835" "spidev" ];

  # mDNS so glance.local resolves on LAN
  services.avahi = {
    enable = true;
    nssmdns4 = true;
    settings.publish = {
      "disable-publishing" = false;
      "publish-addresses" = true;
    };
  };

  systemd.services.seattle-glance = {
    description = "Seattle Glance Board (Waveshare 2.7in e-Paper HAT V2)";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      GLANCE_FONT = "${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans.ttf";
      GLANCE_FONT_BOLD = "${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans-Bold.ttf";
      PYTHONPATH = "${glanceSrc}";
    };
    serviceConfig = {
      ExecStart = "${glancePython}/bin/python3 ${glanceSrc}/glance.py --interval 900";
      Restart = "always";
      RestartSec = 10;
    };
  };

  environment.systemPackages = with pkgs; [
    vim
    tmux
    libgpiod
  ];

  system.stateVersion = lib.mkDefault "25.05";
}
