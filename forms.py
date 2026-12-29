"""Korean application-form helpers: parse question limits, split drafts into answers, count characters.

Character counting follows Korean job portals: code points, reported both with and without whitespace.
Limits are read only from the question text the user pasted; nothing is guessed.
"""
import re
from datetime import date, datetime

_NUMBER = r'[0-9][0-9,]*'
_UNITS = (r'글자|자|bytes?|바이트|characters?|chars?|단어|words?|문장|sentences?|'
          r'줄|lines?|페이지|pages?|쪽|매|토큰|tokens?|[kmg]b|킬로바이트|메가바이트')
_UNIT = rf'(?:{_UNITS})(?=$|[\W\d]|__|이상|이하|초과|미만|이내|내외|내로|부터|까지|제한|으로|로|을|를|은|는|기준)'
_OP = r'이상|이하|초과|미만|이내|내외|내로(?=$|\W|작성|입력|기재|서술)|부터|까지|제한'
_EMPHASIS = r'(?:\*\*|__)?'
_SPACE_SUBJECT = r'(?:공백|띄어쓰기)\s*(?:[을를은는]\s*)?'
_SPACE_END = r'(?:한|하고(?:\s*계산)?|하여(?:\s*계산)?|합니다|입니다|한다)?(?![가-힣])'
_NO_SPACE = re.compile(rf'{_SPACE_SUBJECT}(?:제외|미포함|빼고){_SPACE_END}')
_SPACE_RULE = re.compile(rf'{_SPACE_SUBJECT}(?:포함|제외|미포함|빼고){_SPACE_END}')
_WITH_SPACE = re.compile(rf'{_SPACE_SUBJECT}포함{_SPACE_END}')
_SPACE_LIST = rf'{_SPACE_RULE.pattern}(?:\s*[,/·ㆍ]\s*{_SPACE_RULE.pattern})*'
_SPACE_NOTE = re.compile(rf'\(\s*{_SPACE_LIST}\s*\)|\[\s*{_SPACE_LIST}\s*\]')
_SPACE_QUALIFIER = rf'(?:{_SPACE_NOTE.pattern}|{_SPACE_RULE.pattern})'
_LENGTH_PREFIX = rf'(?:{_SPACE_QUALIFIER}\s*[,;:/·ㆍ]?\s*)*'
_LENGTH_GAP = rf'\s*(?:(?:[,;:/·ㆍ]\s*)?{_SPACE_QUALIFIER}\s*)*'
_PARTICLE = r'(?:으로|로|을|를|은|는)'
_NOTE = re.compile(r'\([^()\r\n]*\)|\[[^\[\]\r\n]*\]')
# Only notes immediately after a length unit may be unrecognized qualifiers.
_AFTER_UNIT = (rf'{_EMPHASIS}{_LENGTH_GAP}(?:{_PARTICLE}{_LENGTH_GAP})?'
               rf'(?:(?:{_NOTE.pattern}){_LENGTH_GAP}(?:{_PARTICLE}{_LENGTH_GAP})?)*')
_RANGE = re.compile(
    rf'(?<![\d,./-]){_LENGTH_PREFIX}{_EMPHASIS}(?P<rprefix>최소|최대)?\s*{_EMPHASIS}'
    rf'(?P<first>{_NUMBER}){_EMPHASIS}\s*(?P<first_unit>{_UNIT})?{_AFTER_UNIT}'
    rf'(?:[~∼～〜–—-]|부터)\s*{_EMPHASIS}(?P<rprefix2>최소|최대)?\s*{_EMPHASIS}'
    rf'(?P<second>{_NUMBER}){_EMPHASIS}\s*(?P<second_unit>{_UNIT}){_AFTER_UNIT}'
    rf'(?:(?P<rop>{_OP}){_EMPHASIS}(?:{_PARTICLE})?{_LENGTH_GAP})?', re.I)
_BOUND = re.compile(
    rf'(?<![\d,./-]){_LENGTH_PREFIX}{_EMPHASIS}(?P<prefix>최소|최대)?\s*{_EMPHASIS}'
    rf'(?P<value>{_NUMBER}){_EMPHASIS}\s*(?P<unit>{_UNIT}){_AFTER_UNIT}'
    rf'(?:(?P<op>{_OP}){_EMPHASIS}(?:{_PARTICLE})?{_LENGTH_GAP})?', re.I)
# Kept available for existing consumers using search/sub; parsing and stripping share these expressions.
_LIMIT = re.compile(rf'(?:{_RANGE.pattern})|(?:{_BOUND.pattern})', re.I)
_QUESTION_START = re.compile(
    r'^\s*(?:#{1,6}[ \t]+)?(?:\*\*|__)?[ \t]*(?!\d{4}[./-]\s*\d)'
    r'(?:\[?\s*(?:문항|질문|Q)\s*\.?\s*(\d+)\s*\]?\s*[.):：]?|'
    r'(\d+)\s*[.):：](?!\d)|\((\d+)\)|\[(\d+)\]|([①-⑳]))[ \t]*', re.I)
_PER_SCOPE = r'(?:당|별|마다)(?=$|[\s:：,;.!?。()\[\]0-9은는을를의])'
_COMMON_SCOPE = re.compile(
    r'(?<![가-힣A-Za-z0-9])(?:(?:모든|각|전체|전)\s*(?:문항|질문|답변|항목)|'
    r'(?:문항|질문|답변|항목)\s*(?:공통|' + _PER_SCOPE + r')|'
    r'공통\s*(?:분량|글자\s*수|작성\s*(?:안내|조건)))')
_GUIDANCE_HEADING = re.compile(
    r'^\s*[#*※\[]*\s*(?:(?:자기소개서|지원서|자소서)\s*)?'
    r'(?:작성\s*)?(?:안내|유의\s*사항)(?=$|[\s:：\].])')
_PREFACE = re.compile(r'(?:아래|다음)[^\r\n]*(?:문항|질문)|(?m:' + _GUIDANCE_HEADING.pattern + ')')
# These grammatical instructions are recognized only in a declared preface,
# before a separate numbering sequence. They never filter question content.
_GUIDE_END = re.compile(r'(?:마세요|마십시오|금지|만\s*(?:작성|기재|입력|서술)(?:하세요|하십시오))\s*[.!。]?\s*$')
_WRITE_REQUEST = re.compile(r'(?:작성|기재|입력|서술)(?:하세요|하십시오|(?:해|하여)\s*주(?:세요|십시오))\s*[.!。]?\s*$')
_DOCUMENT_TITLE = re.compile(r'\s*(?:#{1,6}\s+)?(?:자기소개서|지원서|자소서)\s*[:：]?\s*')
_EACH_ITEM = re.compile(r'(?<![가-힣A-Za-z0-9])(?:각\s*(?:항목|부분)(?=$|[\s은는을를의별마:：])|'
                        r'(?:항목|부분)\s*' + _PER_SCOPE + ')')
_ITEM_DIVISION = re.compile(r'(?:항목|부분|가지)[^.!?\r\n]*(?:나누|구분)|'
                            r'(?:두|세|네|여러|[2-9][0-9]*)\s*(?:가지\s*)?(?:항목|부분)')
_TOTAL = re.compile(r'\s*(?:전체|총|합계|답변\s*전체)(?=$|[\s:：는은분량글자0-9])')
_LOCAL_TOTAL = re.compile(r'(?<![가-힣A-Za-z0-9])(?:이|해당|본)\s*(?:문항|질문)\s*(?:의\s*)?' + _TOTAL.pattern)


def _indent(line):
    return len(re.match(r'^[ \t]*', line).group().expandtabs(8))


def _unknown_length_notes(match):
    return [note.group() for note in _NOTE.finditer(match.group()) if not _SPACE_NOTE.fullmatch(note.group())]


def _length_matches(text, include_unknown=True, include_approximate=False):
    """Mandatory lengths only; recommendations and project quantities stay in the text."""
    for match in _LIMIT.finditer(text):
        # Qualifiers apply to this adjacent bound, never to another comma-separated bound.
        notes = _unknown_length_notes(match)
        if (re.match(r'\s*(?:(?:작성|입력|기재|서술)\s*)?[([]?\s*(?:권장|추천)', text[match.end():]) or
                re.search(r'(?:권장|추천)(?:\s*분량)?\s*(?:은|는|이|가)?\s*[:：]?\s*$', text[:match.start()]) or
                any(re.fullmatch(r'\s*(?:권장|추천)(?:\s*분량)?\s*', note[1:-1]) for note in notes)):
            continue
        fields = match.groupdict()
        # A plain approximate target is guidance, like a recommended length.
        # Keep it in the original question, without inventing mandatory bounds.
        # Prefixes/ranges/unknown qualifiers still require normal validation.
        if (not include_approximate and fields.get('op') == '내외' and not fields.get('prefix') and
                not notes and fields.get('unit', '').lower() in
                ('자', '글자', 'byte', 'bytes', '바이트')):
            continue
        tail = text[match.end():].lstrip()
        drafting = re.match(r'(?:작성|입력|기재|서술)', tail)
        if re.match(r'(?:의\s*|짜리\s*)?(?:문자열|패킷)(?=$|\s|[은는을를이가의])', tail):
            continue
        if notes and not include_unknown:
            continue
        if fields.get('first') or fields.get('prefix') or fields.get('op'):
            yield match
            continue
        if (not notes and (not tail or tail[0] in ')]},;:·ㆍ/。.!?' or _SPACE_RULE.match(tail))) or drafting:
            yield match


def _parse_limit(text):
    matches = list(_length_matches(text))
    if not matches:
        return None
    issues, lower, upper, units = [], [], [], []

    def number(raw):
        digits = raw.replace(',', '')
        if not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)', raw) or len(digits) > 18:
            issues.append('분량 수치의 표기를 확인해 주세요: ' + raw)
            return None
        return int(digits)

    def unit(raw):
        normalized = 'chars' if raw in ('자', '글자') else 'bytes' if raw.lower() in ('byte', 'bytes', '바이트') else None
        if normalized is None:
            issues.append('지원하지 않는 분량 단위: ' + raw)
        elif normalized not in units:
            units.append(normalized)

    def bound(value, prefix, op):
        if value is None:
            return
        direction = 'lower' if op in ('이상', '초과', '부터') else 'upper' if op else None
        expected = 'lower' if prefix == '최소' else 'upper' if prefix else None
        if op == '내외':
            issues.append('내외는 정확한 상한·하한이 아니므로 확인이 필요합니다.')
            return
        if expected and direction and expected != direction:
            issues.append('최소·최대와 이상·이하의 방향이 상충합니다.')
        if (direction or expected) == 'lower':
            lower.append(value + (1 if op == '초과' else 0))
        else:
            upper.append(value - (1 if op == '미만' else 0))

    for match in matches:
        notes = _unknown_length_notes(match)
        if notes:
            issues.append('해석하지 못한 분량 조건: ' + ', '.join(notes))
        fields = match.groupdict()
        if fields.get('first') is not None:
            first, second = number(fields['first']), number(fields['second'])
            unit(fields['first_unit'] or fields['second_unit'])
            unit(fields['second_unit'])
            if fields['rprefix'] == '최대' or fields['rprefix2'] == '최소' or fields['rop'] in ('이상', '초과', '부터', '내외'):
                issues.append('범위의 최소·최대 표기가 상충하거나 불명확합니다.')
            if first is not None:
                lower.append(first)
            if second is not None:
                upper.append(second - (1 if fields['rop'] == '미만' else 0))
        else:
            unit(fields['unit'])
            bound(number(fields['value']), fields['prefix'], fields['op'])
    if len(units) > 1:
        issues.append('글자 수와 바이트 등 서로 다른 분량 단위가 함께 지정되었습니다.')
    if len(set(lower)) > 1 or len(set(upper)) > 1:
        issues.append('서로 다른 최소 또는 최대 분량이 중복 지정되었습니다.')
    minimum, maximum = max(lower, default=None), min(upper, default=None)
    if minimum is not None and maximum is not None and minimum > maximum:
        issues.append('최소 분량이 최대 분량보다 큽니다.')
    if maximum is not None and maximum < 0:
        issues.append('허용 가능한 분량이 없습니다.')
    # A recommendation's counting rule must not conflict with a required bound.
    space_context = _mandatory_space_context(text, matches)
    without_spaces = bool(_NO_SPACE.search(space_context))
    if without_spaces and _WITH_SPACE.search(space_context):
        issues.append('공백 포함과 제외 조건이 함께 지정되었습니다.')
    limit = {'value': maximum, 'without_spaces': without_spaces}
    # An unsupported unit has no measurable canonical unit; never guess characters or bytes.
    if units:
        limit['unit'] = units[0]
    if minimum is not None:
        limit['minimum'] = minimum
    if issues:
        limit.update(ambiguous=True, issues=list(dict.fromkeys(issues)))
    return limit


def _mandatory_space_context(text, matches=None):
    matches = list(_length_matches(text)) if matches is None else matches
    space_context = text
    mandatory_spans = {(match.start(), match.end()) for match in matches}
    for match in reversed(list(_LIMIT.finditer(text))):
        if (match.start(), match.end()) not in mandatory_spans:
            space_context = space_context[:match.start()] + space_context[match.end():]
    return space_context


def strip_length_annotations(value):
    """Normalize question text without length-only annotations; preserve meaningful instructions."""
    def strip(text, standalone=False):
        matches = list(_length_matches(text, include_unknown=False, include_approximate=True))
        for match in reversed(matches):
            text = text[:match.start()] + ' ' + text[match.end():]
        if matches and standalone and re.fullmatch(r'\s*(?:작성|입력|기재|서술)\s*', text):
            return ''
        return text

    def bracket(match):
        inner = strip(match.group()[1:-1], standalone=True).strip(' \t\r\n,;:/·ㆍ-')
        return match.group()[0] + inner + match.group()[-1] if inner else ''

    value = value or ''
    # Flatten space-only notes only inside a recognized mandatory length. This
    # lets the enclosing annotation be stripped without changing recommendations.
    for match in reversed(list(_length_matches(value, include_unknown=False, include_approximate=True))):
        flattened = _SPACE_NOTE.sub(lambda note: ' ' + note.group()[1:-1] + ' ', match.group())
        value = value[:match.start()] + flattened + value[match.end():]
    previous = None
    while previous != value:
        previous = value
        value = re.sub(r'\([^()]*\)|\[[^\[\]]*\]', bracket, value)
    return re.sub(r'\s+', ' ', strip(value)).strip()


def count(text):
    text = text or ''
    return {'with_spaces': len(text), 'without_spaces': len(re.sub(r'\s', '', text)),
            'bytes_utf8': len(text.encode('utf-8'))}


def _question_marker(match):
    # A colon and a period are interchangeable separators, not nesting styles.
    marker = re.sub(r'\s+|\d+|\*\*|__', '', match.group()).replace('：', '.').replace(':', '.')
    return re.sub(r'[①-⑳]', '①', marker)


def _question_number(match):
    raw = next(g for g in match.groups() if g)
    return ord(raw) - ord('①') + 1 if '①' <= raw <= '⑳' else int(raw)


def _question_body(line, match):
    body = line[match.end():]
    prefix = match.group().lstrip().lstrip('#').lstrip()
    # Strip only the matching wrapper opened around this numbered heading.
    # Emphasis in the prompt and all continuation lines remain literal text.
    emphasis = prefix[:2]
    if emphasis in ('**', '__'):
        if body.startswith(emphasis):
            return body[2:].lstrip(' \t')
        if body.count(emphasis) % 2:
            end = body.rfind(emphasis)
            body = body[:end] + body[end + len(emphasis):]
    return body


def _has_length_annotation(text):
    """Approximate targets still mark headings and continuous form guidance."""
    return bool(_parse_limit(text) or any(
        m.groupdict().get('op') == '내외'
        for m in _length_matches(text, include_approximate=True)))


def _guide_list(lines, starts, end):
    bodies = [_question_body(lines[a], _QUESTION_START.match(lines[a])) + ''.join(lines[a + 1:b])
              for a, b in zip(starts, starts[1:] + [end])]
    rules = [bool(_COMMON_SCOPE.search(body) or
                  (_GUIDE_END.search(body.strip()) and not _has_length_annotation(body))) for body in bodies]
    # A polite writing request alone is also a valid question. Only a declared
    # list with an independent caution/shared rule can establish this boundary.
    return any(rules) and all(rule or (_WRITE_REQUEST.search(body.strip()) and not _has_length_annotation(body))
                              for body, rule in zip(bodies, rules))


def _unnumbered_prompt(line):
    text = strip_length_annotations(line)
    if _PREFACE.search(text) or _COMMON_SCOPE.search(text) or _GUIDE_END.search(text):
        return False
    request = _WRITE_REQUEST.search(text)
    if request:
        return bool(text[:request.start()].strip())
    # A wrapped length annotation is still part of the preceding item. A
    # heading with its own bound can identify an unnumbered question instead.
    return bool(_has_length_annotation(line) and text.strip(' \t\r\n.!。:：,;'))


def _preface_count(lines):
    first = next((i for i, line in enumerate(lines) if _QUESTION_START.match(line)), 0)
    introduction = ''.join(lines[:first])
    untitled = ''.join(line for line in lines[:first] if not _DOCUMENT_TITLE.fullmatch(line))
    if not introduction or not (_PREFACE.search(introduction) or _COMMON_SCOPE.search(introduction) or not untitled.strip()):
        return 0
    start = _QUESTION_START.match(lines[first])
    style = _question_marker(start)
    starts, numbers = [], []

    def guide_before(end):
        return (_PREFACE.search(introduction) and starts and
                all(_indent(lines[j]) == _indent(lines[first]) for j in starts) and
                numbers == list(range(1, len(numbers) + 1)) and _guide_list(lines, starts, end))

    for i in range(first, len(lines)):
        match = _QUESTION_START.match(lines[i])
        if not match:
            if (lines[i].strip() and i > first and not lines[i - 1].strip() and
                    _indent(lines[i]) == _indent(lines[first]) and
                    guide_before(i) and _unnumbered_prompt(lines[i])):
                return i
            continue
        number = _question_number(match)
        if i > first and _question_marker(match) == style and number == 1:
            # Inspect wrapped bodies too: a real prompt's length or nested
            # requirements must not be hidden by a declared rule list.
            if (_indent(lines[i]) == _indent(lines[first]) and guide_before(i) and
                    not _GUIDE_END.search(_question_body(lines[i], match).strip())):
                return i
            break
        if i > first and _question_marker(match) != style:
            # Preserve a numbered list of writing rules with the preface only
            # when a new sequence follows it. Ordinary duplicate questions and
            # numbered subrequirements are not classified by their topic words.
            if ((number == 1 or match.group(1)) and
                    _indent(lines[i]) == _indent(lines[first]) and guide_before(i)):
                return i
            break
        starts.append(i)
        numbers.append(number)
    return first


def _common_blocks(lines, preface_count=0, local_items=()):
    for i, line in enumerate(lines):
        if not _COMMON_SCOPE.search(line) or _LOCAL_TOTAL.search(line):
            continue
        # A requirement inside a numbered prompt is local. In a divided prompt,
        # a wrapped "각 항목" sentence also refers to its children, not all Qs.
        if i >= preface_count and (_QUESTION_START.match(line) or (i in local_items and _EACH_ITEM.search(line))):
            continue
        block = [i]
        for j in range(i + 1, len(lines)):
            following = lines[j]
            if _QUESTION_START.match(following) or not following.strip() or _LOCAL_TOTAL.search(following):
                break
            if not (_has_length_annotation(following) or re.fullmatch(rf'\s*{_SPACE_QUALIFIER}\s*[.。]?\s*', following)):
                break
            block.append(j)
        yield block


def _common_conditions(lines, preface_count=0, local_items=()):
    indices = set()
    for block in _common_blocks(lines, preface_count, local_items):
        text = ''.join(lines[j] for j in block)
        if _has_length_annotation(text) or (_SPACE_RULE.search(text) and not re.search(r'권장|추천', text)):
            indices.update(block)
    text = ''.join(lines[i] for i in sorted(indices))
    return indices, text, _parse_limit(text)


def _review_instructions(lines):
    """Project declared shared rules, without list layout or counting annotations."""
    parts = []
    for line in lines:
        marker = _QUESTION_START.match(line)
        line = _question_body(line, marker) if marker else line
        line = re.sub(r'^\s*[-+*]\s+', '', line)
        heading = _GUIDANCE_HEADING.match(line)
        if heading:
            line = line[heading.end():].lstrip(' \t:：]*#')
        parts.append(line)
    return strip_length_annotations(''.join(parts))


def question_review_text(question):
    """Review-only projection; raw text, answer headings and limit scopes stay intact."""
    return question.get('review_text', question['text'])


def _inherit_limit(common, local, text, common_text):
    """Local bounds replace the same common bound; omitted bounds/rules inherit."""
    if not common and not local:
        return local
    result = dict(common or local)
    issues = list((common or {}).get('issues', []))
    if local:
        issues += local.get('issues', [])
        if local.get('unit') != (common or {}).get('unit'):
            # A question can explicitly use a different unit. Never combine a
            # character minimum with a byte maximum, or invent an unknown unit.
            result = dict(local)
        else:
            for key in ('value', 'minimum'):
                if local.get(key) is not None:
                    result[key] = local[key]
    context = _mandatory_space_context(text)
    if _SPACE_RULE.search(context):
        result['without_spaces'] = bool(_NO_SPACE.search(context))
        if result['without_spaces'] and _WITH_SPACE.search(context):
            issues.append('공백 포함과 제외 조건이 함께 지정되었습니다.')
    else:
        common_context = _mandatory_space_context(common_text)
        if _SPACE_RULE.search(common_context):
            result['without_spaces'] = bool(_NO_SPACE.search(common_context))
            if result['without_spaces'] and _WITH_SPACE.search(common_context):
                issues.append('공백 포함과 제외 조건이 함께 지정되었습니다.')
    if result.get('minimum') is not None and result.get('value') is not None and result['minimum'] > result['value']:
        issues.append('최소 분량이 최대 분량보다 큽니다.')
    if issues:
        result.update(ambiguous=True, issues=list(dict.fromkeys(issues)))
    return result


def _scoped_limit_text(parts, child_starts, common_lines):
    """Keep the whole question text; partition only the text used for counting."""
    overall, children, active = [], [], None
    for i, line in parts:
        if i in common_lines:
            continue
        if i in child_starts:
            match = _QUESTION_START.match(line)
            active = dict(number=child_starts[i], indent=_indent(line), lines=[_question_body(line, match)])
            children.append(active)
        else:
            if active and line.strip() and (_indent(line) < active['indent'] or
                                           _TOTAL.match(line) or _LOCAL_TOTAL.match(line.lstrip())):
                active = None
            (active['lines'] if active else overall).append(line)
    text = ''.join(overall)
    each_parts, spans = [], []
    for match in _EACH_ITEM.finditer(text):
        tail = text[match.start():]
        end = re.search(r'[.!?。](?=\s|$)|(?:\r\n|\r|\n)(?=\s*(?:전체|총|합계)\s)', tail)
        stop = match.start() + end.end() if end else len(text)
        clause = text[match.start():stop]
        if _has_length_annotation(clause):
            each_parts.append(clause)
            spans.append((match.start(), stop))
    for start, stop in reversed(spans):
        text = text[:start] + ' ' + text[stop:]
    return text, children, ''.join(each_parts)


def parse_questions(raw):
    """Optional instructions/sub_limits never change the overall limit dictionary."""
    raw = raw or ''
    if not raw.strip():
        return []
    lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n|$)', raw)
    preface_count = _preface_count(lines)
    common_lines, common_text, common = _common_conditions(lines, preface_count)
    titles = set()
    for i, line in enumerate(lines):
        if _DOCUMENT_TITLE.fullmatch(line):
            titles.add(i)
        elif line.strip():
            break
    preface = [(i, line) for i, line in enumerate(lines[:preface_count]) if i not in titles]
    items, current, base_indent = [], None, 0
    base_marker, nested_markers = None, set()
    # Do not strip the document first: its first heading may share an indented
    # baseline with all other top-level questions. Retain continuation layout.
    for i in range(preface_count, len(lines)):
        if i in titles:
            continue
        raw_line = lines[i]
        line = raw_line.rstrip('\r\n')
        indent = _indent(line)
        match = _QUESTION_START.match(line)
        explicit = match is not None and match.group(1) is not None
        number = _question_number(match) if match else None
        marker = _question_marker(match) if match else None
        continued_question = False
        if match and current and indent > base_indent and marker == base_marker and number == current['number'] + 1:
            # Pasting can add indentation to a peer question. Require its own bound
            # and no prior restart of this numbering style at this nesting depth.
            continuation = []
            for following in lines[i + 1:]:
                if _QUESTION_START.match(following):
                    break
                continuation.append(following)
            limit = _parse_limit(_question_body(raw_line, match) + ''.join(continuation)) or common
            continued_question = bool((limit or _has_length_annotation(_question_body(raw_line, match) + ''.join(continuation))) and
                                      not (limit or {}).get('ambiguous') and
                                      not any(depth <= indent and style == marker for depth, style in nested_markers))
        nested_restart = bool(match and current and base_marker is not None and not explicit and
                              indent == base_indent and marker != base_marker and
                              (number == 1 or (indent, marker) in nested_markers))
        if match and not nested_restart and (current is None or explicit or indent <= base_indent or continued_question):
            current = {'number': number, 'lines': [(i, _question_body(raw_line, match))]}
            if not items:
                current['lines'][:0] = preface
            items.append(current)
            base_indent, base_marker, nested_markers = indent, marker, set()
        elif current is not None:
            current['lines'].append((i, raw_line))
            if match:
                nested_markers.add((indent, marker))
                current.setdefault('child_starts', {})[i] = number
        elif line.strip():
            current = {'number': 1, 'lines': preface + [(i, raw_line)]}
            items.append(current)
            base_indent = indent
    local_items = set()
    for item in items:
        if item.get('child_starts') or _ITEM_DIVISION.search(''.join(line for _, line in item['lines'])):
            local_items.update(i for i, _ in item['lines'] if i >= preface_count)
    common_lines, common_text, common = _common_conditions(lines, preface_count, local_items)
    shared_lines = {i for i, _ in preface}
    for block in _common_blocks(lines, preface_count, local_items):
        shared_lines.update(block)
    instructions = _review_instructions([line for i, line in enumerate(lines) if i in shared_lines])
    for index, item in enumerate(items, 1):
        item['number'] = item.get('number') or index
        parts = item.pop('lines')
        item['text'] = ''.join(line for _, line in parts).strip()
        if preface_count and any(i < preface_count for i, _ in parts):
            # Keep shared instructions in text for review/freshness, but expose
            # the actual prompt separately for answer headings.
            item['prompt_text'] = ''.join(line for i, line in parts if i >= preface_count).strip()
        if index == 1 and titles:
            item['instructions'] = ''.join(lines[i] for i in sorted(titles)).strip()
        if instructions:
            # Flatten only the shared list. Its numbering and global length
            # figures must never become this question's children or bounds.
            prompt = ''.join(line for i, line in parts if i not in shared_lines).strip()
            item['review_instructions'] = instructions
            item['review_text'] = instructions + '\n' + prompt
        local_text, children, each_text = _scoped_limit_text(parts, item.pop('child_starts', {}), common_lines)
        item['limit'] = _inherit_limit(common, _parse_limit(local_text), local_text, common_text)
        each = _parse_limit(each_text)
        sub_limits = []
        for child in children:
            text = ''.join(child['lines']).strip()
            limit = _inherit_limit(each, _parse_limit(text), text, each_text)
            sub_limits.append(dict(number=child['number'], text=text, limit=limit))
        # Unbounded siblings are useful section boundaries, but do not create
        # required length checks when a question has no child bounds at all.
        if not any(sub['limit'] for sub in sub_limits):
            sub_limits = []
        if each and not children:
            rule = dict(number=None, scope='each_item', text=each_text.strip(), limit=each)
            amount = re.search(r'(?<![가-힣A-Za-z0-9])([1-9][0-9]*|한|두|세|네)\s*(?:가지\s*)?(?:항목|부분)', item['text'])
            if amount:
                rule['expected_count'] = {'한': 1, '두': 2, '세': 3, '네': 4}.get(amount[1]) or int(amount[1])
            sub_limits.append(rule)
        if sub_limits:
            # Children can inherit the counting convention, never the parent's
            # numeric minimum/maximum or a different child's unit.
            context = _mandatory_space_context(local_text)
            default_spaces = bool(_NO_SPACE.search(context if _SPACE_RULE.search(context) else common_text))
            for sub in sub_limits:
                if sub['limit'] and not _SPACE_RULE.search(_mandatory_space_context(sub['text'] + each_text)):
                    sub['limit']['without_spaces'] = default_spaces
            item['sub_limits'] = sub_limits
    return items


def _answer_spans(markdown):
    """Shared extraction/replacement boundaries; fenced headings are literal text."""
    sections, current, fence = [], None, None
    for match in re.finditer(r'[^\r\n]*(?:\r\n|\r|\n|$)', markdown):
        line = match.group().rstrip('\r\n')
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip(' \t'):
                fence = None
            continue
        if marker and (marker[1][0] == '~' or '`' not in marker[2]):
            fence = marker[1]
            continue
        heading = re.match(r'^ {0,3}(#{1,6})[ \t]+(.+)$', line)
        title = heading[2].strip() if heading else ''
        number = re.match(r'(?:문항|질문|Q)\s*(\d+)', title, re.I)
        if heading and (number or current is None or len(heading[1]) <= current['level']):
            if current:
                current['end'] = match.start()
            current = dict(number=int(number[1]), title=title, level=len(heading[1]),
                           heading_start=match.start(), start=match.end(), end=len(markdown)) if number else None
            if current:
                sections.append(current)
    return sections


def answer_sections(markdown):
    """Explicit questions always split; ordinary deeper headings belong to the body."""
    markdown = markdown or ''
    return [dict(number=s['number'], title=s['title'],
                 body=re.sub(r'\*\*([^*]+)\*\*', r'\1', markdown[s['start']:s['end']]).strip())
            for s in _answer_spans(markdown)]


def measure(value, limit):
    counts = count(value)
    if not limit:
        return counts, None
    if limit.get('unit') == 'bytes':
        used = len(re.sub(r'\s', '', value or '').encode('utf-8')) if limit.get('without_spaces') else counts['bytes_utf8']
    elif limit.get('unit') == 'chars':
        used = counts['without_spaces'] if limit.get('without_spaces') else counts['with_spaces']
    else:
        used = None
    return counts, used


def limit_state(used, limit):
    """Only explicit bounds determine length status; an upper bound never implies a minimum."""
    if not limit:
        return 'no_limit'
    maximum, minimum = limit.get('value'), limit.get('minimum')
    if limit.get('ambiguous') or (minimum is not None and maximum is not None and minimum > maximum):
        return 'ambiguous'
    if maximum is None and minimum is None:
        return 'no_limit'
    if used is None:
        return 'ambiguous'
    if maximum is not None and used > maximum:
        return 'over'
    if minimum is not None and used < minimum:
        return 'below_min'
    return 'ok'


def _sub_limit_checks(body, rules):
    """Measure explicit numbered/labeled sections; never guess prose boundaries."""
    aliases = []
    for rule in rules:
        if rule['number'] is None:
            continue
        title = strip_length_annotations(next(iter(rule['text'].splitlines()), '')).strip(' \t.:：?!')
        labels = [title] if title else []
        last = title.split()[-1] if title else ''
        if last in ('상황', '행동', '역할', '결과', '목표', '성과') and last != title:
            labels.append(last)
        for label in labels:
            pattern = r'\s*'.join(re.escape(c) for c in re.sub(r'\s', '', label))
            aliases.append((rule['number'], re.compile(r'^\[?\s*' + pattern + r'\s*\]?\s*(?:[:：]\s*(.*)|$)')))
    generic = next((rule for rule in rules if rule['number'] is None), None)
    numbers = {rule['number'] for rule in rules}
    sections, active, fence = [], None, None
    for raw_line in body.splitlines(keepends=True):
        line = raw_line.rstrip('\r\n')
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            visible = re.sub(r'^\s{0,3}#{1,6}[ \t]+', '', line).strip()
            visible = re.sub(r'\*\*|__', '', visible)
            match = _QUESTION_START.match(visible)
            number = _question_number(match) if match else None
            rest = visible[match.end():] if match else visible
            for candidate, pattern in aliases:
                label = pattern.fullmatch(rest)
                if label and (number is None or number == candidate):
                    number, rest = candidate, label[1] or ''
                    break
            if number is not None and (generic or number in numbers):
                active = dict(number=number, lines=[rest + ('\n' if raw_line.endswith(('\r', '\n')) else '')])
                sections.append(active)
                continue
        if active:
            active['lines'].append(raw_line)

    def check(rule, section=None, number=None):
        counts, used = measure(''.join(section['lines']).strip(), rule['limit']) if section else (count(''), None)
        row = dict(number=rule['number'] if number is None else number, limit=rule['limit'],
                   counts=counts, used=used, state=limit_state(used, rule['limit']) if section else 'ambiguous')
        if section is None:
            row['issues'] = ['하위 항목의 답변 구간을 구분할 수 없어 분량 확인이 필요합니다.']
        return row

    if generic:
        if not sections or (generic.get('expected_count') is not None and len(sections) != generic['expected_count']) or len({s['number'] for s in sections}) != len(sections):
            return [check(generic)]
        return [check(generic, section, section['number']) for section in sections]
    rows = []
    for rule in rules:
        if not rule['limit']:
            continue
        matches = [section for section in sections if section['number'] == rule['number']]
        unique = sum(other['number'] == rule['number'] for other in rules) == 1
        rows.append(check(rule, matches[0] if unique and len(matches) == 1 else None))
    return rows


def check_answer(body, question):
    """Check one body against a parsed question without rejecting a draft.

    limit/used/counts describe only the overall bound. Optional sub_limits rows
    describe child checks; their failures also contribute to the shared state.
    Unidentifiable child boundaries yield ambiguous with issues in those rows.
    """
    body = body or ''
    limit = question.get('limit') if question else None
    counts, used = measure(body, limit)
    state = limit_state(used, limit)
    row = dict(counts=counts, limit=limit, used=used, state=state)
    if question and question.get('sub_limits'):
        row['sub_limits'] = _sub_limit_checks(body, question['sub_limits'])
        if state not in ('ambiguous', 'over', 'below_min'):
            states = {sub['state'] for sub in row['sub_limits']}
            row['state'] = next((s for s in ('ambiguous', 'over', 'below_min') if s in states),
                                'ok' if states == {'ok'} else state)
    return row


def check_answers(markdown, questions):
    """Compare each numbered answer with its question's limit. Returns rows the UI and the fixer both use."""
    by_number = {q['number']: q for q in questions}
    rows = []
    for section in answer_sections(markdown):
        question = by_number.get(section['number'])
        rows.append(dict(number=section['number'], title=section['title'], **check_answer(section['body'], question)))
    return rows


def replace_answer(markdown, number, new_body):
    markdown = markdown or ''
    section = next((s for s in _answer_spans(markdown) if s['number'] == number), None)
    if section is None:
        return markdown
    heading = markdown[section['heading_start']:section['start']]
    ending = re.search(r'(\r\n|\r|\n)$', heading)
    newline = ending[1] if ending else '\n'
    prefix, suffix = markdown[:section['start']], markdown[section['end']:]
    if not ending:
        prefix += newline
    return prefix + newline + new_body.strip() + newline * (2 if suffix else 1) + suffix


def days_until(deadline, today=None):
    try:
        target = datetime.strptime((deadline or '')[:10], '%Y-%m-%d').date()
    except ValueError:
        return None
    return (target - (today or date.today())).days
