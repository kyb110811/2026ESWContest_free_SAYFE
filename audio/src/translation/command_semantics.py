"""Small source-bound command checks; no inference or translation model calls.

Unknown target constructions fail closed. These rules bind action, object and
polarity, and allow explicitly equivalent word orders rather than word bags.
"""
import re


PPE_TERMS = {
    'helmet': (r'(?:안전모|헬멧)', r'安全帽', r'mũ (?:bảo hộ|an toàn)'),
    'harness': (r'(?:추락\s*방지용\s*)?안전대', r'(?:防坠落)?安全带',
                r'dây (?:đai )?an toàn(?: chống rơi)?'),
}


def ppe_source_items(source):
    """Only a complete before-work wear command may generate a fallback."""
    item = '(?:' + '|'.join(t[0] for t in PPE_TERMS.values()) + ')'
    objects = rf'{item}(?:\s*(?:와|과|및|하고|랑|이랑|[,，])\s*{item})*'
    match = re.fullmatch(
        rf'\s*작업\s*(?:시작(?:하기)?\s*)?전(?:에)?\s*[,，]?\s*'
        rf'{objects}\s*(?:을|를)?\s*착용(?:하세요|하십시오|해\s*주세요|해요|해)\s*[.!。！]?\s*',
        source,
    )
    return [k for k, t in PPE_TERMS.items() if re.search(t[0], source)] if match else []


def command_roles(source):
    """Yield role fields for the existing Guard requirement structure."""
    if re.search(r'작업(?:을)?\s*(?:즉시\s*)?(?:중단|중지|정지|멈추)', source):
        yield dict(kind='stop_work', action='stop_work')
    if '대피' in source:
        yield dict(kind='evacuate_command', action='evacuate')
    if re.search(r'(?:안전모|헬멧|안전대).*착용', source):
        yield dict(kind='wear_ppe', action='wear',
                   target=[k for k, t in PPE_TERMS.items() if re.search(t[0], source)],
                   condition_sequence='before_event' if re.search(r'작업\s*(?:시작(?:하기)?\s*)?전', source) else None)
    if ('굴착기' in source and re.search(r'작업\s*반경', source)
            and re.search(r'(?:들어가|들어오|접근하)지\s*마|진입\s*금지|접근\s*금지', source)):
        yield dict(kind='excavator_radius',
                   action='approach' if '접근' in source else 'enter', polarity='prohibited')


def _positive_command(text, action, language):
    clauses = re.split(r'[。.!！?？,，;；]', text.lower())
    neg = r'不|别|勿|禁止|无需|无须|不得' if language == 'zh' else r'\b(?:không|đừng|cấm|chưa)\b'
    # Any opposite occurrence, even alongside a positive command, is unsafe.
    relevant = [c for c in clauses if re.search(action, c)]
    return bool(relevant) and all(not re.search(neg, c) for c in relevant)


def prohibited_action_preserved(text, language, action):
    """The negative marker must govern the action, including contradictions."""
    if language == 'zh':
        verb = r'(?:通行|通过|走过|过)' if action == 'pass' else r'(?:进入|靠近|接近)'
        pattern = r'(?:不要|请勿|禁止|不得|不准|别|严禁)(?:再|随意)?' + verb
    else:
        verb = r'(?:đi qua|qua lại|đi dưới)' if action == 'pass' else r'(?:đi vào|vào|tiếp cận|đến gần)'
        pattern = r'(?:không được|đừng|cấm|không nên)(?: phép)? ' + verb
    value = text.lower()
    matches = list(re.finditer(pattern, value))
    if not matches:
        return False
    # Remove governed actions; a separate permission/positive occurrence of
    # that action cannot be hidden by an unrelated negative instruction.
    remainder = re.sub(pattern, '', value)
    permission = (r'(?:可以|允许|请)' + verb if language == 'zh' else
                  r'(?:hãy|được phép|có thể) ' + verb)
    return not re.search(permission, remainder)


def _wear_preserved(req, text, language):
    zh = language == 'zh'
    value = text.lower().strip()
    value = re.sub(r'[，,。.!！;；、]', '' if zh else ' ', value)
    value = re.sub(r'\s+', '' if zh else ' ', value).strip()
    if re.search(r'착용\s*(?:하지|안|금지)', req['source_span']):
        return False
    before = req['condition_sequence'] == 'before_event'
    if zh:
        time = r'(?:在)?(?:开始)?(?:工作|作业|施工)(?:之前|前)'
        verb = r'(?:佩戴|穿戴|戴好|戴上|系好|系上|戴)'
        objects = [PPE_TERMS[k][1] for k in req['target']]
        if len(objects) == 1:
            body = verb + objects[0]
        else:
            a, b = objects
            body = rf'(?:{verb}{a}(?:和|及|并|与)(?:{verb})?{b}|{verb}{b}(?:和|及|并|与)(?:{verb})?{a})'
        body = r'(?:请|必须|务必|要)?' + body
        pattern = rf'(?:{time}{body}|{body}{time})' if before else body
    else:
        time = r'trước khi (?:bắt đầu )?(?:làm việc|công việc|thi công)'
        pieces = {k: (r'(?:đội) ' if k == 'helmet' else r'(?:đeo|thắt) ') + PPE_TERMS[k][2]
                  for k in req['target']}
        if len(pieces) == 1:
            body = next(iter(pieces.values()))
        else:
            a, b = pieces.values()
            body = rf'(?:{a} và {b}|{b} và {a})'
        body = r'(?:(?:hãy|phải|cần) )?' + body
        pattern = rf'(?:{time} {body}|{body} {time})' if before else body
    if before or re.fullmatch(pattern, value):
        return bool(re.fullmatch(pattern, value))
    # In compound instructions, other roles check the other clauses. Bind each
    # PPE object to a positive wear verb instead of full-matching the sentence.
    for item in req['target']:
        if zh:
            action = verb + r'(?:安全帽和|安全带和)?' + PPE_TERMS[item][1]
        else:
            action = pieces[item]
        if not _positive_command(text, action, language):
            return False
    return bool(req['target'])


def validate_command_role(req, text, language):
    """Return None for roles owned by the existing Guard."""
    kind = req['kind']
    zh = language == 'zh'
    if kind == 'wear_ppe':
        return _wear_preserved(req, text, language)
    if kind == 'stop_work':
        action = r'(?:停止|停下|暂停|中止)(?:作业|工作|施工)' if zh else r'(?:dừng|ngừng|dừng lại|ngừng lại) (?:công việc|làm việc|thi công)'
        opposite = r'(?:继续|恢复)(?:作业|工作|施工)|做(?:点|一点)' if zh else r'(?:tiếp tục|làm tiếp|làm việc một chút)'
        return (_positive_command(text, action, language)
                and not re.search(opposite, text.lower())
                and not re.search(r'(?:중단|중지|정지|멈추)\s*(?:하지|지\s*마)', req['source_span']))
    if kind == 'evacuate_command':
        action = r'(?:撤离|疏散|离开|逃离|逃到)' if zh else r'(?:sơ tán|rời khỏi|rời đi|thoát khỏi|chạy trốn)'
        return (_positive_command(text, action, language)
                and not re.search(r'대피\s*(?:하지|금지)', req['source_span']))
    if kind == 'excavator_radius':
        if zh:
            area = r'(?:挖掘机|挖土机)(?:的)?(?:作业|工作|操作|回转)(?:范围|半径|区域)(?:内)?'
            action = r'(?:靠近|接近)' if req['action'] == 'approach' else r'(?:进入)'
            ban = r'(?:请勿|禁止|不要|不得|严禁|不准)' + action
            pattern = rf'(?:{ban}{area}|{area}{ban})'
            if '이동 중' in req['source_span']:
                pattern = rf'(?:{pattern}|(?:挖掘机|挖土机)正在移动{ban}(?:作业|工作)半径内)'
            value = re.sub(r'[\s，,。.!！]', '', text)
        else:
            area = r'(?:phạm vi|bán kính|khu vực) (?:hoạt động|làm việc|vận hành) của (?:máy đào|máy xúc)'
            action = r'(?:tiếp cận|đến gần)' if req['action'] == 'approach' else r'(?:đi vào|vào)'
            ban = r'(?:không được|đừng|cấm) ' + action
            pattern = rf'(?:{ban} (?:trong |vào )?{area}|trong {area} {ban})'
            if '이동 중' in req['source_span']:
                pattern = rf'(?:{pattern}|(?:máy đào|máy xúc) đang di chuyển {ban} trong bán kính làm việc)'
            value = ' '.join(re.sub(r'[,.;!]', ' ', text.lower()).split())
        return bool(re.fullmatch(pattern, value))
    return None


def ppe_fallback(source, language):
    items = ppe_source_items(source)
    if not items:
        return None
    if language == 'zh':
        nouns = {'helmet': '安全帽', 'harness': '安全带'}
        return '作业前，请佩戴' + '和'.join(nouns[k] for k in items) + '。'
    actions = {'helmet': 'đội mũ bảo hộ', 'harness': 'đeo dây an toàn'}
    return 'Trước khi làm việc, hãy ' + ' và '.join(actions[k] for k in items) + '.'
