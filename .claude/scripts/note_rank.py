"""Bounded exact literal-link rank signal over already scoped lexical matches.

Never adds a candidate, reads a target, crawls, or resolves a basename. Link
support is navigation evidence only; it does not verify a note's claims.
"""
from pathlib import PurePosixPath
import re
import math
from literal_terms import term_root, literal_words

POLICY = 'literal-paragraph-title-rrf-v4'
SEEDS = 5
MAX_LINKS = 32
RANK_CONSTANT = 60
# SHA-group diversity guard for the ranking head. At most this many
# byte-identical (same sha256) candidates are admitted into the first
# DIVERSITY_WINDOW slots, so a crowd of identical copies cannot push every
# distinct content group out of the seed window or the ranked head. The raw
# candidate pool is never reduced; excess copies only wait behind the window
# in their original relative order.
DIVERSITY_WINDOW = SEEDS
MAX_PER_SHA_IN_WINDOW = 2
COMMON_TERM_MIN_SOURCES = 10
COMMON_TERM_RATIO = 0.8


def window_for_limit(limit: int, cap: int = MAX_PER_SHA_IN_WINDOW,
                     base: int = DIVERSITY_WINDOW, seeds: int = SEEDS) -> int:
    """Diversity head width coupled to the consumer's result limit.

    Base headroom beyond one saturated SHA group (base - cap) scales with the
    limit/SEEDS ratio, so a larger limit keeps proportionally more headroom
    for distinct content groups. Never narrows below `base`; scores, limits
    and the pool itself are untouched, only reorder headroom grows.
    """
    limit = int(limit)
    if limit < 1:
        raise ValueError('limit must be >= 1')
    scale = max(1, math.ceil(limit / seeds))
    return max(int(base), int(cap) + (int(base) - int(cap)) * scale)


def group_recall_at_k(pool: list[dict], ordered: list[dict], k: int,
                      relevant: set[str] | None = None) -> float:
    """Synthetic pre-grouping recall: fraction of distinct sha256 groups (or
    of `relevant` SHAs when given) represented in the first `k` slots of
    `ordered`. Pure in-memory diagnostic for the copy-crowd/limit
    interaction; it never mutates, drops, or scores candidates.
    """
    groups = list(dict.fromkeys(item['sha256'] for item in pool))
    targets = groups if relevant is None else [sha for sha in groups if sha in relevant]
    if not targets:
        return 1.0
    seen = {item['sha256'] for item in ordered[:max(0, int(k))]}
    return sum(sha in seen for sha in targets) / len(targets)


def diversify(candidates: list[dict], width: int = DIVERSITY_WINDOW,
              cap: int = MAX_PER_SHA_IN_WINDOW, limit: int | None = None) -> list[dict]:
    """Stable SHA-group diversity reorder; never drops or duplicates anyone.

    The first `width` slots admit at most `cap` items per sha256. When the
    pool holds a second content group, at least one distinct item is pulled
    into the head (cap < width guarantees the reservation). Pools with a
    single content group, or with no group exceeding the cap inside the
    window, keep their exact original order. When `limit` is given, the head
    widens to window_for_limit(limit) so headroom tracks the consumer limit;
    the default (limit=None) keeps the exact historical behavior.
    """
    if limit is not None:
        width = max(width, window_for_limit(limit, cap=cap, base=width))
    head, tail, counts = [], [], {}
    for item in candidates:
        seen = counts.get(item['sha256'], 0)
        if len(head) < width and seen < cap:
            head.append(item)
            counts[item['sha256']] = seen + 1
        else:
            tail.append(item)
    return head + tail


def _title_words(body: str, normalize) -> set[str]:
    front = re.match(r'\A---\s*\n(.*?)\n---(?:\s*\n|\Z)', body, re.S)
    title = re.search(r'^title:\s*(.+)$', front[1], re.M) if front else None
    heading = re.search(r'^#\s+(.+)$', body, re.M)
    label = (title[1] if title else '') + ' ' + (heading[1] if heading else '')
    return set(re.findall(r'\w+', normalize(label)))


def features(body: str) -> dict:
    import memory_search as ms
    content = re.sub(r'\A---\s*\n.*?\n---(?:\s*\n|\Z)', '', body, flags=re.S)
    return {'title': sorted(term_root(word) for word in _title_words(body, ms.normalize)),
            'paragraphs': [sorted(literal_words(block, ms.normalize)) for block in re.split(r'\n\s*\n', content)]}


def rank(candidates: list[dict], bodies: dict[str, str], query: str = '',
         limit: int | None = None) -> list[dict]:
    import memory_search as ms
    words = {term_root(word) for word in ms.query_terms(query, sentence=True)}
    lookup = {item['path']: item for item in candidates}
    cached = getattr(bodies, 'rank_features', {})
    features_by_path = {item['path']: cached.get(item['path']) or features(bodies[item['path']]) for item in candidates}
    titles = {path: set(data['title']) for path, data in features_by_path.items()}
    # A shared project/directory identity is not task relevance. Count each
    # byte-identical source once; path aliases cannot manufacture ubiquity.
    identities = {}
    for item in candidates:
        identity = titles[item['path']] | literal_words(item['path'], ms.normalize)
        if item['sha256'] in identities:
            identities[item['sha256']] &= identity
        else:
            identities[item['sha256']] = identity
    common = set()
    if len(identities) >= COMMON_TERM_MIN_SOURCES:
        common = {word for word in words if
            sum(word in identity for identity in identities.values()) / len(identities)
            >= COMMON_TERM_RATIO}
    navigation_words = words - common
    support = {}
    # Original lexical ranks feed the unchanged fusion formula below.
    lexical_rank_by_path = {item['path']: rank for rank, item in enumerate(candidates, 1)}
    # Seed parents come from a SHA-diversified head of the lexical order: at
    # most MAX_PER_SHA_IN_WINDOW byte-identical copies, so a distinct content
    # group keeps at least one seed slot when the pool holds one. Identical
    # bodies carry identical links, so a delayed copy loses no signal.
    for parent in diversify(candidates, limit=limit)[:SEEDS]:
        parent_rank = lexical_rank_by_path[parent['path']]
        literal = list(dict.fromkeys(re.findall(r'\[\[([^\[\]\n]+)\]\]', bodies[parent['path']])))[:MAX_LINKS]
        for link in literal:
            if len(link) > 4096:
                continue
            target = link.split('|', 1)[0].split('#', 1)[0].strip()
            path = PurePosixPath(target)
            if (not target or path.is_absolute() or '\\' in target or ':' in target
                    or any(part in {'.', '..'} for part in target.split('/'))):
                continue
            if path.suffix and path.suffix != '.md':
                continue
            target = target if path.suffix else target + '.md'
            matches = {target, str(PurePosixPath(parent['path']).parent / target)} & lookup.keys()
            if len(matches) != 1:
                continue
            destination = matches.pop()
            if destination == parent['path']:
                continue
            # Navigation support needs a literal query term in the target's
            # authored title or first heading. General link popularity is not
            # relevance evidence. No stemming, synonyms, or labels are added.
            matched = navigation_words & titles[destination]
            if not matched:
                continue
            # One strongest parent signal, not a popularity vote from many
            # duplicated links. Seed order follows the original lexical rank;
            # diversification only decides which heads are eligible parents.
            support.setdefault(destination, {'parent_path': parent['path'],
                'parent_sha256': parent['sha256'], 'parent_lexical_rank': parent_rank,
                'literal_link': '[[' + link + ']]', 'matched_title_terms': sorted(matched), 'claim_verified': False})
    # Rarity is counted once per byte-identical source. Rank concentrated body
    # evidence before navigation; a popular link cannot create task relevance.
    paragraph_lengths = {path: [len(words) for words in data['paragraphs']] for path,data in features_by_path.items()}
    paragraph_terms = {path: [navigation_words.intersection(words) for words in data['paragraphs']] for path,data in features_by_path.items()}
    source_terms = {}
    for item in candidates:
        source_terms.setdefault(item['sha256'], set()).update(set().union(*paragraph_terms[item['path']]))
    weights = {word: math.log(1 + len(source_terms) / (1 + sum(word in terms for terms in source_terms.values())))
               for word in navigation_words}
    results = []
    for lexical_rank, item in enumerate(candidates, 1):
        evidence = support.get(item['path'])
        score = 1 / (RANK_CONSTANT + lexical_rank)
        if evidence:
            score += 1 / (RANK_CONSTANT + evidence['parent_lexical_rank'])
        coverage = max((sum(weights[word] for word in navigation_words & terms)
                        * min(1.0, math.sqrt(80 / max(1, length)))
                        for terms,length in zip(paragraph_terms[item['path']],paragraph_lengths[item['path']])), default=0)
        title_coverage = sum(weights[word] for word in navigation_words & titles[item['path']])
        relevance = coverage + .75 * title_coverage
        numbers = {word for word in navigation_words if word.isdecimal()}
        if numbers and not any(numbers & terms for terms in paragraph_terms[item['path']]):
            relevance *= .25
        results.append({**item, 'rank_signals': {'lexical_rank': lexical_rank,
            'literal_link_support': evidence, 'fusion_score': score,
            'literal_relevance': relevance, 'body_coverage': coverage, 'title_coverage': title_coverage,
            'common_identity_terms_ignored': sorted(common)}})
    # The relevance/fusion sort is unchanged; a final stable diversity pass
    # then keeps a distinct content group inside the ranked head without
    # dropping any candidate.
    ranked = sorted(results, key=lambda item: (-item['rank_signals']['literal_relevance'],
                                                -item['rank_signals']['fusion_score'],
                                                item['rank_signals']['lexical_rank'], item['path']))
    return diversify(ranked, limit=limit)
