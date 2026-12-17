import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(db_path: Path, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path.as_posix()}"}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]


def test_0003_upgrades_a_populated_0002_database(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0002")

    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    now = "2026-10-01 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute(
        "INSERT INTO project (id, workspace_id, title, logline, brief, authoring_mode, aspect_ratio, target_runtime_s,"
        " quality, takes_per_shot, overnight, status, created_at, updated_at)"
        " VALUES ('p1', 'w1', 'Reef', '', '', 'scene_by_scene', '16:9', 120, 'draft', 3, 0, 'draft', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO scene (id, workspace_id, project_id, sort_order, heading, logline, script_text, summary, mood,"
        " lighting, source, locked, version, stale, created_at, updated_at)"
        " VALUES ('s1', 'w1', 'p1', 1, 'EXT. REEF', '', 'Maya dives.', '', '', '', 'user', 1, 2, 0, ?, ?)",
        (now, now),
    )
    for v in (1, 2):
        con.execute(
            "INSERT INTO scene_version (id, workspace_id, scene_id, version, heading, logline, script_text, source,"
            " created_at) VALUES (?, 'w1', 's1', ?, 'EXT. REEF', '', 'Maya dives.', 'user', ?)",
            (f"v{v}", v, now),
        )
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0003")

    con = sqlite3.connect(db)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0003"
    assert con.execute("SELECT script_text, location_id FROM scene").fetchall() == [("Maya dives.", None)]
    assert con.execute("SELECT count(*) FROM scene_version").fetchone()[0] == 2  # nothing cascaded away
    assert con.execute("SELECT style_bible FROM project").fetchone()[0] == ""
    assert con.execute("SELECT count(*) FROM shot").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM location").fetchone()[0] == 0
    con.close()

    _alembic(db, "downgrade", "0002")
    _alembic(db, "upgrade", "0003")


def test_0004_upgrades_a_populated_0003_database(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0003")

    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    now = "2026-10-04 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute(
        "INSERT INTO project (id, workspace_id, title, logline, brief, authoring_mode, aspect_ratio, target_runtime_s,"
        " quality, takes_per_shot, overnight, status, style_bible, created_at, updated_at)"
        " VALUES ('p1', 'w1', 'Reef', '', '', 'scene_by_scene', '16:9', 120, 'draft', 3, 0, 'draft', '', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO scene (id, workspace_id, project_id, sort_order, heading, logline, script_text, summary, mood,"
        " lighting, source, locked, version, stale, created_at, updated_at)"
        " VALUES ('s1', 'w1', 'p1', 1, 'EXT. REEF', '', 'Maya dives.', '', '', '', 'user', 0, 1, 0, ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO scene_version (id, workspace_id, scene_id, version, heading, logline, script_text, source,"
        " created_at) VALUES ('v1', 'w1', 's1', 1, 'EXT. REEF', '', 'Maya dives.', 'user', ?)",
        (now,),
    )
    con.execute(
        "INSERT INTO shot (id, workspace_id, project_id, scene_id, sort_order, shot_type, duration_s, description,"
        " camera, prompt, prompt_mode, start_prompt, end_prompt, motion_prompt, character_ids, seam_in, handoff_text,"
        " stale, source, locked, created_at, updated_at) VALUES ('sh1', 'w1', 'p1', 's1', 1, 'wide', 4.0, 'Dive',"
        " '', '', 'auto', '', '', '', '[]', 'cut', '', 0, 'user', 0, ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO generation (id, workspace_id, project_id, target_type, target_id, kind, version, status, prompt,"
        " params, seed, created_at, updated_at) VALUES ('g1', 'w1', 'p1', 'shot', 'sh1', 'take', 1, 'approved', '',"
        " '{}', 1, ?, ?)",
        (now, now),
    )
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0004")

    con = sqlite3.connect(db)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0004"
    assert con.execute("SELECT id, description, beats FROM shot").fetchall() == [("sh1", "Dive", "[]")]
    assert con.execute("SELECT count(*) FROM scene_version").fetchone()[0] == 1
    assert con.execute("SELECT status FROM generation").fetchall() == [("approved",)]
    assert con.execute("SELECT count(*) FROM reel").fetchone()[0] == 0
    # new rows pick up server defaults, so raw inserts from older code paths still work
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("INSERT INTO reel (id, workspace_id, project_id, created_at, updated_at) VALUES ('r1', 'w1', 'p1', ?, ?)",
                (now, now))
    con.execute("INSERT INTO reel_clip (id, workspace_id, reel_id, shot_id, scene_id, generation_id, created_at,"
                " updated_at) VALUES ('c1', 'w1', 'r1', 'sh1', 's1', 'g1', ?, ?)", (now, now))
    row = con.execute("SELECT trim_in_s, transition_in, transition_s, enabled, changed FROM reel_clip").fetchone()
    assert row == (0, "cut", 0.5, 1, 0)
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0003")
    con = sqlite3.connect(db)
    assert con.execute("SELECT id, description FROM shot").fetchall() == [("sh1", "Dive")]
    con.close()
    _alembic(db, "upgrade", "0004")


def test_0005_adds_media_item_and_keeps_data(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0004")

    con = sqlite3.connect(db)
    now = "2026-10-07 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute(
        "INSERT INTO project (id, workspace_id, title, logline, brief, authoring_mode, aspect_ratio, target_runtime_s,"
        " quality, takes_per_shot, overnight, status, style_bible, created_at, updated_at)"
        " VALUES ('p1', 'w1', 'Reef', '', '', 'quick', '16:9', 30, 'draft', 1, 0, 'done', '', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO generation (id, workspace_id, project_id, target_type, target_id, kind, version, status, prompt,"
        " params, seed, file_path, created_at, updated_at) VALUES ('g1', 'w1', 'p1', 'project', 'p1', 'render', 1,"
        " 'ready', '', '{\"title\": \"Full film\"}', 1, 'workspaces/w1/x.mp4', ?, ?)",
        (now, now),
    )
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0005")

    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0005"
    assert con.execute("SELECT id, status, file_path FROM generation").fetchall() == [
        ("g1", "ready", "workspaces/w1/x.mp4")]
    assert con.execute("SELECT title FROM project").fetchall() == [("Reef",)]
    con.execute("INSERT INTO media_item (id, workspace_id, kind, origin, project_id, created_at, updated_at)"
                " VALUES ('m1', 'w1', 'image', 'upload', 'p1', ?, ?)", (now, now))
    assert con.execute("SELECT title, tags FROM media_item").fetchone() == ("", "[]")
    # deleting a project keeps the standalone item, it just loses the link
    con.execute("DELETE FROM project WHERE id = 'p1'")
    assert con.execute("SELECT id, project_id FROM media_item").fetchall() == [("m1", None)]
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0004")
    con = sqlite3.connect(db)
    assert con.execute("SELECT count(*) FROM sqlite_master WHERE name = 'media_item'").fetchone()[0] == 0
    con.close()
    _alembic(db, "upgrade", "head")


def test_0006_adds_brand_kit_and_keeps_data(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0005")

    con = sqlite3.connect(db)
    now = "2026-10-07 18:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute(
        "INSERT INTO project (id, workspace_id, title, logline, brief, authoring_mode, aspect_ratio, target_runtime_s,"
        " quality, takes_per_shot, overnight, status, style_bible, created_at, updated_at)"
        " VALUES ('p1', 'w1', 'Ad', '', '', 'quick', '16:9', 30, 'draft', 1, 0, 'done', 'warm', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO scene (id, workspace_id, project_id, sort_order, heading, logline, script_text, summary, mood,"
        " lighting, source, locked, version, stale, created_at, updated_at)"
        " VALUES ('s1', 'w1', 'p1', 1, 'INT. CAFE', '', '', '', '', '', 'user', 0, 1, 0, ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO shot (id, workspace_id, project_id, scene_id, sort_order, shot_type, duration_s, description,"
        " camera, prompt, prompt_mode, start_prompt, end_prompt, motion_prompt, character_ids, seam_in, handoff_text,"
        " beats, stale, source, locked, created_at, updated_at) VALUES ('sh1', 'w1', 'p1', 's1', 1, 'wide', 4.0,"
        " 'Cup', '', '', 'auto', '', '', '', '[]', 'cut', '', '[]', 0, 'user', 0, ?, ?)",
        (now, now),
    )
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0006")

    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0006"
    assert con.execute("SELECT title, style_bible, settings FROM project").fetchall() == [("Ad", "warm", "{}")]
    assert con.execute("SELECT description, brand_placements FROM shot").fetchall() == [("Cup", "[]")]
    con.execute("INSERT INTO brand_kit (id, workspace_id, name, created_at, updated_at) VALUES ('k1', 'w1', 'Leaf', ?, ?)",
                (now, now))
    row = con.execute("SELECT is_default, palette, logos, products, settings, tagline FROM brand_kit").fetchone()
    assert row == (0, "[]", "{}", "[]", "{}", "")
    con.execute("DELETE FROM workspace WHERE id = 'w1'")
    assert con.execute("SELECT count(*) FROM brand_kit").fetchone()[0] == 0
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0005")
    con = sqlite3.connect(db)
    assert con.execute("SELECT count(*) FROM sqlite_master WHERE name = 'brand_kit'").fetchone()[0] == 0
    cols = [r[1] for r in con.execute("PRAGMA table_info(shot)")]
    assert "brand_placements" not in cols and "beats" in cols
    con.close()
    _alembic(db, "upgrade", "head")


def test_0007_adds_shot_camera_rack(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0006")
    con = sqlite3.connect(db)
    now = "2026-10-07 18:30:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute(
        "INSERT INTO project (id, workspace_id, title, logline, brief, authoring_mode, aspect_ratio, target_runtime_s,"
        " quality, takes_per_shot, overnight, status, created_at, updated_at)"
        " VALUES ('p1', 'w1', 'Ad', '', '', 'quick', '16:9', 30, 'draft', 1, 0, 'done', ?, ?)", (now, now))
    con.execute(
        "INSERT INTO scene (id, workspace_id, project_id, sort_order, heading, logline, script_text, summary, mood,"
        " lighting, source, locked, version, stale, created_at, updated_at)"
        " VALUES ('s1', 'w1', 'p1', 1, 'INT. CAFE', '', '', '', '', '', 'user', 0, 1, 0, ?, ?)", (now, now))
    con.execute(
        "INSERT INTO shot (id, workspace_id, project_id, scene_id, sort_order, shot_type, duration_s, description,"
        " camera, prompt, prompt_mode, start_prompt, end_prompt, motion_prompt, character_ids, seam_in, handoff_text,"
        " stale, source, locked, created_at, updated_at) VALUES ('sh1', 'w1', 'p1', 's1', 1, 'wide', 4.0,"
        " 'Cup', 'slow dolly', '', 'auto', '', '', '', '[]', 'cut', '', 0, 'user', 0, ?, ?)", (now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0007")
    con = sqlite3.connect(db)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0007"
    assert con.execute("SELECT camera, camera_rack, brand_placements FROM shot").fetchall() == [("slow dolly", "{}", "[]")]
    con.close()
    _alembic(db, "downgrade", "0006")
    _alembic(db, "upgrade", "head")


def test_0008_adds_library_folders_and_keeps_media(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0007")
    con = sqlite3.connect(db)
    now = "2026-10-07 20:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute("INSERT INTO user (id, email, display_name, password_hash, is_active, created_at)"
                " VALUES ('u1', 'a@b.c', 'A', 'x', 1, ?)", (now,))
    con.execute("INSERT INTO media_item (id, workspace_id, kind, origin, title, tags, created_at, updated_at)"
                " VALUES ('m1', 'w1', 'image', 'upload', 'Beach', '[\"sea\"]', ?, ?)", (now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0008")
    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0008"
    assert con.execute("SELECT id, title, tags, folder_id FROM media_item").fetchall() == [("m1", "Beach", '["sea"]', None)]
    # raw inserts from older code paths pick up the server defaults
    con.execute("INSERT INTO folder (id, workspace_id, name, created_at, updated_at) VALUES ('f1', 'w1', 'Ads', ?, ?)",
                (now, now))
    assert con.execute("SELECT kind, sort, parent_id FROM folder").fetchone() == ("any", 0, None)
    con.execute("INSERT INTO folder_link (id, workspace_id, folder_id, media_ref, created_at)"
                " VALUES ('l1', 'w1', 'f1', 'gen:g1', ?)", (now,))
    con.execute("INSERT INTO favourite (id, workspace_id, user_id, media_ref, created_at) VALUES ('v1', 'w1', 'u1', 'm1', ?)",
                (now,))
    con.execute("INSERT INTO saved_filter (id, workspace_id, user_id, name, created_at, updated_at)"
                " VALUES ('s1', 'w1', 'u1', 'Sea', ?, ?)", (now, now))
    assert con.execute("SELECT query FROM saved_filter").fetchone() == ("{}",)
    con.execute("DELETE FROM folder WHERE id = 'f1'")
    assert con.execute("SELECT count(*) FROM folder_link").fetchone()[0] == 0  # links go with their folder
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0007")
    con = sqlite3.connect(db)
    assert con.execute("SELECT id, title FROM media_item").fetchall() == [("m1", "Beach")]
    con.close()
    _alembic(db, "upgrade", "head")


def test_0009_adds_job_lane_and_classifies_existing_jobs(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0008")
    con = sqlite3.connect(db)
    now = "2026-10-08 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    for gid, kind in (("g-img", "portrait"), ("g-take", "take"), ("g-txt", "scene_text"), ("g-old", "keyframe_start")):
        con.execute("INSERT INTO generation (id, workspace_id, target_type, target_id, kind, version, status, prompt,"
                    " params, seed, created_at, updated_at) VALUES (?, 'w1', 'shot', 't1', ?, 1, 'queued', 'p', '{}',"
                    " 1, ?, ?)", (gid, kind, now, now))
    jobs = [("j-img", "generate", "g-img", "queued"), ("j-take", "generate", "g-take", "running"),
            ("j-txt", "generate", "g-txt", "queued"), ("j-up", "upscale", None, "queued"),
            ("j-ai", "ai_outline", None, "queued"), ("j-done", "generate", "g-old", "done")]
    for jid, typ, gid, status in jobs:
        con.execute("INSERT INTO job (id, workspace_id, type, payload, status, priority, progress, message, attempts,"
                    " generation_id, created_at, updated_at) VALUES (?, 'w1', ?, '{}', ?, 0, 0, '', 0, ?, ?, ?)",
                    (jid, typ, status, gid, now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0009")
    con = sqlite3.connect(db)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0009"
    lanes = dict(con.execute("SELECT id, lane FROM job").fetchall())
    # finished jobs too: Retry puts them back in the queue
    assert lanes == {"j-img": "image", "j-take": "video", "j-txt": "general", "j-up": "video",
                     "j-ai": "general", "j-done": "image"}
    assert con.execute("SELECT count(*) FROM generation").fetchone()[0] == 4
    assert "ix_job_lane" in {r[1] for r in con.execute("PRAGMA index_list(job)")}
    # an old API process still inserting without the column gets the default
    con.execute("INSERT INTO job (id, workspace_id, type, payload, status, priority, progress, message, attempts,"
                " created_at, updated_at) VALUES ('j-new', 'w1', 'media_zip', '{}', 'queued', 0, 0, '', 0, ?, ?)",
                (now, now))
    assert con.execute("SELECT lane FROM job WHERE id = 'j-new'").fetchone() == ("general",)
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0008")
    con = sqlite3.connect(db)
    assert con.execute("SELECT count(*) FROM job").fetchone()[0] == 7
    assert "lane" not in {r[1] for r in con.execute("PRAGMA table_info(job)")}
    con.close()
    _alembic(db, "upgrade", "head")


def test_0010_adds_look_table_and_keeps_data(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0009")
    con = sqlite3.connect(db)
    now = "2026-10-09 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute("INSERT INTO media_item (id, workspace_id, kind, origin, title, tags, generation_id, created_at,"
                " updated_at) VALUES ('m1', 'w1', 'image', 'upload', 'Beach', '[]', 'g1', ?, ?)", (now, now))
    con.execute("INSERT INTO generation (id, workspace_id, target_type, target_id, kind, version, status, prompt,"
                " params, seed, file_path, media_type, created_at, updated_at) VALUES ('g1', 'w1', 'media', 'm1',"
                " 'upload', 1, 'ready', '', '{}', 1, 'workspaces/w1/media/g1.png', 'image/png', ?, ?)", (now, now))
    con.execute("INSERT INTO job (id, workspace_id, type, payload, status, priority, progress, message, attempts,"
                " lane, created_at, updated_at) VALUES ('j1', 'w1', 'upscale', '{}', 'done', 0, 1, '', 1, 'video',"
                " ?, ?)", (now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0010")
    con = sqlite3.connect(db)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0010"
    assert con.execute("SELECT title, generation_id FROM media_item").fetchall() == [("Beach", "g1")]
    assert con.execute("SELECT file_path, status FROM generation").fetchall() == [("workspaces/w1/media/g1.png", "ready")]
    assert con.execute("SELECT lane FROM job").fetchall() == [("video",)]
    cols = {r[1] for r in con.execute("PRAGMA table_info(look)")}
    assert {"id", "workspace_id", "name", "params", "cube_path", "source", "thumb_path", "created_at"} <= cols
    # a built-in row has no workspace; params falls back to {}
    con.execute("INSERT INTO look (id, workspace_id, name, source, created_at, updated_at)"
                " VALUES ('builtin-x', NULL, 'X', 'builtin', ?, ?)", (now, now))
    assert con.execute("SELECT params, description FROM look").fetchone() == ("{}", "")
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0009")
    con = sqlite3.connect(db)
    assert "look" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert con.execute("SELECT count(*) FROM generation").fetchone()[0] == 1
    con.close()
    _alembic(db, "upgrade", "head")


def test_0011_adds_catalogue_and_keeps_media(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0010")
    con = sqlite3.connect(db)
    now = "2026-10-09 10:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    con.execute("INSERT INTO media_item (id, workspace_id, kind, origin, title, tags, generation_id, created_at,"
                " updated_at) VALUES ('m1', 'w1', 'image', 'upload', 'Beach', '[\"sea\"]', 'g1', ?, ?)", (now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0011")
    con = sqlite3.connect(db)
    assert con.execute("SELECT title, tags, rating, flag, label, caption, captured_at FROM media_item").fetchall() == \
        [("Beach", '["sea"]', 0, "", "", "", None)]
    con.execute("INSERT INTO client (id, workspace_id, name, created_at, updated_at) VALUES ('c1', 'w1', 'Ayesha', ?, ?)",
                (now, now))
    con.execute("INSERT INTO album (id, workspace_id, kind, name, client_id, created_at, updated_at)"
                " VALUES ('a1', 'w1', 'shoot', 'Mehndi', 'c1', ?, ?)", (now, now))
    con.execute("INSERT INTO album_item (id, workspace_id, album_id, media_id, added_at) VALUES ('ai1', 'w1', 'a1', 'm1', ?)",
                (now,))
    assert con.execute("SELECT venue, notes, sort FROM album").fetchone() == ("", "", 0)
    con.commit()
    con.close()

    _alembic(db, "downgrade", "0010")
    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not {"album", "album_item", "client"} & tables
    assert "rating" not in {r[1] for r in con.execute("PRAGMA table_info(media_item)")}
    assert con.execute("SELECT title FROM media_item").fetchall() == [("Beach",)]
    con.close()
    _alembic(db, "upgrade", "head")


def test_0012_adds_photo_snapshot(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0012")
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(photo_snapshot)")}
    assert {"id", "workspace_id", "target_type", "target_id", "base_id", "name", "params"} <= cols
    con.close()
    _alembic(db, "downgrade", "0011")
    con = sqlite3.connect(db)
    assert "photo_snapshot" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    _alembic(db, "upgrade", "head")


def test_0019_adds_api_token(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0019")
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(api_token)")}
    assert {"id", "user_id", "workspace_id", "name", "prefix", "token_hash", "scopes", "expires_at", "last_used_at",
            "revoked_at", "created_at"} <= cols
    con.close()
    _alembic(db, "downgrade", "0018")
    con = sqlite3.connect(db)
    assert "api_token" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    _alembic(db, "upgrade", "head")


def test_0020_adds_user_template(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0020")
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(user_template)")}
    assert {"id", "workspace_id", "created_by", "title", "target", "prompt", "negative", "style", "model", "aspect",
            "count", "ref_labels", "examples", "preview_generation_id", "created_at", "updated_at"} <= cols
    con.close()
    _alembic(db, "downgrade", "0019")
    con = sqlite3.connect(db)
    assert "user_template" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    _alembic(db, "upgrade", "head")


def test_0024_moves_the_old_social_line_into_socials(tmp_path):
    import json

    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0023")
    con = sqlite3.connect(db)
    now = "2026-10-15 12:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'ws', ?)", (now,))
    for kid, contact in (("k1", {"phone": "+46 70", "social": "@ixperts.se"}),
                         ("k2", {"social": "https://www.linkedin.com/company/ixperts/"}), ("k3", {"phone": "1"})):
        con.execute("INSERT INTO brand_kit (id, workspace_id, name, created_at, updated_at, contact) "
                    "VALUES (?, 'w1', 'Kit', ?, ?, ?)", (kid, now, now, json.dumps(contact)))
    con.commit()
    con.close()
    _alembic(db, "upgrade", "0024")
    con = sqlite3.connect(db)
    rows = {r[0]: (json.loads(r[1]), json.loads(r[2])) for r in con.execute("SELECT id, contact, socials FROM brand_kit")}
    con.close()
    assert rows["k1"][0] == {"phone": "+46 70"}
    assert rows["k1"][1] == [{"platform": "instagram", "handle": "@ixperts.se",
                              "url": "https://instagram.com/ixperts.se", "show_in_ads": True}]
    assert rows["k2"][1][0]["platform"] == "linkedin" and rows["k2"][1][0]["handle"] == "ixperts"
    assert rows["k3"] == ({"phone": "1"}, [])
    _alembic(db, "downgrade", "0023")
    con = sqlite3.connect(db)
    assert json.loads(con.execute("SELECT contact FROM brand_kit WHERE id = 'k1'").fetchone()[0])["social"] == "@ixperts.se"
    con.close()
    _alembic(db, "upgrade", "head")


def test_0027_confirms_everyone_and_makes_the_admin(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0026")
    con = sqlite3.connect(db)
    now = "2026-10-17 12:00:00"
    con.execute("INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'Default', ?)", (now,))
    for uid, email, name in (("u1", "ADMIN@test.local", "Tester"), ("u2", "ed@test.local", "Tester")):
        con.execute("INSERT INTO user (id, email, display_name, password_hash, is_active, created_at)"
                    " VALUES (?, ?, ?, 'x', 1, ?)", (uid, email, name, now))
    con.execute("INSERT INTO membership (id, user_id, workspace_id, role, created_at) VALUES ('m1', 'u1', 'w1', 'owner', ?)",
                (now,))
    con.execute("INSERT INTO membership (id, user_id, workspace_id, role, created_at) VALUES ('m2', 'u2', 'w1', 'editor', ?)",
                (now,))
    con.execute("INSERT INTO job (id, workspace_id, type, payload, status, priority, progress, message, attempts,"
                " created_at, updated_at) VALUES ('j1', 'w1', 'generate', '{}', 'done', 0, 1, '', 1, ?, ?)", (now, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0027")
    con = sqlite3.connect(db)
    rows = con.execute("SELECT id, is_admin, email_verified_at, handle, session_version FROM user ORDER BY id").fetchall()
    assert rows == [("u1", 1, now, "tester", 0), ("u2", 0, now, "tester-2", 0)]
    assert con.execute("SELECT owner_user_id FROM workspace").fetchone() == ("u1",)
    assert con.execute("SELECT user_id FROM job").fetchone() == ("u1",)
    assert con.execute("SELECT count(*) FROM email_token").fetchone() == (0,)
    assert con.execute("SELECT count(*) FROM membership").fetchone() == (2,)
    con.close()

    _alembic(db, "downgrade", "0026")
    con = sqlite3.connect(db)
    assert "is_admin" not in {r[1] for r in con.execute("PRAGMA table_info(user)")}
    assert con.execute("SELECT count(*) FROM membership").fetchone() == (2,)
    con.close()
    _alembic(db, "upgrade", "head")


def test_0028_seeds_packages_and_puts_everyone_but_admins_on_free(tmp_path):
    db = tmp_path / "prod-copy.db"
    _alembic(db, "upgrade", "0027")
    con = sqlite3.connect(db)
    now = "2026-10-17 12:00:00"
    for uid, email, admin in (("u1", "admin@test.local", 1), ("u2", "ed@test.local", 0)):
        con.execute("INSERT INTO user (id, email, display_name, password_hash, is_active, is_admin, session_version,"
                    " created_at) VALUES (?, ?, 'x', 'x', 1, ?, 0, ?)", (uid, email, admin, now))
    con.commit()
    con.close()

    _alembic(db, "upgrade", "0028")
    con = sqlite3.connect(db)
    pkgs = dict(con.execute("SELECT slug, gpu_min_day FROM package").fetchall())
    assert pkgs == {"free": 30.0, "demo": 120.0, "pro": 240.0}
    rows = con.execute("SELECT s.user_id, p.slug, s.status, s.source, s.ends_at FROM subscription s"
                       " JOIN package p ON p.id = s.package_id").fetchall()
    assert rows == [("u2", "free", "active", "signup_default", None)]
    assert {"limit_gpu_min_day", "limit_max_queued"} <= {r[1] for r in con.execute("PRAGMA table_info(user)")}
    for table in ("usage_grant", "payment", "admin_audit"):
        assert con.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    con.close()

    _alembic(db, "downgrade", "0027")
    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not {"package", "subscription", "usage_grant", "payment", "admin_audit"} & tables
    assert "limit_gpu_min_day" not in {r[1] for r in con.execute("PRAGMA table_info(user)")}
    assert con.execute("SELECT count(*) FROM user").fetchone() == (2,)
    con.close()
    _alembic(db, "upgrade", "head")


def test_0037_releases_minimax_h3_only_on_a_running_install(tmp_path):
    fresh = tmp_path / "fresh.db"
    _alembic(fresh, "upgrade", "0037")
    con = sqlite3.connect(fresh)
    # still empty, so ensure_baseline releases everything on first start
    assert con.execute("SELECT COUNT(*) FROM right_release").fetchone()[0] == 0
    con.close()

    db = tmp_path / "live.db"
    _alembic(db, "upgrade", "0036")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO right_release (id, kind, key, released_at) VALUES ('a', 'model', 'ltx23_hq', '2026-12-01')")
    con.commit()
    con.close()
    _alembic(db, "upgrade", "0037")
    con = sqlite3.connect(db)
    rows = {r[0] for r in con.execute("SELECT key FROM right_release WHERE kind = 'model'")}
    con.close()
    assert rows == {"ltx23_hq", "minimax_h3"}
    _alembic(db, "downgrade", "0036")
    _alembic(db, "upgrade", "head")
