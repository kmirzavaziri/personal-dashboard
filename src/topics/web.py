from flask import Blueprint

from topics.view import render


def make_topics_bp(services) -> Blueprint:
    bp = Blueprint('topics', __name__)

    @bp.get('/whiteboard')
    def page():
        return render(services)

    return bp
