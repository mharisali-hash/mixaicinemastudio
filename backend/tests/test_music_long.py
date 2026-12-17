"""Long music in sections, and the finishing every music track gets (app.music_long), on real ffmpeg."""
import json
import subprocess
from pathlib import Path

from app import music_long as ml
from app.config import get_settings
from app.drivers.base import DriverResult


def tone(path: Path, seconds: float, hz: int = 440, volume: float = 0.05, silence: float = 0.0) -> Path:
    src = f"sine=frequency={hz}:duration={seconds}:sample_rate=48000"
    af = f"volume={volume}" + (f",apad=pad_dur={silence}" if silence else "")
    subprocess.run([get_settings().ffmpeg_path(), "-hide_banner", "-y", "-f", "lavfi", "-i", src, "-af", af,
                    "-c:a", "flac", str(path)], check=True, capture_output=True)
    return path


def measure(path: Path) -> dict:
    err = subprocess.run([get_settings().ffmpeg_path(), "-hide_banner", "-i", str(path), "-af",
                          "loudnorm=print_format=json", "-f", "null", "-"], capture_output=True, text=True).stderr
    return json.loads(err[err.rfind("{"): err.rfind("}") + 1])


def test_sections_cover_ten_minutes_with_an_arc():
    assert ml.sections(300, "calm piano") == [(300, "calm piano")]
    plan = ml.sections(600, "calm piano.")
    assert len(plan) == 2
    # the crossfade eats a little of each, so the joined track lands on the length asked for
    assert abs(sum(s for s, _ in plan) - ml.CROSSFADE_S * (len(plan) - 1) - 600) < 0.1
    assert all(s <= ml.ONE_RUN_S for s, _ in plan)
    assert "opening" in plan[0][1] and "resolution" in plan[-1][1]
    assert all(p.startswith("calm piano, ") for _, p in plan)
    # every section is its own idea, never the same prompt twice
    assert len({p for _, p in plan}) == len(plan)


def test_finish_trims_the_tail_and_sets_loudness_and_peaks(tmp_path):
    track = tone(tmp_path / "t.flac", 20, volume=0.03, silence=6)
    meta = ml.finish(track, "standard")
    assert meta["loudness_lufs"] == -14.0 and meta["peak_db"] == -1.0
    assert meta["length_s"] < 21  # six seconds of silence gone
    m = measure(track)
    assert abs(float(m["input_i"]) - -14.0) < 1.0
    assert float(m["input_tp"]) <= -0.9


def test_sleep_music_stays_quieter(tmp_path):
    track = tone(tmp_path / "s.flac", 15, volume=0.3)
    ml.finish(track, "sleep")
    assert abs(float(measure(track)["input_i"]) - -20.0) < 1.0


def test_a_long_track_is_made_in_sections_and_joined(tmp_path, monkeypatch):
    monkeypatch.setattr(ml, "ONE_RUN_S", 12.0)
    monkeypatch.setattr(ml, "CROSSFADE_S", 2.0)
    calls = []

    def run_one(prompt, params, seed, path, progress):
        calls.append((prompt, params["duration_s"], seed))
        progress(0.5, "Rendering")
        tone(path, params["duration_s"], hz=300 + 100 * len(calls), volume=0.1)
        return DriverResult(path=path, media_type="audio/flac", params_update={"template": "sa3_medium"})

    out = tmp_path / "long.flac"
    ticks = []
    res = ml.make(run_one, "ambient pads", {"duration_s": 30, "loudness": "calm"}, 7, out,
                  lambda f, msg=None: ticks.append(msg))
    assert len(calls) == 3 and [c[2] for c in calls] == [7, 8, 9]
    assert len({c[0] for c in calls}) == 3
    assert res.path == out and res.meta["sections"] == 3 and res.meta["loudness_lufs"] == -16.0
    assert res.params_update == {"template": "sa3_medium"}
    assert 27 < res.meta["length_s"] < 31
    assert not list(tmp_path.glob("long.part*"))
    assert any("Section 2 of 3" in (t or "") for t in ticks)


def test_a_silent_track_is_left_alone(tmp_path):
    track = tone(tmp_path / "q.flac", 5, volume=0.0)
    before = track.read_bytes()
    assert ml.finish(track) == {}
    assert track.read_bytes() == before
