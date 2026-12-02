"""Bounded source context with original offsets and explicit budget omission."""
from bisect import bisect_right
import re
import memory_search as ms
from literal_terms import term_root

try:
    import _sentence as _sentence_rule
except ImportError:  # pragma: no cover - script layout always ships the rule
    _sentence_rule = None


def _wanted_roots(query: str) -> set[str]:
    try:
        words = ms.query_terms(query, sentence=True)
    except Exception:
        return set()
    return {term_root(word) for word in words}


def _match_tier(body_terms, wanted: set[str]) -> str:
    terms = set(body_terms or ())
    if wanted and terms >= wanted:
        return 'full'
    if terms:
        return 'partial'
    return 'no-match'


def _align_start_to_word(body: str, first: int, anchor: int) -> int:
    """Advance a mid-word start to the next word boundary without passing anchor."""
    if first <= 0 or first >= len(body) or first >= anchor:
        return first
    if not (body[first - 1].isalnum() and body[first].isalnum()):
        return first
    space = body.find(' ', first, min(anchor, first + 60))
    if space != -1:
        return space + 1
    return first


def _fit_end_to_boundary(raw: str, budget: int, anchor_in_raw: int) -> int:
    """Shorten a budget slice to a sentence end, falling back to word boundary.

    Never exceeds the budget and never cuts before the query anchor. Additive
    helper: previously slices ended mid-sentence/mid-word at exactly budget.
    """
    budget = min(budget, len(raw))
    if budget <= 0:
        return 0
    cut = -1
    if _sentence_rule is not None and budget >= _sentence_rule.MIN_SENTENCE_CHARS:
        try:
            cut = _sentence_rule.sentence_cut(raw, budget)
        except Exception:
            cut = -1
    if cut is not None and cut > anchor_in_raw and cut <= budget:
        return cut
    if budget < len(raw) or len(raw) > anchor_in_raw + 1:
        space = raw.rfind(' ', max(anchor_in_raw + 1, 1), budget + 1)
        if space is not None and space > anchor_in_raw:
            return space
    # Avoid ending mid-word on a hard cut when the next char continues a word.
    if budget < len(raw) and raw[budget - 1].isalnum() and raw[budget].isalnum():
        space = raw.rfind(' ', max(anchor_in_raw + 1, 1), budget + 1)
        if space is not None and space > anchor_in_raw:
            return space
    return budget


_SENT_END_RE = re.compile(r'[.!?]+["\'\u201d\u2019)\]]*(?=\s|$)')
_SENT_START_RE = re.compile(r'[.!?]+["\'\u201d\u2019)\]]*\s+')


def _is_real_terminator(body: str, index: int) -> bool:
    """A sentence terminator is never a decimal point (`5.5` stays intact)."""
    if body[index] not in '.!?':
        return False
    if body[index] != '.' or _sentence_rule is None:
        return True
    try:
        return not _sentence_rule.is_decimal_point(body, index)
    except Exception:
        return True


def _is_sentence_start(body: str, pos: int) -> bool:
    """True when pos is a clean trim edge: body, line, or sentence start."""
    if pos <= 0:
        return True
    if pos >= len(body):
        return False
    if body[pos - 1] == '\n':
        return True
    index = pos - 1
    while index >= 0 and body[index] in ' \t\n"\'\u201d\u2019)\]]':
        index -= 1
    return index >= 0 and _is_real_terminator(body, index)


def _is_sentence_end(body: str, pos: int) -> bool:
    """True when pos is a clean trim edge: body, line, or sentence end."""
    if pos >= len(body):
        return True
    if pos <= 0:
        return False
    if body[pos - 1] == '\n':
        return True
    index = pos - 1
    while index >= 0 and body[index] in '"\'\u201d\u2019)\]]':
        index -= 1
    return index >= 0 and _is_real_terminator(body, index)


def _rewind_to_sentence_start(body: str, pos: int, bound: int) -> int:
    """Latest sentence/line start in [bound, pos]; bound when there is none.

    The edge never passes pos, so a match span starting at pos stays covered
    whenever bound keeps it feasible; trimming comes only from the border.
    """
    if pos <= bound:
        return bound
    if _is_sentence_start(body, pos):
        return pos
    best = bound
    for match in _SENT_START_RE.finditer(body, bound, pos):
        if not _is_real_terminator(body, match.start()):
            continue
        if match.end() > best:
            best = match.end()
    line = body.find('\n', bound, pos)
    while line != -1:
        if line + 1 > best:
            best = line + 1
        line = body.find('\n', line + 1, pos)
    return best


def _forward_to_sentence_end(body: str, pos: int, bound: int) -> int:
    """Earliest sentence/line end in [pos, bound]; bound when there is none."""
    if bound <= pos:
        return bound
    if _is_sentence_end(body, pos):
        return pos
    best = bound
    for match in _SENT_END_RE.finditer(body, pos, bound):
        if not _is_real_terminator(body, match.start()):
            continue
        if match.end() < best:
            best = match.end()
    line = body.find('\n', pos, bound)
    if line != -1 and line + 1 < best:
        best = line + 1
    return best


def window(body: str, query: str, max_chars: int = 3000, *, _passage: dict | None = None) -> dict:
    if type(max_chars) is not int or max_chars < 1:
        raise ValueError('positive-evidence-window-budget-required')
    lines = body.splitlines(keepends=True)
    minimum = 0
    if lines and lines[0].strip() == '---':
        minimum = next((i+1 for i in range(1, len(lines)) if lines[i].strip() == '---'), 0)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    body_start = starts[minimum]
    content = body[body_start:]
    # One selector returns provenance; do not rediscover matching text in YAML
    # titles or a different paragraph with identical bytes.
    passage = _passage if _passage is not None else ms.excerpt_details(content, query, sentence=True)
    if not passage['text'] or passage['offset'] is None:
        return {'text':'','start_line':None,'end_line':None,'truncated':True,
                'context_omitted':True,'evidence_sufficient':None,
                'notice':'No matching source passage.'}
    offset = body_start + passage['offset']
    hit = min(bisect_right(starts, offset)-1, len(lines)-1)
    start = hit
    while start > minimum and lines[start-1].strip():
        start -= 1
    end = hit + 1
    while end < len(lines) and lines[end].strip():
        end += 1
    # Small notes fit completely. For larger notes expand nearest paragraphs
    # in both directions until the budget, rather than an arbitrary one-neighbor
    # boundary that can silently drop a second preceding permission/qualifier.
    if len(content) <= max_chars:
        start, end = minimum, len(lines)
    elif starts[end] - starts[start] <= max_chars:
        while True:
            grew = False
            previous = start
            while previous > minimum and not lines[previous-1].strip():
                previous -= 1
            while previous > minimum and lines[previous-1].strip():
                previous -= 1
            if previous < start and starts[end] - starts[previous] <= max_chars:
                start = previous; grew = True
            following = end
            while following < len(lines) and not lines[following].strip():
                following += 1
            while following < len(lines) and lines[following].strip():
                following += 1
            if following > end and starts[following] - starts[start] <= max_chars:
                end = following; grew = True
            if not grew:
                break
    first, last = starts[start], starts[end]
    if last - first > max_chars:
        # Sentence/line-integral match span: when the ranked passage fits the
        # budget, shift the window so the whole span stays covered and only
        # non-match borders are trimmed or shortened. The end helper below
        # then lands on a sentence end covering every complete matched
        # sentence; no padding is fabricated.
        match_first = max(first, min(offset, last))
        match_last = max(match_first, min(offset + len(passage['text']), last))
        if match_last - match_first <= max_chars:
            first = _rewind_to_sentence_start(body, match_first, max(first, match_last - max_chars))
        else:
            # A single huge paragraph/line may exceed the budget. Keep the ranked
            # passage anchor visible, retaining exact character offsets for partial
            # source lines and clearly exposing omitted context.
            first = max(first, min(offset - max_chars//2, last - max_chars))
        # The end lands on a sentence boundary when possible, otherwise a word
        # boundary, so a second matching section is not lost to a mid-sentence cut.
        first = _align_start_to_word(body, first, offset)
        raw = body[first:first + max_chars]
        last = first + _fit_end_to_boundary(raw, max_chars, max(0, offset - first))
    text = body[first:last]
    omitted = first > body_start or last < len(body)
    start_line = min(bisect_right(starts, first), len(lines))
    end_line = start_line + len(text.splitlines()) - 1
    return {'text':text,'start_line':start_line,'end_line':end_line,
            'start_offset':first,'end_offset':last,
            'start_column':first-starts[start_line-1]+1,
            'truncated':omitted,'context_omitted':omitted,
            'evidence_sufficient':False if omitted else None,
            'notice':'Source passage only; omitted context requires another SHA-pinned read.' if omitted else 'Complete bounded note body is not claim verification.'}


METHOD = 'subject-qualified-literal-passages-v2'


def _dense_anchor(body: str, candidate: dict) -> int:
    terms = set(candidate['body_terms']); position = candidate['start_offset']; hits = []
    for line in body[position:candidate['end_offset']].splitlines(keepends=True):
        words = [(term_root(ms.normalize(match.group())),match.start()) for match in re.finditer(r'\w+',line)]
        overlap = {term for term,_ in words} & terms
        anchor = next((offset for term,offset in words if term in terms),0)
        hits.append((len(overlap),position+anchor)); position += len(line)
    return max(hits,key=lambda hit:(hit[0],-hit[1]))[1] if hits else candidate['start_offset']


def _slice(body: str, first: int, last: int) -> dict:
    text = body[first:last]
    line_start = body.rfind('\n',0,first)+1
    return {'text':text,'start_offset':first,'end_offset':last,
            'start_line':body.count('\n',0,first)+1,'end_line':body.count('\n',0,last-1)+1,
            'start_column':first-line_start+1,'truncated':True,'context_omitted':True,
            'evidence_sufficient':None,'claim_verified':False,
            'notice':'Separate source passage; intervening and surrounding context omitted. Read source by SHA for verification.'}


def windows(body: str, query: str, max_chars: int = 3000) -> dict:
    """Primary plus at most two nonoverlapping additional authored sections.

    Source text shares one total budget. Ranking is literal only with an
    explicit full-match > partial priority; no semantic ranking/model, target
    crawl, query-specific rule, or automatic sufficiency claim is introduced.
    """
    lines=body.splitlines(keepends=True);minimum=0
    if lines and lines[0].strip()=='---':
        minimum=next((i+1 for i in range(1,len(lines)) if lines[i].strip()=='---'),0)
    body_start=sum(len(line) for line in lines[:minimum])
    passage=ms.excerpt_details(body[body_start:],query,sentence=True,include_candidates=True)
    primary=window(body,query,max_chars,_passage=passage)
    rows=[]
    for candidate in passage.get('paragraph_candidates',[]):
        rows.append({**candidate,'start_offset':candidate['start_offset']+body_start,
                     'end_offset':candidate['end_offset']+body_start})
    anchor=body_start+passage['offset'] if passage['offset'] is not None else -1
    main=next((row for row in rows if row['start_offset']<=anchor<row['end_offset']),None)
    selected=[]
    wanted = _wanted_roots(query)
    token_count = len(re.findall(r'\w+', query))
    if 1 <= token_count < 3:
        # A4 short-query second window: legacy primary excerpt and AND/BM25
        # ranking stay unchanged; only the extra window selector is enabled.
        # Filter function words so a generic hit does not promote an
        # unrelated section, mirroring long-path stopword filtering.
        try:
            stop_roots = {term_root(word) for word in ms.SENTENCE_STOP_WORDS}
            wanted = {term for term in wanted
                      if term not in ms.SENTENCE_STOP_WORDS and term not in stop_roots}
        except Exception:
            pass
        if main is None and rows and wanted:
            # Legacy short-query offset lands on a blank/heading line outside
            # any paragraph block. Fall back to the best literal block so the
            # existing selector below can run; the primary window above is
            # unchanged.
            def _fallback_score(row):
                body_terms = set(row['body_terms'])
                heading_terms = set(row['heading_terms'])
                return (body_terms >= wanted,
                        len((body_terms | heading_terms) & wanted),
                        len(heading_terms & wanted),
                        len(body_terms & wanted))
            best = max(range(len(rows)), key=lambda i: (_fallback_score(rows[i]), -i))
            if rows[best]['body_terms']:
                main = rows[best]
    if main and primary.get('context_omitted') and max_chars>=128:
        covered=set(main['body_terms']);sections={main['section']}
        # Subject overlap, not section diversity, supplies a literal candidate. Pure
        # marginal-term coverage can instead favor unrelated identity words in
        # a long handoff question over a qualifier repeating the same subject.
        fingerprints={main['paragraph_sha256']}
        pool=[row for row in rows if row['body_terms'] and row['paragraph_sha256'] not in fingerprints
              and (row['end_offset']<=primary['start_offset'] or row['start_offset']>=primary['end_offset'])]
        main_terms=set(main['body_terms'])
        while pool and len(selected)<2:
            # An unheaded or single-heading note can still contain a distant
            # literal qualifier. Use distinct source paragraphs only when no
            # fresh matching section exists, with two shared subject literals
            # to avoid promoting an unrelated generic one-word hit. A second
            # tier admits a complementary partial match (one shared subject
            # literal plus a new query term) so a second relevant section is
            # not dropped when it covers the query remainder. Full query
            # coverage always outranks partial coverage.
            def _shared(row) -> int:
                return len(set(row['body_terms']) & main_terms)

            def _new(row) -> int:
                return len(set(row['body_terms']) - covered)

            def _full(row) -> int:
                return 1 if wanted and set(row['body_terms']) >= wanted else 0

            eligible=[row for row in pool
                      if _shared(row) >= 2 or (_shared(row) >= 1 and _new(row) > 0)]
            if not eligible:
                break
            candidate=max(enumerate(eligible),key=lambda pair:(_full(pair[1]),_shared(pair[1]),
                _new(pair[1]),len(pair[1]['body_terms']),-abs(pair[1]['start_offset']-main['start_offset']),-pair[0]))[1]
            candidate={**candidate,'structural_signal':'distinct-authored-section' if candidate['section'] not in sections else 'same-section-literal-subject-fallback'}
            selected.append(candidate);sections.add(candidate['section']);covered.update(candidate['body_terms']);fingerprints.add(candidate['paragraph_sha256'])
            pool=[row for row in pool if row['paragraph_sha256'] not in fingerprints]
    additional=[]
    if selected:
        primary_budget=int(max_chars*(.6 if len(selected)==2 else .7))
        secondary_budget=(max_chars-primary_budget)//len(selected)
        primary_passage=passage
        if main['end_offset']-main['start_offset']>primary_budget:
            primary_passage={**passage,'offset':_dense_anchor(body,main)-body_start}
        primary=window(body,query,primary_budget,_passage=primary_passage)
        for candidate in selected:
            first,last=candidate['start_offset'],candidate['end_offset']
            candidate_start, candidate_end = first, last
            exceeds_candidate = last - first > secondary_budget
            if exceeds_candidate:
                # Sentence/line-integral secondary trim: the dense anchored
                # sentence is the preserved span; only non-match borders are
                # shortened. No padding is fabricated.
                anchor = _dense_anchor(body, candidate)
                anchor_first = _rewind_to_sentence_start(body, anchor, first)
                anchor_last = _forward_to_sentence_end(body, anchor, min(last, anchor_first + secondary_budget))
                first = _rewind_to_sentence_start(body, anchor_first, max(first, anchor_last - secondary_budget))
                first = _align_start_to_word(body, first, anchor)
                raw = body[first:min(first + secondary_budget, candidate_end)]
                capped = min(secondary_budget, candidate_end - first)
                last=first+_fit_end_to_boundary(raw, capped, max(0, anchor - first))
                if last > candidate_end:
                    last = candidate_end
            # Added candidates lie outside the prior larger primary; the smaller
            # primary cannot overlap them. Original source gaps remain explicit.
            # Include neighboring qualifiers when they fit, without quoting
            # another selected window twice. The passage span is the trimmed
            # slice itself, so the follow-up window preserves the anchored
            # sentence instead of shifting past its head.
            candidate_passage={'text':body[first:last],'offset':first-body_start}
            nearby=window(body,query,secondary_budget,_passage=candidate_passage)
            occupied=[primary,*additional,*[row for row in selected if row['start_offset']!=candidate['start_offset']]]
            overlaps=any(nearby['start_offset']<prior['end_offset'] and nearby['end_offset']>prior['start_offset'] for prior in occupied)
            if exceeds_candidate and isinstance(nearby.get('start_offset'), int) and isinstance(nearby.get('end_offset'), int):
                if nearby['start_offset'] < candidate_start or nearby['end_offset'] > candidate_end:
                    overlaps = True
            item=_slice(body,first,last) if overlaps else nearby
            item.update(claim_verified=False, evidence_sufficient=None, context_omitted=True,
                        notice='Separate source passage; gaps and surrounding context remain unverified. Read source by SHA for verification.')
            item['section_source_offsets']=[offset+body_start for _,offset in candidate['section']]
            item['matched_literal_terms']=candidate['body_terms'];item['structural_signal']=candidate['structural_signal']
            item['match_tier']=_match_tier(candidate['body_terms'], wanted)
            item['selection_priority']=len(additional)
            additional.append(item)
    if main and primary.get('context_omitted') and max_chars >= 128:
        # Trimmed main-paragraph remainder: the primary window can cut the
        # matched paragraph's head or tail when the budget centers on a dense
        # line. The cut part still carries query literals, so offer it as an
        # explicit follow-up window instead of dropping it silently. Same
        # paragraph continuity outranks distant sections; no gold, task, or
        # semantic knowledge is used, only query-term overlap and offsets.
        gaps = []
        pfirst, plast = primary.get('start_offset'), primary.get('end_offset')
        if isinstance(pfirst, int) and main['start_offset'] < pfirst:
            gaps.append((main['start_offset'], pfirst, 'head'))
        if isinstance(plast, int) and main['end_offset'] > plast:
            gaps.append((plast, main['end_offset'], 'tail'))
        spent = len(primary['text']) + sum(len(item['text']) for item in additional)
        if gaps and not additional and max_chars - spent < 128:
            # Starved remainder: the full-budget primary left no room for the
            # trimmed paragraph content. Narrow the primary to the same 70%
            # share the multi-window path uses, freeing the remainder's share.
            # The anchor passage is unchanged; only borders move.
            primary = window(body, query, int(max_chars * .7), _passage=passage)
            gaps = []
            pfirst, plast = primary.get('start_offset'), primary.get('end_offset')
            if isinstance(pfirst, int) and main['start_offset'] < pfirst:
                gaps.append((main['start_offset'], pfirst, 'head'))
            if isinstance(plast, int) and main['end_offset'] > plast:
                gaps.append((plast, main['end_offset'], 'tail'))
            spent = len(primary['text'])
        if gaps and len(additional) >= 2:
            # Same-paragraph continuity outranks the last distant supplement:
            # make room for the trimmed remainder instead of dropping matched
            # paragraph content silently.
            spent -= len(additional[-1]['text'])
            additional.pop()
        if len(additional) < 2 and primary.get('truncated') \
                and isinstance(primary.get('start_offset'), int):
            # Enclosing section heading first: a primary window starting
            # mid-section drops the heading that frames dates and scope.
            # Pull the nearest heading above the window start when only
            # blanks intervene, it sits within ten lines, room allows, and
            # nothing already covers it. Headings are structural context,
            # never task content.
            room = max_chars - spent
            if room >= 64:
                nlines = body.splitlines(keepends=True)
                pline = body.count('\n', 0, primary['start_offset'])
                cursor, skipped = pline - 1, 0
                while cursor >= 0 and not nlines[cursor].strip() and skipped < 10:
                    cursor -= 1
                    skipped += 1
                if (cursor >= 0 and re.match(r'#{1,6}\s', nlines[cursor]) and pline - cursor <= 10):
                    hstart = sum(len(line) for line in nlines[:cursor])
                    hend = hstart + len(nlines[cursor])
                    occupied = [primary, *additional]
                    if (hend - hstart <= room and not any(
                            hstart < prior.get('end_offset', -1) and hend > prior.get('start_offset', 1 << 62)
                            for prior in occupied if isinstance(prior.get('start_offset'), int))):
                        item = _slice(body, hstart, hend)
                        slice_terms = {term_root(match.group()) for match in re.finditer(r'\w+', item['text'])}
                        item.update(claim_verified=False, context_omitted=True,
                                    notice='Enclosing section heading; surrounding context remains unverified.',
                                    structural_signal='enclosing-section-heading',
                                    matched_literal_terms=sorted(slice_terms & wanted)[:32],
                                    selection_priority=len(additional))
                        item['match_tier'] = _match_tier(sorted(slice_terms), wanted)
                        additional.append(item)
                        spent += len(item['text'])
        for first, last, side in gaps:
            if len(additional) >= 2 or last <= first:
                continue
            occupied = [primary, *additional]
            if any(first < prior.get('end_offset', -1) and last > prior.get('start_offset', 1 << 62)
                   for prior in occupied if isinstance(prior.get('start_offset'), int)):
                first = max(first, max(prior['end_offset'] for prior in occupied
                                       if isinstance(prior.get('end_offset'), int)))
                if last <= first:
                    continue
            room = max_chars - spent
            if room < 128:
                break
            if side == 'head':
                # A trimmed paragraph head loses its section heading, which
                # frames dates and scope the passage relies on. Pull the
                # nearest heading above the gap in when it fits the room;
                # headings are structural context, never task content.
                head_line = body.count('\n', 0, first)
                lines = body.splitlines(keepends=True)
                cursor = head_line - 1
                while cursor >= 0 and not lines[cursor].strip():
                    cursor -= 1
                if cursor >= 0 and re.match(r'#{1,6}\s', lines[cursor]):
                    heading_start = sum(len(line) for line in lines[:cursor])
                    if last - heading_start <= room:
                        first = heading_start
            if last - first > room:
                if side == 'head':
                    first = last - room
                    first = _rewind_to_sentence_start(body, first, last - room)
                else:
                    raw = body[first:first + room]
                    last = first + _fit_end_to_boundary(raw, room, 0)
            if last <= first:
                continue
            item = _slice(body, first, last)
            slice_terms = {term_root(match.group()) for match in re.finditer(r'\w+', item['text'])}
            item.update(claim_verified=False, context_omitted=True,
                        notice='Trimmed main-paragraph remainder; surrounding context remains unverified. Read source by SHA for verification.',
                        structural_signal='trimmed-main-paragraph-remainder',
                        matched_literal_terms=(sorted(slice_terms & wanted) or sorted(slice_terms))[:32],
                        selection_priority=len(additional))
            item['match_tier'] = _match_tier(sorted(slice_terms), wanted)
            additional.append(item)
            spent += len(item['text'])
    primary['match_tier']=_match_tier(main['body_terms'] if main else [], wanted)
    total=len(primary['text'])+sum(len(item['text']) for item in additional)
    assert total<=max_chars
    return {'primary':primary,'additional':additional,'budget_chars':max_chars,
            'exposed_source_chars':total,'method':METHOD,
            'notice':'Markdown section diversity is structural evidence selection, not semantic sufficiency.'}
