"""Browser entry point."""
import os

from flask import Blueprint, current_app, render_template, url_for

bp = Blueprint("web", __name__)


@bp.app_context_processor
def _assets():
    """Cache-busted static URLs.

    The preview keeps a browser tab alive across deploys, and it happily reuses
    an old app.css/pad.js for the new page. Stamping the file's mtime into the
    query string makes every deploy a new URL, so the browser has to fetch the
    file again the moment it changes.
    """

    def asset(path):
        try:
            stamp = os.stat(os.path.join(current_app.static_folder, path)).st_mtime_ns
        except OSError:
            stamp = 0
        return f"{url_for('static', filename=path)}?v={stamp}"

    return {"asset": asset}


@bp.get("/")
def index():
    return render_template("index.html", ui_variant="classic")


@bp.get("/frost", strict_slashes=False)
def frost():
    """Serve the MAT practice hub with the Frost-inspired UI."""
    return render_template("index.html", ui_variant="frost")


@bp.get("/vaultx", strict_slashes=False)
def vaultx():
    """Serve the MAT practice hub with the Vaultx-inspired UI."""
    return render_template("index.html", ui_variant="vaultx")
