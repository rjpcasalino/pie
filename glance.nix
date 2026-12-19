{ pkgs, lib, ... }:
let
  glancePython = pkgs.python3.withPackages (ps: with ps; [
    pillow
    spidev
    gpiod
    qrcode
  ]);
  glanceSrc = pkgs.runCommand "seattle-epaper-glance" { } ''
    mkdir -p $out/waveshare_epd
    cp ${./glance/glance.py} $out/glance.py
    cp ${./glance/waveshare_epd/__init__.py} $out/waveshare_epd/__init__.py
    cp ${./glance/waveshare_epd/epd2in7.py} $out/waveshare_epd/epd2in7.py
    cp ${./glance/waveshare_epd/epdconfig.py} $out/waveshare_epd/epdconfig.py
  '';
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
        f=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null || echo 1200000)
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
in
{
  networking.hostName = "glance";
  time.timeZone = "America/Los_Angeles";

  # Enable SPI0 (/dev/spidev0.0) in the mainline Linux device tree for Waveshare 2.7" e-Paper HAT V2
  hardware.enableRedistributableFirmware = true;
  boot.kernelModules = [ "spi-bcm2835" "spidev" ];
  hardware.deviceTree = {
    enable = true;
    filter = "*rpi-3-b*.dtb";
    overlays = [
      {
        name = "rpi-spi0-spidev";
        dtsText = ''
          /dts-v1/;
          /plugin/;
          / {
            compatible = "brcm,bcm2837";
            fragment@0 {
              target-path = "/soc/gpio@7e200000";
              __overlay__ {
                spi0_pins: spi0_pins {
                  brcm,pins = <9 10 11>;
                  brcm,function = <4>; /* ALT0 */
                };
              };
            };
            fragment@1 {
              target-path = "/soc/spi@7e204000";
              __overlay__ {
                status = "okay";
                pinctrl-names = "default";
                pinctrl-0 = <&spi0_pins>;
                cs-gpios = <0x06 8 1 0x06 7 1>;
                #address-cells = <1>;
                #size-cells = <0>;
                spidev@0 {
                  compatible = "rohm,dh2228fv";
                  reg = <0>;
                  spi-max-frequency = <125000000>;
                  status = "okay";
                };
              };
            };
          };
        '';
      }
    ];
  };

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
    after = [ "network-online.target" "time-sync.target" ];
    wants = [ "network-online.target" "time-sync.target" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      GLANCE_FONT = "${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans.ttf";
      GLANCE_FONT_BOLD = "${pkgs.dejavu_fonts}/share/fonts/truetype/DejaVuSans-Bold.ttf";
      PYTHONPATH = "${glanceSrc}";
    };
    serviceConfig = {
      EnvironmentFile = "-/var/lib/seattle-glance/secrets.env";
      ExecStart = "${glancePython}/bin/python3 ${glanceSrc}/glance.py --interval 900";
      Restart = "always";
      RestartSec = 10;
    };
  };

  # Bluetooth Radar satellite (mesh node -> bt.home.arpa)
  services.btSatellite = {
    enable = true;
    node = "glance";
    location = "Glance";
    memoryMax = "96M";
  };

  environment.systemPackages = with pkgs; [
    vim
    tmux
    libgpiod
    vcgencmdShim
    systempiBin
  ];

  system.stateVersion = lib.mkDefault "25.05";
}
