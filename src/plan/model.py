"""Life · Work · Growth: epics hold tasks, sessions put tasks on days, routines repeat, quarters set targets.

Only sessions and routine days are ticked by hand; every other "done" is worked out from them.
"""
from datetime import date
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from pkg.model.base import Model

Area = Literal['life', 'work', 'growth']
Lane = Literal['focus', 'side']
AREAS: tuple[Area, ...] = ('life', 'work', 'growth')
AREA_LABELS = {'life': 'Life', 'work': 'Work', 'growth': 'Growth'}
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Task(_Strict):
    id: str
    title: str
    estimate: float = 0  # hours; 0 means progress counts sessions instead
    notes: str = ''
    next: bool = False  # picked to do soon, outside the quarter's key results
    archived: bool = False  # finished before the plan existed, so it has no sessions


class SubEpic(_Strict):
    key: str
    name: str
    tasks: list[Task] = []


class Epic(Model):
    SUBDIR: ClassVar[str] = 'plan/epics'

    key: str
    area: Area
    name: str
    status: Literal['active', 'backlog'] = 'active'
    order: int = 0
    tasks: list[Task] = []
    subs: list[SubEpic] = []


class Session(_Strict):
    id: str
    task: str  # task ref: 'epic/task' or 'epic/sub/task'
    date: date
    slot: str = ''  # '20-21', '9:30-11'
    lane: Lane = 'focus'
    done: bool = False


class SessionMonth(Model):
    """All sessions of one month, in one file (key: '2026-12')."""
    SUBDIR: ClassVar[str] = 'plan/sessions'

    key: str
    sessions: list[Session] = []


class Routine(_Strict):
    key: str
    area: Area
    title: str
    days: list[Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']]
    slot: str = ''
    done: list[date] = []


class Milestone(_Strict):
    title: str
    date: date
    area: Area = 'life'


class Rhythm(Model):
    """Routines and milestones (key: 'rhythm')."""
    SUBDIR: ClassVar[str] = 'plan/rhythm'

    key: str = 'rhythm'
    routines: list[Routine] = []
    milestones: list[Milestone] = []


class KeyResult(_Strict):
    """A quarter target: an explicit list of tasks; done when every one of them is done."""
    key: str  # 'KR1'
    name: str
    tasks: list[str] = []  # task refs, from any epic or area; a task belongs to at most one key result
    deadline: date | None = None


class Objective(_Strict):
    key: str  # 'O1'
    name: str
    weight: int = 0
    key_results: list[KeyResult] = []


class Quarter(Model):
    SUBDIR: ClassVar[str] = 'plan/quarters'

    key: str
    name: str
    start: date
    end: date
    objectives: list[Objective] = []


def hours(slot: str) -> float:
    """'20-21' -> 1.0, '9:30-11' -> 1.5; empty -> 0."""
    if not slot or '-' not in slot:
        return 0.0
    def minutes(part: str) -> int:
        h, _, m = part.strip().partition(':')
        return int(h) * 60 + int(m or 0)
    start, end = slot.split('-', 1)
    return max(0, minutes(end) - minutes(start)) / 60
