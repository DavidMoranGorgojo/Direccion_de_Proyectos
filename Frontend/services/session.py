"""Sesión actual (usuario, id y token si existe). Se rellena al iniciar sesión."""
user: str | None = None
token: str | None = None
user_id: str = ""
rol: str = ""


def start(username: str, tok: str | None, uid: str = "", role: str = "") -> None:
    global user, token, user_id, rol
    user, token, user_id, rol = username, tok, uid, role


def clear() -> None:
    start(None, None, "")
