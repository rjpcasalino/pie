{ pkgs, ... }:
let
  piGlancesShim = pkgs.writeScript "pi-glances-shim.py" ''
    #!${pkgs.python3}/bin/python3
    import http.server, json, os, socketserver, time

    def read_model():
        try:
            with open("/proc/device-tree/model") as f:
                m = f.read().replace("\x00", "").strip()
            # Shorten "Raspberry Pi 3 Model B Plus Rev 1.3" -> "Raspberry Pi 3B+"
            m = m.replace(" Model B Plus", "B+").replace(" Model B", "B")
            if " Rev " in m:
                m = m.split(" Rev ")[0]
            return m
        except Exception:
            return "Raspberry Pi"

    CPU_NAME = read_model()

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

    def read_system():
        distro = "Linux"
        try:
            name, ver = "", ""
            with open("/etc/os-release") as f:
                for ln in f:
                    if ln.startswith("NAME="):
                        name = ln.split("=", 1)[1].strip().strip('"')
                    elif ln.startswith("VERSION_ID="):
                        ver = ln.split("=", 1)[1].strip().strip('"')
            distro = f"{name} {ver}".strip() or "Linux"
        except Exception:
            pass
        return {
            "hostname": os.uname().nodename,
            "os_name": "Linux",
            "os_version": os.uname().release,
            "linux_distro": distro,
            "platform": "64bit",
            "hr_name": f"{distro} 64bit",
        }

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            p = self.path.split("?")[0].rstrip("/")
            if p.endswith("/quicklook"):
                cpu = read_cpu()
                mem = read_mem()
                cores = os.cpu_count() or 4
                percpu = [{"cpu_number": i, "total": cpu} for i in range(cores)]
                body = {"cpu": cpu, "mem": mem["percent"], "swap": 0.0, "cpu_name": CPU_NAME, "percpu": percpu}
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
                body = read_system()
            else:
                body = {"status": "ok", "host": os.uname().nodename}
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
  networking.firewall.allowedTCPPorts = [ 61208 ];

  systemd.services.pi-glances-shim = {
    description = "Lightweight Glances API v4 shim for Raspberry Pi";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${piGlancesShim}";
      Restart = "always";
      RestartSec = 3;
    };
  };
}
