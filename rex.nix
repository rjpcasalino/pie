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

  glancesShim = pkgs.writeScript "rex-glances-shim.py" ''
    #!${pkgs.python3}/bin/python3
    import http.server, json, os, socketserver, time

    def read_cpu():
        def snap():
            with open("/proc/stat") as f:
                p = list(map(int, f.readline().split()[1:]))
            return sum(p), p[3] + (p[4] if len(p) > 4 else 0)
        t1, i1 = snap(); time.sleep(0.15); t2, i2 = snap()
        dt = max(1, t2 - t1)
        return round(100.0 * (dt - (i2 - i1)) / dt, 1)

    def read_mem():
        m = {}
        with open("/proc/meminfo") as f:
            for ln in f:
                k, v = ln.split(":", 1)
                m[k] = int(v.strip().split()[0]) * 1024
        tot = m.get("MemTotal", 1)
        avail = m.get("MemAvailable", m.get("MemFree", 0))
        used = tot - avail
        return {"total": tot, "available": avail, "used": used, "free": avail, "percent": round(100.0 * used / tot, 1)}

    def read_temp():
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                return round(int(f.read().strip()) / 1000.0, 1)
        except Exception:
            return 0.0

    def read_fs():
        st = os.statvfs("/")
        tot = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = tot - free
        return [{"mnt_point": "/", "size": tot, "used": used, "free": free, "percent": round(100.0 * used / max(1, tot), 1)}]

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            p = self.path.split("?")[0].rstrip("/")
            if p.endswith("/quicklook"):
                cpu = read_cpu()
                mem = read_mem()
                cores = os.cpu_count() or 4
                percpu = [{"cpu_number": i, "total": cpu} for i in range(cores)]
                body = {"cpu": cpu, "mem": mem["percent"], "swap": 0.0, "cpu_name": "Raspberry Pi 3B", "percpu": percpu}
            elif p.endswith("/percpu"):
                cpu = read_cpu()
                cores = os.cpu_count() or 4
                body = [{"cpu_number": i, "total": cpu} for i in range(cores)]
            elif p.endswith("/cpu"):
                body = {"total": read_cpu()}
            elif p.endswith("/mem"):
                body = read_mem()
            elif p.endswith("/fs"):
                body = read_fs()
            elif p.endswith("/sensors"):
                body = [{"label": "cpu_thermal", "value": read_temp(), "unit": "C", "type": "temperature_core"}]
            elif p.endswith("/load"):
                l1, l5, l15 = os.getloadavg()
                body = {"min1": l1, "min5": l5, "min15": l15, "cpucore": os.cpu_count() or 4}
            elif p.endswith("/system"):
                os_ver = "27.05"
                try:
                    with open("/etc/os-release") as f:
                        for ln in f:
                            if ln.startswith("VERSION_ID="):
                                os_ver = ln.split("=", 1)[1].strip().strip('"')
                except Exception:
                    pass
                body = {
                    "hostname": os.uname().nodename,
                    "os_name": "Linux",
                    "os_version": os.uname().release,
                    "linux_distro": f"NixOS {os_ver}",
                    "platform": "64bit",
                    "hr_name": f"NixOS {os_ver} 64bit",
                }
            else:
                body = {"status": "ok", "host": "rex"}
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def log_message(self, *args):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("0.0.0.0", 61208), H) as srv:
        srv.serve_forever()
  '';
in
{
  networking.hostName = "rex";

  # Headless Pi 3B: reclaim GPU RAM and disable X11/LightDM
  sdImage.extraFirmwareConfig.gpu_mem = 16;
  services.xserver.enable = false;
  services.xserver.displayManager.lightdm.enable = false;
  services.xserver.windowManager.cwm.enable = false;
  networking.useDHCP = false;

  # Ensure mt7921u USB Wi-Fi firmware (mediatek/WIFI_RAM_CODE_MT7961_1.bin) is included,
  # disable USB scatter-gather for Pi 3 stability, and pin the USB dongle MAC to wlan0
  hardware.enableRedistributableFirmware = true;
  hardware.firmware = [ pkgs.linux-firmware ];
  boot.extraModprobeConfig = ''
    options mt76_usb disable_usb_sg=1
  '';
  services.udev.extraRules = ''
    SUBSYSTEM=="net", ACTION=="add", ATTR{address}=="e8:4e:06:af:b9:c7", NAME="wlan0"
  '';

  # Wi-Fi uplink managed solely by NetworkManager (from common.nix); keep eth0 static/unmanaged
  networking.networkmanager.unmanaged = [ "interface-name:eth0" ];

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
    externalInterface = "wlan1";
    internalInterfaces = [ "eth0" ];
  };

  networking.firewall = {
    enable = true;
    allowedTCPPorts = [ 22 61208 ];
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

  # Lightweight Glances API v4 shim (:61208) for bufflehead Homepage dashboard
  systemd.services.rex-glances-shim = {
    description = "Lightweight Glances API v4 shim for rex";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${glancesShim}";
      Restart = "always";
      RestartSec = 3;
    };
  };

  # mDNS so rex.local resolves even if DHCP assigns a new IP
  services.avahi = {
    enable = true;
    nssmdns4 = true;
    publish = {
      enable = true;
      addresses = true;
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
