"""Sign-in endpoints + the request hook that makes login mode safe (see fantaball/auth_session.py)."""
from flask import g, jsonify, request

from flask_jwt_auth_manager import JWTAuthUser
from root import app
from fantaball import auth_session as sess
from fantaball.errors import ApiError
from views.api_common import body, origin_allowed


@app.before_request
def _identity_from_session():
    """Login mode: the ONLY identity is a token we signed. Ignore dummy users and any client-supplied JWT."""
    if not request.path.startswith("/api/") or not sess.login_mode():
        return
    user = None
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        data = sess.read_token(header[7:].strip())
        if data:
            user = JWTAuthUser(email=data["email"], name=data.get("name"), picture=data.get("picture"))
    g._jwt_auth_user = user          # None = not signed in -> the API answers 401


def _check_origin():
    origin = request.headers.get("Origin")
    if origin and not origin_allowed(origin) and origin.split("://", 1)[-1] != request.host:
        raise ApiError("Origin not allowed", 403)


def _client_ip() -> str:
    return request.remote_addr or "?"


@app.route("/api/auth/config")
def auth_config():
    return jsonify(login_required=sess.login_mode(), registration_open=sess.registration_open(), google_client_id=sess.google_client_id())


def _session_response(info):
    return jsonify(token=sess.issue_token(info["email"], info["name"], info.get("picture")), name=info["name"])


@app.route("/api/auth/register", methods=["POST"])
def auth_register():
    _check_origin()
    sess.throttle("register", _client_ip(), 20, 3600)
    d = body()
    return _session_response(sess.register(d.get("username"), d.get("password"), d.get("display_name")))


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    _check_origin()
    d = body()
    sess.throttle("login-ip", _client_ip(), 30, 300)
    sess.throttle("login-user", str(d.get("username") or "").strip().lower(), 8, 300)
    return _session_response(sess.login(d.get("username"), d.get("password")))


@app.route("/api/auth/google", methods=["POST"])
def auth_google():
    _check_origin()
    info = sess.verify_google(str(body().get("credential") or ""))
    return _session_response(info)
