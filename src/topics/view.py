from dataclasses import dataclass
from datetime import date
from pathlib import Path

from agenda.model import CalendarEntry
from core.web.templating import make_env
from planner.model import Task
from topics.model import Topic

HERE = Path(__file__).parent

_jinja = make_env(HERE)


@dataclass(frozen=True)
class Card:
    title: str
    status: str
    next_date: date | None


@dataclass(frozen=True)
class Group:
    name: str
    cards: list[Card]


@dataclass(frozen=True)
class Column:
    name: str
    groups: list[Group]


def _next_dates() -> dict[str, date]:
    today = date.today()
    upcoming: dict[str, date] = {}
    for entry in CalendarEntry.objects.all():
        if not entry.task_key or not entry.date:
            continue
        day = date.fromisoformat(entry.date)
        if day >= today and (entry.task_key not in upcoming or day < upcoming[entry.task_key]):
            upcoming[entry.task_key] = day
    return upcoming


def _card(item: Topic.Item, tasks: dict[str, Task], next_dates: dict[str, date]) -> Card:
    task = tasks.get(item.task)
    if task is None:
        return Card(title=item.title, status='idea', next_date=None)
    return Card(title=item.title, status=task.status, next_date=next_dates.get(task.key) if task.status != 'done' else None)


def render(services) -> str:
    tasks = {task.key: task for task in Task.objects.all()}
    next_dates = _next_dates()
    columns = [
        Column(
            name=topic.name,
            groups=[Group(name=group.name, cards=[_card(item, tasks, next_dates) for item in group.items]) for group in topic.groups],
        )
        for topic in sorted(Topic.objects.all(), key=lambda topic: topic.order)
    ]
    return _jinja.get_template('topics.html').render(columns=columns, today=date.today())
