"""Sign-in for multi-user ("login") mode.

The bundled JWT helper does not verify signatures (it expects an OAuth2 proxy in front). When the app is reachable by other
people without that proxy (FLASK_AUTH_MODE=login), identity comes ONLY from a session token this server signed after a
verified sign-in; any Authorization header a client invents is ignored.

Two ways to sign in:
  * Google: the browser sends Google's ID token, we ask Google to validate it and check it was issued for OUR client id.
    (Google only allows https or localhost origins, so this works on localhost / a public https address, not on http://192.168.x.x.)
  * Username + password accounts (user_accounts table, salted hashes): anyone on the network can register; this is the default for a classroom demo.
"""
import json
import os
import re
import secrets
import urllib.parse
import urllib.request

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from fantaball.errors import ApiError, bad_request

SESSION_DAYS = 7
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,200}\.[^@\s]{2,}$")


def login_mode() -> bool:
    return str(current_app.config.get("AUTH_MODE", "dev")).lower() == "login"


def _secret() -> str:
    configured = current_app.config.get("AUTH_SECRET")
    if configured:
        return str(configured)
    path = os.path.join(current_app.instance_path, "auth_secret")      # generated once, kept out of git (instance/ is ignored)
    if not os.path.exists(path):
        os.makedirs(current_app.instance_path, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_secret(), salt="fantaball-session")


def issue_token(email: str, name: str, picture: str | None = None) -> str:
    return _serializer().dumps({"email": email.strip().lower(), "name": name.strip()[:40], "picture": picture})


def read_token(token: str) -> dict | None:
    try:
        data = _serializer().loads(token, max_age=SESSION_DAYS * 86400)
    except (BadSignature, SignatureExpired):
        return None
    return data if isinstance(data, dict) and data.get("email") else None


def google_client_id() -> str | None:
    return (current_app.config.get("GOOGLE_CLIENT_ID") or "").strip() or None


def verify_google(credential: str) -> dict:
    """Have Google validate the ID token, then check audience, issuer and verified email."""
    client_id = google_client_id()
    if not client_id:
        raise bad_request("Google sign-in is not configured on this server")
    url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": credential})
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            info = json.loads(r.read().decode())
    except Exception:
        raise ApiError("Google could not verify that sign-in. Try again.", 401)
    if info.get("aud") != client_id or info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise ApiError("That Google sign-in was not issued for this app", 401)
    if str(info.get("email_verified")).lower() != "true" or not info.get("email"):
        raise ApiError("Your Google email address is not verified", 401)
    return dict(email=info["email"], name=info.get("name") or info["email"].split("@")[0], picture=info.get("picture"))


USERNAME_RE = re.compile(r"^(?=.{3,20}$)[a-z0-9_]+(\.[a-z0-9_]+)*$")      # letters, digits, underscore; dots between parts (e.g. first.last)
_attempts: dict = {}          # (kind, key) -> [timestamps]; in memory is enough for one server process


def throttle(kind: str, key: str, limit: int, window: int):
    """Allow `limit` tries per `window` seconds for this key, otherwise 429 (slows password guessing)."""
    import time
    now = time.time()
    hits = [t for t in _attempts.get((kind, key), []) if now - t < window]
    if len(hits) >= limit:
        raise ApiError("Too many attempts. Wait a minute and try again.", 429)
    hits.append(now)
    _attempts[(kind, key)] = hits


def registration_open() -> bool:
    return str(current_app.config.get("REGISTRATION_OPEN", "true")).lower() in ("1", "true", "yes")


def clean_username(raw) -> str:
    u = str(raw or "").strip().lower()
    if not USERNAME_RE.match(u):
        raise bad_request("Username must be 3-20 characters: letters, numbers, underscore, or a dot between parts")
    return u


def check_password(pw) -> str:
    pw = str(pw or "")
    if not 8 <= len(pw) <= 100:
        raise bad_request("Password must be 8-100 characters")
    return pw


def account_email(username: str) -> str:
    return f"{username}@users.fantaball.local"          # synthetic: accounts never use (or expose) a real email


def register(username, password, display_name=None) -> dict:
    from werkzeug.security import generate_password_hash
    from root import db
    from models.fantasy import Manager, UserAccount
    if not registration_open():
        raise ApiError("New accounts are turned off on this server", 403)
    username = clean_username(username)
    pw = check_password(password)
    if db.session.scalar(db.select(UserAccount.id).where(UserAccount.username == username)):
        raise ApiError("That username is taken", 409)
    name = re.sub(r"\s+", " ", str(display_name or username).strip())[:40] or username
    mgr = Manager(email=account_email(username), display_name=name)
    db.session.add(mgr)
    db.session.flush()
    db.session.add(UserAccount(manager_id=mgr.id, username=username, password_hash=generate_password_hash(pw)))
    db.session.commit()
    return dict(email=mgr.email, name=mgr.display_name)


def login(username, password) -> dict:
    from werkzeug.security import check_password_hash
    from root import db
    from models.fantasy import Manager, UserAccount
    username = str(username or "").strip().lower()
    acct = db.session.scalar(db.select(UserAccount).where(UserAccount.username == username))
    if acct is None:
        check_password_hash(_DUMMY_HASH, str(password or ""))
        raise ApiError("Wrong username or password", 401)
    if not check_password_hash(acct.password_hash, str(password or "")):
        raise ApiError("Wrong username or password", 401)
    mgr = db.session.get(Manager, acct.manager_id)
    return dict(email=mgr.email, name=mgr.display_name)


from werkzeug.security import generate_password_hash as _gph
_DUMMY_HASH = _gph("not-a-real-password")           # makes unknown usernames cost the same time as wrong passwords
