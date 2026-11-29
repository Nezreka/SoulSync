"""8e01847ad imported a module that doesn't exist inside register_routes, so
the server died at boot and the dev launcher restarted it forever. Route
registration has to actually run in a test."""

from flask import Blueprint, Flask

import api.video.discover as discover


def test_discover_routes_register():
    bp = Blueprint("video_discover_check", __name__)
    discover.register_routes(bp)
    app = Flask(__name__)
    app.register_blueprint(bp)
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/discover/morelike" in rules
