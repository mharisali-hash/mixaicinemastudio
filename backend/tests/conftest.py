import os
import shutil
import tempfile
from pathlib import Path

import pytest

# must happen before anything imports app.config / app.db
_TMP = Path(tempfile.mkdtemp(prefix="mixai-test-"))
os.environ.update(
    {
        "APP_ENV": "dev",
        "APP_SECRET": "test-secret",
        "DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
        "DATA_DIR": str(_TMP / "data"),
        "ADMIN_EMAIL": "admin@test.local",
        "ADMIN_PASSWORD": "pw-test-123",
        "ADMIN_NAME": "Tester",
        "GEN_DRIVER": "mock",
        # the suite was written against LTX / Wan S2V; test_minimax_h3 switches H3 on where it checks it
        "VIDEO_ENGINE": "ltx",
        "FILM_LIPSYNC_ENGINE": "wan_s2v",
        "COMFY_URLS": "",
        "COMFY_IMAGE_URLS": "",
        "COMFY_VIDEO_URLS": "",
        "CORS_ORIGINS": "http://localhost:5173",
        # nothing listens on port 9: tests never reach a real Ollama unless they install a fake transport
        "LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "LLM_API": "openai",
        "LLM_MODEL_REASONING": "fake-reasoner",
        "LLM_MODEL_CREATIVE": "fake-writer",
        "LLM_MODEL_VISION": "fake-eye",
        "LLM_REASONING_FORMAT": "deepseek",
        # older tests script the fake LLM call by call; an extra enhancer call would shift them
        "MAGIC_PROMPT_DEFAULT": "off",
        # the same for TranslateGemma's model listing; test_translate turns it on
        "TRANSLATE_LLM_MODEL": "",
        # and for the marking model's installed check
        "AERAB_LLM_MODEL": "creative",
        # and the film model's (test_quick_language turns it on)
        "FILM_LLM_MODEL": "off",
        # and Ideogram's caption writer
        "IDEOGRAM_CAPTION_MODEL": "creative",
        # the lip-sync tests were written against LTX's graph; test_wan_s2v covers Wan
        "FILM_LIPSYNC_ENGINE": "ltx",
    }
)

from fastapi.testclient import TestClient  # noqa: E402

from app import models  # noqa: E402,F401
from app.config import get_settings  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.drivers.mock import MockDriver  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402

ADMIN = {"email": "admin@test.local", "password": "pw-test-123"}


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    shutil.rmtree(get_settings().data_dir, ignore_errors=True)
    get_settings().data_dir.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        seed(db)
    from app.api.auth import LIMITS

    for window in LIMITS:
        window.clear()
    yield


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def anon():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client():
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json=ADMIN)
        assert r.status_code == 200, r.text
        yield c


@pytest.fixture
def fast_driver():
    return lambda: MockDriver(step_seconds=0)


@pytest.fixture
def project(client):
    r = client.post("/api/projects", json={"title": "Reef", "authoring_mode": "scene_by_scene"})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def character(client, project):
    r = client.post(f"/api/projects/{project['id']}/characters", json={"name": "Diver", "description": "Grey hair"})
    assert r.status_code == 201, r.text
    return r.json()
