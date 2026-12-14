import pytest

from src.translation.verified_site_translations import (
    FUZZY_MATCH_MIN_SCORE,
    STT_ALIASES,
    VERIFIED_SITE_TRANSLATIONS,
    get_guarded_verified_translation,
    get_verified_translation,
    match_verified_translation,
)


def _canonical_for(text):
    translation = get_verified_translation(text)
    if translation is None:
        return None
    return next(
        source
        for source, expected in VERIFIED_SITE_TRANSLATIONS.items()
        if expected == translation
    )


@pytest.mark.parametrize("canonical", VERIFIED_SITE_TRANSLATIONS)
def test_all_canonical_sentences(canonical):
    assert _canonical_for(canonical) == canonical


@pytest.mark.parametrize("alias, canonical", STT_ALIASES.items())
def test_all_observed_aliases(alias, canonical):
    assert _canonical_for(alias) == canonical


@pytest.mark.parametrize(
    "observed, canonical",
    [
        ("여긴 접근근지니까 절대 들어오지 마.", "여긴 접근금지니까 절대 들어오지 마."),
        ("용답 들어가면 수정 안 돼? 취부 다시 확인해.", "용접 들어가면 수정 안 돼, 취부 다시 확인해."),
        (
            "용답 들어가면 수정 안 돼? 부재 위치 맞춤 및 고정 다시 확인해.",
            "용접 들어가면 수정 안 돼, 취부 다시 확인해.",
        ),
        ("양종, 추리니가, 아리전부, 피워.", "양중 중이니까 아래 전부 비워"),
        ("양정 중이니까 안의 전복이오.", "양중 중이니까 아래 전부 비워"),
        (
            "배면, 흔한 발견주의 주변. 여기 화기 엉덩이니까 불사용금지야.",
            "여기 화기엄금이니까 불 사용 금지야.",
        ),
    ],
)
def test_new_microphone_observations(observed, canonical):
    assert _canonical_for(observed) == canonical


@pytest.mark.parametrize(
    "opposite_or_incomplete",
    [
        "여긴 접근 가능하니까 들어와.",
        "용접 들어가도 수정할 수 있어, 확인 안 해도 돼.",
        "양중 중이지만 아래에 있어도 돼.",
        "여기 화기 엉덩이니까 불 사용해도 돼.",
        "여기 불사용금지라는 말은 잘못됐어.",
        "화기 엉덩이",
        "불사용금지",
    ],
)
def test_opposite_and_incomplete_phrases_do_not_match(opposite_or_incomplete):
    assert _canonical_for(opposite_or_incomplete) is None


def test_fuzzy_threshold_remains_unchanged():
    assert FUZZY_MATCH_MIN_SCORE == 0.78


def test_gold_2_uses_only_field_confirmed_canonical_source():
    canonical = "나라시까기 덜 됐어, 다시 한 번 밀어."
    assert canonical in VERIFIED_SITE_TRANSLATIONS
    assert "나라기까기 덜 됐어, 다시 한 번 밀어." not in VERIFIED_SITE_TRANSLATIONS
    assert _canonical_for("나라기까기 덜 됐어, 다시 한 번 밀어.") == canonical
    assert _canonical_for("나라시 가기 덜 됐어, 다시 한 번 밀어.") is None


def test_gold_2_verified_translation_preserves_surface_leveling_instruction():
    translated = get_verified_translation("나라시까기 덜 됐어, 다시 한 번 밀어.")
    assert translated == {
        "zh": "表面找平还没做好，再找平一遍。",
        "vi": "Bề mặt vẫn chưa được làm phẳng đạt yêu cầu, hãy làm phẳng lại một lượt nữa.",
    }


def test_lifting_hazard_evacuation_is_exact_verified_and_guarded():
    canonical = "지금 양중 작업중입니다. 아래 위험구역에서 모두 대피하세요."
    expected = {
        "zh": "目前正在进行吊装作业，请所有人员撤离下方危险区域。",
        "vi": "Hiện đang tiến hành công tác nâng hạ, tất cả mọi người hãy rời khỏi khu vực nguy hiểm phía dưới.",
    }
    match = match_verified_translation(canonical)
    assert match["canonical"] == canonical
    assert match["match_type"] == "exact"
    assert get_verified_translation(canonical) == expected

    guarded = get_guarded_verified_translation(canonical)
    assert guarded["verified_translation_used"] is True
    assert guarded["all_safe"] is True
    assert guarded["blocked"] is False
    assert guarded["zh"] == expected["zh"]
    assert guarded["vi"] == expected["vi"]


def test_lifting_hazard_evacuation_does_not_add_fuzzy_matching():
    assert get_verified_translation(
        "지금 양중 작업중입니다. 아래 위험구역에서 대기하세요."
    ) is None
