"""Multi-user sign-in (FLASK_AUTH_MODE=login): only server-signed tokens identify a user; forged headers and the dev dummy user do not."""
import pytest

from tests.conftest import Client, make_jwt


@pytest.fixture()
def login_app(flask_app):
    from fantaball import auth_session
    cfg = flask_app.config
    saved = {k: cfg.get(k) for k in ("AUTH_MODE", "GOOGLE_CLIENT_ID", "AUTH_SECRET", "REGISTRATION_OPEN")}
    cfg.update(AUTH_MODE="login", GOOGLE_CLIENT_ID="", AUTH_SECRET="test-secret", REGISTRATION_OPEN="true")
    auth_session._attempts.clear()
    yield flask_app
    cfg.update(saved)
    from root import db
    from models.fantasy import Manager, UserAccount
    with flask_app.app_context():                                    # accounts created by a test do not leak into the next one
        db.session.execute(db.delete(UserAccount))
        db.session.execute(db.delete(Manager).where(Manager.email.like("%@users.fantaball.local")))
        db.session.commit()


def anon(app):
    return Client(app.test_client())


def register(app, username, password="correct horse"):
    return anon(app).post("/api/auth/register", {"username": username, "password": password})


def authed(app, token):
    c = Client(app.test_client())
    c.headers = {"Authorization": "Bearer " + token}
    return c


def test_config_and_unauthenticated_requests(login_app):
    c = anon(login_app)
    s, d = c.get("/api/auth/config")
    assert s == 200 and d["login_required"] is True and d["registration_open"] is True
    assert c.get("/api/me")[0] == 401                                       # no dummy user in login mode


def test_forged_jwt_is_ignored(login_app):
    forged = Client(login_app.test_client(), "admin@example.com")           # carries an unsigned JWT claiming to be an admin
    assert forged.get("/api/me")[0] == 401


def test_register_then_sign_in_gives_each_person_their_own_account(login_app):
    s, a = register(login_app, "ann_lee")
    assert s == 200
    s, b = register(login_app, "bo_kim")
    ca, cb = authed(login_app, a["token"]), authed(login_app, b["token"])
    me_a = ca.get("/api/me")[1]
    assert me_a["auth_mode"] == "login" and me_a["display_name"] == "ann_lee" and me_a["is_admin"] is False
    assert cb.get("/api/me")[1]["display_name"] == "bo_kim"
    s, again = anon(login_app).post("/api/auth/login", {"username": "Ann_Lee", "password": "correct horse"})       # usernames are case-insensitive
    assert s == 200 and authed(login_app, again["token"]).get("/api/me")[1]["id"] == me_a["id"]
    assert authed(login_app, a["token"] + "x").get("/api/me")[0] == 401     # tampered token


def test_bad_registrations_and_logins_are_rejected(login_app):
    assert register(login_app, "ann_lee")[0] == 200
    assert register(login_app, "ANN_LEE")[0] == 409                          # taken (case-insensitive)
    assert register(login_app, "x")[0] == 400                                # too short
    assert register(login_app, "bad name!")[0] == 400
    assert register(login_app, ".leading")[0] == 400 and register(login_app, "trailing.")[0] == 400 and register(login_app, "a..b")[0] == 400
    assert register(login_app, "first.last")[0] == 200                       # a dot between parts is fine
    assert register(login_app, "bo_kim", password="short")[0] == 400
    assert anon(login_app).post("/api/auth/login", {"username": "ann_lee", "password": "wrong password"})[0] == 401
    assert anon(login_app).post("/api/auth/login", {"username": "nobody", "password": "whatever123"})[0] == 401
    login_app.config["REGISTRATION_OPEN"] = "false"
    assert register(login_app, "late_user")[0] == 403


def test_password_is_stored_hashed_and_guessing_is_throttled(login_app):
    from root import db
    from models.fantasy import UserAccount
    register(login_app, "ann_lee", "correct horse")
    with login_app.app_context():
        h = db.session.scalar(db.select(UserAccount.password_hash).where(UserAccount.username == "ann_lee"))
    assert "correct horse" not in h and h.count("$") >= 2
    codes = [anon(login_app).post("/api/auth/login", {"username": "ann_lee", "password": f"guess{i}"})[0] for i in range(10)]
    assert codes[:8] == [401] * 8 and 429 in codes[8:]
    assert anon(login_app).post("/api/auth/login", {"username": "ann_lee", "password": "correct horse"})[0] == 429   # locked for a few minutes


def test_google_sign_in_is_off_unless_configured(login_app):
    assert anon(login_app).post("/api/auth/google", {"credential": "x"})[0] == 400


def test_two_real_people_can_share_a_league_with_an_invite_code(login_app, nba_data):
    _, a = register(login_app, "ann_lee")
    _, b = register(login_app, "bo_kim")
    ca, cb = authed(login_app, a["token"]), authed(login_app, b["token"])
    s, lg = ca.post("/api/leagues", {"sport": "nba", "name": "Friends League", "num_teams": 4})
    assert s == 201
    code = ca.get(f"/api/leagues/{lg['id']}")[1]["invite_code"]
    assert cb.post("/api/leagues/join", {"code": code, "team_name": "Bo's Team"})[0] == 200
    assert any(x["id"] == lg["id"] for x in cb.get("/api/leagues")[1])
    humans = [t for t in ca.get(f"/api/leagues/{lg['id']}")[1]["teams"] if not t["is_bot"]]
    assert len(humans) == 2


def test_lan_origins_are_allowed_only_when_enabled(login_app):
    from views.api_common import origin_allowed
    with login_app.app_context():
        assert not origin_allowed("http://192.168.1.20:3000")
        login_app.config["CORS_ALLOW_LAN"] = "true"
        assert origin_allowed("http://192.168.1.20:3000") and origin_allowed("http://macbook.local:3000")
        assert not origin_allowed("http://evil.example.com:3000") and not origin_allowed("http://8.8.8.8:3000")
        login_app.config["CORS_ALLOW_LAN"] = ""
