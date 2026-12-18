from dataclasses import dataclass
from datetime import date

from plan.model import Schedule, slot_span

Span = tuple[int, int]


@dataclass(frozen=True)
class Issue:
    label: str
    detail: str


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    slot: str
    owners: frozenset[str]

    @property
    def span(self) -> Span | None:
        return slot_span(self.slot)


def check_day(schedule: Schedule | None, day: date, entries: list[Entry]) -> dict[str, list[Issue]]:
    claimed = schedule.claimed(day) if schedule else []
    found = {entry.key: _placement(entry, claimed) + _overlaps(entry, entries) for entry in entries}
    return {key: issues for key, issues in found.items() if issues}


def _placement(entry: Entry, claimed: list[tuple[str, Span]]) -> list[Issue]:
    span = entry.span
    if span is None:
        return [Issue('No time', 'No time set')]
    intruded: dict[tuple[str, ...], list[Span]] = {}
    for piece in _pieces(span, [part for _, part in claimed]):
        claimants = tuple(dict.fromkeys(name for name, part in claimed if _contains(part, piece)))
        if claimants and not set(claimants) & entry.owners:
            intruded.setdefault(claimants, []).append(piece)
    return [Issue(' · '.join(name.capitalize() for name in names),
                  f'In {" or ".join(names)} time ({", ".join(_label(piece) for piece in _merged(pieces))})')
            for names, pieces in intruded.items()]


def _overlaps(entry: Entry, entries: list[Entry]) -> list[Issue]:
    span = entry.span
    if span is None:
        return []
    return [Issue('Overlap', f'Overlaps {other.title} ({other.slot})')
            for other in entries if other.key != entry.key and other.span and _intersect(span, other.span)]


def _pieces(span: Span, parts: list[Span]) -> list[Span]:
    cuts = sorted({span[0], span[1], *(edge for part in parts for edge in part if span[0] < edge < span[1])})
    return list(zip(cuts, cuts[1:]))


def _merged(pieces: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for piece in pieces:
        if merged and merged[-1][1] == piece[0]:
            merged[-1] = (merged[-1][0], piece[1])
        else:
            merged.append(piece)
    return merged


def _contains(part: Span, piece: Span) -> bool:
    return part[0] <= piece[0] and piece[1] <= part[1]


def _intersect(a: Span, b: Span) -> bool:
    return max(a[0], b[0]) < min(a[1], b[1])


def _label(part: Span) -> str:
    return '–'.join(f'{m // 60}:{m % 60:02d}'.removesuffix(':00') for m in part)
