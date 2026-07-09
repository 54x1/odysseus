"""Unit tests for the Projects API (routes/project_routes.py).

Covers CRUD endpoints, owner scoping, session assignment/unassignment,
slug collision, and helper functions -- all via direct endpoint extraction
with stubbed DB / auth helpers (no real database, no network).
"""

import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from datetime import datetime

import pytest
from fastapi import HTTPException


@pytest.fixture
def proj_mod(monkeypatch):
    """Yield routes.project_routes with stubbed core.database / auth."""

    class _DBStub(types.ModuleType):
        def __getattr__(self, name):
            return MagicMock()

    db_stub = _DBStub("core.database")
    db_stub.SessionLocal = MagicMock()
    db_stub.Project = MagicMock()
    db_stub.Session = MagicMock()
    db_stub.utcnow_naive = MagicMock(return_value=datetime(2026, 7, 7, 12, 0, 0))
    monkeypatch.setitem(sys.modules, "core.database", db_stub)

    class _AuthStub(types.ModuleType):
        def __getattr__(self, name):
            return MagicMock()

    monkeypatch.setitem(sys.modules, "src.auth_helpers", _AuthStub("src.auth_helpers"))
    monkeypatch.delitem(sys.modules, "routes.project_routes", raising=False)

    import routes.project_routes as mod  # noqa: PLC0415
    # owner_filter must pass through the query chain for mocks to work
    mod.owner_filter = lambda q, *a, **k: q
    return mod


def _get_handler(mod, method, path):
    """Extract endpoint by full path + method."""
    router = mod.setup_project_routes()
    full = router.prefix + path
    for route in router.routes:
        rpath = getattr(route, "path", "")
        rmethods = getattr(route, "methods", set())
        if rpath == full and method.upper() in rmethods:
            return route.endpoint
    raise KeyError(f"No {method} at {full}")


def _req():
    return MagicMock()


def _chain(first_val=None, all_val=None):
    """Build a query chain mock: .filter().first() -> first_val, .all() -> all_val."""
    c = MagicMock()
    c.filter.return_value = c
    c.order_by.return_value = c
    c.first.return_value = first_val
    c.all.return_value = all_val if all_val is not None else []
    return c


def _fake_db(*chains):
    """Build a fake SessionLocal() that returns the given chains in order."""
    fake = MagicMock()
    fake.query.side_effect = iter(chains)
    fake.commit = MagicMock()
    fake.refresh = MagicMock()
    fake.delete = MagicMock()
    return fake


def _count_chain(count=0):
    """Chain that returns `count` MagicMock items for .all()."""
    return _chain(first_val=None, all_val=[MagicMock()]*count)


def _setup_create(proj_mod, monkeypatch, user="alice", dup_found=False):
    """Return (handler, captured_dict, fake_db) for create tests."""
    handler = _get_handler(proj_mod, "POST", "/")
    captured = {}

    class _FP:
        created_at = None
        slug = None
        updated_at = None
        def __init__(self, **kw):
            captured.update(kw); self.__dict__.update(kw)

    monkeypatch.setattr(proj_mod, "Project", _FP)
    monkeypatch.setattr(proj_mod, "effective_user", lambda req: user)

    # Query 1: check dup, Query 2: _project_to_dict session count
    q1 = _chain(first_val=MagicMock() if dup_found else None)
    q2 = _count_chain(0)
    fake = _fake_db(q1, q2)
    return handler, captured, fake


# ---------------------------------------------------------------------------
# 1. _slugify
# ---------------------------------------------------------------------------

class TestSlugify:
    def test_normal(self, proj_mod):
        assert proj_mod._slugify("My Project") == "my-project"

    def test_special(self, proj_mod):
        assert proj_mod._slugify("Hello   World!") == "hello-world"

    def test_numbers(self, proj_mod):
        assert proj_mod._slugify("Project 3") == "project-3"

    def test_trim(self, proj_mod):
        assert proj_mod._slugify("  Trimmed  ") == "trimmed"

    def test_empty(self, proj_mod):
        s = proj_mod._slugify("")
        assert s and len(s) > 0

    def test_clamped(self, proj_mod):
        assert len(proj_mod._slugify("A" * 200)) <= 64


# ---------------------------------------------------------------------------
# 2. Serialization helpers
# ---------------------------------------------------------------------------

class TestSerialization:
    def test_project_to_dict_keys(self, proj_mod):
        p = SimpleNamespace(id="p1", name="A", slug="a",
                            description="d", created_at=None, updated_at=None)
        fake = _fake_db(_count_chain(0))
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = proj_mod._project_to_dict(p)
        assert r["id"] == "p1" and r["session_count"] == 0

    def test_project_to_dict_count(self, proj_mod):
        p = SimpleNamespace(id="p2", name="B", slug="b",
                            description=None, created_at=None, updated_at=None)
        fake = _fake_db(_count_chain(3))
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = proj_mod._project_to_dict(p)
        assert r["session_count"] == 3 and r["description"] == ""

    def test_session_info(self, proj_mod):
        s = SimpleNamespace(id="s1", name="C", model="m", updated_at=None)
        r = proj_mod._session_to_project_info(s)
        assert r["id"] == "s1" and r["model"] == "m"


# ---------------------------------------------------------------------------
# 3. POST /  (create)
# ---------------------------------------------------------------------------

class TestCreate:
    def test_basic(self, proj_mod, monkeypatch):
        handler, cap, fake = _setup_create(proj_mod, monkeypatch)
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            handler(request=_req(), body=proj_mod.ProjectCreate(name="My Project"))
        assert cap["owner"] == "alice" and cap["slug"] == "my-project"

    def test_slug_collision(self, proj_mod, monkeypatch):
        handler, cap, fake = _setup_create(proj_mod, monkeypatch, dup_found=True)
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            handler(request=_req(), body=proj_mod.ProjectCreate(name="Dup"))
        assert cap["slug"].startswith("dup-")

    def test_db_error(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/")
        fake = _fake_db(_chain(first_val=None))
        fake.commit = MagicMock(side_effect=Exception("fail"))
        fake.rollback = MagicMock()
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        monkeypatch.setattr(proj_mod, "Project", MagicMock)
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), body=proj_mod.ProjectCreate(name="X"))
        assert exc.value.status_code == 400
        fake.rollback.assert_called_once()


# ---------------------------------------------------------------------------
# 4. PATCH /{id} (update)
# ---------------------------------------------------------------------------

class TestUpdate:
    def test_not_found(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "PATCH", "/{project_id}")
        fake = _fake_db(_chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="x",
                        body=proj_mod.ProjectUpdate(name="X"))
        assert exc.value.status_code == 404

    def test_update_description(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "PATCH", "/{project_id}")
        fp = SimpleNamespace(id="p1", name="Old", slug="old",
                             description="before", created_at=None, updated_at=None)
        # Query 1: find project, Query 2: _project_to_dict count
        fake = _fake_db(
            _chain(first_val=fp),
            _count_chain(0)
        )
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            handler(request=_req(), project_id="p1",
                    body=proj_mod.ProjectUpdate(description="new desc"))
        assert fp.description == "new desc" and fp.name == "Old"

    def test_update_name_propagates_slug(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "PATCH", "/{project_id}")
        fp = SimpleNamespace(id="p1", name="Old", slug="old",
                             description="", created_at=None, updated_at=None)
        fs = SimpleNamespace(id="s1", folder="project:old")
        # Query 1: find project, 2: no dup for new slug, 3: update sessions, 4: _project_to_dict
        fake = _fake_db(
            _chain(first_val=fp),
            _chain(first_val=None, all_val=[fs]),
            _chain(first_val=None, all_val=[fs]),
            _count_chain(1)
        )
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            handler(request=_req(), project_id="p1",
                    body=proj_mod.ProjectUpdate(name="New"))
        assert fp.slug == "new" and fs.folder == "project:new"


# ---------------------------------------------------------------------------
# 5. DELETE /{id}
# ---------------------------------------------------------------------------

class TestDelete:
    def test_not_found(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "DELETE", "/{project_id}")
        fake = _fake_db(_chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="x")
        assert exc.value.status_code == 404

    def test_unassigns_sessions(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "DELETE", "/{project_id}")
        fp = SimpleNamespace(id="p1", slug="alpha")
        s1 = SimpleNamespace(id="s1", folder="project:alpha")
        s2 = SimpleNamespace(id="s2", folder="project:alpha")
        # Query 1: find project, Query 2: get sessions to unassign
        fake = _fake_db(
            _chain(first_val=fp),
            _chain(first_val=None, all_val=[s1, s2])
        )
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1")
        assert r == {"ok": True}
        assert s1.folder is None and s2.folder is None

    def test_error_rollback(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "DELETE", "/{project_id}")
        fake = _fake_db(
            _chain(first_val=SimpleNamespace(slug="x")),
            _chain(first_val=None, all_val=[])
        )
        fake.commit = MagicMock(side_effect=Exception("fail"))
        fake.rollback = MagicMock()
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="p1")
        assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# 6. GET /{id}/sessions
# ---------------------------------------------------------------------------

class TestProjectSessions:
    def test_not_found(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "GET", "/{project_id}/sessions")
        fake = _fake_db(_chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="x")
        assert exc.value.status_code == 404

    def test_returns_list(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "GET", "/{project_id}/sessions")
        fp = SimpleNamespace(id="p1", slug="a")
        fs = SimpleNamespace(id="s1", name="C", model="m", updated_at=None)
        # Query 1: find project, Query 2: get sessions
        fake = _fake_db(
            _chain(first_val=fp),
            _chain(first_val=None, all_val=[fs])
        )
        # owner_filter on the session query returns the same chain
        fake.query.side_effect = iter([
            _chain(first_val=fp),
            _chain(first_val=None, all_val=[fs])
        ])
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1")
        assert len(r) == 1 and r[0]["id"] == "s1"


# ---------------------------------------------------------------------------
# 7. POST /{id}/assign
# ---------------------------------------------------------------------------

class TestAssign:
    def test_basic(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/assign")
        fp = SimpleNamespace(id="p1", slug="alpha")
        fs = SimpleNamespace(id="s1", folder=None)
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=fs))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1", body={"session_id": "s1"})
        assert r["assigned"] == 1 and fs.folder == "project:alpha"

    def test_multiple(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/assign")
        fp = SimpleNamespace(id="p1", slug="beta")
        s1 = SimpleNamespace(id="s1", folder=None)
        s2 = SimpleNamespace(id="s2", folder=None)
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=s1), _chain(first_val=s2))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1",
                        body={"session_ids": ["s1", "s2"]})
        assert r["assigned"] == 2 and s1.folder == "project:beta"

    def test_missing_session(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/assign")
        fp = SimpleNamespace(id="p1", slug="x")
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1",
                        body={"session_id": "nope"})
        assert r["assigned"] == 0

    def test_empty_body(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/assign")
        fp = SimpleNamespace(id="p1", slug="x")
        fake = _fake_db(_chain(first_val=fp))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="p1", body={})
        assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# 8. POST /{id}/unassign
# ---------------------------------------------------------------------------

class TestUnassign:
    def test_basic(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/unassign")
        fp = SimpleNamespace(id="p1", slug="alpha")
        fs = SimpleNamespace(id="s1", folder="project:alpha")
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=fs))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1", body={"session_id": "s1"})
        assert r["unassigned"] == 1 and fs.folder is None

    def test_not_in_project(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/unassign")
        fp = SimpleNamespace(id="p1", slug="alpha")
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1", body={"session_id": "s1"})
        assert r["unassigned"] == 0

    def test_multiple(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "POST", "/{project_id}/unassign")
        fp = SimpleNamespace(id="p1", slug="beta")
        s1 = SimpleNamespace(id="s1", folder="project:beta")
        s2 = SimpleNamespace(id="s2", folder="project:beta")
        fake = _fake_db(_chain(first_val=fp), _chain(first_val=s1), _chain(first_val=s2))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "a")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            r = handler(request=_req(), project_id="p1",
                        body={"session_ids": ["s1", "s2"]})
        assert r["unassigned"] == 2


# ---------------------------------------------------------------------------
# 9. Owner scoping
# ---------------------------------------------------------------------------

class TestOwnerScope:
    def test_create_sets_owner(self, proj_mod, monkeypatch):
        handler, cap, fake = _setup_create(proj_mod, monkeypatch, user="bob")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            handler(request=_req(), body=proj_mod.ProjectCreate(name="X"))
        assert cap["owner"] == "bob"

    def test_update_blocked(self, proj_mod, monkeypatch):
        handler = _get_handler(proj_mod, "PATCH", "/{project_id}")
        fake = _fake_db(_chain(first_val=None))
        monkeypatch.setattr(proj_mod, "effective_user", lambda r: "bob")
        with patch.object(proj_mod, "SessionLocal", return_value=fake):
            with pytest.raises(HTTPException) as exc:
                handler(request=_req(), project_id="alice_p",
                        body=proj_mod.ProjectUpdate(name="X"))
        assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# 10. Pydantic models
# ---------------------------------------------------------------------------

class TestModels:
    def test_create_with_desc(self, proj_mod):
        p = proj_mod.ProjectCreate(name="T", description="d")
        assert p.name == "T" and p.description == "d"

    def test_create_default_desc(self, proj_mod):
        assert proj_mod.ProjectCreate(name="T").description == ""

    def test_update_partial(self, proj_mod):
        u = proj_mod.ProjectUpdate(name="N")
        assert u.name == "N" and u.description is None

    def test_assign_model(self, proj_mod):
        a = proj_mod.ProjectAssign(session_id="s1")
        assert a.session_id == "s1" and a.project_id is None

    def test_session_info(self, proj_mod):
        i = proj_mod.ProjectSessionInfo(id="s1", name="C", model="m")
        assert i.id == "s1" and i.updated_at is None


# ---------------------------------------------------------------------------
# 11. Router structure
# ---------------------------------------------------------------------------

class TestRouter:
    def test_prefix(self, proj_mod):
        assert proj_mod.setup_project_routes().prefix == "/api/projects"

    def test_count(self, proj_mod):
        assert len(proj_mod.setup_project_routes().routes) == 7
