"""Slash-joined glaze notation, e.g. ``灰蓝/Celadon``.

A slash name carries two competing readings:

* ``whole`` -- the joined string is one archived glaze name (the legacy
  "整名" card).  Records reached only by splitting the slash must never enter
  the receipt.
* ``either`` -- the slash separates alternative names ("任选"); every side
  that owns a qualified trial tile must be represented when the quota allows.
* ``open`` -- the order does not state a reading.  The receipt planner compares
  the two readings and either applies the configured conflict policy or defers
  the slip to manual review.

The reading is fixed by an explicit marker in the query text (``任选`` /
``整名`` / ``either`` / ``whole`` ...), by the structured context, or by
quoting the whole name.  All matching is normalization based so full-width
slashes, case and surrounding whitespace do not change the interpretation.
"""

from dataclasses import dataclass, replace
import re
from unicodedata import normalize

from ..domain import InputError, wording

# A name atom: CJK runes (Extension A + main unified block) or latin/digits
# with the occasional dot/hyphen.
ATOM = r'[A-Za-z0-9㐀-鿿][A-Za-z0-9㐀-鿿.\-]*'
SLASH_RUN = re.compile(rf'{ATOM}(?:\s*[/／⁄]\s*{ATOM})+')
SLASH_SPLIT = re.compile(r'\s*[/／⁄]\s*')

EITHER_MARKERS = (
    '任选其一', '任选一种', '任选', '二选一', '任一', '任选一个',
    'either-or', 'either/or', 'either', 'any one', 'any-of', 'any',
)
WHOLE_MARKERS = (
    '整名引用', '整名', '全名', '全称', '完整名称', '完整名', '原名',
    'exact name', 'whole name', 'whole-name', 'exact-name', 'literal name',
    'literal', 'whole', 'exact',
)

CONTEXT_KEYS = (
    'slash_reading', 'name_reading', 'name_mode', 'slash_mode',
    'reading_mode', 'reading', 'notation', 'slash',
)
VALUE_ALIASES = {
    'either': 'either', 'any': 'either', 'any-one': 'either', 'any-side': 'either',
    'optional': 'either', 'alternative': 'either', 'alternatives': 'either',
    'alternate': 'either', 'or': 'either', 'split': 'either', 'union': 'either',
    'both': 'either', 'sides': 'either', 'multi': 'either', 'two-sides': 'either',
    '任选': 'either', '任选其一': 'either', '任选一种': 'either', '任选一个': 'either',
    '二选一': 'either', '任一': 'either', '两侧': 'either',
    'whole': 'whole', 'exact': 'whole', 'full': 'whole', 'literal': 'whole',
    'complete': 'whole', 'joined': 'whole', 'combined': 'whole', 'single': 'whole',
    'full-name': 'whole', 'fullname': 'whole', 'exact-name': 'whole',
    '整名': 'whole', '全名': 'whole', '全称': 'whole', '完整名': 'whole',
    '完整名称': 'whole', '合并名': 'whole', '原名': 'whole',
}
BOOL_CONTEXT_FLAGS = {
    'alternatives': 'either', 'alternative': 'either', 'either': 'either',
    'optional': 'either', 'any_of': 'either', 'split_sides': 'either',
    'whole_name': 'whole', 'exact_name': 'whole', 'whole': 'whole', 'joined_name': 'whole',
}

CONFLICT_POLICIES = ('manual-review', 'prefer-whole', 'prefer-either')

QUOTE_PAIRS = (
    ('"', '"'), ('“', '”'), ('「', '」'), ('『', '』'), ('‘', '’'), ("'", "'"),
)


@dataclass(frozen=True)
class SlashName:
    text: str
    parts: tuple[str, ...]
    start: int
    end: int
    mode: str = 'open'  # whole | either | open
    quoted: bool = False


def name_key(value):
    """Stable comparison key for glaze names (NFKC + casefold + no spaces)."""
    return ''.join(normalize('NFKC', str(value)).casefold().split())


def find_slash_names(text):
    found = []
    for match in SLASH_RUN.finditer(text):
        raw = match.group(0).strip()
        parts = tuple(part.strip() for part in SLASH_SPLIT.split(raw) if part.strip())
        if len(parts) < 2:
            continue
        found.append(SlashName(raw, parts, match.start(), match.end(),
                               quoted=_is_quoted(text, match.start(), match.end())))
    return tuple(found)


def _is_quoted(text, start, end):
    return any(start > 0 and end < len(text) and text[start - 1] == left and text[end] == right
               for left, right in QUOTE_PAIRS)


def _marker_hits(text):
    hits = []

    def add_chinese(word, mode):
        start = 0
        while True:
            index = text.find(word, start)
            if index < 0:
                break
            hits.append((index, index + len(word), mode, len(word)))
            start = index + len(word)

    for word in EITHER_MARKERS:
        if word.isascii():
            pattern = r'(?<![A-Za-z0-9])' + re.escape(word) + r'(?![A-Za-z0-9])'
            for match in re.finditer(pattern, text, re.IGNORECASE):
                hits.append((match.start(), match.end(), 'either', match.end() - match.start()))
        else:
            add_chinese(word, 'either')
    for word in WHOLE_MARKERS:
        if word.isascii():
            pattern = r'(?<![A-Za-z0-9])' + re.escape(word) + r'(?![A-Za-z0-9])'
            for match in re.finditer(pattern, text, re.IGNORECASE):
                hits.append((match.start(), match.end(), 'whole', match.end() - match.start()))
        else:
            add_chinese(word, 'whole')

    # Longest match wins when markers overlap (e.g. 任选其一 contains 任选).
    hits.sort(key=lambda item: (item[0], -item[3]))
    chosen = []
    for hit in hits:
        start, end, mode, _ = hit
        if any(start < old_end and old_start < end for old_start, old_end, _, _ in chosen):
            continue
        chosen.append(hit)
    modes = {hit[2] for hit in chosen}
    if len(modes) > 1:
        raise InputError('conflicting slash-name readings: 任选 and 整名 markers cannot coexist')
    mode = next(iter(modes), '')
    spans = tuple((start, end) for start, end, _, _ in chosen)
    return mode, spans


def context_reading(context):
    mode = ''
    for key in CONTEXT_KEYS:
        if key not in context or context[key] in ('', None):
            continue
        raw = context[key]
        if isinstance(raw, bool):
            mapped = 'either' if raw else ''
        elif isinstance(raw, str):
            mapped = VALUE_ALIASES.get(raw.strip().casefold())
            if mapped is None:
                raise InputError(f'{key}: unknown slash-name reading {raw!r}')
        else:
            raise InputError(f'{key}: expected a reading token')
        if mapped and mode and mapped != mode:
            raise InputError('conflicting slash-name readings from request context')
        if mapped:
            mode = mapped
    for key, wanted in BOOL_CONTEXT_FLAGS.items():
        if context.get(key) is True:
            if mode and mode != wanted:
                raise InputError('conflicting slash-name readings from request context')
            mode = wanted
    return mode


def resolve_notation(text, context):
    """Return ``(groups, marker_spans, forced_mode)`` for one request."""
    text_mode, marker_spans = _marker_hits(text)
    ctx_mode = context_reading(context or {})
    modes = {mode for mode in (text_mode, ctx_mode) if mode}
    if len(modes) > 1:
        raise InputError('conflicting slash-name readings between text and context')
    forced = next(iter(modes), '')
    groups = tuple(
        replace(group, mode=forced or ('whole' if group.quoted else 'open'))
        for group in find_slash_names(text)
    )
    return groups, marker_spans, forced


def term_is_marked(span, marker_spans):
    start, end = span
    return any(start < marker_end and marker_start < end for marker_start, marker_end in marker_spans)


def whole_matches(label, group_text):
    return name_key(label) == name_key(group_text)


def side_matches(label, part):
    return name_key(label) == name_key(part)


def side_matchers(group):
    """Ordered predicates, one per slash side, for coverage selection."""
    parts = group['parts'] if isinstance(group, dict) else group.parts
    return tuple(lambda record, part=part: side_matches(record.label, part)
                 for part in parts)


def conflict_policy(frame):
    data = getattr(frame, 'data', None)
    config = data.get('config', {}) if isinstance(data, dict) else {}
    section = config.get('slash_reading', {}) if isinstance(config, dict) else {}
    if not isinstance(section, dict):
        raise InputError('slash_reading: expected configuration mapping')
    policy = section.get('conflict_policy', 'manual-review')
    policy = wording(policy, 'slash conflict policy', 32)
    if policy not in CONFLICT_POLICIES:
        raise InputError(f'slash_reading.conflict_policy must be one of {", ".join(CONFLICT_POLICIES)}')
    return policy
