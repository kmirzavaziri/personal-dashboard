"""Reads the plan, works out progress and done, and makes the few writes the plan allows."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from plan.model import (AREAS, DAYS, Epic, Objective, KeyResult, Quarter, Rhythm, Routine, Schedule, Session,
                        SessionMonth, SubEpic, Task, hours, slot_span)
from plan.schedule import Entry, Issue, check_day
from transactions.rules import Clock


def local_now(config) -> datetime:
    return Clock.load(config.db).local(datetime.now(timezone.utc))


def today(config) -> date:
    return local_now(config).date()


def slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:48] or 'item'


@dataclass
class Progress:
    done: float = 0
    total: float = 0
    unit: str = 'h'
    finished: bool = False

    @property
    def percent(self) -> int:
        return min(100, round(self.done / self.total * 100)) if self.total else 0

    @property
    def tip(self) -> str:
        if not self.total:
            return 'Not started'
        unit = self.unit if self.unit == 'h' else f' {self.unit}'
        return f'{self.done:g} / {self.total:g}{unit} ({self.percent}%)'


@dataclass
class Node:
    """An epic, sub-epic or task, with its place in the tree."""
    ref: str
    kind: str  # 'epic' | 'sub' | 'task'
    title: str
    epic: Epic
    sub: SubEpic | None = None
    task: Task | None = None
    children: list['Node'] = field(default_factory=list)


class Plan:
    """A read-only snapshot of everything the plan pages and tools need."""

    def __init__(self, day: date):
        self.today = day
        self.epics = sorted(Epic.objects.all(), key=lambda e: (AREAS.index(e.area), e.order, e.name))
        self.months = {m.key: m for m in SessionMonth.objects.all()}
        self.sessions = sorted((s for m in self.months.values() for s in m.sessions), key=lambda s: (s.date, s.slot))
        self.rhythm = Rhythm.objects.get_or_none(key='rhythm') or Rhythm()
        self.schedule = Schedule.objects.get_or_none(key='schedule')
        self._issues: dict[date, dict[str, list[Issue]]] = {}
        self.nodes: dict[str, Node] = {}
        for epic in self.epics:
            root = self._add(Node(ref=epic.key, kind='epic', title=epic.name, epic=epic))
            for task in epic.tasks:
                root.children.append(self._add(Node(ref=f'{epic.key}/{task.id}', kind='task', title=task.title, epic=epic, task=task)))
            for sub in epic.subs:
                node = self._add(Node(ref=f'{epic.key}/{sub.key}', kind='sub', title=sub.name, epic=epic, sub=sub))
                root.children.append(node)
                for task in sub.tasks:
                    node.children.append(self._add(Node(ref=f'{epic.key}/{sub.key}/{task.id}', kind='task', title=task.title,
                                                        epic=epic, sub=sub, task=task)))
        self.by_task: dict[str, list[Session]] = {}
        for session in self.sessions:
            self.by_task.setdefault(session.task, []).append(session)
        self.quarter = self._quarter()
        self._kr_of: dict[str, tuple[Objective, KeyResult]] = {}
        if self.quarter:
            for objective in self.quarter.objectives:
                for kr in objective.key_results:
                    for ref in kr.tasks:
                        if ref in self._kr_of:
                            raise ValueError(f'Task {ref!r} is in two key results; a task belongs to at most one')
                        self._kr_of[ref] = (objective, kr)

    def _add(self, node: Node) -> Node:
        if node.ref in self.nodes:
            raise ValueError(f'Duplicate plan ref {node.ref!r}')
        self.nodes[node.ref] = node
        return node

    def _quarter(self) -> Quarter | None:
        quarters = Quarter.objects.all()
        running = [q for q in quarters if q.start <= self.today <= q.end]
        if running:
            return min(running, key=lambda q: q.start)
        started = [q for q in quarters if q.start <= self.today]
        return max(started or quarters, key=lambda q: q.start) if quarters else None

    # ---- tree helpers
    def node(self, ref: str) -> Node:
        if ref not in self.nodes:
            raise KeyError(f'No epic, sub-epic or task {ref!r}')
        return self.nodes[ref]

    def tasks_under(self, node: Node) -> list[Node]:
        if node.kind == 'task':
            return [node]
        return [t for child in node.children for t in self.tasks_under(child)]

    def agent_of(self, ref: str) -> str:
        node = self.node(ref)
        owners = (node.task, node.sub, node.epic)
        return next((owner.agent for owner in owners if owner is not None and owner.agent), '')

    def key_result_for(self, task_ref: str) -> tuple[Objective, KeyResult] | None:
        """The key result that lists this task, if any."""
        return self._kr_of.get(task_ref)

    # ---- progress: only sessions are ticked; everything above is worked out
    def task_progress(self, ref: str) -> Progress:
        node = self.node(ref)
        sessions = self.by_task.get(ref, [])
        finished = node.task.archived or (bool(sessions) and all(s.done for s in sessions))
        if node.task.estimate:
            return Progress(sum(hours(s.slot) for s in sessions if s.done), node.task.estimate, 'h', finished)
        return Progress(sum(1 for s in sessions if s.done), len(sessions), 'sessions', finished)

    def is_done(self, ref: str) -> bool:
        node = self.node(ref)
        tasks = self.tasks_under(node)
        return bool(tasks) and all(self.task_progress(t.ref).finished for t in tasks)

    def section(self, ref: str) -> str:
        """Where a task sits on the Epics tab: done, then this quarter, then next, then backlog."""
        node = self.node(ref)
        if self.task_progress(ref).finished:
            return 'done'
        if ref in self._kr_of:
            return 'quarter'
        return 'next' if node.task.next else 'backlog'

    def progress(self, ref: str) -> Progress:
        node = self.node(ref)
        if node.kind == 'task':
            return self.task_progress(ref)
        tasks = self.tasks_under(node)
        done = sum(1 for t in tasks if self.task_progress(t.ref).finished)
        return Progress(done, len(tasks), 'tasks', bool(tasks) and done == len(tasks))

    def kr_progress(self, kr: KeyResult) -> Progress:
        done = sum(1 for ref in kr.tasks if ref in self.nodes and self.task_progress(ref).finished)
        return Progress(done, len(kr.tasks), 'tasks', bool(kr.tasks) and done == len(kr.tasks))

    def objective_progress(self, objective: Objective) -> Progress:
        """Finished tasks over all tasks across its key results."""
        parts = [self.kr_progress(kr) for kr in objective.key_results]
        done, total = sum(p.done for p in parts), sum(p.total for p in parts)
        return Progress(done, total, 'tasks', bool(total) and done == total)

    def kr_label(self, kr: KeyResult) -> str:
        return kr.name

    def issues(self, day: date) -> dict[str, list[Issue]]:
        if day not in self._issues:
            self._issues[day] = check_day(self.schedule, day, self._entries(day))
        return self._issues[day]

    def session_issues(self, session: Session) -> list[Issue]:
        return self.issues(session.date).get(session.id, [])

    def routines_on(self, day: date) -> list[tuple[Routine, str]]:
        return sorted(((r, slot) for r in self.rhythm.routines for slot in r.slots_on(day)),
                      key=lambda pair: slot_span(pair[1]) or (1440, 0))

    def routine_issues(self, routine: Routine, day: date, slot: str) -> list[Issue]:
        return self.issues(day).get(routine_entry_key(routine, slot), [])

    def _entries(self, day: date) -> list[Entry]:
        sessions = [Entry(s.id, node.title, s.slot, frozenset({node.epic.area, node.epic.key, *s.tolerates}))
                    for s in self.sessions if s.date == day and (node := self.nodes.get(s.task))]
        routines = [Entry(routine_entry_key(r, slot), r.title, slot, frozenset({r.area, *r.tolerates}))
                    for r, slot in self.routines_on(day)]
        return sessions + routines

    def routine_done(self, routine: Routine, day: date) -> bool:
        return day in routine.done


def routine_entry_key(routine: Routine, slot: str) -> str:
    return f'routine:{routine.key}@{slot}'


def snapshot(config) -> Plan:
    return Plan(today(config))


# ---- writes
def _month(day: date) -> SessionMonth:
    key = day.strftime('%Y-%m')
    return SessionMonth.objects.get_or_none(key=key) or SessionMonth(key=key)


def _find_session(session_id: str) -> tuple[SessionMonth, Session]:
    for month in SessionMonth.objects.all():
        for session in month.sessions:
            if session.id == session_id:
                return month, session
    raise KeyError(f'No session {session_id!r}')


def toggle_session(session_id: str) -> Session:
    month, session = _find_session(session_id)
    session.done = not session.done
    month.save()
    return session


def set_session_done(session_id: str, done: bool = True) -> Session:
    month, session = _find_session(session_id)
    session.done = done
    month.save()
    return session


def add_session(task_ref: str, day: date, slot: str = '', lane: str = 'focus', tolerates: list[str] = ()) -> Session:
    plan = Plan(day)
    if plan.node(task_ref).kind != 'task':
        raise ValueError(f'{task_ref!r} is not a task; sessions belong to tasks')
    month = _month(day)
    used = {s.id for m in SessionMonth.objects.all() for s in m.sessions}
    base = f'{day:%Y%m%d}-{slug(task_ref.split("/")[-1])[:20]}'
    session_id, n = base, 2
    while session_id in used:
        session_id, n = f'{base}-{n}', n + 1
    session = Session(id=session_id, task=task_ref, date=day, slot=slot.replace('–', '-'), lane=lane, tolerates=list(tolerates))
    month.sessions.append(session)
    month.sessions.sort(key=lambda s: (s.date, s.slot))
    month.save()
    return session


def move_session(session_id: str, day: date | None = None, slot: str | None = None, lane: str | None = None,
                 tolerates: list[str] | None = None) -> Session:
    month, session = _find_session(session_id)
    month.sessions.remove(session)
    if day:
        session.date = day
    if slot is not None:
        session.slot = slot.replace('–', '-')
    if lane:
        session.lane = lane
    if tolerates is not None:
        session.tolerates = list(tolerates)
    month.save()
    target = _month(session.date)
    target.sessions.append(session)
    target.sessions.sort(key=lambda s: (s.date, s.slot))
    target.save()
    return session


def remove_session(session_id: str) -> None:
    month, session = _find_session(session_id)
    month.sessions.remove(session)
    month.save()


ROUTINE_STATES = ('done', 'skipped', 'open')


def set_routine_state(key: str, day: date, state: str) -> str:
    if state not in ROUTINE_STATES:
        raise ValueError(f'{state!r} is not one of {", ".join(ROUTINE_STATES)}')
    rhythm = Rhythm.objects.get(key='rhythm')
    routine = next((r for r in rhythm.routines if r.key == key), None)
    if routine is None:
        raise KeyError(f'No routine {key!r}')
    routine.done = sorted(d for d in routine.done if d != day)
    routine.skipped = sorted(d for d in routine.skipped if d != day)
    if state != 'open':
        getattr(routine, state).append(day)
        getattr(routine, state).sort()
    rhythm.save()
    return routine.state_on(day)


def add_task(parent_ref: str, title: str, estimate: float = 0, notes: str = '') -> str:
    epic_key, _, sub_key = parent_ref.partition('/')
    epic = Epic.objects.get(key=epic_key)
    holder = epic if not sub_key else next((s for s in epic.subs if s.key == sub_key), None)
    if holder is None:
        raise KeyError(f'No sub-epic {parent_ref!r}')
    used = {t.id for t in epic.tasks} | {s.key for s in epic.subs} | {t.id for s in epic.subs for t in s.tasks}
    task_id, n = slug(title), 2
    while task_id in used:
        task_id, n = f'{slug(title)}-{n}', n + 1
    holder.tasks.append(Task(id=task_id, title=title, estimate=estimate, notes=notes))
    epic.save()
    return f'{parent_ref}/{task_id}'


def edit_task(ref: str, title: str | None = None, estimate: float | None = None, notes: str | None = None,
              next_: bool | None = None) -> Task:
    parts = ref.split('/')
    epic = Epic.objects.get(key=parts[0])
    holder = epic if len(parts) == 2 else next(s for s in epic.subs if s.key == parts[1])
    task = next(t for t in holder.tasks if t.id == parts[-1])
    if title is not None:
        task.title = title
    if estimate is not None:
        task.estimate = estimate
    if notes is not None:
        task.notes = notes
    if next_ is not None:
        task.next = next_
    epic.save()
    return task


def add_epic(area: str, name: str, status: str = 'active', parent: str = '') -> str:
    if parent:
        epic = Epic.objects.get(key=parent)
        key = slug(name)
        if any(s.key == key for s in epic.subs) or any(t.id == key for t in epic.tasks):
            raise ValueError(f'{parent}/{key} already exists')
        epic.subs.append(SubEpic(key=key, name=name))
        epic.save()
        return f'{parent}/{key}'
    key = slug(name)
    if Epic.objects.get_or_none(key=key):
        raise ValueError(f'Epic {key!r} already exists')
    Epic(key=key, area=area, name=name, status=status,
         order=max((e.order for e in Epic.objects.filter(area=area)), default=0) + 10).save()
    return key


def set_epic_status(key: str, status: str) -> Epic:
    epic = Epic.objects.get(key=key)
    epic.status = status
    epic.save()
    return epic


def _key_result(quarter: Quarter, objective_key: str, kr_key: str) -> KeyResult:
    for objective in quarter.objectives:
        if objective.key == objective_key:
            for kr in objective.key_results:
                if kr.key == kr_key:
                    return kr
    raise KeyError(f'No key result {objective_key}.{kr_key} in {quarter.key}')


def kr_add_task(quarter_key: str, objective_key: str, kr_key: str, task_ref: str) -> KeyResult:
    quarter = Quarter.objects.get(key=quarter_key)
    plan = Plan(quarter.start)
    if plan.node(task_ref).kind != 'task':
        raise ValueError(f'{task_ref!r} is not a task')
    for objective in quarter.objectives:
        for other in objective.key_results:
            if task_ref in other.tasks:
                raise ValueError(f'{task_ref!r} is already in {objective.key}.{other.key}')
    kr = _key_result(quarter, objective_key, kr_key)
    kr.tasks.append(task_ref)
    quarter.save()
    return kr


def kr_remove_task(quarter_key: str, objective_key: str, kr_key: str, task_ref: str) -> KeyResult:
    quarter = Quarter.objects.get(key=quarter_key)
    kr = _key_result(quarter, objective_key, kr_key)
    kr.tasks = [ref for ref in kr.tasks if ref != task_ref]
    quarter.save()
    return kr


def _quarter_objective(quarter: Quarter, objective_key: str) -> Objective:
    objective = next((o for o in quarter.objectives if o.key == objective_key), None)
    if objective is None:
        raise KeyError(f'No objective {objective_key} in {quarter.key}')
    return objective


def edit_kr(quarter_key: str, objective_key: str, kr_key: str, name: str | None = None,
            deadline: date | None | str = '') -> KeyResult:
    quarter = Quarter.objects.get(key=quarter_key)
    kr = _key_result(quarter, objective_key, kr_key)
    if name is not None:
        kr.name = name
    if deadline != '':
        kr.deadline = deadline
    quarter.save()
    return kr


def add_kr(quarter_key: str, objective_key: str, name: str, deadline: date | None = None) -> KeyResult:
    quarter = Quarter.objects.get(key=quarter_key)
    objective = _quarter_objective(quarter, objective_key)
    used = {int(kr.key[2:]) for kr in objective.key_results if kr.key[2:].isdigit()}
    kr = KeyResult(key=f'KR{max(used, default=0) + 1}', name=name, deadline=deadline)
    objective.key_results.append(kr)
    quarter.save()
    return kr


def remove_kr(quarter_key: str, objective_key: str, kr_key: str) -> KeyResult:
    quarter = Quarter.objects.get(key=quarter_key)
    objective = _quarter_objective(quarter, objective_key)
    kr = _key_result(quarter, objective_key, kr_key)
    objective.key_results.remove(kr)
    quarter.save()
    return kr


def _task_holder(ref: str) -> tuple[Epic, Epic | SubEpic, Task]:
    parts = ref.split('/')
    if len(parts) not in (2, 3):
        raise KeyError(f'{ref!r} is not a task ref')
    epic = Epic.objects.get(key=parts[0])
    holder = epic if len(parts) == 2 else next((s for s in epic.subs if s.key == parts[1]), None)
    task = next((t for t in holder.tasks if t.id == parts[-1]), None) if holder else None
    if task is None:
        raise KeyError(f'No task {ref!r}')
    return epic, holder, task


def _quarters_listing(task_ref: str) -> list[str]:
    return [f'{q.key}.{o.key}.{kr.key}' for q in Quarter.objects.all() for o in q.objectives
            for kr in o.key_results if task_ref in kr.tasks]


def remove_task(ref: str, cascade: bool = False) -> Task:
    epic, holder, task = _task_holder(ref)
    sessions = [s.id for m in SessionMonth.objects.all() for s in m.sessions if s.task == ref]
    listed = _quarters_listing(ref)
    if not cascade and sessions:
        raise ValueError(f'{ref!r} has {len(sessions)} sessions; remove them first: {", ".join(sessions)}')
    if not cascade and listed:
        raise ValueError(f'{ref!r} is in {", ".join(listed)}; remove it from the key result first')
    for month in SessionMonth.objects.all():
        kept = [s for s in month.sessions if s.task != ref]
        if len(kept) != len(month.sessions):
            month.sessions = kept
            month.save()
    for quarter in Quarter.objects.all():
        linked = [kr for o in quarter.objectives for kr in o.key_results if ref in kr.tasks]
        for kr in linked:
            kr.tasks = [r for r in kr.tasks if r != ref]
        if linked:
            quarter.save()
    holder.tasks.remove(task)
    epic.save()
    return task


def move_task(ref: str, parent_ref: str) -> str:
    epic, holder, task = _task_holder(ref)
    target_key, _, sub_key = parent_ref.partition('/')
    target_epic = epic if target_key == epic.key else Epic.objects.get(key=target_key)
    target = target_epic if not sub_key else next((s for s in target_epic.subs if s.key == sub_key), None)
    if target is None:
        raise KeyError(f'No sub-epic {parent_ref!r}')
    new_ref = f'{parent_ref}/{task.id}'
    if new_ref == ref:
        return ref
    if any(t.id == task.id for t in target.tasks):
        raise ValueError(f'{new_ref!r} already exists')
    holder.tasks.remove(task)
    target.tasks.append(task)
    epic.save()
    if target_epic is not epic:
        target_epic.save()
    for month in SessionMonth.objects.all():
        moved = [s for s in month.sessions if s.task == ref]
        for session in moved:
            session.task = new_ref
        if moved:
            month.save()
    for quarter in Quarter.objects.all():
        listed = [kr for o in quarter.objectives for kr in o.key_results if ref in kr.tasks]
        for kr in listed:
            kr.tasks = [new_ref if r == ref else r for r in kr.tasks]
        if listed:
            quarter.save()
    return new_ref


def set_agent(ref: str, agent: str) -> str:
    rhythm = Rhythm.objects.get_or_none(key='rhythm')
    routine = next((r for r in rhythm.routines if r.key == ref), None) if rhythm else None
    if routine and Epic.objects.get_or_none(key=ref):
        raise ValueError(f'{ref!r} is both a routine and an epic')
    if routine:
        routine.agent = agent
        rhythm.save()
        return ref
    parts = ref.split('/')
    epic = Epic.objects.get(key=parts[0])
    sub = next((s for s in epic.subs if s.key == parts[1]), None) if len(parts) == 2 else None
    if len(parts) == 1 or sub:
        (sub or epic).agent = agent
    else:
        epic, _, task = _task_holder(ref)
        task.agent = agent
    epic.save()
    return ref


def rename_epic(ref: str, name: str) -> str:
    epic_key, _, sub_key = ref.partition('/')
    epic = Epic.objects.get(key=epic_key)
    if sub_key:
        sub = next((s for s in epic.subs if s.key == sub_key), None)
        if sub is None:
            raise KeyError(f'No sub-epic {ref!r}')
        sub.name = name
    else:
        epic.name = name
    epic.save()
    return ref
