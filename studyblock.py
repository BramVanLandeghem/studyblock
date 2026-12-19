#!/usr/bin/python3
"""
studyblock - blokkeert websites in Firefox; ontgrendelen kan alleen met je QR-code.

Onderdelen:
  * een root-daemon (systemd) die /etc/hosts en de Firefox-policies beheert
    en ze elke 20 seconden opnieuw afdwingt zolang je geblokkeerd bent;
  * een client voor je gewone gebruiker: lock / unlock (webcam-scan) / status / stats.

Commando's:
  sudo studyblock init [--generate]   eenmalig: QR-code instellen (scannen of nieuwe maken)
  studyblock lock                     blokkeren starten
  studyblock unlock                   QR-code voor de webcam houden om te ontgrendelen
  studyblock status                   huidige toestand
  studyblock stats [--plot]           overzicht van je focustijd (--plot: grafieken als PNG)
  sudo studyblock phone-setup         URL + token voor de koppeling met iPhone/iPad (Opdrachten)
  sudo studyblock install-extension X.xpi   Firefox-extensie installeren (geen herstart meer nodig)
"""
import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import pwd
import re
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import sys
import threading
import time
import zipfile

ROOT = os.environ.get("STUDYBLOCK_ROOT", "")  # alleen voor testen
CONFIG_DIR = ROOT + "/etc/studyblock"
CONFIG = CONFIG_DIR + "/config.json"
STATE_DIR = ROOT + "/var/lib/studyblock"
STATE = STATE_DIR + "/state.json"
LOG = STATE_DIR + "/sessions.jsonl"
SOCK = ROOT + "/run/studyblock.sock"
HOSTS = ROOT + "/etc/hosts"
POLICY_DIR = ROOT + "/etc/firefox/policies"
POLICY = POLICY_DIR + "/policies.json"
XPI = ROOT + "/usr/local/lib/studyblock/studyblock.xpi"

MARK_BEGIN = "# >>> studyblock (niet aanpassen) >>>"
MARK_END = "# <<< studyblock <<<"
DEFAULT_SITES = ["youtube.com", "youtu.be", "youtube-nocookie.com"]
HOST_PREFIXES = ["", "www.", "m.", "music.", "studio."]
ENFORCE_EVERY = 20  # seconden
STREAK_MIN_MINUTES = 30
DEFAULT_PORT = 8765
# vaste kleur per toestel (gevalideerde categorische volgorde: blauw, oranje, aqua, ...)
SOURCE_ORDER = ["laptop", "iphone", "ipad"]
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


# ---------------------------------------------------------------- helpers

def die(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def require_root():
    if os.geteuid() != 0:
        die("Dit commando moet als root draaien (gebruik sudo).")


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_atomic(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".studyblock-tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_config():
    return read_json(CONFIG, {})


def code_matches(cfg, code):
    if not cfg.get("code_hash") or not cfg.get("salt"):
        return False
    h = hashlib.sha256((cfg["salt"] + code.strip()).encode()).hexdigest()
    return hmac.compare_digest(h, cfg["code_hash"])


def clean_source(s):
    s = re.sub(r"[^a-z0-9_-]", "", str(s or "").lower())[:20]
    return s or "laptop"


def ensure_token():
    """Zorgt dat er een API-token is voor de iPhone/iPad-koppeling (alleen als root)."""
    cfg = load_config()
    if not cfg.get("api_token"):
        cfg["api_token"] = secrets.token_urlsafe(9)
        write_atomic(CONFIG, json.dumps(cfg, indent=2) + "\n", 0o600)
    return cfg


def fmt_dur(seconds):
    seconds = int(seconds)
    h, m = divmod(seconds // 60, 60)
    return f"{h}u{m:02d}" if h else f"{m} min"


# ---------------------------------------------------------- enforcement

def hosts_block(sites):
    lines = [MARK_BEGIN]
    for site in sites:
        for p in HOST_PREFIXES:
            lines.append(f"0.0.0.0 {p}{site}")
            lines.append(f":: {p}{site}")
    lines.append(MARK_END)
    return "\n".join(lines) + "\n"


def strip_block(text):
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.strip() == MARK_BEGIN:
            inside = True
            continue
        if line.strip() == MARK_END:
            inside = False
            continue
        if not inside:
            out.append(line)
    return "".join(out)


def apply_hosts(locked, sites):
    try:
        with open(HOSTS) as f:
            current = f.read()
    except FileNotFoundError:
        current = ""
    base = strip_block(current)
    if base and not base.endswith("\n"):
        base += "\n"
    wanted = base + (hosts_block(sites) if locked else "")
    if wanted != current:
        write_atomic(HOSTS, wanted, 0o644)


def apply_policy(locked, sites):
    data = read_json(POLICY, {})
    pol = data.setdefault("policies", {})
    before = json.dumps(data, sort_keys=True)
    # DNS-over-HTTPS omzeilt /etc/hosts, dus dat staat altijd uit (en vergrendeld).
    pol["DNSOverHTTPS"] = {"Enabled": False, "Locked": True}
    # WebsiteFilter werkt pas na een herstart van Firefox; de extensie doet dit nu live.
    pol.pop("WebsiteFilter", None)
    # Firefox onthoudt DNS-antwoorden kort, zodat wijzigingen in /etc/hosts snel doorwerken.
    prefs = pol.setdefault("Preferences", {})
    prefs["network.dnsCacheExpiration"] = {"Value": 5, "Status": "locked"}
    prefs["network.dnsCacheExpirationGracePeriod"] = {"Value": 0, "Status": "locked"}
    ext_id = load_config().get("extension_id")
    if ext_id and os.path.exists(XPI):
        port = int(load_config().get("http_port", DEFAULT_PORT))
        pol.setdefault("ExtensionSettings", {})[ext_id] = {
            "installation_mode": "force_installed",  # niet uit te schakelen of te verwijderen
            "install_url": f"http://127.0.0.1:{port}/studyblock.xpi",
            "private_browsing": True,
        }
    if json.dumps(data, sort_keys=True) != before or not os.path.exists(POLICY):
        write_atomic(POLICY, json.dumps(data, indent=2) + "\n", 0o644)


def enforce(locked):
    sites = load_config().get("sites", DEFAULT_SITES)
    apply_hosts(locked, sites)
    apply_policy(locked, sites)


def log_event(event, **extra):
    os.makedirs(STATE_DIR, exist_ok=True)
    rec = {"event": event, "t": time.time(), **extra}
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")
    os.chmod(LOG, 0o644)


# ---------------------------------------------------------------- daemon

class Daemon:
    def __init__(self):
        self.mutex = threading.Lock()
        self.state = read_json(STATE, {"locked": False, "since": None})

    def save(self):
        write_atomic(STATE, json.dumps(self.state) + "\n", 0o644)

    def enforcer(self):
        while True:
            time.sleep(ENFORCE_EVERY)
            with self.mutex:
                try:
                    enforce(self.state["locked"])
                except Exception as e:  # nooit stoppen met afdwingen
                    print(f"enforce-fout: {e}", file=sys.stderr, flush=True)

    def handle(self, req):
        cmd = req.get("cmd")
        with self.mutex:
            st = self.state
            if cmd == "status":
                return {"ok": True, "locked": st["locked"], "since": st["since"],
                        "configured": bool(load_config().get("code_hash"))}

            source = clean_source(req.get("source"))
            if cmd == "lock":
                if not load_config().get("code_hash"):
                    return {"ok": False, "msg": "Nog geen QR-code ingesteld. Voer eerst 'sudo studyblock init' uit."}
                if st["locked"]:
                    return {"ok": True, "msg": "Je was al geblokkeerd."}
                st["locked"], st["since"], st["source"] = True, time.time(), source
                self.save()
                enforce(True)
                log_event("lock", source=source)
                return {"ok": True, "msg": "Laptop geblokkeerd. Veel succes met studeren!"}

            if cmd == "unlock":
                if not code_matches(load_config(), str(req.get("code", ""))):
                    log_event("failed_unlock", source=source)
                    time.sleep(2)
                    return {"ok": False, "msg": "Verkeerde code."}
                if not st["locked"]:
                    return {"ok": True, "msg": "Code klopt, maar je laptop was niet geblokkeerd."}
                dur = time.time() - (st["since"] or time.time())
                st["locked"], st["since"] = False, None
                st.pop("source", None)
                self.save()
                enforce(False)
                log_event("unlock", duration=dur, source=source)
                return {"ok": True, "msg": f"Ontgrendeld na {fmt_dur(dur)} focus. Goed bezig!"}

            return {"ok": False, "msg": f"Onbekend commando: {cmd}"}

    def serve_http(self):
        cfg = ensure_token()
        if not cfg.get("http_enabled", True):
            return
        port = int(cfg.get("http_port", DEFAULT_PORT))
        daemon = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, code, obj):
                body = (json.dumps(obj) + "\n").encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self.reply(403, {"ok": False, "msg": "Alleen lokaal"})
                path = self.path.split("?")[0]
                if path == "/state":
                    with daemon.mutex:
                        locked = daemon.state["locked"]
                    return self.reply(200, {"locked": locked,
                                            "sites": load_config().get("sites", DEFAULT_SITES)})
                if path == "/studyblock.xpi" and os.path.exists(XPI):
                    with open(XPI, "rb") as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-xpinstall")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.reply(404, {"ok": False, "msg": "Onbekend pad"})

            def do_POST(self):
                cmd = self.path.split("?")[0].strip("/")
                if cmd not in ("lock", "unlock", "status"):
                    return self.reply(404, {"ok": False, "msg": "Onbekend pad"})
                n = int(self.headers.get("Content-Length") or 0)
                if n > 65536:
                    return self.reply(413, {"ok": False, "msg": "Te groot"})
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except json.JSONDecodeError:
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                token = load_config().get("api_token", "")
                if not token or not hmac.compare_digest(str(body.get("token", "")), token):
                    time.sleep(1)
                    return self.reply(403, {"ok": False, "msg": "Verkeerd token"})
                req = {"cmd": cmd, "code": body.get("code", ""), "source": body.get("source", "iphone")}
                # altijd 200, zodat Opdrachten de melding ('msg') kan tonen
                self.reply(200, daemon.handle(req))

            def log_message(self, *a):
                pass

        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        except OSError as e:
            print(f"HTTP-koppeling niet gestart op poort {port}: {e}", file=sys.stderr, flush=True)
            return
        print(f"HTTP-koppeling actief op poort {port}", flush=True)
        srv.serve_forever()

    def run(self):
        require_root()
        os.makedirs(STATE_DIR, exist_ok=True)
        enforce(self.state["locked"])
        threading.Thread(target=self.serve_http, daemon=True).start()
        os.makedirs(os.path.dirname(SOCK), exist_ok=True)
        if os.path.exists(SOCK):
            os.unlink(SOCK)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK)
        os.chmod(SOCK, 0o666)  # iedereen mag vragen; ontgrendelen vereist de code
        srv.listen(5)
        threading.Thread(target=self.enforcer, daemon=True).start()
        print(f"studyblock draait (locked={self.state['locked']})", flush=True)
        while True:
            conn, _ = srv.accept()
            with conn:
                try:
                    conn.settimeout(5)
                    buf = b""
                    while not buf.endswith(b"\n") and len(buf) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    resp = self.handle(json.loads(buf.decode() or "{}"))
                except Exception as e:
                    resp = {"ok": False, "msg": f"Fout: {e}"}
                try:
                    conn.sendall((json.dumps(resp) + "\n").encode())
                except OSError:
                    pass


# ---------------------------------------------------------------- client

def send(req):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCK)
    except (FileNotFoundError, ConnectionRefusedError):
        die("De studyblock-service draait niet. Start hem met: sudo systemctl start studyblock")
    s.settimeout(10)
    s.sendall((json.dumps(req) + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    s.close()
    return json.loads(buf.decode())


def scan_qr(timeout=60, camera=0):
    try:
        import cv2
    except Exception as e:
        die(f"OpenCV kan niet geladen worden ({type(e).__name__}: {e}).\n"
            f"Python: {sys.executable}\n"
            "Installeer het met: sudo apt install python3-opencv")
    try:
        from pyzbar import pyzbar  # optioneel: ook gewone barcodes
    except Exception:
        pyzbar = None

    cap = cv2.VideoCapture(camera)
    if not cap.isOpened():
        die("Kan de webcam niet openen.")
    detector = cv2.QRCodeDetector()
    show = True
    title = "studyblock - houd je code voor de camera (q = stoppen)"
    print(f"Houd je code voor de webcam (max {timeout} s)...")
    end = time.time() + timeout
    try:
        while time.time() < end:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            if pyzbar is not None:
                found = pyzbar.decode(frame)
                if found:
                    return found[0].data.decode("utf-8", "replace")
            data, _, _ = detector.detectAndDecode(frame)
            if data:
                return data
            if show:
                try:
                    cv2.imshow(title, frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break
                except cv2.error:
                    show = False  # geen scherm beschikbaar; gewoon verder scannen
    finally:
        cap.release()
        if show:
            try:
                cv2.destroyAllWindows()
                cv2.waitKey(1)
            except Exception:
                pass
    return None


def cmd_lock(_):
    r = send({"cmd": "lock"})
    print(r["msg"])
    if r["ok"] and not os.path.exists(XPI):
        print("Tip: installeer de Firefox-extensie (zie README) zodat je Firefox niet hoeft te herstarten.")
    sys.exit(0 if r["ok"] else 1)


def cmd_unlock(args):
    code = scan_qr(timeout=args.timeout, camera=args.camera)
    if not code:
        die("Geen code gevonden.")
    r = send({"cmd": "unlock", "code": code})
    print(r["msg"])
    sys.exit(0 if r["ok"] else 1)


def cmd_status(_):
    r = send({"cmd": "status"})
    if not r.get("configured"):
        print("Nog geen QR-code ingesteld (sudo studyblock init).")
    if r["locked"]:
        print(f"GEBLOKKEERD sinds {fmt_dur(time.time() - r['since'])}.")
    else:
        print("Niet geblokkeerd.")


def sessions():
    """Geeft (start, einde, toestel) per blokkeersessie; een lopende sessie eindigt 'nu'."""
    out, start, src = [], None, "laptop"
    try:
        with open(LOG) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("event") == "lock":
                    start, src = e["t"], clean_source(e.get("source"))
                elif e.get("event") == "unlock" and start is not None:
                    out.append((start, e["t"], src))
                    start = None
    except FileNotFoundError:
        pass
    st = read_json(STATE, {})
    if st.get("locked") and st.get("since"):
        out.append((st["since"], time.time(), clean_source(st.get("source"))))
    return out


def split_by(sess, step):
    """Knipt sessies op grenzen (step='day' of 'hour'); levert (begin, seconden, toestel)."""
    for a, b, src in sess:
        while a < b:
            t = dt.datetime.fromtimestamp(a)
            if step == "day":
                nxt = dt.datetime.combine(t.date() + dt.timedelta(days=1), dt.time())
            else:
                nxt = t.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
            seg_end = min(b, nxt.timestamp())
            yield t, seg_end - a, src
            a = seg_end


def per_day(sess):
    """{datum: {toestel: seconden}}"""
    days = {}
    for t, secs, src in split_by(sess, "day"):
        d = days.setdefault(t.date(), {})
        d[src] = d.get(src, 0) + secs
    return days


def day_total(days, d):
    return sum(days.get(d, {}).values())


def streak(days, today):
    n, d = 0, today
    if day_total(days, d) < STREAK_MIN_MINUTES * 60:
        d -= dt.timedelta(days=1)  # vandaag telt nog niet mee als je nog bezig bent
    while day_total(days, d) >= STREAK_MIN_MINUTES * 60:
        n += 1
        d -= dt.timedelta(days=1)
    return n


def cmd_stats(args):
    sess = sessions()
    if not sess:
        die("Nog geen sessies. Start er een met 'studyblock lock'.")
    if args.plot:
        return plot_stats(sess, args)
    days = per_day(sess)
    today = dt.date.today()
    week_start = today - dt.timedelta(days=today.weekday())
    week = sum(day_total(days, d) for d in days if d >= week_start)
    total = sum(day_total(days, d) for d in days)

    print(f"Vandaag:     {fmt_dur(day_total(days, today))}")
    print(f"Deze week:   {fmt_dur(week)}")
    print(f"Totaal:      {fmt_dur(total)} in {len(sess)} sessies")
    print(f"Streak:      {streak(days, today)} dag(en) met minstens {STREAK_MIN_MINUTES} min focus")
    by_src = {}
    for _, secs, src in split_by(sess, "day"):
        by_src[src] = by_src.get(src, 0) + secs
    if len(by_src) > 1:
        print("Gestart via: " + ", ".join(f"{s} {fmt_dur(v)}" for s, v in sorted(by_src.items())))
    print("\nLaatste 7 dagen:")
    names = ["ma", "di", "wo", "do", "vr", "za", "zo"]
    vals = [(today - dt.timedelta(days=i)) for i in range(6, -1, -1)]
    mx = max([day_total(days, x) for x in vals] + [1])
    for x in vals:
        v = day_total(days, x)
        bar = "█" * int(round(30 * v / mx))
        print(f"  {names[x.weekday()]} {x.strftime('%d/%m')}  {bar:<30} {fmt_dur(v)}")
    print("\nGrafieken: studyblock stats --plot")


def plot_stats(sess, args):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
        from matplotlib.lines import Line2D
    except Exception as e:
        die(f"matplotlib kan niet geladen worden ({e}).\nInstalleer het met: sudo apt install python3-matplotlib")

    days = per_day(sess)
    today = dt.date.today()
    week_start = today - dt.timedelta(days=today.weekday())
    sources = sorted({s for _, _, s in sess},
                     key=lambda s: (SOURCE_ORDER.index(s) if s in SOURCE_ORDER else 99, s))
    color = {s: PALETTE[i % len(PALETTE)] for i, s in enumerate(
        [s for s in SOURCE_ORDER if s in sources] + [s for s in sources if s not in SOURCE_ORDER])}

    plt.rcParams.update({
        "font.size": 10, "text.color": INK, "axes.labelcolor": INK2,
        "xtick.color": INK2, "ytick.color": INK2, "axes.edgecolor": GRID,
    })
    fig = plt.figure(figsize=(12, 8), facecolor="white")
    gs = fig.add_gridspec(2, 2, height_ratios=[1.15, 1], hspace=0.45, wspace=0.22)

    def style(ax, title):
        ax.set_title(title, loc="left", fontsize=11, fontweight="bold", color=INK, pad=10)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(length=0)

    # 1) per dag, laatste N dagen, gestapeld per toestel
    n = args.days
    dates = [today - dt.timedelta(days=i) for i in range(n - 1, -1, -1)]
    ax = fig.add_subplot(gs[0, :])
    bottom = [0.0] * n
    for s in sources:
        vals = [days.get(d, {}).get(s, 0) / 3600 for d in dates]
        ax.bar(range(n), vals, bottom=bottom, width=0.72, color=color[s],
               edgecolor="white", linewidth=1.2)
        bottom = [b + v for b, v in zip(bottom, vals)]
    style(ax, f"Focustijd per dag (laatste {n} dagen)")
    ax.set_ylabel("uren")
    step = max(1, n // 15)
    ax.set_xticks(range(0, n, step))
    ax.set_xticklabels([dates[i].strftime("%d/%m") for i in range(0, n, step)])
    ax.axhline(STREAK_MIN_MINUTES / 60, color=INK2, linewidth=1, linestyle=(0, (3, 3)))
    if bottom[-1] > 0:
        ax.annotate(fmt_dur(bottom[-1] * 3600), (n - 1, bottom[-1]), xytext=(0, 4),
                    textcoords="offset points", ha="center", fontsize=9, color=INK)
    handles = [Patch(color=color[s], label=s) for s in sources] if len(sources) > 1 else []
    handles.append(Line2D([], [], color=INK2, linewidth=1, linestyle=(0, (3, 3)),
                          label=f"streak-drempel ({STREAK_MIN_MINUTES} min)"))
    ax.legend(handles=handles, loc="upper right", frameon=True, facecolor="white",
              edgecolor="white", framealpha=1, ncol=len(handles), fontsize=9)
    ax.set_ylim(0, max(bottom + [1]) * 1.15)

    # 2) per week, laatste 12 weken
    ax = fig.add_subplot(gs[1, 0])
    weeks = [week_start - dt.timedelta(weeks=i) for i in range(11, -1, -1)]
    wvals = [sum(day_total(days, w + dt.timedelta(days=k)) for k in range(7)) / 3600 for w in weeks]
    ax.bar(range(12), wvals, width=0.72, color=PALETTE[0])
    style(ax, "Per week (laatste 12 weken)")
    ax.set_ylabel("uren")
    ax.set_xticks(range(0, 12, 2))
    ax.set_xticklabels([f"W{weeks[i].isocalendar()[1]}" for i in range(0, 12, 2)])
    if wvals[-1] > 0:
        ax.annotate(fmt_dur(wvals[-1] * 3600), (11, wvals[-1]), xytext=(0, 4),
                    textcoords="offset points", ha="center", fontsize=9, color=INK)

    # 3) wanneer studeer je? gemiddelde minuten per uur van de dag
    ax = fig.add_subplot(gs[1, 1])
    since = dt.datetime.combine(today - dt.timedelta(days=n - 1), dt.time())
    hours = [0.0] * 24
    for t, secs, _ in split_by(sess, "hour"):
        if t >= since:
            hours[t.hour] += secs / 60 / n
    ax.bar(range(24), hours, width=0.72, color=PALETTE[0])
    style(ax, f"Wanneer focus je? (gem. min per uur, {n} dagen)")
    ax.set_ylabel("minuten")
    ax.set_xticks(range(0, 24, 3))
    ax.set_xticklabels([f"{h}u" for h in range(0, 24, 3)])

    week = sum(day_total(days, d) for d in days if d >= week_start)
    fig.suptitle(f"Vandaag {fmt_dur(day_total(days, today))}   ·   deze week {fmt_dur(week)}   ·   "
                 f"streak {streak(days, today)} dag(en)",
                 x=0.06, y=0.98, ha="left", fontsize=15, fontweight="bold", color=INK)
    fig.subplots_adjust(left=0.06, right=0.98, top=0.90, bottom=0.07)

    out = args.out or os.path.expanduser("~/studyblock-stats.png")
    fig.savefig(out, dpi=150, facecolor="white")
    print(f"Grafiek opgeslagen: {out}")
    if not args.no_open:
        try:
            subprocess.Popen(["xdg-open", out], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            pass


def local_ips():
    ips = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout
        ips = [ip for ip in out.split() if ":" not in ip]
    except FileNotFoundError:
        pass
    return ips


def cmd_phone_setup(_):
    require_root()
    cfg = ensure_token()
    port = int(cfg.get("http_port", DEFAULT_PORT))
    host = socket.gethostname()
    print("Gegevens voor je Opdrachten (Shortcuts) op iPhone/iPad:\n")
    print(f"  URL (voorkeur):  http://{host}.local:{port}/lock   en   .../unlock")
    for ip in local_ips():
        print(f"  URL (via IP):    http://{ip}:{port}/lock")
    print(f"  token:           {cfg['api_token']}")
    ips = local_ips()
    url = f"http://{ips[0] if ips else host + '.local'}:{port}"
    payload = "studyblock-setup:" + json.dumps({"url": url, "token": cfg["api_token"]})
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(payload)
        qr.make(fit=True)
        print("\nAndroid (Lock + studyblock): tik op het QR-icoon en scan deze code om te koppelen:\n")
        qr.print_ascii(invert=True)
    except Exception as e:
        print(f"\n(Koppel-QR voor Android niet getoond: {e})")
    print("\nZie README.md, sectie 'Foqos-integratie', voor de stappen.")
    print("Werkt het niet? Herstart eerst de service: sudo systemctl restart studyblock")


def cmd_install_extension(args):
    require_root()
    try:
        with zipfile.ZipFile(args.xpi) as z:
            manifest = json.loads(z.read("manifest.json"))
            signed = any(n.startswith("META-INF/") for n in z.namelist())
    except (OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError) as e:
        die(f"Geen geldige extensie: {e}")
    if not signed:
        die("Deze .xpi is niet ondertekend; Firefox weigert hem. Zie README: 'Extensie ondertekenen'.")
    ext_id = manifest["browser_specific_settings"]["gecko"]["id"]
    os.makedirs(os.path.dirname(XPI), exist_ok=True)
    with open(args.xpi, "rb") as src:
        write_bytes = src.read()
    with open(XPI + ".tmp", "wb") as f:
        f.write(write_bytes)
    os.replace(XPI + ".tmp", XPI)
    cfg = load_config()
    cfg["extension_id"] = ext_id
    write_atomic(CONFIG, json.dumps(cfg, indent=2) + "\n", 0o600)
    apply_policy(read_json(STATE, {}).get("locked", False), cfg.get("sites", DEFAULT_SITES))
    print("Extensie geïnstalleerd. Herstart Firefox één keer; daarna nooit meer nodig.")
    print("Controleer in Firefox via about:addons dat 'studyblock' erbij staat.")


def cmd_init(args):
    require_root()
    if read_json(STATE, {}).get("locked"):
        die("Je bent geblokkeerd. Ontgrendel eerst met je huidige code.")
    if args.generate:
        try:
            import qrcode
        except Exception:
            die("qrcode-module ontbreekt: sudo apt install python3-qrcode")
        code = "studyblock:" + secrets.token_urlsafe(24)
        user = os.environ.get("SUDO_USER") or "root"
        home = pwd.getpwnam(user).pw_dir
        out = os.path.join(home, "studyblock-qr.png")
        qrcode.make(code).save(out)
        pw = pwd.getpwnam(user)
        os.chown(out, pw.pw_uid, pw.pw_gid)
        print(f"Nieuwe QR-code opgeslagen in {out}")
        print("1) Print hem, 2) scan hem ook in Foqos, 3) VERWIJDER het bestand daarna.")
    else:
        print("Scan je bestaande code (bv. die je voor Foqos gebruikt).")
        code = scan_qr(timeout=args.timeout, camera=args.camera)
        if not code:
            die("Geen code gevonden.")
        print("Code gelezen.")
    cfg = load_config()
    cfg["salt"] = secrets.token_hex(16)
    cfg["code_hash"] = hashlib.sha256((cfg["salt"] + code.strip()).encode()).hexdigest()
    cfg.setdefault("sites", DEFAULT_SITES)
    write_atomic(CONFIG, json.dumps(cfg, indent=2) + "\n", 0o600)
    print(f"Ingesteld. Geblokkeerde sites: {', '.join(cfg['sites'])}")
    print("Test met: studyblock lock  en daarna  studyblock unlock")


def cmd_cleanup(args):
    """Gebruikt door uninstall.sh: haalt alle blokkeringen weg."""
    require_root()
    if read_json(STATE, {}).get("locked") and not args.force:
        die("Je bent geblokkeerd. Ontgrendel eerst (of gebruik --force).")
    apply_hosts(False, [])
    data = read_json(POLICY, None)
    if data is not None:
        pol = data.get("policies", {})
        pol.pop("WebsiteFilter", None)
        pol.pop("DNSOverHTTPS", None)
        prefs = pol.get("Preferences", {})
        for k in ("network.dnsCacheExpiration", "network.dnsCacheExpirationGracePeriod"):
            prefs.pop(k, None)
        if not prefs:
            pol.pop("Preferences", None)
        ext = pol.get("ExtensionSettings", {})
        ext.pop(load_config().get("extension_id", ""), None)
        if not ext:
            pol.pop("ExtensionSettings", None)
        if pol:
            write_atomic(POLICY, json.dumps(data, indent=2) + "\n", 0o644)
        else:
            os.remove(POLICY)
    print("Blokkeringen verwijderd.")


def main():
    p = argparse.ArgumentParser(prog="studyblock", description="Websiteblokker met QR-ontgrendeling.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daemon")
    sub.add_parser("lock")
    for name in ("unlock", "init"):
        sp = sub.add_parser(name)
        sp.add_argument("--timeout", type=int, default=60)
        sp.add_argument("--camera", type=int, default=0)
        if name == "init":
            sp.add_argument("--generate", action="store_true", help="maak een nieuwe QR-code")
    sub.add_parser("status")
    sp = sub.add_parser("stats")
    sp.add_argument("--plot", action="store_true", help="maak een PNG met grafieken")
    sp.add_argument("--days", type=int, default=30, help="aantal dagen in de grafiek")
    sp.add_argument("--out", help="pad voor de PNG (standaard ~/studyblock-stats.png)")
    sp.add_argument("--no-open", action="store_true", help="PNG niet automatisch openen")
    sub.add_parser("phone-setup")
    sp = sub.add_parser("install-extension")
    sp.add_argument("xpi", help="pad naar de ondertekende .xpi")
    sp = sub.add_parser("cleanup")
    sp.add_argument("--force", action="store_true")
    args = p.parse_args()

    {
        "daemon": lambda a: Daemon().run(),
        "lock": cmd_lock,
        "unlock": cmd_unlock,
        "status": cmd_status,
        "stats": cmd_stats,
        "init": cmd_init,
        "phone-setup": cmd_phone_setup,
        "install-extension": cmd_install_extension,
        "cleanup": cmd_cleanup,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
