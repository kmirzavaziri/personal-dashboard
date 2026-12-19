"""Life · Work · Growth: epics hold tasks, sessions put tasks on days, routines repeat, quarters set targets.

Only sessions and routine days are ticked by hand; every other "done" is worked out from them.
"""
import re
from datetime import date, timedelta
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from pkg.model.base import Model

Area = Literal['life', 'work', 'growth']
Lane = Literal['focus', 'side']
AREAS: tuple[Area, ...] = ('life', 'work', 'growth')
AREA_LABELS = {'life': 'Life', 'work': 'Work', 'growth': 'Growth'}
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
Weekday = Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


TITLE_MAX_LENGTH = 42


class Task(_Strict):
    id: str
    title: str = Field(max_length=TITLE_MAX_LENGTH)
    estimate: float = 0  # hours; 0 means progress counts sessions instead
    notes: str = ''
    next: bool = False  # picked to do soon, outside the quarter's key results
    archived: bool = False  # finished before the plan existed, so it has no sessions
    agent: str = ''


class SubEpic(_Strict):
    key: str
    name: str
    agent: str = ''
    tasks: list[Task] = []


class Epic(Model):
    SUBDIR: ClassVar[str] = 'plan/epics'

    key: str
    area: Area
    name: str
    status: Literal['active', 'backlog'] = 'active'
    order: int = 0
    agent: str = ''
    tasks: list[Task] = []
    subs: list[SubEpic] = []


class Session(_Strict):
    id: str
    task: str  # task ref: 'epic/task' or 'epic/sub/task'
    date: date
    slot: str = ''  # '20-21', '9:30-11'
    lane: Lane = 'focus'
    tolerates: list[str] = []
    done: bool = False


class SessionMonth(Model):
    """All sessions of one month, in one file (key: '2026-12')."""
    SUBDIR: ClassVar[str] = 'plan/sessions'

    key: str
    sessions: list[Session] = []


class RoutineMove(_Strict):
    date: date
    by: str

    @field_validator('by')
    @classmethod
    def _valid_shift(cls, by: str) -> str:
        shift_minutes(by)
        return by


class Routine(_Strict):
    key: str
    area: Area
    title: str
    days: list[Weekday]
    slot: str = ''
    tolerates: list[str] = []
    moves: list[RoutineMove] = []
    agent: str = ''
    done: list[date] = []
    skipped: list[date] = []

    def state_on(self, day: date) -> str:
        return 'done' if day in self.done else 'skipped' if day in self.skipped else 'open'

    def slots_on(self, day: date) -> list[str]:
        regular = [self.slot] if DAYS[day.weekday()] in self.days and all(m.date != day for m in self.moves) else []
        return regular + [slot for move in self.moves for target, slot in [shifted(move.date, self.slot, move.by)]
                          if target == day]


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


class Claim(_Strict):
    name: str
    week: dict[str, list[str]]
    dates: str = ''

    @field_validator('dates', mode='before')
    @classmethod
    def _valid_dates(cls, dates: str | date) -> str:
        if dates:
            date_range(str(dates))
        return str(dates or '')

    def covers(self, day: date) -> bool:
        first, last = date_range(self.dates)
        return first <= day <= last

    @field_validator('week')
    @classmethod
    def _known_days(cls, week: dict[str, list[str]]) -> dict[str, list[str]]:
        for key in week:
            weekdays(key)
        return week

    def spans(self, weekday: str) -> list[tuple[int, int]]:
        return [span for key, slots in self.week.items() if weekday in weekdays(key)
                for span in map(slot_span, slots) if span]


class DayLayout(_Strict):
    dates: str
    like: Weekday
    note: str = ''

    @field_validator('dates', mode='before')
    @classmethod
    def _valid_range(cls, dates: str | date) -> str:
        date_range(str(dates))
        return str(dates)

    def covers(self, day: date) -> bool:
        first, last = date_range(self.dates)
        return first <= day <= last


class Schedule(Model):
    SUBDIR: ClassVar[str] = 'plan/schedule'

    key: str = 'schedule'
    claims: list[Claim] = []
    days: list[DayLayout] = []
    offscreen: list[str] = []

    def layout(self, day: date) -> Weekday:
        override = next((d for d in self.days if d.covers(day)), None)
        return override.like if override else DAYS[day.weekday()]

    def claimed(self, day: date) -> list[tuple[str, tuple[int, int]]]:
        weekday = self.layout(day)
        return [(claim.name, span) for claim in self.active_claims(day) for span in claim.spans(weekday)]

    def visible(self, day: date) -> tuple[int, int]:
        hidden = [span for name, span in self.claimed(day) if name in self.offscreen]
        start = max((end for begin, end in hidden if begin == 0), default=0)
        end = min((begin for begin, finish in hidden if finish == 1440), default=1440)
        return start, end

    def active_claims(self, day: date) -> list[Claim]:
        dated = {claim.name for claim in self.claims if claim.dates and claim.covers(day)}
        return [claim for claim in self.claims
                if (claim.covers(day) if claim.dates else claim.name not in dated)]


def weekdays(key: str) -> tuple[str, ...]:
    first, _, last = key.partition('-')
    if first not in DAYS or (last and last not in DAYS):
        raise ValueError(f'{key!r} is not a weekday or a range like mon-fri')
    return DAYS[DAYS.index(first):DAYS.index(last or first) + 1]


def date_range(dates: str) -> tuple[date, date]:
    first, _, last = dates.partition('..')
    return date.fromisoformat(first), date.fromisoformat(last or first)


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


def shift_minutes(by: str) -> int:
    match = re.fullmatch(r'([+-])(\d+)([hm])', by.strip())
    if not match:
        raise ValueError(f'{by!r} is not a shift like +24h, -2h or +30m')
    sign, amount, unit = match.groups()
    return (1 if sign == '+' else -1) * int(amount) * (60 if unit == 'h' else 1)


def shifted(day: date, slot: str, by: str) -> tuple[date, str]:
    delta = shift_minutes(by)
    span = slot_span(slot)
    if span is None:
        return day + timedelta(days=round(delta / 1440)), slot
    start = span[0] + delta
    moved = day + timedelta(days=start // 1440)
    start %= 1440
    return moved, f'{clock(start)}-{clock(start + span[1] - span[0])}'


def clock(minutes: int) -> str:
    return f'{minutes // 60}:{minutes % 60:02d}'.removesuffix(':00')


def slot_span(slot: str) -> tuple[int, int] | None:
    if not slot or '-' not in slot:
        return None
    def minutes(part: str) -> int:
        h, _, m = part.strip().partition(':')
        return int(h) * 60 + int(m or 0)
    start, end = slot.split('-', 1)
    return minutes(start), minutes(end)


def hours(slot: str) -> float:
    span = slot_span(slot)
    return max(0, span[1] - span[0]) / 60 if span else 0.0
