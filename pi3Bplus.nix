{ pkgs, config, ... }: {

  networking.hostName = config.hostname;

  # Wired Ethernet static IP (192.168.12.92) for Tvheadend OTA streaming
  networking.interfaces.eth0.ipv4.addresses = [
    {
      address = "192.168.12.92";
      prefixLength = 24;
    }
  ];
  networking.interfaces.eth0.ipv6.addresses = [
    {
      address = "2001:470:b:68e::92";
      prefixLength = 64;
    }
  ];
  networking.defaultGateway = "192.168.12.1";
  networking.nameservers = [ "192.168.12.80" "192.168.12.122" ];
  networking.search = [ "home.arpa" ];

  environment.systemPackages = with pkgs; [
    xscreensaver
    wget
  ];

  programs.bash.enableCompletion = true;
  # above needed for below
  programs.git = {
    enable = true;
    package = pkgs.git;
    config = {
      prompt.enable = true;
    };
  };
}
