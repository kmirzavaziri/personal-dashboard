from datetime import date

from flask import Blueprint, jsonify, request

from plan import service
from plan.view import render


def make_plan_bp(services) -> Blueprint:
    bp = Blueprint('plan', __name__)

    @bp.get('/plan')
    @bp.get('/plan/<tab>')
    def page(tab: str = ''):
        return render(services)

    @bp.post('/api/plan/sessions/<session_id>/toggle')
    def toggle_session(session_id: str):
        session = service.toggle_session(session_id)
        return jsonify(ok=True, done=session.done)

    @bp.delete('/api/plan/tasks/<path:ref>')
    def delete_task(ref: str):
        service.remove_task(ref, cascade=True)
        return jsonify(ok=True)

    @bp.post('/api/plan/routines/<key>/state')
    def set_routine_state(key: str):
        body = request.get_json(force=True, silent=True) or {}
        day = date.fromisoformat(body.get('day') or service.today(services.config).isoformat())
        return jsonify(ok=True, state=service.set_routine_state(key, day, body.get('state', 'done')))

    return bp
