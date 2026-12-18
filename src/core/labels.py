# The one categorical palette: 11 hues, none of them blue, so the accent stays unique.
# The colours themselves are theme tokens (--c-<name>), with a shade per light/dark mode.
PALETTE_NAMES = ('coral', 'violet', 'green', 'pink', 'amber', 'teal', 'plum', 'olive', 'sand', 'red', 'stone')
PALETTE = tuple(f'var(--c-{name})' for name in PALETTE_NAMES)

UNLABELED = 'General'

_RESERVED = {
    UNLABELED: 'var(--faint)',
    'Routine': 'var(--c-teal)',
}


def colors_for(labels) -> dict[str, str]:
    ordered = sorted(label for label in labels if label not in _RESERVED)
    colors = {label: PALETTE[index % len(PALETTE)] for index, label in enumerate(ordered)}
    colors.update(_RESERVED)
    return colors


def label_colors(items) -> dict[str, str]:
    return colors_for({label for item in items for label in item.labels})
