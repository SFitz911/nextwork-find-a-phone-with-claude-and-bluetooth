"""Find an owned Bluetooth device by signal strength (RSSI): survey, hunt mode with median smoothing,
parking-sensor clicks, privacy redaction, a hunt recording, and a home signal map (secret mission).
Radio backends: 'sim' (a physics-based simulator, default; no hardware needed) or 'bleak' (real BLE scanning on
Linux/macOS/Windows via the bleak library, if installed and a Bluetooth adapter is present).
Usage:
  python findphone.py survey  [--seconds 5] [--show-private]
  python findphone.py hunt --target "Sean's Earbuds" [--path walk] [--wav hunt.wav] [--record hunt.csv]
  python findphone.py map  --target "Sean's Earbuds" [--out signal-map.md]"""
import argparse, csv, hashlib, math, random, statistics, struct, sys, time, wave
from collections import defaultdict, deque

# ---------------- radio backends ----------------
class SimRadio:
    """Log-distance path-loss model: rssi = tx_power - 10*n*log10(d) - obstacle_loss + noise, with dropouts."""
    def __init__(self, devices, seed=11, n=2.2, sigma=4.0, dropout=0.15):
        self.devices, self.rng, self.n, self.sigma, self.dropout = devices, random.Random(seed), n, sigma, dropout
        self.pos, self.obstacle_db, self.t = (0.0, 0.0), 0.0, 0.0
    def move_to(self, xy, obstacle_db=0.0): self.pos, self.obstacle_db = xy, obstacle_db
    def scan(self, dt=0.5):
        self.t += dt; out = []
        for d in self.devices:
            if self.rng.random() < self.dropout: continue
            dist = max(0.3, math.dist(self.pos, d["xy"]))
            loss = self.obstacle_db if d.get("owned") else 0.0
            rssi = d["tx"] - 10 * self.n * math.log10(dist) - loss + self.rng.gauss(0, self.sigma)
            out.append(dict(t=self.t, name=d["name"] if not d.get("anonymous") else None, addr=d["addr"], rssi=round(rssi)))
        return out

class BleakRadio:  # real hardware path (not exercised on the headless build box)
    def __init__(self):
        import asyncio, bleak; self.asyncio, self.bleak, self.t0 = asyncio, bleak, time.time()
    def scan(self, dt=1.0):
        found = self.asyncio.run(self.bleak.BleakScanner.discover(timeout=dt, return_adv=True))
        return [dict(t=time.time() - self.t0, name=adv.local_name, addr=dev.address, rssi=adv.rssi) for dev, adv in found.values()]

DEMO_DEVICES = [
    dict(name="Sean's Earbuds", addr="AA:BB:CC:11:22:33", tx=-59, xy=(6.0, 2.0), owned=True),
    dict(name="Neighbor TV", addr="10:20:30:40:50:60", tx=-55, xy=(14.0, 9.0)),
    dict(name="Fitness Band 7", addr="DE:AD:BE:EF:00:01", tx=-62, xy=(-4.0, 5.0)),
    dict(name=None, addr="7C:1E:52:9A:00:FF", tx=-60, xy=(3.0, -6.0), anonymous=True),
]

# ---------------- privacy ----------------
def redact(rec, target=None):
    """Survey: hide every name and address. Hunt: keep only the confirmed owned target readable."""
    if target and rec["name"] == target: return dict(rec)
    tag = hashlib.sha256(rec["addr"].encode()).hexdigest()[:6]
    return dict(rec, name=f"device-{tag}", addr="••:••:••:••:••:••")

# ---------------- hunt logic ----------------
class Smoother:
    def __init__(self, window=7, stale_after=10.0): self.buf, self.stale_after, self.last_t = deque(maxlen=window), stale_after, None
    def add(self, t, rssi): self.buf.append(rssi); self.last_t = t
    def value(self, now):
        if not self.buf or self.last_t is None or now - self.last_t > self.stale_after: return None
        return statistics.median(self.buf)

def click_interval(rssi):
    """Parking-sensor mapping: -90 dBm (far) -> 1.5 s between clicks; -45 dBm or stronger -> 0.08 s; None (stale) -> silent."""
    if rssi is None: return None
    x = min(1.0, max(0.0, (rssi + 90) / 45)); return round(1.5 * (1 - x) + 0.08 * x, 3)

def proximity_label(rssi):
    if rssi is None: return "no recent signal"
    return "very close" if rssi >= -50 else "close" if rssi >= -62 else "same room" if rssi >= -75 else "far"

def walk_path(target_xy, steps=24, start=(-8.0, -8.0)):
    pts = [(start[0] + (target_xy[0] - start[0]) * i / steps, start[1] + (target_xy[1] - start[1]) * i / steps) for i in range(steps + 1)]
    return pts + [target_xy] * 4

def write_clicks_wav(path, timeline, rate=16000):
    """Render the click track: timeline = [(t_start, t_end, interval or None)]."""
    frames = bytearray(); click = [int(12000 * math.sin(2 * math.pi * 2200 * i / rate) * math.exp(-i / 60)) for i in range(400)]
    for t0, t1, iv in timeline:
        n = int((t1 - t0) * rate); seg = [0] * n
        if iv:
            k = 0.0
            while k < (t1 - t0):
                s = int(k * rate)
                for j, v in enumerate(click):
                    if s + j < n: seg[s + j] = v
                k += iv
        frames += b"".join(struct.pack("<h", v) for v in seg)
    with wave.open(str(path), "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(bytes(frames))

def hunt(radio, target, path, record=None, wav=None, quiet=False):
    sm, rows, timeline, best = Smoother(), [], [], None
    for xy in path:
        radio.move_to(xy)
        for _ in range(2):
            for rec in radio.scan(0.5):
                if rec["name"] == target: sm.add(rec["t"], rec["rssi"])
        v = sm.value(radio.t); iv = click_interval(v)
        timeline.append((radio.t - 1.0, radio.t, iv))
        if v is not None and (best is None or v > best[1]): best = (radio.t, v)
        rows.append(dict(elapsed_s=round(radio.t, 1), smoothed_rssi=v, proximity=proximity_label(v), click_interval_s=iv))
        if not quiet: print(f"t={radio.t:5.1f}s  {target}: {('%6.1f dBm' % v) if v is not None else '   --   '}  {proximity_label(v):16} clicks every {iv or '-'} s")
    # stale test: target goes out of range -> clicks stop after 10 s
    radio.move_to((60.0, 60.0), obstacle_db=40)
    for _ in range(12):
        for rec in radio.scan(1.0):
            if rec["name"] == target and rec["rssi"] > -100: sm.add(rec["t"], rec["rssi"])
        v = sm.value(radio.t); rows.append(dict(elapsed_s=round(radio.t, 1), smoothed_rssi=v, proximity=proximity_label(v), click_interval_s=click_interval(v)))
        timeline.append((radio.t - 1.0, radio.t, click_interval(v)))
    if record:
        with open(record, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
            f.write(f"# target={target}; strongest={best[1]} dBm at t={best[0]:.1f}s; unrelated devices never recorded\n")
    if wav: write_clicks_wav(wav, timeline)
    return rows, best

def survey(radio, seconds=5, show_private=False):
    seen = defaultdict(list)
    for _ in range(int(seconds / 0.5)):
        for rec in radio.scan(0.5):
            r = rec if show_private else redact(rec); seen[(r["name"] or "(no name)", r["addr"])].append(r["rssi"])
    print(f"{'DEVICE':24} {'ADDRESS':20} {'READINGS':>8} {'MIN':>5} {'MAX':>5} {'SPREAD':>6}")
    for (n, a), v in sorted(seen.items(), key=lambda kv: -max(kv[1])):
        print(f"{n:24} {a:20} {len(v):8} {min(v):5} {max(v):5} {max(v)-min(v):6}")
    return seen

def signal_map(target, out):
    """Secret mission: same 2 m distance, three conditions, repeated; the weakest condition is measured again."""
    conds = [("open hallway, line of sight", 0.0), ("behind a closed wooden door", 4.0), ("inside a sofa cushion", 9.0)]
    L = [f"# Home signal map for {target}\n", "Each condition: the device 2 m away, 30 scans, median RSSI. Simulated radio (see README).\n",
         "| Condition | Median RSSI | Spread (p10–p90) | Proximity label |", "|---|---|---|---|"]
    res = {}
    for i, (label, db) in enumerate(conds):
        r = SimRadio([dict(DEMO_DEVICES[0], xy=(2.0, 0.0))], seed=100 + i); r.move_to((0.0, 0.0), obstacle_db=db)
        vals = sorted(x["rssi"] for _ in range(30) for x in r.scan(0.5)); med = statistics.median(vals); res[label] = med
        L.append(f"| {label} | {med:.0f} dBm | {vals[len(vals)//10]}…{vals[9*len(vals)//10]} | {proximity_label(med)} |")
    weakest = min(res, key=res.get); db = dict(conds)[weakest]
    r = SimRadio([dict(DEMO_DEVICES[0], xy=(2.0, 0.0))], seed=999); r.move_to((0.0, 0.0), obstacle_db=db)
    rep = statistics.median(x["rssi"] for _ in range(30) for x in r.scan(0.5))
    L += ["", f"Repeat of the weakest condition (**{weakest}**): {rep:.0f} dBm (first run {res[weakest]:.0f} dBm).", "",
          "**Rule of thumb for this home:** a reading in the 'far' band can still mean the device is close but buried. "
          "When hunt mode stalls around -75 dBm, check inside furniture before searching other rooms."]
    open(out, "w").write("\n".join(L) + "\n"); print("\n".join(L)); return res, rep

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["survey", "hunt", "map"]); ap.add_argument("--target", default="Sean's Earbuds")
    ap.add_argument("--radio", default="sim", choices=["sim", "bleak"]); ap.add_argument("--seconds", type=float, default=5)
    ap.add_argument("--show-private", action="store_true"); ap.add_argument("--wav"); ap.add_argument("--record"); ap.add_argument("--out", default="signal-map.md")
    a = ap.parse_args()
    radio = SimRadio(DEMO_DEVICES) if a.radio == "sim" else BleakRadio()
    if a.cmd == "survey": survey(radio, a.seconds, a.show_private)
    elif a.cmd == "hunt":
        target_xy = next(d["xy"] for d in DEMO_DEVICES if d["name"] == a.target)
        rows, best = hunt(radio, a.target, walk_path(target_xy), a.record, a.wav)
        print(f"strongest reading {best[1]} dBm at t={best[0]:.1f}s; clicks stop when the signal is stale (>10 s)")
    else: signal_map(a.target, a.out)

if __name__ == "__main__": main()
