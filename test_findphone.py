import findphone as f
def test_redaction_hides_unrelated():
    r = f.redact(dict(t=0, name="Neighbor TV", addr="10:20:30:40:50:60", rssi=-70), target="Sean's Earbuds")
    assert r["name"].startswith("device-") and "10:20" not in r["addr"]
    k = f.redact(dict(t=0, name="Sean's Earbuds", addr="AA:BB:CC:11:22:33", rssi=-50), target="Sean's Earbuds"); assert k["name"] == "Sean's Earbuds"
def test_click_mapping_monotonic_and_silent_when_stale():
    assert f.click_interval(None) is None
    assert f.click_interval(-90) > f.click_interval(-70) > f.click_interval(-50) >= 0.08
def test_smoother_median_and_stale():
    s = f.Smoother(window=5, stale_after=10)
    for t, v in enumerate([-80, -40, -78, -79, -81]): s.add(t, v)
    assert s.value(5) == -79          # outlier -40 rejected by the median
    assert s.value(20) is None        # stale after 10 s
def test_hunt_gets_warmer_and_records_only_target(tmp_path):
    radio = f.SimRadio(f.DEMO_DEVICES, seed=3)
    rows, best = f.hunt(radio, "Sean's Earbuds", f.walk_path((6.0, 2.0)), record=tmp_path / "h.csv", wav=tmp_path / "h.wav", quiet=True)
    vals = [r["smoothed_rssi"] for r in rows if r["smoothed_rssi"] is not None]
    assert vals[-1] > vals[0] + 15 and best[1] >= -55
    assert rows[-1]["click_interval_s"] is None            # out of range -> silent
    txt = (tmp_path / "h.csv").read_text(); assert "Neighbor" not in txt and "10:20:30" not in txt
    assert (tmp_path / "h.wav").stat().st_size > 10000
def test_signal_map(tmp_path):
    res, rep = f.signal_map("Sean's Earbuds", tmp_path / "m.md")
    assert res["open hallway, line of sight"] > res["inside a sofa cushion"]; assert "Repeat of the weakest" in (tmp_path / "m.md").read_text()
