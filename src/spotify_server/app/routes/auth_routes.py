import secrets
from datetime import datetime, timedelta
from flask import Blueprint, redirect, request, session, url_for, render_template
from spotipy.oauth2 import SpotifyOAuth
import spotipy

from spotify_server.config import Config
from spotify_server.app.services.user_repository import UserRepository

bp = Blueprint("auth", __name__)
user_repo = None


def create_auth_blueprint(user_repository: UserRepository):
    """
    FIX: Diese Funktion hat gefehlt.
    Die __init__.py braucht sie, um den Blueprint zu laden.
    """
    global user_repo
    user_repo = user_repository
    return bp


def get_spotify_auth(state: str | None = None):
    """
    Konfiguriert den OAuth Manager.

    Wichtig: MemoryCacheHandler statt dem Standard-Datei-Cache (.cache).
    Der Datei-Cache ist für ALLE User gemeinsam: spotipy hat beim Login
    zuerst den gecachten Token des ersten Users verwendet (falscher Account)
    bzw. versucht, dessen abgelaufenen/widerrufenen Refresh-Token zu erneuern
    -> "invalid_grant: Refresh token revoked".
    """
    return SpotifyOAuth(
        client_id=Config.SPOTIFY_CLIENT_ID,
        client_secret=Config.SPOTIFY_CLIENT_SECRET,
        redirect_uri=Config.SPOTIFY_REDIRECT_URI,
        # Scopes: Playback steuern, Private Playlists lesen, User Details lesen
        scope="user-read-private user-read-email user-modify-playback-state user-read-playback-state playlist-read-private",
        state=state,
        cache_handler=spotipy.cache_handler.MemoryCacheHandler(),
        show_dialog=True  # WICHTIG: Erzwingt das Spotify-Login-Fenster (für Account-Wechsel)
    )


@bp.route("/", methods=["GET"])
def index():
    """Startseite."""
    assert user_repo is not None
    user = None
    if "user_id" in session:
        user = user_repo.get_user_by_id(session["user_id"])

    return render_template("index.html", user=user)


@bp.route("/login")
def login():
    """Startet den Login-Prozess -> Redirect zu Spotify."""
    # Zufälliger state-Wert schützt den Callback gegen CSRF
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    auth_manager = get_spotify_auth(state)
    auth_url = auth_manager.get_authorize_url()
    return redirect(auth_url)


@bp.route("/logout")
def logout():
    """Beendet die Session."""
    session.clear()
    return redirect(url_for("auth.index"))


@bp.route("/callback")
def callback():
    """
    Rückkehr von Spotify.
    Holt Token, Identifiziert User via API und loggt ihn ein.
    """
    auth_manager = get_spotify_auth()
    code = request.args.get("code")

    if not code:
        # Falls User "Abbrechen" geklickt hat
        return redirect(url_for("auth.index"))

    expected_state = session.pop("oauth_state", None)
    if not expected_state or request.args.get("state") != expected_state:
        return "Fehler beim Login: ungültiger state. Bitte erneut einloggen.", 400

    try:
        # 1. Code gegen Token tauschen (ohne Cache, immer frisch)
        token_info = auth_manager.get_access_token(code, as_dict=True, check_cache=False)
        access_token = token_info["access_token"]

        # 2. User-Daten von Spotify laden (wir brauchen die ID!)
        sp = spotipy.Spotify(auth=access_token)
        spotify_user_data = sp.current_user()
        if spotify_user_data is None:
            raise Exception

        spotify_id = spotify_user_data["id"]
        # Falls kein Display Name gesetzt ist, fallback auf ID
        display_name = spotify_user_data.get("display_name") or spotify_id

        # Ablaufzeit berechnen
        expires_at = datetime.utcnow() + timedelta(seconds=token_info["expires_in"])

        # 3. User in DB anlegen oder updaten
        assert user_repo is not None
        user = user_repo.create_or_update_spotify_user(
            spotify_id=spotify_id,
            display_name=display_name,
            access_token=access_token,
            refresh_token=token_info.get("refresh_token"),
            expires_at=expires_at
        )

        # 4. User ID in die Flask Session schreiben -> Eingeloggt
        session["user_id"] = user.user_id

        return redirect(url_for("auth.index"))

    except Exception as e:
        print(f"[AUTH ERROR] Fehler im Callback: {e}")
        return f"Fehler beim Login: {e}", 500
