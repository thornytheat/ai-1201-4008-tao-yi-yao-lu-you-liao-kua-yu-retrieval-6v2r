from dataclasses import dataclass
from ..domain import InputError, integer, number, string_set, wording
from ..glaze_notation.naming import side_matchers, whole_matches
from .contracts import Instruction, identifier, integral


@dataclass(frozen=True)
class FiringSlip:
    tile: str
    batch: str
    clay: frozenset[str]
    appearance: str
    tested: int

    @classmethod
    def after_inspection(cls, glaze):
        chip = identifier(glaze, 'tile_ref')
        lot = identifier(glaze, 'lot')
        base = string_set(glaze.recipe_data.get('clay_bodies',[]), 'tested clay bodies')
        finish = identifier(glaze, 'finish')
        date = integral(glaze, 'trial_at',0,largest=2**52)
        if not (chip and lot and base and finish):
            raise InputError('unfinished glaze trial record')
        return cls(chip,lot,base,finish,date)


def _trial_constraints(query):
    brief = query.firing_brief
    return (wording(brief.get('clay', ''), 'clay body', 80),
            wording(brief.get('finish', ''), 'finish', 80),
            integer(brief.get('max_trial_age', 2592000), 'maximum trial age', 1))


def _trial_mix(query, record, clay, finish, age):
    """Validate one archived card against the trial brief.

    Returns ``(mix, None)`` for a usable tested tile or ``(None, reason)``.
    """
    try:
        tile = FiringSlip.after_inspection(record)
    except InputError:
        return None, 'trial-card-incomplete'
    if (clay and clay not in tile.clay) or (finish and tile.appearance != finish):
        return None, 'incompatible-test-tile'
    if not 0 <= query.at - tile.tested <= age:
        return None, 'trial-outside-age-window'
    safe = record.recipe_data.get('range')
    requested_heat = query.firing_brief.get('range')
    slack = None
    if safe is not None and requested_heat is not None:
        if safe[0] > requested_heat[0] or safe[1] < requested_heat[1]:
            return None, 'trial-cannot-cover-target-range'
        slack = min(requested_heat[0] - safe[0], safe[1] - requested_heat[1])
    mix = {'id': record.key, 'tile': tile.tile, 'batch': tile.batch, 'finish': tile.appearance,
           'thermal_headroom': slack, 'firing_range': record.recipe_data.get('range'),
           'trial_at': tile.tested}
    return mix, None


def _issue_plain(query, selection):
    clay, finish, age = _trial_constraints(query)
    mixes = []
    failures = []
    for hit in selection.accepted_glazes:
        mix, reason = _trial_mix(query, hit.record, clay, finish, age)
        if reason is not None:
            failures.append(reason)
        else:
            mixes.append(mix)
    if not mixes:
        return Instruction.manual('fire-a-new-test-tile', blocks=sorted(set(failures)))
    return Instruction('substitute-tested-glaze', tuple(mixes), ('compare-dry-and-fired-color',),
                       details={'checked_clay': clay, 'unusable_trials': len(failures)})


def _ranked_pool(selection):
    """Accepted picks plus the ranked tail beyond the response quota."""
    pool = []
    seen = set()
    for hit in (*selection.accepted_glazes, *selection.backups):
        if hit.record.key in seen:
            continue
        seen.add(hit.record.key)
        pool.append(hit)
    return pool


def _evaluate_reading(query, pool, predicate, constraints):
    clay, finish, age = constraints
    pairs = []
    failures = []
    for hit in pool:
        if not predicate(hit.record):
            continue
        mix, reason = _trial_mix(query, hit.record, clay, finish, age)
        if reason is None:
            pairs.append((hit, mix))
        else:
            failures.append(reason)
    return pairs, failures


def _cover_sides(pairs, matchers, limit):
    """Select qualified tiles while guaranteeing every slash side is represented.

    When all qualified pairs fit the quota they are all returned, so an
    adequately sized online response brings back every side's trial chips.
    """
    if limit <= 0:
        return []
    if len(pairs) <= limit:
        return [mix for _, mix in pairs]
    reserved = set()
    for matcher in matchers:
        representative = next(((hit, mix) for hit, mix in pairs
                                if mix['id'] not in reserved and matcher(hit.record)), None)
        if representative is not None:
            reserved.add(representative[1]['id'])
        if len(reserved) >= limit:
            break
    mixes = [mix for _, mix in pairs if mix['id'] in reserved]
    for _, mix in pairs:
        if len(mixes) >= limit:
            break
        if mix['id'] not in reserved:
            reserved.add(mix['id'])
            mixes.append(mix)
    return mixes[:limit]


def _reading_row(mix):
    return {'id': mix['id'], 'tile': mix['tile'], 'batch': mix['batch'], 'finish': mix['finish']}


def _issue_slash(query, selection, groups):
    constraints = _trial_constraints(query)
    limit = query.limit
    pool = _ranked_pool(selection)
    policy = query.firing_brief.get('_slash_conflict_policy', 'manual-review')

    whole_groups = [group for group in groups if group.get('mode') == 'whole']
    either_groups = [group for group in groups if group.get('mode') == 'either']
    open_groups = [group for group in groups if group.get('mode') not in ('whole', 'either')]

    failures = []
    chosen = []
    details = {}

    def add_mixes(mixes):
        for mix in mixes:
            if mix['id'] not in {item['id'] for item in chosen}:
                chosen.append(mix)

    # Explicit whole-name marking: only the archived joined name may be signed.
    # Retrieval already scoped the corpus; the predicate is the receipt guard.
    if whole_groups:
        predicates = [lambda record, group=group: whole_matches(record.label, group['text'])
                      for group in whole_groups]
        pairs, failed = _evaluate_reading(
            query, pool, lambda record: any(predicate(record) for predicate in predicates), constraints)
        failures.extend(failed)
        add_mixes([mix for _, mix in pairs[:limit]])
        details['slash_reading'] = 'whole'
        details['whole_name_groups'] = [group['text'] for group in whole_groups]

    # Explicit 任选: cover every side that has a qualified trial tile.
    if either_groups:
        matchers = [matcher for group in either_groups for matcher in side_matchers(group)]
        pairs, failed = _evaluate_reading(
            query, pool, lambda record: any(matcher(record) for matcher in matchers), constraints)
        failures.extend(failed)
        add_mixes(_cover_sides(pairs, matchers, max(0, limit - len(chosen))))
        details['slash_reading'] = 'either'
        details['slash_sides'] = [part for group in either_groups for part in group['parts']]

    # Unmarked notation: compare the whole-name and either-side readings.
    if open_groups:
        whole_predicates = [lambda record, group=group: whole_matches(record.label, group['text'])
                            for group in open_groups]
        side_matchers_all = [matcher for group in open_groups for matcher in side_matchers(group)]
        whole_pairs, whole_failed = _evaluate_reading(
            query, pool, lambda record: any(p(record) for p in whole_predicates), constraints)
        either_pairs, either_failed = _evaluate_reading(
            query, pool, lambda record: any(m(record) for m in side_matchers_all), constraints)
        failures.extend(whole_failed + either_failed)

        whole_all = [mix for _, mix in whole_pairs]
        either_all = [mix for _, mix in either_pairs]
        either_covered = _cover_sides(either_pairs, side_matchers_all, limit)
        whole_tiles = {mix['tile'] for mix in whole_all}
        either_tiles = {mix['tile'] for mix in either_all}
        readings = {
            'whole_name': [_reading_row(mix) for mix in whole_all],
            'either_sides': [_reading_row(mix) for mix in either_all],
            'tile_sets': {'whole': sorted(whole_tiles), 'either': sorted(either_tiles)},
        }
        divergent = bool(whole_all and either_all and whole_tiles != either_tiles)

        if divergent and policy == 'manual-review':
            return Instruction.manual(
                'ambiguous-slash-reading',
                blocks=sorted(set(failures)) or ['slash-reading-conflict'],
                conflict_policy=policy, readings=readings)
        if divergent and policy == 'prefer-whole':
            open_mixes = whole_all[:limit]
            details['slash_reading'] = 'open:prefer-whole'
        elif divergent and policy == 'prefer-either':
            open_mixes = either_covered
            details['slash_reading'] = 'open:prefer-either'
        elif whole_all and not either_all:
            open_mixes = whole_all[:limit]
            details['slash_reading'] = 'open:whole-only'
        elif either_all and not whole_all:
            open_mixes = either_covered
            details['slash_reading'] = 'open:either-only'
        elif whole_all and either_all:
            # The two readings land on the same physical trial chips.
            open_mixes = whole_all[:limit]
            details['slash_reading'] = 'open:converged'
        else:
            return Instruction.manual('fire-a-new-test-tile', blocks=sorted(set(failures)))
        add_mixes(open_mixes)
        details['name_readings'] = readings
        details['conflict_policy'] = policy

    chosen = chosen[:limit]
    clay, _, _ = constraints
    if not chosen:
        return Instruction.manual('fire-a-new-test-tile', blocks=sorted(set(failures)))
    details.update({'checked_clay': clay, 'unusable_trials': len(failures)})
    return Instruction('substitute-tested-glaze', tuple(chosen),
                       ('compare-dry-and-fired-color',), details=details)


def issue(query, selection):
    groups = query.firing_brief.get('_slash_names', ())
    if not groups:
        return _issue_plain(query, selection)
    return _issue_slash(query, selection, groups)


def checks_for(instruction):
    groups = {}
    seasons = []
    for trial in instruction.items:
        groups.setdefault(trial['finish'],set()).add(trial['batch'])
        seasons.append(trial['trial_at'])
    by_finish = {finish:sorted(lots) for finish,lots in groups.items()}
    newest = max(seasons,default=None)
    earliest = min(seasons,default=None)
    return {'accepted_lots':by_finish,'newest_trial':newest,'oldest_trial':earliest,
            'test_span':newest-earliest if seasons else 0}




def ops_check(brief, items):
    wanted = brief.get('range')
    stable = []
    for tested in items:
        heat = tested['firing_range']
        common = None
        if heat:
            common = heat if not wanted else [max(heat[0],wanted[0]),min(heat[1],wanted[1])]
        stable.append({'sample_chip':tested['tile'],'firing_interval':common,'shelf_appearance':tested['finish'],
                       'tested_batch':tested['batch']})
    return {'sample_slips':stable,'clay_body_to_verify':brief.get('clay',''),
            'chips_required_per_formula':brief.get('sample_count',1)}
