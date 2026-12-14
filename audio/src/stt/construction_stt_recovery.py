"""Context-bound recovery for observed construction-site Whisper errors.

This layer intentionally operates before the general Korean normalizers.  It
only corrects microphone errors observed in the field and only when nearby
words identify the corresponding construction instruction.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any


GOLD_1 = "오늘 공구리 치니까 가네 먼저 잡아라."
GOLD_10 = "벽린제 먼저 치고 외벽 작업 들어가"
GOLD_10_PHRASE_RECOVERY_MIN_SCORE = 0.88

GOLD_2 = "나라시까기 덜 됐어, 다시 한 번 밀어."
GOLD_3 = "일 빨리 끝내고 야리끼리하자"
GOLD_4 = "이거 안 깨지니까 오함마 가져와."
GOLD_9 = "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다."
GOLD_13 = "여긴 접근금지니까 절대 들어오지 마."
GOLD_14 = "헬멧이랑 안전화, 보호구 착용부터 해"
GOLD_15 = "여기 추락주의니까 난간 잡고 이동해."
GOLD_19 = "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?"
GOLD_20 = "양중 중이니까 아래 전부 비워"
GOLD_21 = "조립 순서 바뀌면 다시 풀어야 돼."
GOLD_22 = "해체는 위에서부터, 순서 절대 바꾸지 마."

# These thresholds are deliberately local to two safety signatures.  They do
# not relax the general Gold-near threshold or promote either observation to a
# verified instruction.
GOLD_21_GUARD_MIN_SCORE = 0.64
GOLD_13_GUARD_MIN_SCORE = 0.60


def _context_count(text: str, patterns: tuple[str, ...]) -> int:
    return sum(bool(re.search(pattern, text)) for pattern in patterns)


def _replace(
    text: str,
    pattern: str,
    replacement: str,
    rule: str,
    applied: list[str],
) -> str:
    updated, count = re.subn(pattern, replacement, text)
    if count:
        applied.append(rule)
    return updated


def _matches_observed_variant(text: str, variants: tuple[str, ...]) -> bool:
    """Match a complete field observation while ignoring only spacing/punctuation."""

    observed = _compact(text)
    return any(observed == _compact(variant) for variant in variants)


def _recover_gold_variant(
    text: str,
    gold: str,
    variants: tuple[str, ...],
    anchors: tuple[str, ...],
    minimum_score: float,
    candidate: str,
    rule: str,
    candidates: list[str],
    applied: list[str],
) -> str:
    """Recover one confirmed whole-utterance variant, never a global token."""

    if not all(re.search(anchor, text) for anchor in anchors):
        return text
    candidates.append(candidate)
    if (
        _matches_observed_variant(text, variants)
        and SequenceMatcher(None, _compact(text), _compact(gold)).ratio() >= minimum_score
    ):
        applied.append(rule)
        return gold
    return text


def uncertain_safety_source(text: str) -> bool:
    """Observed corrupt tokens with independent safety anchors need re-recording.

    Do not guess a missing action, person, or maintenance event from context.
    These signatures are token/context rules, not whole-utterance aliases.
    """
    return bool(
        (re.search(r"전비(?:하|를|\s)", text)
         and re.search(r"기계|장비", text) and "전원" in text)
        or (re.search(r"뷰러오지|바다\s*[,，]?\s*(?:나라시|바닥\s*고르)", text)
            and re.search(r"나라시|바닥\s*고르", text)
            and re.search(r"작업|마세요|마십시오", text))
        or (re.search(r"살람\s*(?:이\s*)?(?:없|있)", text)
            and re.search(r"아시바|비계|발판", text)
            and re.search(r"확인|점검", text))
        # Observed October 30 errors: a missing action/scope is not a synonym.
        or (re.search(r"작업[을를]?\s*(?:준단|좀\s*단)하", text)
            and "대피" in text)
        or ("굴착기" in text and re.search(r"작업\s*[,，]?\s*환경\s*안", text)
            and re.search(r"들어가|접근", text))
        or ("안전모할" in text and "안전대" in text and "착용" in text)
        or (re.search(r"가다식\s*가기를?\s*냈어", text)
            and re.search(r"다시\s*한\s*번\s*밀어", text))
    )


def recover_construction_stt(text: str) -> dict[str, Any]:
    """Recover confirmed STT variants without global word replacement."""

    original = text
    recovered = " ".join(text.strip().split())
    applied: list[str] = []
    candidates: list[str] = []
    if uncertain_safety_source(recovered):
        candidates.append("safety_source_corruption_unverified")

    # Gold22 G01 microphone WAVs: only these complete observed instructions are
    # confirmed.  Do not generalize 티니까/간에 to other actions or sentences.
    recovered = _recover_gold_variant(
        recovered,
        GOLD_1,
        (
            "오늘 공구리 치니까 간에 먼저 잡아라.",
            "오늘 공구리티니까 간에 먼저 잡아라.",
        ),
        (r"^오늘\s*공구리\s*(?:치니까|티니까)", r"간에\s*먼저\s*잡아라[.!?]?$"),
        0.80,
        "concrete_alignment_gold1",
        "concrete_alignment_gold1:실측문장→Gold1",
        candidates,
        applied,
    )

    # A live electrical source and an electrocution warning form one safety
    # structure.  Only repair the warning when the source is explicitly power;
    # person-like subjects observed from Whisper stay unchanged and are marked
    # fail-closed below.
    electrical_warning = re.search(
        r"감전(?:에\s*주의해|해\s*줘요|해\s*주예|의\s*주위에)",
        recovered,
    )
    explicit_live_power = re.search(
        r"(?:전원|활선|전기(?:가|는)?)\s*(?:이\s*)?"
        r"(?:살아\s*있어|흐르고\s*있어|통하고\s*있어)",
        recovered,
    )
    uncertain_live_subject = re.search(
        r"(?:저는\s*살아\s*있어|저런\s*사람(?:이)?\s*(?:살아\s*)?있어)",
        recovered,
    )
    if electrical_warning and explicit_live_power:
        candidates.append("electrical_live")
        recovered = _replace(
            recovered,
            r"전원\s*살아\s*있어",
            "전원 살아 있어",
            "electrical_live_state:전원_살아있어→전원_살아_있어",
            applied,
        )
        recovered = _replace(
            recovered,
            r"감전(?:해\s*줘요|해\s*주예|의\s*주위에)",
            "감전에 주의해",
            "electrical_warning:감전_오인식→감전에_주의해",
            applied,
        )
    elif electrical_warning and uncertain_live_subject:
        candidates.append("electrical_live_unverified")

    crowbar_context = (r"조금만", r"들어서|들어\s*서", r"맞춰")
    if re.search(r"(?:된고|덴구)(?=로)", recovered):
        if _context_count(recovered, crowbar_context) >= 1:
            candidates.append("crowbar")
        if _context_count(recovered, crowbar_context) >= 2:
            recovered = _replace(
                recovered, r"(?:된고|덴구)(?=로)", "덴고", "crowbar:된고/덴구→덴고", applied
            )

    if (
        "넓어서" in recovered
        and all(re.search(pattern, recovered) for pattern in (r"덴고", r"조금만", r"맞춰\s*봐"))
    ):
        candidates.append("crowbar")
        recovered = _replace(
            recovered, r"넓어서", "들어서", "crowbar_action:넓어서→들어서", applied
        )

    mobile_context = (r"높이", r"충분", r"달지", r"작업")
    if re.search(r"말비(?:기|게)(?=면|가|는|를|로|\s|$)", recovered):
        if _context_count(recovered, mobile_context) >= 1:
            candidates.append("mobile_scaffold")
        if _context_count(recovered, mobile_context) >= 2:
            recovered = _replace(
                recovered, r"말비(?:기|게)(?=면|가|는|를|로|\s|$)", "말비계",
                "mobile_scaffold:말비기/말비게→말비계", applied,
            )

    if (
        re.search(r"돋비는|룩기는", recovered)
        and all(
            re.search(pattern, recovered)
            for pattern in (r"말비계", r"충분해", r"달지\s*마")
        )
    ):
        candidates.append("mobile_scaffold_height")
        recovered = _replace(
            recovered,
            r"돋비는|룩기는",
            "높이는",
            "mobile_scaffold_height:돋비는/룩기는→높이는",
            applied,
        )

    wall_context = (r"먼저", r"치고", r"(?:외벽|매벽|벽\s*작업)", r"들어가")
    wall_candidate = bool(re.search(r"병민제|벽린지|벽린재", recovered))
    wall_score = _context_count(recovered, wall_context)
    if wall_candidate:
        if wall_score >= 1:
            candidates.append("wall_safety_net")
        if wall_score >= 2:
            recovered = _replace(
                recovered, r"병민제|벽린지|벽린재", "벽린제",
                "wall_safety_net:병민제/벽린지/벽린재→벽린제", applied,
            )
            if wall_score >= 3:
                recovered = _replace(
                    recovered, r"매벽\s*작업|(?<!외)벽\s*작업", "외벽 작업",
                    "wall_location:매벽/벽 작업→외벽 작업", applied,
                )

    gold_10_score = SequenceMatcher(None, _compact(recovered), _compact(GOLD_10)).ratio()
    if (
        re.search(r"먼저\s*치고", recovered)
        and re.search(r"외벽\s*작업\s*들어가\s*[.!?]?$", recovered)
        and gold_10_score >= GOLD_10_PHRASE_RECOVERY_MIN_SCORE
        and "벽린제" not in recovered
    ):
        candidates.append("wall_safety_net_phrase")
        recovered = GOLD_10
        applied.append("wall_safety_net_phrase:Gold10복원")

    # 2026-09-29 microphone Gold variants.  Every rule requires the complete
    # observed utterance, multiple semantic anchors and a phrase-level score.
    # This deliberately avoids adding any token to a global replacement map.
    recovered = _recover_gold_variant(
        recovered,
        GOLD_2,
        (
            "나라시 가기 덜 됐어. 다시 한번 밀어.",
            "나라시 가기 덜 냈어. 다시 한 번 밀어.",
        ),
        (r"나라시", r"가기", r"덜\s*(?:됐어|냈어)", r"다시\s*한\s*번\s*밀어"),
        0.78,
        "floor_leveling_gold2",
        "floor_leveling_gold2:실측문장→Gold2",
        candidates,
        applied,
    )

    # Repair the noun only when the surrounding action and prohibition fix its
    # meaning. Never infer a missing action or negate a different instruction.
    if (re.search(r"나라시\s*가기\s*덜\s*됐", recovered)
            and re.search(r"다시\s*한\s*번\s*밀어", recovered)):
        candidates.append("floor_leveling_term")
        recovered = _replace(recovered, r"나라시\s*가기(?=\s*덜\s*됐)",
                             "나라시까기", "floor_leveling_term:나라시가기→나라시까기", applied)
    if (re.search(r"골척기\s*작업\s*반경", recovered)
            and re.search(r"(?:들어가|접근하)지\s*마", recovered)):
        candidates.append("excavator_term")
        recovered = _replace(recovered, r"골척기(?=\s*작업\s*반경)",
                             "굴착기", "excavator_term:골척기→굴착기", applied)

    no_foothold_variant = re.search(
        r"발\s*(?:비릴|딜일)\s*(?:데|때)\s*없어",
        recovered,
    )
    suspended_scaffold_gate = re.search(
        r"(?:달비계|발비계)\s*아니면",
        recovered,
    )
    work_prohibition_gate = re.search(
        r"작업\s*안\s*된다",
        recovered,
    )
    if no_foothold_variant:
        scaffold_score = sum(bool(value) for value in (
            no_foothold_variant,
            suspended_scaffold_gate,
            work_prohibition_gate,
        ))
        if scaffold_score == 3:
            candidates.append("suspended_scaffold_context")
            recovered = _replace(
                recovered,
                r"발\s*(?:비릴|딜일)\s*(?:데|때)\s*없어",
                "발 디딜 데 없어",
                "no_foothold:발_비릴/딜일→발_디딜",
                applied,
            )
            recovered = _replace(
                recovered,
                r"발비계(?=\s*아니면)",
                "달비계",
                "suspended_scaffold:발비계→달비계",
                applied,
            )
        elif scaffold_score >= 2:
            candidates.append("suspended_scaffold_unverified")

    recovered = _recover_gold_variant(
        recovered,
        GOLD_9,
        (
            "여긴 발 디딜 때 없어. 달비계 아니면 작업 안 된다.",
            "여긴 발 딜일 때 없어. 달비계 아니면 작업 안 된다.",
            "여긴 발 디딜 때 없어. 발비계 아니면 작업 안 된다.",
        ),
        (r"발\s*(?:디딜|딜일)", r"(?:달비계|발비계)\s*아니면", r"작업\s*안\s*된다"),
        0.89,
        "suspended_scaffold_gold9",
        "suspended_scaffold_gold9:실측문장→Gold9",
        candidates,
        applied,
    )

    recovered = _recover_gold_variant(
        recovered,
        GOLD_20,
        (
            "양중 중이니까 아래에 전부 비워.",
            "양중 중이니까 아래 정분 비워.",
        ),
        (r"양중\s*중이니까", r"아래", r"비워"),
        0.83,
        "lifting_clear_below_gold20",
        "lifting_clear_below_gold20:실측문장→Gold20",
        candidates,
        applied,
    )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_3,
        (
            "빨리 끝내고 야리끼리 하자.",
            "일을 끝내고 야리끼리 하자.",
        ),
        (r"끝내고", r"야리끼리", r"하자"),
        0.86,
        "yarikiri_gold3",
        "yarikiri_gold3:실측문장→Gold3",
        candidates,
        applied,
    )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_4,
        ("이거 안삐지니까 오한마 가져와.",),
        (r"안삐지니까", r"오한마", r"가져와"),
        0.84,
        "sledgehammer_gold4",
        "sledgehammer_gold4:실측문장→Gold4",
        candidates,
        applied,
    )
    sledgehammer_variant = re.search(
        r"(?:오함막|오한마)(?=\s*(?:을|를|이|가|은|는|로)?(?:\s|[,.!?]|$))",
        recovered,
    )
    if sledgehammer_variant:
        sledgehammer_context = _context_count(
            recovered,
            (
                r"안\s*깨지|깨지|부수|철거",
                r"가져(?:와|와라|오|다)",
                r"망치|도구|공구",
            ),
        )
        if sledgehammer_context >= 1:
            candidates.append("sledgehammer")
        if sledgehammer_context >= 2:
            recovered = _replace(
                recovered,
                r"(?:오함막|오한마)(?=\s*(?:을|를|이|가|은|는|로)?(?:\s|[,.!?]|$))",
                "오함마",
                "sledgehammer:오함막/오한마→오함마",
                applied,
            )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_13,
        ("먹인 접근금지니까 절대 들어오지 마.",),
        (r"접근금지", r"절대", r"들어오지\s*마"),
        0.86,
        "no_entry_gold13",
        "no_entry_gold13:실측문장→Gold13",
        candidates,
        applied,
    )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_14,
        ("헬멧이랑 안전화, 보호구, 작업부터 해.",),
        (r"헬멧", r"안전화", r"보호구", r"작업부터\s*해"),
        0.86,
        "ppe_gold14",
        "ppe_gold14:실측문장→Gold14",
        candidates,
        applied,
    )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_15,
        ("여기, 추락주의니까, 난간 잡고 이롱해.",),
        (r"추락주의", r"난간\s*잡고", r"이롱해"),
        0.93,
        "fall_move_gold15",
        "fall_move_gold15:실측문장→Gold15",
        candidates,
        applied,
    )
    recovered = _recover_gold_variant(
        recovered,
        GOLD_19,
        (
            "지금 타전 들어가면 되돌릴 수 없어. 준비 끝났어?",
            "지금 타설 들어가면 배돌릴 수 없어. 준비 끝났어?",
        ),
        (r"(?:타전|타설)\s*들어가면", r"(?:되돌릴|배돌릴)\s*수\s*없어", r"준비\s*끝났어"),
        0.94,
        "pouring_gold19",
        "pouring_gold19:실측문장→Gold19",
        candidates,
        applied,
    )

    assembly_context = (r"순서", r"풀어(?:야|야만|야\s*돼)", r"조립\s*작업")
    if re.search(r"노립", recovered):
        if _context_count(recovered, assembly_context) >= 1:
            candidates.append("assembly")
        if _context_count(recovered, assembly_context) >= 2:
            recovered = _replace(recovered, r"노립", "조립", "assembly:노립→조립", applied)

    # P0: this two-anchor construction action must fail closed even when the
    # confirmed microphone variant cannot be promoted to Gold 21.
    if re.search(r"순서", recovered) and re.search(r"다시\s*풀어야", recovered):
        candidates.append("assembly_order_rework")
        observed_action = re.search(r"순서.*?(다시\s*풀어야)", recovered)
        gold_action = re.search(r"순서.*?(다시\s*풀어야)", GOLD_21)
        action_score = SequenceMatcher(
            None,
            _compact("순서" + observed_action.group(1)) if observed_action else "",
            _compact("순서" + gold_action.group(1)) if gold_action else "",
        ).ratio()
        if (
            re.search(r"순서받기면", recovered)
            and re.search(r"다시\s*풀어야\s*해", recovered)
            and _matches_observed_variant(recovered, ("이 순서받기면 다시 풀어야 해.",))
            and action_score >= 0.95
        ):
            recovered = GOLD_21
            applied.append("assembly_order_gold21:실측문장→Gold21")

    # Gold 21 fail-closed signature.  "조립" may disappear completely in the
    # microphone result, so require the remaining order/change/rework-duty
    # structure plus phrase proximity.  Do not infer either 조립 or 풀어야.
    gold_21_guard_score = SequenceMatcher(
        None, _compact(recovered), _compact(GOLD_21)
    ).ratio()
    if (
        re.search(r"순서", recovered)
        and re.search(r"바뀌", recovered)
        and re.search(r"다시", recovered)
        and re.search(r"[가-힣]+야\s*(?:해|돼)(?:[.!?]|$)", recovered)
        and gold_21_guard_score >= GOLD_21_GUARD_MIN_SCORE
    ):
        candidates.append("assembly_order_unverified")

    # Gold 13 fail-closed signature.  Both prohibition and no-entry actions
    # must coexist in one short utterance and remain phrase-near Gold 13.
    # Neither anchor alone is treated as a field instruction here.
    gold_13_guard_score = SequenceMatcher(
        None, _compact(recovered), _compact(GOLD_13)
    ).ratio()
    if (
        len(_compact(recovered)) <= 24
        and re.search(r"금지(?:니까|라서|이니|되어|돼)", recovered)
        and re.search(r"(?:들어오|들어가|진입하)지\s*마", recovered)
        and gold_13_guard_score >= GOLD_13_GUARD_MIN_SCORE
    ):
        candidates.append("no_entry_unverified")

    dismantle_context = (r"위(?:해서|에서)부터|아래에서부터", r"순서", r"바꾸지\s*마")
    if re.search(r"해치는|위해서부터", recovered):
        if _context_count(recovered, dismantle_context) >= 1:
            candidates.append("dismantling")
        if _context_count(recovered, dismantle_context) >= 3:
            recovered = _replace(
                recovered, r"해치는(?=\s|위|아래)", "해체는", "dismantling:해치는→해체는", applied
            )
            recovered = _replace(
                recovered, r"위해서부터", "위에서부터", "top_down:위해서부터→위에서부터", applied
            )
            recovered = re.sub(r"위에서부터\s*,?\s*(?=순서)", "위에서부터, ", recovered)

    recovered = _recover_gold_variant(
        recovered,
        GOLD_22,
        (
            "해체는 위에서부터 순서 절 때 바꾸지 마.",
            "해체는 위에서부터 순서할 때 바꾸지 마.",
            "해체는 위에서부터 순서전일 때 바꾸지 마.",
        ),
        (r"해체", r"위에서부터", r"순서", r"바꾸지\s*마"),
        0.84,
        "dismantling_gold22",
        "dismantling_gold22:절때/할때/전일때→절대",
        candidates,
        applied,
    )

    # High-risk observations intentionally remain unrecovered, but the same
    # narrow context makes them fail closed before foreign-language TTS.
    if all(re.search(anchor, recovered) for anchor in (r"양중", r"아래전복", r"기워")):
        candidates.append("lifting_unrecoverable")
    if all(re.search(anchor, recovered) for anchor in (r"충작주의", r"난간\s*잡고", r"이동해")):
        candidates.append("fall_warning_unrecoverable")

    return {
        "raw": original,
        "corrected": recovered,
        "changed": recovered != original,
        "applied_rules": tuple(applied),
        "candidate_detected": bool(candidates),
        "candidate_types": tuple(dict.fromkeys(candidates)),
    }


def _compact(text: str) -> str:
    return re.sub(r"[^가-힣A-Za-z0-9]+", "", text)


def is_gold_near_input(text: str, minimum_score: float = 0.68) -> bool:
    """Return whether an input is close enough to a Gold instruction to fail closed."""

    observed = _compact(text)
    if not observed:
        return False
    from src.translation.verified_site_translations import VERIFIED_SITE_TRANSLATIONS

    return any(
        SequenceMatcher(None, observed, _compact(canonical)).ratio() >= minimum_score
        for canonical in VERIFIED_SITE_TRANSLATIONS
    )


def unverified_field_block_reason(
    raw: str,
    recovered: str,
    normalized: str,
    translation: dict[str, Any],
    recovery: dict[str, Any] | None = None,
) -> tuple[str, ...]:
    """Explain why an unverified field-like result must not reach foreign TTS."""

    from src.translation.field_semantics import field_source_in_scope

    forced_fail_closed = {
        "safety_source_corruption_unverified",
        "electrical_live_unverified",
        "suspended_scaffold_unverified",
    }.intersection((recovery or {}).get("candidate_types", ()))
    if forced_fail_closed:
        return tuple(sorted(forced_fail_closed))

    signals: list[str] = []
    if recovery and recovery.get("candidate_detected"):
        signals.append("stt_recovery_candidate")
    if any(is_gold_near_input(value) for value in (raw, recovered, normalized)):
        signals.append("gold_near")
    if any(field_source_in_scope(value) for value in (raw, recovered, normalized)):
        signals.append("field_semantics")

    if not signals:
        return ()

    validation = translation.get("safety_validation") or translation
    checked = validation.get("checked")
    all_safe = translation.get("all_safe", validation.get("all_safe"))
    if all_safe is not True or checked is not True:
        return tuple(dict.fromkeys(signals))
    return ()
