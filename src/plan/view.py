from dataclasses import dataclass, field
import math
from datetime import date, timedelta
from pathlib import Path

from core.labels import PALETTE_NAMES
from core.web.templating import make_env
from plan.model import AREA_LABELS, AREAS, DAYS, clock, hours, slot_span
from plan.schedule import Issue
from plan.service import Plan, Progress, local_now, snapshot

HERE = Path(__file__).parent
_jinja = make_env(HERE)

LOOKAHEAD_DAYS = 14
AREA_TONE = {'life': 'green', 'work': 'teal', 'growth': 'violet'}
OBJECTIVE_TONES = tuple(name for name in PALETTE_NAMES if name not in AREA_TONE.values())
MAX_DAYS = 60


def slot_label(slot: str) -> str:
    return slot.replace('-', '–')


@dataclass
class Badge:
    label: str  # 'O1·KR2' or 'O1'
    objective: int  # 1-based index into the objective palette
    progress: Progress | None = None


@dataclass
class Pill:
    text: str
    warn: bool = False


def pills_for(issues: list[Issue], rest: list[str] = (), when: str = '') -> list[Pill]:
    pills = [Pill(when)] if when else []
    if issues:
        pills.append(Pill(issues[0].label, True))
    return pills + [Pill(text) for text in rest]


@dataclass
class Item:
    title: str
    area: str
    slot: str = ''
    badge: Badge | None = None
    session: str = ''  # session id
    task: str = ''  # task ref, opens the task modal
    routine: str = ''  # routine key, opens the routine modal
    pills: list[Pill] = field(default_factory=list)
    done: bool = False
    tone: str = 'faint'  # edge colour: the objective's, or neutral outside the quarter's key results
    epic: str = ''  # epic key, for the Days filter
    objective: str = ''  # objective key, for the Days filter
    lane: str = 'side'
    skipped: bool = False


HEIGHT_BY_MINUTES = ((15, 19), (30, 22), (60, 38), (120, 74), (240, 110), (360, 130), (480, 150), (960, 170))


def height(minutes: int) -> int:
    first, last = HEIGHT_BY_MINUTES[0], HEIGHT_BY_MINUTES[-1]
    minutes = min(max(minutes, first[0]), last[0])
    for (lo, lo_px), (hi, hi_px) in zip(HEIGHT_BY_MINUTES, HEIGHT_BY_MINUTES[1:]):
        if minutes <= hi:
            return round(lo_px + (hi_px - lo_px) * math.log(minutes / lo) / math.log(hi / lo))
    return last[1]


@dataclass
class Block:
    height: int
    item: Item | None = None
    now: float | None = None
    at: str = ''


@dataclass
class DayRow:
    day: date
    today: bool
    track: list[Block] = field(default_factory=list)
    row: int = 0


def build_track(entries: list[tuple[tuple[int, int] | None, Item]], window: tuple[int, int],
                now: int | None) -> list[Block]:
    timed = sorted(((span, item) for span, item in entries if span), key=lambda pair: pair[0])
    start = min([window[0]] + [span[0] for span, _ in timed])
    end = max([window[1]] + [span[1] for span, _ in timed])
    track, cursor, spans = [], start, []
    for span, item in timed:
        if span[0] > cursor:
            track.append(Block(height(span[0] - cursor), at=clock(cursor)))
            spans.append((cursor, span[0]))
        track.append(Block(height(span[1] - span[0]), item))
        spans.append(span)
        cursor = max(cursor, span[1])
    if end > cursor:
        track.append(Block(height(end - cursor), at=clock(cursor)))
        spans.append((cursor, end))
    if now is not None and track:
        at = next((i for i, (a, b) in enumerate(spans) if a <= now < b), None)
        if at is None:
            at, fraction = (0, 0.0) if now < start else (len(track) - 1, 1.0)
        else:
            a, b = spans[at]
            fraction = (now - a) / (b - a)
        track[at].now = round(fraction, 3)
    return track + [Block(height(0), item) for span, item in entries if not span]


@dataclass
class TaskRow:
    ref: str
    title: str
    area: str
    badge: Badge | None
    progress: Progress


@dataclass
class Group:
    name: str
    tasks: list[TaskRow]
    badge: Badge | None = None


@dataclass
class EpicBlock:
    name: str
    badge: Badge | None
    groups: list[Group]


@dataclass
class AreaBlock:
    key: str
    label: str
    epics: list[EpicBlock]
    routines: list[dict] = field(default_factory=list)


class Builder:
    def __init__(self, plan: Plan):
        self.plan = plan
        self.objective_index = {o.key: i + 1 for i, o in enumerate(plan.quarter.objectives)} if plan.quarter else {}
        # Epics outside the key results get a palette colour of their own, like a label.
        taken = {OBJECTIVE_TONES[(i - 1) % len(OBJECTIVE_TONES)] for i in self.objective_index.values()}
        free = [name for name in PALETTE_NAMES if name not in taken] or list(PALETTE_NAMES)
        self.epic_tone = {e.key: free[i % len(free)] for i, e in enumerate(sorted(plan.epics, key=lambda e: e.key))}

    def badge_for_task(self, task_ref: str) -> Badge | None:
        found = self.plan.key_result_for(task_ref)
        if not found:
            return None
        objective, kr = found
        return Badge(f'{objective.key}·{kr.key}', self.objective_index[objective.key])

    def badge_for_ref(self, ref: str, with_progress: bool) -> Badge | None:
        found = self.plan._kr_of.get(ref)
        if not found:
            return None
        objective, kr = found
        return Badge(f'{objective.key}·{kr.key}', self.objective_index[objective.key],
                     self.plan.kr_progress(kr) if with_progress else None)

    # ---- Days
    def session_item(self, session, when: str = '') -> Item:
        node = self.plan.node(session.task)
        badge = self.badge_for_task(session.task)
        rest = badge.label.split('·') if badge else [node.epic.name] + ([node.sub.name] if node.sub else [])
        parts = pills_for(self.plan.session_issues(session), rest, when)
        found = self.plan.key_result_for(session.task)
        return Item(title=node.title, area=node.epic.area, slot=slot_label(session.slot), badge=badge,
                    session=session.id, task=session.task, pills=parts, lane=session.lane,
                    epic=node.epic.key, objective=found[0].key if found else '',
                    tone=OBJECTIVE_TONES[(self.objective_index[found[0].key] - 1) % len(OBJECTIVE_TONES)] if found
                    else self.epic_tone[node.epic.key])

    def days(self, now: tuple[int, int]) -> tuple[DayRow | None, list[DayRow]]:
        plan, today = self.plan, self.plan.today
        late = [self.session_item(s, when=f'{s.date:%a} {s.date.day}') for s in plan.sessions
                if s.date < today and not s.done]
        missed = DayRow(day=today, today=False, row=1, track=[Block(height(0), item) for item in late])
        last = max((s.date for s in plan.sessions if s.date >= today), default=today)
        end = min(max(last, today + timedelta(days=LOOKAHEAD_DAYS - 1)), today + timedelta(days=MAX_DAYS - 1))
        rows, day, next_row = [], today, 2 if late else 1
        while day <= end:
            entries = []
            for s in plan.sessions:
                if s.date == day:
                    item = self.session_item(s)
                    item.done = s.done
                    entries.append((slot_span(s.slot), item))
            for r, slot in plan.routines_on(day):
                entries.append((slot_span(slot), Item(
                    title=r.title, area=r.area, slot=slot_label(slot), routine=r.key, lane='routine',
                    tone=AREA_TONE[r.area], pills=pills_for(plan.routine_issues(r, day, slot)),
                    done=day in r.done, skipped=day in r.skipped)))
            window = plan.schedule.visible(day) if plan.schedule else (0, 1440)
            minute = now[0] * 60 + now[1] if day == today else None
            rows.append(DayRow(day=day, today=day == today, row=next_row, track=build_track(entries, window, minute)))
            next_row += 1
            day += timedelta(days=1)
        return (missed if late else None), rows

    @staticmethod
    def months(rows: list[DayRow]) -> list[dict]:
        out = []
        for r in rows:
            if out and out[-1]['month'] == (r.day.year, r.day.month):
                out[-1]['span'] += 1
            else:
                out.append(dict(month=(r.day.year, r.day.month), label=r.day.strftime('%b'), row=r.row, span=1))
        return out

    # ---- Modal data: every task and routine, so a click needs no round trip
    def filters(self) -> dict:
        plan = self.plan
        epics = [(e.key, f'{AREA_LABELS[e.area]} › {e.name}', f'var(--c-{AREA_TONE[e.area]})')
                 for e in plan.epics if e.status == 'active']
        objectives = [(o.key, f'{o.key} {o.name}', f'var(--c-{OBJECTIVE_TONES[i % len(OBJECTIVE_TONES)]})')
                      for i, o in enumerate(plan.quarter.objectives)] if plan.quarter else []
        return dict(epics=epics, objectives=objectives)

    def modal_data(self) -> dict:
        plan = self.plan
        tasks = {}
        for ref, node in plan.nodes.items():
            if node.kind != 'task':
                continue
            found = plan.key_result_for(ref)
            kr = f'{found[0].key} {found[0].name} · {found[1].key} {plan.kr_label(found[1])}' if found else ''
            path = [AREA_LABELS[node.epic.area], node.epic.name] + ([node.sub.name] if node.sub else [])
            tasks[ref] = dict(
                title=node.title, area=node.epic.area, path=' › '.join(path), kr=kr, notes=node.task.notes,
                epic_tone=f'var(--c-{self.epic_tone[node.epic.key]})',
                kr_tone=f'var(--c-{OBJECTIVE_TONES[(self.objective_index[found[0].key] - 1) % len(OBJECTIVE_TONES)]})' if found else '',
                estimate=node.task.estimate,
                sessions=[dict(id=s.id, day=s.date.day, date=s.date.isoformat(), label=s.date.strftime('%a %d'), slot=slot_label(s.slot),
                               hours=hours(s.slot) or 1, done=s.done) for s in plan.by_task.get(ref, [])],
                agent=plan.agent_of(ref))
        routines = {}
        for r in plan.rhythm.routines:
            routines[r.key] = dict(title=r.title, area=r.area, path=AREA_LABELS[r.area], area_tone=f'var(--c-{AREA_TONE[r.area]})',
                                   when=('Daily' if len(r.days) == 7 else ' '.join(d.capitalize() for d in r.days)) + ' · ' + slot_label(r.slot),
                                   done=[d.isoformat() for d in r.done], skipped=[d.isoformat() for d in r.skipped],
                                   agent=r.agent)
        return dict(tasks=tasks, routines=routines)

    # ---- Epics, Backlog, Done
    SECTIONS = (('quarter', 'This quarter'), ('routines', 'Routines'), ('next', 'Next'), ('backlog', 'Backlog'), ('done', 'Done'))

    def _task_rows(self, nodes, section: str) -> list[TaskRow]:
        return [TaskRow(n.ref, n.task.title, n.epic.area, None, self.plan.task_progress(n.ref))
                for n in nodes if self.plan.section(n.ref) == section]

    def areas(self, section: str, with_routines: bool) -> list[AreaBlock]:
        blocks = []
        for area in AREAS:
            epics = []
            for epic in self.plan.epics:
                if epic.area != area:
                    continue
                root = self.plan.node(epic.key)
                groups = []
                rows = self._task_rows([c for c in root.children if c.kind == 'task'], section)
                if rows:
                    groups.append(Group('', rows))
                for sub in (c for c in root.children if c.kind == 'sub'):
                    rows = self._task_rows(sub.children, section)
                    if rows:
                        groups.append(Group(sub.title, rows))
                if groups:
                    epics.append(EpicBlock(epic.name, None, groups))
            routines = []
            if with_routines:
                for r in sorted(self.plan.rhythm.routines, key=lambda r: _start(r.slot)):
                    if r.area == area:
                        when = 'daily' if len(r.days) == 7 else ' '.join(d.capitalize() for d in r.days)
                        routines.append(dict(key=r.key, title=r.title, when=f'{when} · {slot_label(r.slot)}'))
            blocks.append(AreaBlock(area, AREA_LABELS[area], epics, routines))
        return blocks

    def sections(self) -> list[dict]:
        out = []
        for key, label in self.SECTIONS:
            areas = self.areas(key, with_routines=key == 'routines')
            if key == 'routines':
                for block in areas:
                    block.epics = []
            out.append(dict(key=key, label=label, areas=areas))
        return out

    # ---- Quarter
    def quarter(self) -> list[dict]:
        plan = self.plan
        if not plan.quarter:
            return []
        out = []
        for objective in plan.quarter.objectives:
            krs = []
            for kr in objective.key_results:
                tasks = []
                for ref in kr.tasks:
                    node = plan.nodes.get(ref)
                    if node is not None:
                        tasks.append(dict(ref=ref, title=node.title, area=node.epic.area, done=plan.task_progress(ref).finished))
                krs.append(dict(badge=Badge(kr.key, self.objective_index[objective.key], plan.kr_progress(kr)),
                                label=plan.kr_label(kr), tasks=tasks, deadline=kr.deadline))
            out.append(dict(key=objective.key, name=objective.name, weight=objective.weight,
                            badge=Badge(objective.key, self.objective_index[objective.key], plan.objective_progress(objective)),
                            krs=krs))
        return out


def _start(slot: str) -> tuple[int, int]:
    if not slot:
        return (99, 0)
    h, _, m = slot.split('-')[0].partition(':')
    return (int(h), int(m or 0))


def render(services) -> str:
    plan = snapshot(services.config)
    b = Builder(plan)
    clock = local_now(services.config)
    missed, days = b.days((clock.hour, clock.minute))
    return _jinja.get_template('plan.html').render(
        plan=plan, missed=missed, days=days, months=b.months(days), modal=b.modal_data(), filters=b.filters(),
        AREA_TONE=AREA_TONE, OBJ_TONE=OBJECTIVE_TONES,
        sections=b.sections(),
        quarter=b.quarter(),
    )
