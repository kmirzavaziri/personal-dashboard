import json
from datetime import datetime, timedelta, timezone

import yaml
from flask import Blueprint, jsonify, request

from pkg.model.io import read_yaml

import core.item.service as items
import styling.service as styling
import health.service as health
import transactions.service as transactions
from transactions.ledger import Ledger
import messaging.service as messaging
import plan.service as plan
from core.oauth import valid_access_token

PROTOCOL_VERSION = '2024-11-05'


def _p(services):
    return plan.snapshot(services.config)


def _session_line(p, s):
    node = p.node(s.task)
    kr = p.key_result_for(s.task)
    tag = f' {kr[0].key}.{kr[1].key}' if kr else ''
    tolerates = f' tolerates {",".join(s.tolerates)}' if s.tolerates else ''
    issues = p.session_issues(s)
    warning = f' | warning: {"; ".join(i.detail for i in issues)}' if issues else ''
    return f'{s.id} [{"x" if s.done else " "}] {s.date} {s.slot or "-"} {s.lane}{tolerates} {s.task} "{node.title}"{tag}{warning}'


def _owned(p, ref, agent):
    return not agent or p.agent_of(ref) == agent


def _agent_tag(owner):
    return f' @{owner.agent}' if owner and owner.agent else ''


def plan_tree(services, area=None, status=None, done=False, agent=None):
    p = _p(services)
    lines = []
    for epic in p.epics:
        if (area and epic.area != area) or (status and epic.status != status):
            continue
        if agent and not any(_owned(p, t.ref, agent) for t in p.tasks_under(p.node(epic.key))):
            continue
        lines.append(f'{epic.area} | {epic.key} "{epic.name}" [{epic.status}]{_agent_tag(epic)} {p.progress(epic.key).tip}')
        for child in p.node(epic.key).children:
            nodes = [child] if child.kind == 'task' else child.children
            if child.kind == 'sub' and any(_owned(p, t.ref, agent) for t in nodes):
                lines.append(f'  {child.ref} "{child.title}"{_agent_tag(child.sub)} {p.progress(child.ref).tip}')
            for t in nodes:
                prog = p.task_progress(t.ref)
                if (prog.finished and not done) or not _owned(p, t.ref, agent):
                    continue
                est = f' est {t.task.estimate:g}h' if t.task.estimate else ''
                lines.append(f'    {t.ref} "{t.title}"{est}{_agent_tag(t.task)} [{p.section(t.ref)}] {prog.tip}')
    return '\n'.join(lines) or '(empty)'


def plan_days(services, start=None, end=None, agent=None):
    p = _p(services)
    lo = datetime.fromisoformat(start).date() if start else p.today
    hi = datetime.fromisoformat(end).date() if end else lo + timedelta(days=6)
    lines = [_session_line(p, s) for s in p.sessions if lo <= s.date <= hi and _owned(p, s.task, agent)]
    routines = [r for r in p.rhythm.routines if not agent or r.agent == agent]
    lines.append('routines:')
    lines += [f'  {r.key} {r.area} {"/".join(r.days)} {r.slot}{" tolerates " + ",".join(r.tolerates) if r.tolerates else ""}'
              f'{_agent_tag(r)} "{r.title}"' for r in routines]
    day = lo
    while day <= hi:
        lines += [f'  warning {day} {r.key}: {"; ".join(i.detail for i in issues)}'
                  for r, slot in p.routines_on(day) if r in routines and (issues := p.routine_issues(r, day, slot))]
        day += timedelta(days=1)
    return '\n'.join(lines)


def plan_quarter(services):
    p = _p(services)
    if not p.quarter:
        return '(no quarter)'
    lines = [f'{p.quarter.key} {p.quarter.name} {p.quarter.start}..{p.quarter.end}']
    for o in p.quarter.objectives:
        lines.append(f'{o.key} {o.name} ({o.weight}%) {p.objective_progress(o).tip}')
        for kr in o.key_results:
            lines.append(f'  {kr.key} "{kr.name}" {p.kr_progress(kr).tip} deadline {kr.deadline or "-"}')
            for ref in kr.tasks:
                node = p.nodes.get(ref)
                state = 'DONE' if node and p.task_progress(ref).finished else 'open' if node else 'MISSING'
                lines.append(f'    {ref} "{node.title if node else "?"}" {state}')
    return '\n'.join(lines)


def plan_kr_add_task(services, objective, kr, task, quarter=None):
    q = plan.Quarter.objects.get(key=quarter) if quarter else _p(services).quarter
    k = plan.kr_add_task(q.key, objective, kr, task)
    return f'{objective}.{kr} now has {len(k.tasks)} tasks'


def plan_kr_remove_task(services, objective, kr, task, quarter=None):
    q = plan.Quarter.objects.get(key=quarter) if quarter else _p(services).quarter
    k = plan.kr_remove_task(q.key, objective, kr, task)
    return f'{objective}.{kr} now has {len(k.tasks)} tasks'


def _quarter_key(services, quarter):
    return quarter or _p(services).quarter.key


def _deadline(value):
    if value is None:
        return ''
    return datetime.fromisoformat(value).date() if value else None


def plan_edit_kr(services, objective, kr, name=None, deadline=None, quarter=None):
    k = plan.edit_kr(_quarter_key(services, quarter), objective, kr, name, _deadline(deadline))
    return f'{objective}.{k.key} "{k.name}" deadline {k.deadline or "-"}'


def plan_add_kr(services, objective, name, deadline=None, quarter=None):
    k = plan.add_kr(_quarter_key(services, quarter), objective, name, _deadline(deadline) or None)
    return f'{objective}.{k.key} "{k.name}" deadline {k.deadline or "-"}'


def plan_remove_kr(services, objective, kr, quarter=None):
    k = plan.remove_kr(_quarter_key(services, quarter), objective, kr)
    return f'removed {objective}.{k.key} "{k.name}" ({len(k.tasks)} tasks stay in their epics)'


def plan_rm_task(services, ref):
    return f'removed {ref} "{plan.remove_task(ref).title}"'


def plan_move_task(services, ref, parent):
    return f'{ref} -> {plan.move_task(ref, parent)} (sessions and key results follow)'


def plan_routine_check(services, routine, date_=None, state='done'):
    day = datetime.fromisoformat(date_).date() if date_ else _p(services).today
    return f'{routine} {day} -> {plan.set_routine_state(routine, day, state)}'


def plan_set_agent(services, ref, agent=''):
    return f'{plan.set_agent(ref, agent)} -> {"@" + agent if agent else "no agent"}'


def plan_rename_epic(services, ref, name):
    return f'{plan.rename_epic(ref, name)} "{name}"'


def plan_add_epic(services, area, name, status='active', parent=''):
    return plan.add_epic(area, name, status, parent)


def plan_epic_status(services, key, status):
    return f'{plan.set_epic_status(key, status).key} -> {status}'


def plan_add_task(services, parent, title, estimate=0, notes=''):
    return plan.add_task(parent, title, estimate, notes)


def plan_edit_task(services, ref, title=None, estimate=None, notes=None, next=None):
    t = plan.edit_task(ref, title, estimate, notes, next)
    return f'{ref} "{t.title}" est {t.estimate:g}h{" next" if t.next else ""}'


def plan_add_session(services, task, date_, slot='', lane='focus', tolerates=()):
    s = plan.add_session(task, datetime.fromisoformat(date_).date(), slot, lane, tolerates)
    return _session_line(_p(services), s)


def plan_move_session(services, session, date_=None, slot=None, lane=None, tolerates=None):
    s = plan.move_session(session, datetime.fromisoformat(date_).date() if date_ else None, slot, lane, tolerates)
    return _session_line(_p(services), s)


def plan_check(services, session, done=True):
    return _session_line(_p(services), plan.set_session_done(session, done))


def plan_rm_session(services, session):
    plan.remove_session(session)
    return f'removed {session}'


def report(services):
    return json.dumps(health.report_dict(services.config), ensure_ascii=False)


def profile(services):
    config = services.config
    return json.dumps({
        'health': read_yaml(config.health_db / 'profile.yaml') or {},
        'styling': read_yaml(config.styling_db / 'profile.yaml') or {},
    }, ensure_ascii=False)


def data_sync(services):
    if services.data is None:
        return 'no DATA_REPO configured — data is local files only'
    return services.data.sync()


def version(services):
    config = services.config
    return json.dumps({'sha': config.git_sha})


def item_list(services, kind=None, category=None):
    return json.dumps(items.listing(kind, category), ensure_ascii=False)


def _as_object(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def _as_container(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return value
        if isinstance(parsed, (dict, list)):
            return parsed
    return value


def item_create(services, key, data):
    return items.create(key, _as_object(data))


def item_get(services, key, field):
    value = items.get_field(key, field)
    return yaml.dump(value, allow_unicode=True, sort_keys=False).strip() if value is not None else '(empty)'


def item_set(services, key, field, value, replace=False):
    return items.set_field(services.config, key, field, _as_container(value), replace)


def item_delete(services, key):
    return items.delete(key)


def item_add_source(services, key, store, id, price=None, url=None, title='', out_of_stock=False,
                    size_ml=None, specs_servings=None, servings_per_item=None, iherb_serving_units=1):
    return items.add_source(services.config, key, store, id, price, url, title, out_of_stock,
                            size_ml, specs_servings, servings_per_item, iherb_serving_units)


def item_set_image(services, key, image_url):
    return items.set_image(services.config, key, image_url)


def item_chosen_source(services, key, store=None):
    return json.dumps(items.chosen_source(key, store))


def sync_images(services):
    return items.sync_images(services.config)


def styling_add(services, store, url, category, goal='', sku=None, title='', price=None,
                image_url='', brand='', sizes=None, no_size_check=False):
    return styling.add(services.config, store, url, category, goal, sku, title, price,
                       image_url, brand, sizes, no_size_check)


def styling_recheck_targets(services):
    return json.dumps(styling.recheck_targets())


def styling_recheck(services, key, sizes):
    return styling.recheck(services.config, key, sizes)


def styling_flag(services, key, labels=None):
    return styling.flag(key, labels)


def styling_move(services, key, status):
    return styling.move(key, status)


def transactions_list(services, month=None):
    ledger = Ledger.load(services.config)
    entries = ledger.between(*ledger.clock.month(month or f'{ledger.clock.local(datetime.now(timezone.utc)):%Y-%m}'))
    return json.dumps([
        {'id': e.tx.id, 'ts': e.tx.ts, 'account': e.account, 'type': e.type, 'amount': e.tx.amount,
         'currency': e.tx.currency, 'amount_aed': e.tx.amount_aed, 'venue': e.tx.description,
         'category': e.category_name, 'note': e.note}
        for e in entries
    ], ensure_ascii=False)


def transactions_backfill(services, rebuild=False):
    summary = transactions.backfill(services.config, rebuild=rebuild)
    if services.data is not None:
        services.data.mark_dirty()
    return summary


def messaging_senders(services):
    return json.dumps(messaging.relay_senders(services.config))


def messaging_ingest(services, source, messages):
    outcome = transactions.receive(services.config, source, _as_container(messages))
    if services.data is not None:
        services.data.mark_dirty()
    return json.dumps(dict(outcome))


_STR = {'type': 'string'}
_INT = {'type': 'integer'}
_BOOL = {'type': 'boolean'}
_NUM = {'type': 'number'}
_LABELS = {'type': 'array', 'items': {'type': 'string'}}
_OBJ = {'type': 'object'}
_ANY = {}

TOOLS = [
    ('plan_tree', 'Show epics, sub-epics and open tasks with refs and progress; @name marks the agent that owns them. Pass agent to see only the tasks that agent owns (a task inherits its sub-epic\'s or epic\'s agent). Filter by area (life/work/growth) or '
     'status (active/backlog); done=true also lists finished tasks.',
     {'area': _STR, 'status': _STR, 'done': _BOOL, 'agent': _STR}, [], plan_tree),
    ('plan_days', 'List sessions (id, done, date, slot, lane, task ref, title, key result, any schedule warning) between '
     'start and end (pass agent to list only that agent\'s sessions and routines; ISO dates; default: the 7 days from today), then the routines and their warnings on those days. '
     'The schedule (which areas, epics or names claim which hours, and dated days that take another weekday\'s layout) '
     'is data in plan/schedule.',
     {'start': _STR, 'end': _STR, 'agent': _STR}, [], plan_days),
    ('plan_quarter', 'Show the current quarter: objectives, key results with progress and deadlines, and each key result\'s tasks. '
     'A key result is done when all its tasks are; an objective\'s progress is done tasks over all its key results\' tasks.', {}, [], plan_quarter),
    ('plan_kr_add_task', 'Add a task (ref like epic/task) to a key result, e.g. objective O2, kr KR5. A task belongs to at most one key result.',
     {'objective': _STR, 'kr': _STR, 'task': _STR, 'quarter': _STR}, ['objective', 'kr', 'task'], plan_kr_add_task),
    ('plan_kr_remove_task', 'Remove a task from a key result.',
     {'objective': _STR, 'kr': _STR, 'task': _STR, 'quarter': _STR}, ['objective', 'kr', 'task'], plan_kr_remove_task),
    ('plan_edit_kr', 'Rename a key result or change its deadline (YYYY-MM-DD; empty string clears it); only passed fields change.',
     {'objective': _STR, 'kr': _STR, 'name': _STR, 'deadline': _STR, 'quarter': _STR}, ['objective', 'kr'], plan_edit_kr),
    ('plan_add_kr', 'Add a key result to an objective (gets the next KR number); link tasks with plan_kr_add_task.',
     {'objective': _STR, 'name': _STR, 'deadline': _STR, 'quarter': _STR}, ['objective', 'name'], plan_add_kr),
    ('plan_remove_kr', 'Remove a key result from an objective; its tasks stay in their epics.',
     {'objective': _STR, 'kr': _STR, 'quarter': _STR}, ['objective', 'kr'], plan_remove_kr),
    ('plan_rm_task', 'Delete a task. Refused while it has sessions or is in a key result; remove those first (the page\'s Delete button removes them too).',
     {'ref': _STR}, ['ref'], plan_rm_task),
    ('plan_move_task', 'Move a task to another epic or sub-epic (parent like passport or passport/prep); its sessions and key results follow the new ref.',
     {'ref': _STR, 'parent': _STR}, ['ref', 'parent'], plan_move_task),
    ('plan_routine_check', 'Mark a routine done, skipped (on purpose, not counted as done or missed) or open for a day '
     '(date_ YYYY-MM-DD; default today).', {'routine': _STR, 'date_': _STR, 'state': _STR}, ['routine'], plan_routine_check),
    ('plan_set_agent', 'Name the agent (a Claude session, e.g. arm) that takes care of an epic, sub-epic, task or routine (by its key); '
     'tasks inherit it from their sub-epic and epic. An empty agent clears it.',
     {'ref': _STR, 'agent': _STR}, ['ref'], plan_set_agent),
    ('plan_rename_epic', 'Rename an epic or sub-epic (ref like passport or passport/prep); refs stay the same.',
     {'ref': _STR, 'name': _STR}, ['ref', 'name'], plan_rename_epic),
    ('plan_add_epic', 'Add an epic to an area (life/work/growth), or a sub-epic when parent is an epic key.',
     {'area': _STR, 'name': _STR, 'status': _STR, 'parent': _STR}, ['area', 'name'], plan_add_epic),
    ('plan_epic_status', 'Set an epic active or backlog.', {'key': _STR, 'status': _STR}, ['key', 'status'], plan_epic_status),
    ('plan_add_task', 'Add a task under an epic or sub-epic ref (e.g. side-project or side-project/blog). Estimate in hours. '
     'Titles are at most 42 characters, so they fit one line on a card; put detail in notes.',
     {'parent': _STR, 'title': _STR, 'estimate': _NUM, 'notes': _STR}, ['parent', 'title'], plan_add_task),
    ('plan_edit_task', 'Edit a task; only passed fields change. next=true puts it in the Next section of the Epics tab '
     '(unless it is done or in a current key result).',
     {'ref': _STR, 'title': _STR, 'estimate': _NUM, 'notes': _STR, 'next': _BOOL}, ['ref'], plan_edit_task),
    ('plan_add_session', 'Put a task on a day: date_ (YYYY-MM-DD), slot like 20-21, lane focus or side. The schedule '
     '(plan/schedule) lets areas, epics and names like commute or sleep claim hours; a session fits time nobody claims or '
     'claimed by its own area or epic, and tolerates lists other claims it may sit in (e.g. [commute] for a quick call). '
     'The reply ends with "| warning: …" on an overlap, no time, or time claimed by others; warnings never block, so tell '
     'the user or fix the slot.',
     {'task': _STR, 'date_': _STR, 'slot': _STR, 'lane': _STR, 'tolerates': _LABELS}, ['task', 'date_'], plan_add_session),
    ('plan_move_session', 'Move a session to another day, slot or lane, or replace its tolerates list. Replies with any '
     'schedule warning.',
     {'session': _STR, 'date_': _STR, 'slot': _STR, 'lane': _STR, 'tolerates': _LABELS}, ['session'], plan_move_session),
    ('plan_check', 'Tick a session done (done=false to untick). Tasks, epics and key results are worked out from sessions.',
     {'session': _STR, 'done': _BOOL}, ['session'], plan_check),
    ('plan_rm_session', 'Remove a session.', {'session': _STR}, ['session'], plan_rm_session),
    ('report', 'Return the full health plan (meals, nutrient targets, item pool) as JSON.', {}, [], report),
    ('profile', 'Return the health and styling profiles (context, goals, fit targets) as JSON — '
     'the personal context to ground health/shopping/styling decisions.', {}, [], profile),
    ('data_sync', 'Sync the server with the data repo now: commit pending server changes, bring in remote ones '
     '(merging if both moved), and report the commit it ended on.', {}, [], data_sync),
    ('version', 'Return the deployed code commit (sha) — confirm a code deploy is live.', {}, [], version),
    ('item_list', 'List items as [{key,short_name,kind,status,category}], optionally by kind/category.',
     {'kind': _STR, 'category': _STR}, [], item_list),
    ('item_create', 'Create a new item file from a full data object (key, kind, fields).',
     {'key': _STR, 'data': _OBJ}, ['key', 'data'], item_create),
    ('item_get', 'Read one field from an item file (YAML).', {'key': _STR, 'field': _STR}, ['key', 'field'], item_get),
    ('item_set', 'Set or append a field on an item. field may be dotted for nested paths '
     '(e.g. metadata.edible.nutrition). value is any JSON; dicts merge and lists append unless replace=true. '
     'Special: field "image" with a URL downloads it; field "sources" validates + dedups.',
     {'key': _STR, 'field': _STR, 'value': _ANY, 'replace': _BOOL}, ['key', 'field', 'value'], item_set),
    ('item_delete', 'Delete an item file.', {'key': _STR}, ['key'], item_delete),
    ('item_add_source', 'Persist a scraped store source onto an item; the server derives servings and dedups.',
     {'key': _STR, 'store': _STR, 'id': _STR, 'price': _NUM, 'url': _STR, 'title': _STR,
      'out_of_stock': _BOOL, 'size_ml': _NUM, 'specs_servings': _ANY, 'servings_per_item': _ANY,
      'iherb_serving_units': _INT}, ['key', 'store', 'id'], item_add_source),
    ('item_set_image', 'Download an image URL to the item and set its image field.',
     {'key': _STR, 'image_url': _STR}, ['key', 'image_url'], item_set_image),
    ('item_chosen_source', 'Return {store,id,url} of an item source (chosen by default, or a named store).',
     {'key': _STR, 'store': _STR}, ['key'], item_chosen_source),
    ('sync_images', 'Download all remote edible-item image URLs to local storage.', {}, [], sync_images),
    ('styling_add', 'Add a scraped product as a candidate styling item; the server runs the size check.',
     {'store': _STR, 'url': _STR, 'category': _STR, 'goal': _STR, 'sku': _STR, 'title': _STR,
      'price': _NUM, 'image_url': _STR, 'brand': _STR, 'sizes': _LABELS, 'no_size_check': _BOOL},
     ['store', 'url', 'category'], styling_add),
    ('styling_recheck_targets', 'List clothing items with a scrapeable source to recheck: [{key,store,url}].',
     {}, [], styling_recheck_targets),
    ('styling_recheck', 'Recompute size availability for a styling item from freshly scraped sizes.',
     {'key': _STR, 'sizes': _LABELS}, ['key', 'sizes'], styling_recheck),
    ('styling_flag', 'Set concern badges on a styling item; empty clears them.',
     {'key': _STR, 'labels': _LABELS}, ['key'], styling_flag),
    ('styling_move', 'Move a styling item to another status group.',
     {'key': _STR, 'status': _STR}, ['key', 'status'], styling_move),
    ('transactions_list', 'List recorded transactions for a month (YYYY-MM, default current) as JSON.',
     {'month': _STR}, [], transactions_list),
    ('transactions_backfill', 'Replay every inbox message through the transaction parser without sending alerts; '
     'idempotent (dedups against recorded transactions). rebuild=true re-derives every transaction from the inbox, '
     'keeping manually set categories. Returns a summary.', {'rebuild': _BOOL}, [], transactions_backfill),
    ('messaging_senders', 'List the message senders the Mac relay forwards (from messaging/config.yaml relay.senders).',
     {}, [], messaging_senders),
    ('messaging_ingest', 'Store a batch of messages ({text, sender, sent_at}) in the inbox, skipping duplicates, and '
     'parse each into transactions; alerts fire only for messages sent within the last day. Returns counts.',
     {'source': _STR, 'messages': {'type': 'array', 'items': _OBJ}}, ['source', 'messages'], messaging_ingest),
]

_DISPATCH = {name: fn for name, _d, _p, _r, fn in TOOLS}


def _tool_defs() -> list[dict]:
    return [
        {'name': name, 'description': desc,
         'inputSchema': {'type': 'object', 'properties': props, 'required': required}}
        for name, desc, props, required, _fn in TOOLS
    ]


def make_mcp_bp(services) -> Blueprint:
    bp = Blueprint('mcp', __name__)
    token = services.config.api_token

    def _authorized() -> bool:
        header = request.headers.get('Authorization', '')
        if not token and not services.config.oauth_client_secret:
            return True
        if token and header == f'Bearer {token}':
            return True
        return valid_access_token(services.config, header)

    @bp.post('/mcp')
    def endpoint():
        if not _authorized():
            return jsonify(error='unauthorized'), 401
        msg = request.get_json(force=True, silent=True) or {}
        method, mid, params = msg.get('method'), msg.get('id'), msg.get('params') or {}
        if mid is None:
            return '', 202
        if method == 'initialize':
            result = {'protocolVersion': PROTOCOL_VERSION, 'capabilities': {'tools': {}},
                      'serverInfo': {'name': 'personal-dashboard', 'version': '1'}}
        elif method == 'tools/list':
            result = {'tools': _tool_defs()}
        elif method == 'tools/call':
            fn = _DISPATCH.get(params.get('name'))
            if fn is None:
                return jsonify(jsonrpc='2.0', id=mid, error={'code': -32601, 'message': 'unknown tool'})
            try:
                text = fn(services, **(params.get('arguments') or {}))
                result = {'content': [{'type': 'text', 'text': str(text)}], 'isError': False}
            except Exception as exc:
                result = {'content': [{'type': 'text', 'text': f'Error: {exc}'}], 'isError': True}
        else:
            return jsonify(jsonrpc='2.0', id=mid, error={'code': -32601, 'message': 'method not found'})
        return jsonify(jsonrpc='2.0', id=mid, result=result)

    return bp
