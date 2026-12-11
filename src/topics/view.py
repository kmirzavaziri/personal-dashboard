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


def _card(item: Topic.Item, tasks: dict[str, Task], next_dates: dict[str, date]) -> Card | None:
    task = tasks.get(item.task)
    if task is None:
        return Card(title=item.title, status='idea', next_date=None)
    if task.status == 'done':
        return None
    return Card(title=item.title, status=task.status, next_date=next_dates.get(task.key))


def _group(group: Topic.Group, tasks: dict[str, Task], next_dates: dict[str, date]) -> Group | None:
    cards = [card for card in (_card(item, tasks, next_dates) for item in group.items) if card is not None]
    return Group(name=group.name, cards=cards) if cards else None


def _column(topic: Topic, tasks: dict[str, Task], next_dates: dict[str, date]) -> Column | None:
    groups = [group for group in (_group(group, tasks, next_dates) for group in topic.groups) if group is not None]
    return Column(name=topic.name, groups=groups) if groups else None


def render(services) -> str:
    tasks = {task.key: task for task in Task.objects.all()}
    next_dates = _next_dates()
    topics = sorted(Topic.objects.all(), key=lambda topic: topic.order)
    columns = [column for column in (_column(topic, tasks, next_dates) for topic in topics) if column is not None]
    return _jinja.get_template('topics.html').render(columns=columns, today=date.today())
