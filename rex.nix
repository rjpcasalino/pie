{ pkgs, lib, ... }:
let
  jellyfinDiscoveryRelay = pkgs.writeScript "jellyfin-discovery-relay.py" ''
    #!${pkgs.python3}/bin/python3
    import socket

    LISTEN_IP = "0.0.0.0"
    PORT = 7359
    JELLYFIN_SERVER = ("192.168.12.122", 7359)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind((LISTEN_IP, PORT))

    while True:
        try:
            data, client_addr = sock.recvfrom(4096)
            if b"who is JellyfinServer?" in data and client_addr[0].startswith("192.168.14."):
                up = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                up.settimeout(2.0)
                try:
                    up.sendto(data, JELLYFIN_SERVER)
                    reply, _ = up.recvfrom(4096)
                    sock.sendto(reply, client_addr)
                finally:
                    up.close()
        except Exception:
            pass
  '';
in
{
  networking.hostName = "rex";
  networking.useDHCP = false;

  # Wi-Fi uplink (wlan0) via DHCP; keep credentials out of git in /etc/wpa_supplicant.conf
  networking.interfaces.wlan0.useDHCP = true;
  networking.wireless = {
    enable = true;
    interfaces = [ "wlan0" ];
    allowAuxiliaryImperativeNetworks = true;
  };

  # Basement Samsung TV bridge (eth0 -> 192.168.14.0/24)
  networking.interfaces.eth0.ipv4.addresses = [
    {
      address = "192.168.14.1";
      prefixLength = 24;
    }
  ];

  boot.kernel.sysctl."net.ipv4.ip_forward" = 1;

  networking.nat = {
    enable = true;
    externalInterface = "wlan0";
    internalInterfaces = [ "eth0" ];
  };

  networking.firewall = {
    enable = true;
    allowedTCPPorts = [ 22 ];
    interfaces.eth0 = {
      allowedUDPPorts = [ 53 67 7359 ];
      allowedTCPPorts = [ 53 ];
    };
  };

  # DHCP & DNS relay for Samsung TV subnet (192.168.14.0/24)
  services.dnsmasq = {
    enable = true;
    settings = {
      interface = "eth0";
      bind-dynamic = true;
      listen-address = "192.168.14.1";
      dhcp-range = "192.168.14.50,192.168.14.150,255.255.255.0,24h";
      dhcp-option = [
        "option:router,192.168.14.1"
        "option:dns-server,192.168.12.80,192.168.12.122"
        "option:domain-search,home.arpa"
      ];
      server = [
        "192.168.12.80"
        "192.168.12.122"
      ];
    };
  };

  # Forward Jellyfin UDP :7359 discovery broadcasts from 192.168.14.0/24 to bufflehead
  systemd.services.jellyfin-discovery-relay = {
    description = "Jellyfin UDP Discovery Relay for 192.168.14.0/24 (Samsung TV)";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${jellyfinDiscoveryRelay}";
      Restart = "always";
      RestartSec = 3;
    };
  };

  environment.systemPackages = with pkgs; [
    vim
    tmux
    tcpdump
    iw
  ];

  system.stateVersion = lib.mkDefault "25.05";
}
