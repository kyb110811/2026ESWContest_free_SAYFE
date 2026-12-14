from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache


# ============================================================
# SAY:FE
# 건설현장 Gold Set 22개 문장 + 현장 확정 문장 번역 DB
#
# 중국어/베트남어 건설용어:
# 현장관리자 제공 용어집 기준 우선 적용
# ============================================================

VERIFIED_SITE_TRANSLATIONS = {

    # ========================================================
    # 1장. 현장은어
    # ========================================================

    "오늘 공구리 치니까 가네 먼저 잡아라.": {
        "zh": "今天要浇筑混凝土，先把直角和位置校准好。",
        "vi": "Hôm nay sẽ đổ bê tông, trước tiên hãy căn chỉnh góc vuông và vị trí cho chính xác.",
    },

    "나라시까기 덜 됐어, 다시 한 번 밀어.": {
        "zh": "表面找平还没做好，再找平一遍。",
        "vi": "Bề mặt vẫn chưa được làm phẳng đạt yêu cầu, hãy làm phẳng lại một lượt nữa.",
    },

    "일 빨리 끝내고 야리끼리하자": {
        "zh": "抓紧把活干完，然后做收尾处理。",
        "vi": "Nhanh chóng làm xong công việc rồi tiến hành hoàn thiện cuối.",
    },

    "이거 안 깨지니까 오함마 가져와.": {
        "zh": "这个砸不碎，把大锤拿来。",
        "vi": "Cái này đập không vỡ, mang búa tạ lại đây.",
    },

    "아시바 먼저 놓고 위에서 작업해": {
        "zh": "先把脚手架搭好，再到上面作业。",
        "vi": "Lắp giàn giáo trước rồi mới làm việc ở phía trên.",
    },

    "덴고로 조금만 들어서 맞춰봐": {
        "zh": "用撬棍稍微抬起一点，再对准位置。",
        "vi": "Dùng xà beng nâng lên một chút rồi căn chỉnh cho đúng vị trí.",
    },


    # ========================================================
    # 2장. 가설 / 설치 / 외장 핵심 용어
    # ========================================================

    "취부 안 맞으면 다음 공정 다 틀어진다.": {
        "zh": "定位安装不准确，后续工序都会出问题。",
        "vi": "Nếu lắp đặt căn chỉnh không chính xác, các công đoạn sau đều sẽ bị sai.",
    },

    "이 높이는 말비계면 충분해, 괜히 달지마": {
        "zh": "这个高度使用移动式脚手架就足够了，不要无谓地悬挂脚手架。",
        "vi": "Ở độ cao này dùng giàn giáo di động là đủ, đừng treo giàn giáo khi không cần thiết.",
    },

    "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다.": {
        "zh": "这里没有落脚的地方，不使用吊脚手架就不能作业。",
        "vi": "Ở đây không có chỗ đặt chân; nếu không dùng giàn giáo treo thì không được làm việc.",
    },

    "벽린제 먼저 치고 외벽 작업 들어가": {
        "zh": "先安装外墙防护网，再进行外墙作业。",
        "vi": "Lắp lưới an toàn tường trước, sau đó mới tiến hành công việc tường ngoài.",
    },

    "판넬 순서 잘못 올라갔어, 다시 내려.": {
        "zh": "面板吊装顺序错了，重新放下来。",
        "vi": "Thứ tự nâng các tấm panel lên bị sai, hãy hạ xuống lại.",
    },


    # ========================================================
    # 3장. 위치 / 부위 / 방향 / 안전지시
    # ========================================================

    "위험하니까 전부 작업중지해": {
        "zh": "有危险，所有人员停止作业。",
        "vi": "Có nguy hiểm, tất cả mọi người phải dừng công việc.",
    },

    "여긴 접근금지니까 절대 들어오지 마.": {
        "zh": "这里禁止进入，绝对不要进去。",
        "vi": "Khu vực này cấm vào, tuyệt đối không được đi vào.",
    },

    "헬멧이랑 안전화, 보호구 착용부터 해": {
        "zh": "先佩戴安全帽、安全鞋及其他防护用品。",
        "vi": "Trước tiên phải đội mũ bảo hộ, mang giày bảo hộ và các trang bị bảo hộ khác.",
    },

    "여기 추락주의니까 난간 잡고 이동해.": {
        "zh": "这里有坠落危险，移动时要抓稳护栏。",
        "vi": "Khu vực này có nguy cơ rơi ngã, hãy bám chắc lan can khi di chuyển.",
    },

    "전원 살아 있어, 감전에 주의해.": {
        "zh": "电源仍然带电，注意触电。",
        "vi": "Nguồn điện vẫn đang có điện, chú ý nguy cơ điện giật.",
    },

    "여기 화기엄금이니까 불 사용 금지야.": {
        "zh": "此处严禁明火，禁止使用火源。",
        "vi": "Khu vực này cấm lửa, không được sử dụng nguồn lửa.",
    },


    # ========================================================
    # 4장. 전문 작업 용어
    # ========================================================

    "용접 들어가면 수정 안 돼, 취부 다시 확인해.": {
        "zh": "一旦开始焊接就不能再修改，重新确认定位安装是否正确。",
        "vi": "Một khi bắt đầu hàn sẽ không thể sửa lại, hãy kiểm tra lại việc lắp đặt căn chỉnh.",
    },

    "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?": {
        "zh": "现在开始浇筑混凝土后就无法返工，准备工作都完成了吗？",
        "vi": "Nếu bắt đầu đổ bê tông bây giờ thì sẽ không thể làm lại, mọi công tác chuẩn bị đã hoàn tất chưa?",
    },

    "양중 중이니까 아래 전부 비워": {
        "zh": "正在进行吊装作业，下面区域所有人员撤离。",
        "vi": "Đang thực hiện công việc nâng hạ, tất cả mọi người phải rời khỏi khu vực phía dưới.",
    },

    "지금 양중 작업중입니다. 아래 위험구역에서 모두 대피하세요.": {
        "zh": "目前正在进行吊装作业，请所有人员撤离下方危险区域。",
        "vi": "Hiện đang tiến hành công tác nâng hạ, tất cả mọi người hãy rời khỏi khu vực nguy hiểm phía dưới.",
    },

    "조립 순서 바뀌면 다시 풀어야 돼.": {
        "zh": "如果组装顺序改变，就必须重新拆开。",
        "vi": "Nếu thay đổi trình tự lắp ráp thì phải tháo ra một lần nữa.",
    },

    "해체는 위에서부터, 순서 절대 바꾸지 마.": {
        "zh": "拆除作业必须从上往下进行，绝对不得改变作业顺序。",
        "vi": "Công việc tháo dỡ phải thực hiện từ trên xuống dưới, tuyệt đối không được thay đổi trình tự thi công.",
    },
}


def _normalize(text: str) -> str:
    """
    STT의 띄어쓰기/구두점 차이를 허용하되
    다른 문장을 fuzzy matching 하지는 않는다.
    """

    text = text.strip()

    # 공백 제거
    text = re.sub(r"\s+", "", text)

    # STT에서 흔히 달라질 수 있는 구두점 제거
    text = re.sub(
        r"[.,!?~…·,:;。！？，；：\"'“”‘’(){}\[\]]",
        "",
        text,
    )

    return text


# ============================================================
# Whisper STT에서 실제 확인된 오인식 별칭
#
# fuzzy matching은 사용하지 않는다.
# 실제 시험에서 확인된 표현만 명시적으로 canonical 문장에 연결한다.
# ============================================================

STT_ALIASES = {
    "여긴 접근근지니까 절대 들어오지 마": "여긴 접근금지니까 절대 들어오지 마.",

    # Gold 14와 작업 의미가 동일한 실마이크 어순. 전체 문장 alias로만
    # 허용하며 "작업/촬영부터" 같은 다른 행동에는 적용하지 않는다.
    "헬멧이랑 안전화, 보호구부터 착용해.": "헬멧이랑 안전화, 보호구 착용부터 해",
    "헬멧이랑 안전화, 보호구 부터 착용해.": "헬멧이랑 안전화, 보호구 착용부터 해",

    "용답 들어가면 수정 안 돼 취부 다시 확인해": "용접 들어가면 수정 안 돼, 취부 다시 확인해.",
    "용답 들어가면 수정 안 돼 부재 위치 맞춤 및 고정 다시 확인해": "용접 들어가면 수정 안 돼, 취부 다시 확인해.",

    "양종 추리니가 아리전부 피워": "양중 중이니까 아래 전부 비워",
    "양정 중이니까 안의 전복이오": "양중 중이니까 아래 전부 비워",

    # 실제 관측된 전체 발화만 허용한다. 두 안전 의미 조각 중 하나만
    # 남은 일반 문장이나 반대 의미 문장에는 적용하지 않는다.
    "배면 흔한 발견주의 주변 여기 화기 엉덩이니까 불사용금지야": "여기 화기엄금이니까 불 사용 금지야.",

    # Gold 2 전체문장 별칭만 허용한다. "나라시까기"나 일반 "까기"를
    # 토큰 단위로 치환하지 않는다.
    "나라기까기 덜 됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",
    "나라시가 기별됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",
    "바닥 고르기가 기별됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",

    "양종 중이니까 아래 전부 비워": "양중 중이니까 아래 전부 비워",

    "위험하니까 전부 작업중지에": "위험하니까 전부 작업중지해",
    "위험하니까 전부 작업 중지에": "위험하니까 전부 작업중지해",

    "나라시 깍이 덜 됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",
    "바닥 고르기 깍이 덜 됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",
    "나라시각이 발됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",
    "바닥 고르기각이 발됐어 다시 한 번 밀어": "나라시까기 덜 됐어, 다시 한 번 밀어.",


    "오늘 공구리 찌니까 간을 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",
    "오늘 콘크리트 찌니까 간을 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",

    "오늘 공구리치니까 갈래 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",
    "오늘 콘크리트치니까 갈래 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",
    "오늘 공구리치니까 간에 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",
    "오늘 콘크리트치니까 간에 먼저 잡아라": "오늘 공구리 치니까 가네 먼저 잡아라.",

    "여기 초락주의니까 난간 잡고 이동해": "여기 추락주의니까 난간 잡고 이동해.",
    "된고로 조금만 들어서 맞춰봐": "덴고로 조금만 들어서 맞춰봐",
    "판넬 순서 잘못 올라갔어 다시 내려": "판넬 순서 잘못 올라갔어, 다시 내려.",
    "일 빨리 끝나고 야리끼리 하자": "일 빨리 끝내고 야리끼리하자",
    "일 빨리 끝나고 야리끼리 하죠": "일 빨리 끝내고 야리끼리하자",
}


# 각 확정 문장에만 연결되는 현장용어 앵커다. 아래의 제한형 유사도
# 매칭은 이 앵커 중 하나가 남아 있을 때만 사용한다. 따라서 일반 문장이나
# 다른 안전지시가 우연히 검증 문장 중 하나로 치환되는 것을 막는다.
CANONICAL_ANCHORS = {
    "오늘 공구리 치니까 가네 먼저 잡아라.": ("공구리", "콘크리트"),
    "나라시까기 덜 됐어, 다시 한 번 밀어.": ("나라시까기", "나라시", "바닥고르기"),
    "일 빨리 끝내고 야리끼리하자": ("야리끼리",),
    "이거 안 깨지니까 오함마 가져와.": ("오함마", "대형망치"),
    "아시바 먼저 놓고 위에서 작업해": ("아시바", "비계"),
    "덴고로 조금만 들어서 맞춰봐": ("덴고", "된고"),
    "취부 안 맞으면 다음 공정 다 틀어진다.": ("취부",),
    "이 높이는 말비계면 충분해, 괜히 달지마": ("말비계", "우마"),
    "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다.": ("달비계",),
    "벽린제 먼저 치고 외벽 작업 들어가": ("벽린제",),
    "판넬 순서 잘못 올라갔어, 다시 내려.": ("판넬", "패널"),
    "위험하니까 전부 작업중지해": ("작업중지", "작업중단"),
    "여긴 접근금지니까 절대 들어오지 마.": ("접근금지",),
    "헬멧이랑 안전화, 보호구 착용부터 해": ("헬멧", "안전화", "보호구"),
    "여기 추락주의니까 난간 잡고 이동해.": ("추락", "초락", "난간"),
    "전원 살아 있어, 감전에 주의해.": ("감전", "전원"),
    "여기 화기엄금이니까 불 사용 금지야.": ("화기엄금", "불사용"),
    "용접 들어가면 수정 안 돼, 취부 다시 확인해.": ("용접",),
    "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?": ("타설",),
    "양중 중이니까 아래 전부 비워": ("양중", "양종", "양정"),
    # 관리자 확정 문장 그대로만 허용하고 fuzzy 후보에는 포함하지 않는다.
    "지금 양중 작업중입니다. 아래 위험구역에서 모두 대피하세요.": (),
    "해체는 위에서부터, 순서 절대 바꾸지 마.": ("해체",),
    "조립 순서 바뀌면 다시 풀어야 돼.": ("조립",),
}

FUZZY_MATCH_MIN_SCORE = 0.78
FUZZY_MATCH_MIN_MARGIN = 0.08


def _semantic_value(
    text: str,
    positive_markers: tuple[str, ...],
    negative_markers: tuple[str, ...],
):
    """상호 배타적인 의미가 명시된 경우에만 극성을 반환한다."""

    if any(marker in text for marker in negative_markers):
        return "negative"
    if any(marker in text for marker in positive_markers):
        return "positive"
    return None


def _has_semantic_conflict(observed: str, canonical: str) -> bool:
    """fuzzy 점수가 높아도 안전 의미가 반대인 후보는 제외한다."""

    observed = _normalize(observed)
    canonical = _normalize(canonical)

    # 위치 방향과 작업 순서는 서로 바뀌면 안 된다.
    exclusive_groups = (
        (("위에서", "상부에서", "위쪽에서"),
         ("아래에서", "하부에서", "아래쪽에서")),
        (("먼저", "우선"),
         ("나중", "나중에", "후에", "마지막에")),
    )
    for first, second in exclusive_groups:
        observed_first = any(marker in observed for marker in first)
        observed_second = any(marker in observed for marker in second)
        canonical_first = any(marker in canonical for marker in first)
        canonical_second = any(marker in canonical for marker in second)
        if (
            (observed_first and canonical_second)
            or (observed_second and canonical_first)
        ):
            return True

    # 같은 행동이 긍정/부정으로 뒤집힌 경우를 차단한다. 부정형을 먼저
    # 검사하여 "들어가지 말다" 안의 "들어가"를 긍정으로 보지 않는다.
    action_polarities = (
        (("놓고", "놓아", "설치해"),
         ("놓지마", "놓지말", "놓으면안", "설치하지마", "설치하지말", "설치금지")),
        (("들어가", "들어오", "진입해", "진입하"),
         ("들어가지마", "들어가지말", "들어오지마", "들어오지말",
          "진입하지마", "진입하지말", "진입금지", "접근금지")),
        (("사용해", "사용하", "사용가능"),
         ("사용하지마", "사용하지말", "사용금지", "사용하면안", "화기엄금")),
        (("접근해", "접근하", "접근가능"),
         ("접근하지마", "접근하지말", "접근금지", "접근하면안")),
    )
    for positive, negative in action_polarities:
        observed_value = _semantic_value(observed, positive, negative)
        canonical_value = _semantic_value(canonical, positive, negative)
        if (
            observed_value is not None
            and canonical_value is not None
            and observed_value != canonical_value
        ):
            return True

    return False


@lru_cache(maxsize=128)
def _source_forms(source: str) -> tuple[str, ...]:
    # The same sentence may arrive before or after either preprocessing stage.
    # These are whole-sentence equivalences, never substring replacements.
    from src.safety.construction_rules import normalize_construction_korean
    from src.translation.safety_preprocessor import preprocess_for_translation

    normalized = normalize_construction_korean(source)["normalized"]
    processed = preprocess_for_translation(source)["processed"]
    return tuple({_normalize(s) for s in (source, normalized, processed)})


def _same_instruction(observed: str, canonical: str) -> bool:
    """Only explicitly equivalent equipment names may differ in fuzzy input.

    All remaining content (including conditions, particles and action endings)
    must agree. Similarity alone cannot establish semantic equivalence. Unknown
    STT errors are left for NLLB/Guard instead of guessing an opposite command.
    """
    def skeleton(value: str) -> str:
        value = _normalize(value)
        for terms in (("아시바", "비계"), ("판넬", "패널"),
                      ("오함마", "대형망치"), ("덴고", "된고"),
                      ("양중", "양종", "양정")):
            for term in terms:
                value = value.replace(term, terms[0])
        return value

    return skeleton(observed) == skeleton(canonical)


def match_verified_translation(text: str):
    """
    현장관리자 제공 문장 또는 실제 확인된 STT 별칭과 일치할 경우
    검증된 ZH/VI 번역을 반환한다.

    완전 일치 별칭을 먼저 확인하고, 그 다음에만 현장용어 앵커가 있는
    고신뢰 발화 변형을 같은 확정 문장으로 연결한다.
    """

    normalized = _normalize(text)

    # 1. 관리자 원문 직접 매칭
    for source, translation in (
        VERIFIED_SITE_TRANSLATIONS.items()
    ):
        if _normalize(source) == normalized:
            return {"canonical": source, "translation": translation, "match_type": "exact"}

    # 2. 실제 확인된 Whisper 오인식 별칭 매칭
    for alias, canonical in STT_ALIASES.items():
        if _normalize(alias) == normalized:

            canonical_normalized = _normalize(
                canonical
            )

            for source, translation in (
                VERIFIED_SITE_TRANSLATIONS.items()
            ):
                if _normalize(source) == canonical_normalized:
                    return {"canonical": source, "translation": translation, "match_type": "alias"}

    for source, translation in VERIFIED_SITE_TRANSLATIONS.items():
        if normalized in _source_forms(source):
            return {"canonical": source, "translation": translation, "match_type": "normalized"}

    # 3. STT가 한두 음절을 틀린 경우의 제한형 문장 매칭
    #
    # 검증 문장 사이에서만 비교한다. 핵심 현장용어 앵커가 있어야 하고,
    # 최고 점수가 충분히 높으며 다음 후보보다도 뚜렷하게 높아야 한다.
    # 이 조건을 만족하지 않으면 기존 NLLB 경로를 그대로 사용한다.
    candidates = []
    for source, translation in VERIFIED_SITE_TRANSLATIONS.items():
        anchors = CANONICAL_ANCHORS[source]
        if not any(_normalize(anchor) in normalized for anchor in anchors):
            continue

        if _has_semantic_conflict(text, source):
            continue

        if not _same_instruction(text, source):
            continue

        score = SequenceMatcher(
            None,
            normalized,
            _normalize(source),
        ).ratio()
        candidates.append((score, source, translation))

    if not candidates:
        return None

    candidates.sort(reverse=True, key=lambda item: item[0])
    best_score, _source, best_translation = candidates[0]
    next_score = candidates[1][0] if len(candidates) > 1 else 0.0

    if (
        best_score >= FUZZY_MATCH_MIN_SCORE
        and best_score - next_score >= FUZZY_MATCH_MIN_MARGIN
    ):
        return {"canonical": _source, "translation": best_translation, "match_type": "fuzzy"}

    return None


def get_verified_translation(text: str):
    """Compatibility lookup; callers must validate before returning or speaking."""
    match = match_verified_translation(text)
    return dict(match["translation"]) if match else None


def get_guarded_verified_translation(text: str):
    """Shared UI/engine final gate; known STT aliases retain their source meaning."""
    match = match_verified_translation(text)
    if match is None:
        return None
    from src.translation.safety_guard import validate_translation

    candidate = match["translation"]
    validation = validate_translation(match["canonical"], candidate["zh"], candidate["vi"])
    blocked = validation["all_safe"] is not True
    return {
        **validation,
        "source": text,
        "canonical": match["canonical"],
        "match_type": match["match_type"],
        "zh": "" if blocked else candidate["zh"],
        "vi": "" if blocked else candidate["vi"],
        "raw_zh": candidate["zh"],
        "raw_vi": candidate["vi"],
        "blocked": blocked,
        "fallback_used": False,
        "verified_translation_used": True,
        "translation_time": 0.0,
    }
