from __future__ import annotations

from typing import Any


# =========================================================
# Safety Fallback
# =========================================================
#
# 목적:
#   NLLB 번역에서 핵심 안전 의미가 누락된 경우,
#   누락된 "안전 개념"만 보완한다.
#
# 원칙:
#   1. 평가문장 전체를 1:1 매핑하지 않는다.
#   2. Safety Guard가 검출한 concept 단위로만 동작한다.
#   3. 이미 정상적으로 번역된 의미는 수정하지 않는다.
#   4. 안전상 중요한 금지/정지/대피 등의 의미를 우선한다.
# =========================================================


SAFETY_FALLBACKS: dict[str, dict[str, str]] = {

    # -----------------------------------------------------
    # 작업 정지
    # -----------------------------------------------------
    "stop": {
        "zh": "请立即停止作业。",
        "vi": "Hãy dừng công việc ngay lập tức.",
    },

    # -----------------------------------------------------
    # 대피
    # -----------------------------------------------------
    "evacuate": {
        "zh": "请立即撤离。",
        "vi": "Hãy sơ tán ngay lập tức.",
    },

    # -----------------------------------------------------
    # 접근 / 진입 / 통행 금지
    # -----------------------------------------------------
    "no_entry": {
        "zh": "请勿进入或靠近危险区域。",
        "vi": "Không được vào hoặc tiếp cận khu vực nguy hiểm.",
    },

    # -----------------------------------------------------
    # 전원 차단
    # -----------------------------------------------------
    "power_off": {
        "zh": "请切断电源。",
        "vi": "Hãy ngắt nguồn điện.",
    },

    # -----------------------------------------------------
    # 환기
    # -----------------------------------------------------
    "ventilation": {
        "zh": "请保持通风。",
        "vi": "Hãy duy trì thông gió.",
    },

    # 환기 장치를 끄지 말 것
    "keep_ventilation_on": {
        "zh": "请勿关闭通风设备。",
        "vi": "Không được tắt thiết bị thông gió.",
    },

    # 환기 장치를 계속 작동
    "keep_ventilation_running": {
        "zh": "请保持通风设备持续运行。",
        "vi": "Hãy giữ thiết bị thông gió hoạt động liên tục.",
    },

    # -----------------------------------------------------
    # 안전모
    # -----------------------------------------------------
    "helmet": {
        "zh": "请佩戴安全帽。",
        "vi": "Hãy đội mũ bảo hộ.",
    },

    # -----------------------------------------------------
    # 유해가스
    # -----------------------------------------------------
    "gas": {
        "zh": "存在有害气体危险。",
        "vi": "Có nguy cơ khí có hại.",
    },

    # -----------------------------------------------------
    # 감전
    # -----------------------------------------------------
    "electric_shock": {
        "zh": "有触电危险。",
        "vi": "Có nguy cơ điện giật.",
    },

    # -----------------------------------------------------
    # 저산소
    # -----------------------------------------------------
    "low_oxygen": {
        "zh": "氧气浓度过低。",
        "vi": "Nồng độ oxy quá thấp.",
    },

    # -----------------------------------------------------
    # 안전거리
    # -----------------------------------------------------
    "safe_distance": {
        "zh": "请保持安全距离。",
        "vi": "Hãy giữ khoảng cách an toàn.",
    },

    # -----------------------------------------------------
    # 추락 방지
    # -----------------------------------------------------
    "fall_protection": {
        "zh": "请佩戴防坠落安全带。",
        "vi": "Hãy sử dụng dây an toàn chống rơi.",
    },

    # -----------------------------------------------------
    # 위험부에 손 넣지 않기
    # -----------------------------------------------------
    "hands_off": {
        "zh": "请勿将手伸入危险部位。",
        "vi": "Không được đưa tay vào khu vực nguy hiểm.",
    },

    # -----------------------------------------------------
    # 가연물 제거
    # -----------------------------------------------------
    "remove_flammable": {
        "zh": "请清除周围的易燃物。",
        "vi": "Hãy loại bỏ vật liệu dễ cháy xung quanh.",
    },

    # -----------------------------------------------------
    # 무단 장비 조작 금지
    # -----------------------------------------------------
    "no_operation": {
        "zh": "未经许可请勿操作设备。",
        "vi": "Không được vận hành thiết bị khi chưa được phép.",
    },

    # -----------------------------------------------------
    # 통로 / 작업구역 비우기
    # -----------------------------------------------------
    "keep_clear": {
        "zh": "请清空该区域的人员和物品。",
        "vi": "Hãy đưa người và vật dụng ra khỏi khu vực này.",
    },

    # -----------------------------------------------------
    # 자재 적치 금지
    # -----------------------------------------------------
    "no_material_storage": {
        "zh": "请勿在该区域堆放材料。",
        "vi": "Không được để vật liệu trong khu vực này.",
    },

    # -----------------------------------------------------
    # 작업 준비 완료 후 작업 시작
    # -----------------------------------------------------
    "start_work_after_prepare": {
        "zh": "准备工作完成后，请开始工作。",
        "vi": "Sau khi hoàn tất công tác chuẩn bị, hãy bắt đầu công việc.",
    },

    # -----------------------------------------------------
    # 콘크리트 타설
    # -----------------------------------------------------
    "concrete_pouring": {
        "zh": "浇筑混凝土。",
        "vi": "Đổ bê tông.",
    },

    # -----------------------------------------------------
    # 바닥 평탄화 작업 시작
    # -----------------------------------------------------
    "floor_leveling_start": {
        "zh": "开始进行地面找平作业。",
        "vi": "Bắt đầu công việc san phẳng mặt sàn.",
    },

    # -----------------------------------------------------
    # 벽면 시멘트 풀 바르기 작업 시작
    # -----------------------------------------------------
    "cement_wall_coating_start": {
        "zh": "开始在墙面涂抹水泥浆。",
        "vi": "Bắt đầu bôi hồ xi măng lên bề mặt tường.",
    },

    # -----------------------------------------------------
    # 자재를 벽체 쪽으로 운반
    # -----------------------------------------------------
    "material_move_to_wall": {
        "zh": "请将材料运送到墙体一侧。",
        "vi": "Hãy vận chuyển vật liệu đến phía tường.",
    },

    # -----------------------------------------------------
    # 자재 운반 후 통로 정리
    # -----------------------------------------------------
    "clear_path_after_transport": {
        "zh": "材料运输完成后，请清理通道。",
        "vi": "Sau khi vận chuyển vật liệu xong, hãy dọn sạch lối đi.",
    },

    # -----------------------------------------------------
    # 콘크리트 작업 전 주변 정리
    # -----------------------------------------------------
    "clear_area_for_concrete": {
        "zh": "进行混凝土作业前，请清理作业区域周围。",
        "vi": "Trước khi thi công bê tông, hãy dọn khu vực xung quanh.",
    },

    # -----------------------------------------------------
    # 콘크리트 작업 전 준비
    # -----------------------------------------------------
    "prepare_before_concrete": {
        "zh": "进行混凝土作业前，请完成作业准备。",
        "vi": "Trước khi thi công bê tông, hãy hoàn tất công tác chuẩn bị.",
    },

    # -----------------------------------------------------
    # 콘크리트 틀 작업 전 준비
    # -----------------------------------------------------
    "prepare_before_formwork": {
        "zh": "进行模板作业前，请完成作业准备。",
        "vi": "Trước khi làm công tác cốp pha, hãy hoàn tất công tác chuẩn bị.",
    },

    # -----------------------------------------------------
    # 작업용 발판 이동 전 준비
    # -----------------------------------------------------
    "prepare_before_scaffold_move": {
        "zh": "移动脚手架前，请完成作业准备。",
        "vi": "Trước khi di chuyển giàn giáo, hãy hoàn tất công tác chuẩn bị.",
    },

    # -----------------------------------------------------
    # 바닥 평탄화 전 바닥 상태 확인
    # -----------------------------------------------------
    "check_floor_before_leveling": {
        "zh": "进行地面找平前，请检查地面状况。",
        "vi": "Trước khi san phẳng mặt sàn, hãy kiểm tra tình trạng sàn.",
    },

    # -----------------------------------------------------
    # 자재 운반 후 바닥 평탄화 준비
    # -----------------------------------------------------
    "prepare_leveling_after_transport": {
        "zh": "材料运输完成后，请准备地面找平作业。",
        "vi": "Sau khi vận chuyển vật liệu xong, hãy chuẩn bị công việc san phẳng mặt sàn.",
    },

    # -----------------------------------------------------
    # 사람 존재 여부 확인
    # -----------------------------------------------------
    "person_check": {
        "zh": "请确认该区域是否有人。",
        "vi": "Hãy kiểm tra xem có người trong khu vực hay không.",
    },

    # -----------------------------------------------------
    # 접촉 금지
    # -----------------------------------------------------
    "no_touch": {
        "zh": "请勿触摸。",
        "vi": "Không được chạm vào.",
    },
}


def _normalize_sentence_end(text: str) -> str:
    text = text.strip()

    if not text:
        return ""

    if text[-1] not in ".!?。！？":
        text += "."

    return text


# Complete, reusable constructions for compound safety instructions.  They are
# selected from source concepts, never from an evaluation sentence ID or a
# Korean-to-answer lookup.  Replacing a failed unit with one of these prevents
# the old "append one missing word" behavior from creating contradictions.
COMPOUND_FALLBACKS: dict[str, dict[str, str]] = {
    "excavator_moving_keep_out": {
        "zh": "挖掘机正在移动。请勿进入作业半径内。",
        "vi": "Máy xúc đang di chuyển. Không được vào trong bán kính làm việc.",
    },
    "excavator_rear_keep_out": {
        "zh": "请勿靠近挖掘机后方。",
        "vi": "Không được tiếp cận phía sau máy xúc.",
    },
    "ventilate_before_entry": {
        "zh": "进入密闭空间前，请充分通风。",
        "vi": "Trước khi vào không gian kín, hãy thông gió đầy đủ.",
    },
    "gas_oxygen_measurement": {
        "zh": "作业前，请测量氧气浓度和有害气体浓度。",
        "vi": "Trước khi làm việc, hãy đo nồng độ oxy và khí độc.",
    },
    "gas_leak_evacuate_safe_area": {
        "zh": "怀疑发生气体泄漏。请撤离到安全区域。",
        "vi": "Nghi có rò rỉ khí. Hãy sơ tán đến khu vực an toàn.",
    },
    "electric_shock_power_off_before_work": {
        "zh": "有触电危险。切断电源后再作业。",
        "vi": "Có nguy cơ điện giật. Chỉ làm việc sau khi ngắt nguồn điện.",
    },
    "welding_remove_flammable": {
        "zh": "焊接作业前，请清除周围的易燃物。",
        "vi": "Trước khi hàn, hãy loại bỏ vật liệu dễ cháy xung quanh.",
    },
    "formwork_prepare_recheck_before_pouring": {
        "zh": "浇筑混凝土前，请再次检查模板作业准备。",
        "vi": "Trước khi đổ bê tông, hãy kiểm tra lại công tác chuẩn bị cốp pha.",
    },
    "material_transport_helmet_passage_move": {
        "zh": "运输材料的工人请佩戴安全帽，并经通道移动。",
        "vi": "Công nhân vận chuyển vật liệu phải đội mũ bảo hộ và di chuyển qua lối đi.",
    },
    "formwork_dismantle_scaffold_person_check": {
        "zh": "开始拆除模板时，请确认脚手架下方无人。",
        "vi": "Khi bắt đầu tháo dỡ cốp pha, hãy kiểm tra không có người dưới giàn giáo.",
    },
    "floor_leveling_no_pass": {
        "zh": "地面找平完成前，请勿从此处通行。",
        "vi": "Không được đi qua đây cho đến khi hoàn thành san phẳng mặt sàn.",
    },
    "formwork_dismantle_clear_below": {
        "zh": "开始拆除模板时，请清除下方区域的人员和物品。",
        "vi": "Khi bắt đầu tháo dỡ cốp pha, hãy dọn người và vật dụng khỏi khu vực phía dưới.",
    },
    "scaffold_helmet_check_before_climb": {
        "zh": "攀登脚手架前，请确认已佩戴安全帽。",
        "vi": "Trước khi leo lên giàn giáo, hãy kiểm tra đã đội mũ bảo hộ.",
    },
    "ventilation_device_start_for_gas": {
        "zh": "由于存在气体危险，请先启动通风设备。",
        "vi": "Vì có nguy cơ khí, hãy khởi động thiết bị thông gió trước.",
    },
    "keep_ventilation_until_work_end": {
        "zh": "请让通风设备持续运行至作业结束。",
        "vi": "Hãy giữ thiết bị thông gió hoạt động liên tục cho đến khi kết thúc công việc.",
    },
    "check_floor_before_leveling_profile": {
        "zh": "进行地面找平前，请检查地面状况。",
        "vi": "Trước khi san phẳng mặt sàn, hãy kiểm tra tình trạng sàn.",
    },
    "cement_coating_do_not_touch_wall": {
        "zh": "墙面正在涂抹水泥浆，请勿触摸墙面。",
        "vi": "Đang bôi hồ xi măng lên tường, không được chạm vào tường.",
    },
}


def _has_unrepresented_source_relation(
    source_text: str,
    requirements: list[dict[str, Any]],
) -> bool:
    """Reject spatial/conditional source relations the Phase-1 grammar did not capture."""
    represented_locations = {item.get("location") for item in requirements}
    represented_sequences = {item.get("condition_sequence") for item in requirements}
    if any(term in source_text for term in ("내부", "안쪽", "외부", "바깥")):
        return True
    if any(term in source_text for term in ("위쪽", "위 구역", "상부 구역")) \
            and not any(item.get("target") for item in requirements):
        return True
    if "아래" in source_text and "below_area" not in represented_locations:
        return True
    if any(term in source_text for term in ("올라가", "내려가", "위로 이동", "아래로 이동")) \
            and not any(item.get("direction") for item in requirements):
        return True
    temporal_markers = {
        "전에": ("before_pouring", "before_event"),
        "한 뒤": ("after_check", "after_pouring"),
        "한 후": ("after_check", "after_pouring"),
        "하고 나서": ("after_check",),
        "콘크리트치고": ("after_pouring",),
        "콘크리트 치고": ("after_pouring",),
        "공구리치고": ("after_pouring",),
        "공구리 치고": ("after_pouring",),
        "끝날 때까지": ("until_complete",),
        "하는 동안": ("during",),
    }
    for marker, accepted in temporal_markers.items():
        if marker in source_text and not any(value in accepted for value in represented_sequences):
            return True
    if any(term in source_text for term in ("하면", "하지 않으면")) \
            and not any(value for value in represented_sequences):
        return True
    return False


def _build_no_entry_candidate(
    source_text: str,
    language: str,
    requirement: dict[str, Any],
) -> str | None:
    targets = set(requirement["target"])
    sequence = requirement["condition_sequence"]
    passing = requirement["action"] == "pass"

    if sequence == "until_complete":
        if targets == {"heavy_equipment_work"} and "위험구역" in source_text.replace(" ", ""):
            return (
                "重型设备作业结束前，请勿进入危险区域。" if language == "zh" else
                "Không được vào khu vực nguy hiểm cho đến khi hoạt động của máy móc hạng nặng kết thúc."
            )
        if "floor_leveling" in targets:
            return (
                "地面找平完成前，请勿通过此处。" if language == "zh" else
                "Không được đi qua đây cho đến khi hoàn thành việc san phẳng mặt sàn."
            )
        if "concrete" in targets:
            return (
                "混凝土浇筑结束前，请勿进入该区域。" if language == "zh" else
                "Không được đi vào khu vực này cho đến khi hoàn thành việc đổ bê tông."
            )
        return None

    if sequence == "during":
        if "formwork" in targets and "해체" in source_text:
            return (
                "模板拆除作业期间，请勿进入下方区域。" if language == "zh" else
                "Trong khi tháo dỡ cốp pha, không được đi vào khu vực phía dưới."
            )
        if (requirement["location"] == "below_area"
                and any(term in source_text for term in ("상부", "위에서", "고소 작업", "위쪽 작업 구역"))):
            return (
                "高处作业期间，请勿进入下方区域。" if language == "zh" else
                "Trong khi làm việc trên cao, không được đi vào khu vực phía dưới."
            )
        return None

    if "lifted_load" in targets and requirement["location"] == "below_area":
        return (
            "不要通过起吊中的载荷下方。" if language == "zh" else
            "Không được đi qua phía dưới tải đang được nâng."
        )
    if targets == {"worksite"} and sequence is None:
        # Preserve the source action; do not invent an additional approach ban.
        action = ("通过" if passing else "进入") if language == "zh" else ("đi qua" if passing else "vào")
        return (f"请勿{action}作业区域。" if language == "zh" else
                f"Không được {action} khu vực làm việc.")
    if "guardrail" in targets and "없는" in source_text:
        area = "没有安全护栏的区域" if language == "zh" else "khu vực không có lan can an toàn"
    elif "scaffold" in targets and requirement["location"] == "below_area":
        area = "脚手架下方区域" if language == "zh" else "khu vực phía dưới giàn giáo"
    elif "concrete" in targets:
        area = "混凝土浇筑区域" if language == "zh" else "khu vực đổ bê tông"
    elif "formwork" in targets:
        area = "模板作业区域" if language == "zh" else "khu vực thi công cốp pha"
    elif requirement["location"] == "below_area":
        area = "下方区域" if language == "zh" else "khu vực phía dưới"
    elif targets:
        return None
    else:
        area = "危险区域" if language == "zh" else "khu vực nguy hiểm"

    if language == "zh":
        return f"请勿通过{area}。" if passing else f"请勿进入或靠近{area}。"
    return (f"Không được đi qua {area}." if passing else
            f"Không được đi vào hoặc tiếp cận {area}.")


def _build_person_check_candidate(
    source_text: str,
    language: str,
    requirement: dict[str, Any],
) -> str | None:
    targets = set(requirement["target"])
    absent = requirement["polarity"] == "presence_absent"
    if requirement["location"] != "around_entity":
        if targets != {"person"}:
            return None
        if absent:
            return (
                "请确认该区域内无人。" if language == "zh" else
                "Hãy kiểm tra để xác nhận không có người trong khu vực."
            )
        return SAFETY_FALLBACKS["person_check"][language]

    if targets != {"person", "frame_formwork"}:
        return None
    formwork = "거푸집" in source_text
    if language == "zh":
        entity = "模板" if formwork else "框架"
        return (f"请确认{entity}周围无人。" if absent else
                f"请确认{entity}周围是否有人。")
    entity = "cốp pha" if formwork else "khung"
    return (f"Hãy kiểm tra để xác nhận không có người ở xung quanh {entity}." if absent else
            f"Hãy kiểm tra xem có ai ở xung quanh {entity}.")


def _build_leveling_after_pouring_candidate(
    language: str,
    requirement: dict[str, Any],
) -> str | None:
    if (set(requirement["target"]) != {"concrete", "floor_leveling"}
            or requirement["action"] != "start_floor_leveling"
            or requirement["condition_sequence"] != "after_pouring"
            or requirement["polarity"] != "positive"):
        return None
    return (
        "混凝土浇筑完成后，开始进行地面找平作业。" if language == "zh" else
        "Sau khi đổ bê tông xong, bắt đầu công việc san phẳng mặt sàn."
    )


# Verified wording for the excavator work-radius prohibition (same pair that the
# regression fixtures already validate against the Guard).
_EXCAVATOR_RADIUS_NO_ENTRY: dict[str, str] = {
    "zh": "请勿进入挖掘机的作业范围内。",
    "vi": "Không được đi vào phạm vi hoạt động của máy đào.",
}

_STOP_TERMS = ("중단", "멈추", "중지", "정지")
_EVACUATE_TERMS = ("대피", "피난")
# A fixed "evacuate" sentence cannot carry a destination/route, so a source that
# names one is refused (the Guard then withholds it) instead of dropping it.
_DESTINATION_TERMS = (
    "밖", "바깥", "안전한", "곳", "장소", "구역", "지역", "대피소",
    "집결", "출구", "비상구", "방향", "쪽", "층", "계단",
)


def _names_destination(text: str) -> bool:
    return any(term in text for term in _DESTINATION_TERMS)


# The requirement extractor labels "중단하지 마세요" / "대피하지 마세요" as positive
# commands, so negation is refused here explicitly: a positive fixed sentence must
# never replace a prohibition or a "do not" clause.
_NEGATION_MARKERS = ("지 마", "지마", "지 말", "지말", "말고", "지 않", "않도록", "금지", "안 돼", "안돼", " 못")


def _has_negation(text: str) -> bool:
    return any(marker in text for marker in _NEGATION_MARKERS)


def _is_plain_positive_command(requirement: dict[str, Any]) -> bool:
    """A bare imperative: no negation, target, place, direction or condition."""
    return (
        requirement["polarity"] == "positive"
        and requirement["clause_role"] == "command"
        and requirement["coverage"] == "resolved"
        and not requirement["target"]
        and not requirement["location"]
        and not requirement["direction"]
        and not requirement["condition_sequence"]
    )


def _first_index(text: str, terms: tuple[str, ...]) -> int:
    positions = [text.find(term) for term in terms if term in text]
    return min(positions) if positions else -1


def _build_multi_role_candidate(
    source_text: str,
    language: str,
    requirements: list[dict[str, Any]],
) -> str | None:
    """Fixed, order-preserving candidates for the few role pairs that are one
    instruction (excavator radius) or two plain commands (stop work, evacuate).
    Any other combination is refused so the Guard still withholds it."""
    by_id = {item["id"]: item for item in requirements}
    if len(by_id) != len(requirements):
        return None

    if set(by_id) == {"role_excavator_radius", "role_no_entry"}:
        radius, entry = by_id["role_excavator_radius"], by_id["role_no_entry"]
        for item in (radius, entry):
            if (item["polarity"] != "prohibited" or item["action"] != "enter"
                    or item["location"] or item["direction"]
                    or item["condition_sequence"]):
                return None
        if list(entry["target"]) != ["excavator"] or radius["target"]:
            return None
        if "접근" in source_text:
            # "approach" is a different, unverified field instruction.
            return None
        return _EXCAVATOR_RADIUS_NO_ENTRY[language]

    if set(by_id) == {"role_stop_work", "role_evacuate_command"}:
        if not all(_is_plain_positive_command(item) for item in requirements):
            return None
        if _has_negation(source_text) or _names_destination(source_text):
            return None
        stop_at = _first_index(source_text, _STOP_TERMS)
        evacuate_at = _first_index(source_text, _EVACUATE_TERMS)
        # Only "stop work, then evacuate" in that source order.
        if stop_at < 0 or evacuate_at < 0 or stop_at > evacuate_at:
            return None
        return (SAFETY_FALLBACKS["stop"][language] + SAFETY_FALLBACKS["evacuate"][language]
                if language == "zh" else
                SAFETY_FALLBACKS["stop"][language] + " " + SAFETY_FALLBACKS["evacuate"][language])
    return None


def _build_role_preserving_candidate(
    source_text: str,
    language: str,
    requirements: list[dict[str, Any]],
) -> str | None:
    """Build one complete candidate, or refuse when every role cannot be expressed."""
    if not requirements or any(item["coverage"] != "resolved" for item in requirements):
        return None
    if _has_unrepresented_source_relation(source_text, requirements):
        return None
    if len(requirements) != 1:
        # Joining independently generated commands can change their roles, so
        # only the explicitly enumerated pairs are built.
        return _build_multi_role_candidate(source_text, language, requirements)

    requirement = requirements[0]
    kind = requirement["kind"]
    if kind in ("stop_work", "evacuate_command"):
        if not _is_plain_positive_command(requirement):
            return None
        if _has_negation(source_text):
            return None
        if kind == "evacuate_command" and _names_destination(source_text):
            return None
        return SAFETY_FALLBACKS["stop" if kind == "stop_work" else "evacuate"][language]
    if kind == "wear_ppe":
        from src.translation.command_semantics import ppe_fallback
        return ppe_fallback(source_text, language)
    if kind == "no_entry":
        return _build_no_entry_candidate(source_text, language, requirement)
    if kind == "no_storage":
        targets = set(requirement["target"])
        if "scaffold" in targets and requirement["location"] == "below_area":
            return (
                "脚手架下方不要堆放材料。" if language == "zh" else
                "Không được để vật liệu ở phía dưới giàn giáo."
            )
        if "material_transport" in targets:
            return (
                "材料运输区域不要堆放材料。" if language == "zh" else
                "Không được để vật liệu trong khu vực vận chuyển vật liệu."
            )
        if targets or requirement["location"]:
            return None
        return SAFETY_FALLBACKS["no_material_storage"][language]
    if kind == "person_check":
        return _build_person_check_candidate(source_text, language, requirement)
    if kind == "leveling_after_pouring":
        return _build_leveling_after_pouring_candidate(language, requirement)
    if kind == "check_before_pouring":
        targets = set(requirement["target"])
        if "preparation" not in targets:
            return None
        if language == "zh":
            return ("浇筑混凝土前，请再次检查模板作业准备。" if "formwork" in targets else
                    "浇筑混凝土前，请再次检查准备工作。")
        return ("Trước khi đổ bê tông, hãy kiểm tra lại công tác chuẩn bị cốp pha."
                if "formwork" in targets else
                "Trước khi đổ bê tông, hãy kiểm tra lại công tác chuẩn bị.")
    if kind == "pour_after_check":
        return (
            "确认准备工作后，请浇筑混凝土。" if language == "zh" else
            "Sau khi kiểm tra công tác chuẩn bị, hãy đổ bê tông."
        )
    if kind == "no_pouring":
        return "请勿浇筑混凝土。" if language == "zh" else "Không được đổ bê tông."
    if kind == "power_off_before_event":
        event_terms = {
            "정비": ("设备维护", "bảo trì thiết bị"),
            "점검": ("检查设备", "kiểm tra thiết bị"),
            "수리": ("维修设备", "sửa chữa thiết bị"),
            "작업": ("作业", "làm việc"),
        }
        event = next((value for key, value in event_terms.items() if key in source_text), None)
        if event is None:
            return None
        return (f"进行{event[0]}前，请切断电源。" if language == "zh" else
                f"Trước khi {event[1]}, hãy ngắt nguồn điện.")
    if kind == "start_after_preparation":
        if "ventilation_device" in requirement["target"]:
            return (
                "请运行通风设备，准备工作完成后再开始作业。" if language == "zh" else
                "Hãy vận hành thiết bị thông gió và chỉ bắt đầu công việc sau khi hoàn tất chuẩn bị."
            )
        return SAFETY_FALLBACKS["start_work_after_prepare"][language]
    return None


def _candidate_preserves_source_requirements(
    source_text: str,
    candidate: str,
    language: str,
    requirements: list[dict[str, Any]],
) -> bool:
    """Accept only a complete candidate that passes every source role and Guard."""
    from src.translation.safety_guard import validate_translation

    validation = validate_translation(
        source_text,
        candidate if language == "zh" else "",
        candidate if language == "vi" else "",
    )
    if validation[language + "_safe"] is not True:
        return False
    role_ids = {item["id"] for item in requirements}
    role_details = {
        item["concept"]: item for item in validation["details"]
        if item["concept"] in role_ids
    }
    return all(
        item["id"] in role_details and role_details[item["id"]][language + "_ok"] is True
        for item in requirements
    )


def apply_safety_fallback(
    chinese: str,
    vietnamese: str,
    zh_missing: list[str],
    vi_missing: list[str],
    source_text: str = "",
) -> dict[str, Any]:
    """Replace a failed language only with a source-bound, revalidated unit.

    Missing concept IDs alone cannot establish the original instruction. With
    no source, ambiguous bundles or failed revalidation, leave the text alone
    and let the final Guard withhold it. Never append a contradictory command.
    """

    final_zh = chinese.strip()
    final_vi = vietnamese.strip()

    zh_added: list[dict[str, str]] = []
    vi_added: list[dict[str, str]] = []

    if not source_text:
        return {"zh": final_zh, "vi": final_vi, "zh_added": [],
                "vi_added": [], "fallback_used": False}

    from src.translation.field_semantics import changed_field_instruction, field_contract
    from src.translation.verified_site_translations import get_guarded_verified_translation

    # Field fallbacks require the WHOLE source, never just a missing keyword.
    # In particular, a readiness question must not turn into "pour concrete".
    field_missing = any(c.startswith("field_") for c in zh_missing + vi_missing)
    if field_missing or (source_text and (
            field_contract(source_text) or changed_field_instruction(source_text))):
        candidate = get_guarded_verified_translation(source_text) if source_text else None
        if candidate and candidate["all_safe"] is True:
            if zh_missing:
                final_zh = candidate["zh"]
                zh_added.append({"concept": "field_complete_source", "text": final_zh})
            if vi_missing:
                final_vi = candidate["vi"]
                vi_added.append({"concept": "field_complete_source", "text": final_vi})
        return {
            "zh": final_zh, "vi": final_vi,
            "zh_added": zh_added, "vi_added": vi_added,
            "fallback_used": bool(zh_added or vi_added),
        }

    from src.translation.safety_guard import (
        detect_required_concepts, extract_source_requirements,
    )
    source_concepts = set(detect_required_concepts(source_text))
    source_requirements = extract_source_requirements(source_text)

    def repair(language, original, missing):
        if not missing or not set(missing).issubset(source_concepts):
            return original, []
        compounds = sorted(set(missing) & COMPOUND_FALLBACKS.keys())
        if len(compounds) > 1:
            return original, []
        if compounds:
            concept = compounds[0]
            candidate = COMPOUND_FALLBACKS[concept][language]
            added = [{"concept": concept, "text": candidate}]
        elif source_requirements:
            candidate = _build_role_preserving_candidate(
                source_text, language, source_requirements,
            )
            if not candidate:
                return original, []
            added = [{
                "concept": "+".join(item["id"] for item in source_requirements),
                "text": candidate,
            }]
        else:
            added = [{"concept": c, "text": SAFETY_FALLBACKS[c][language]}
                     for c in dict.fromkeys(missing) if c in SAFETY_FALLBACKS]
            candidate = " ".join(item["text"] for item in added)
        if not _candidate_preserves_source_requirements(
            source_text, candidate, language, source_requirements,
        ):
            return original, []
        return candidate, added

    final_zh, zh_added = repair("zh", final_zh, zh_missing)
    final_vi, vi_added = repair("vi", final_vi, vi_missing)

    return {
        "zh": final_zh,
        "vi": final_vi,
        "zh_added": zh_added,
        "vi_added": vi_added,
        "fallback_used": bool(
            zh_added or vi_added
        ),
    }


# English fallbacks are kept separate so the established dual fallback API and
# its ZH/VI outputs remain exactly as before.
ENGLISH_SAFETY_FALLBACKS: dict[str, str] = {
    "stop": "Stop work immediately.",
    "evacuate": "Evacuate immediately.",
    "no_entry": "Do not enter or approach the hazardous area.",
    "power_off": "Disconnect the power supply.",
    "electric_shock": "There is a risk of electric shock.",
    "gas": "There is a risk of hazardous gas.",
    "low_oxygen": "The oxygen concentration is too low.",
    "ventilation": "Maintain ventilation.",
    "keep_ventilation_on": "Do not turn off the ventilation equipment.",
    "keep_ventilation_running": "Keep the ventilation equipment running.",
    "safe_distance": "Keep a safe distance.",
    "fall_protection": "Wear fall-protection safety equipment.",
    "helmet": "Wear a safety helmet.",
    "remove_flammable": "Remove flammable materials from the surrounding area.",
    "no_operation": "Do not operate the equipment without permission.",
    "hands_off": "Do not put your hands into hazardous parts.",
    "keep_clear": "Keep people and objects clear of this area.",
    "no_material_storage": "Do not store materials in this area.",
    "no_touch": "Do not touch it.",
    "start_work_after_prepare": "Complete the preparation, then start work.",
    "concrete_pouring": "Pour concrete.",
    "floor_leveling_start": "Start leveling the floor.",
    "cement_wall_coating_start": "Start applying cement paste to the wall.",
    "material_move_to_wall": "Move the materials to the wall.",
    "clear_path_after_transport": "After transport, clear the path.",
    "clear_area_for_concrete": "Clear the area around the concrete work.",
    "prepare_before_concrete": "Prepare before concrete work.",
    "prepare_before_formwork": "Prepare before formwork work.",
    "prepare_before_scaffold_move": "Prepare before moving the scaffold.",
    "check_floor_before_leveling": "Check the floor before leveling it.",
    "prepare_leveling_after_transport": "After transport, prepare to level the floor.",
    "person_check": "Check whether there are people in the area.",
}


def apply_safety_fallback_triple(
    english: str,
    chinese: str,
    vietnamese: str,
    en_missing: list[str],
    zh_missing: list[str],
    vi_missing: list[str],
    source_text: str = "",
) -> dict[str, Any]:
    """Return language-specific fallback text for the additive triple path."""
    dual = apply_safety_fallback(
        chinese=chinese,
        vietnamese=vietnamese,
        zh_missing=zh_missing,
        vi_missing=vi_missing,
        source_text=source_text,
    )
    final_en = english.strip()
    en_added: list[dict[str, str]] = []
    for concept in en_missing:
        fallback_text = ENGLISH_SAFETY_FALLBACKS.get(concept, "").strip()
        if not fallback_text:
            continue
        final_en = (_normalize_sentence_end(final_en) + " " + fallback_text).strip()
        en_added.append({"concept": concept, "text": fallback_text})
    return {
        "en": final_en,
        "zh": dual["zh"],
        "vi": dual["vi"],
        "en_added": en_added,
        "zh_added": dual["zh_added"],
        "vi_added": dual["vi_added"],
        "fallback_used": bool(en_added) or dual["fallback_used"],
    }


# =========================================================
# 단독 테스트
# =========================================================

if __name__ == "__main__":

    tests = [
        {
            "zh": "试着保持安全.",
            "vi": "Đừng tiếp cận các thiết bị đào phía sau.",
            "zh_missing": ["no_entry"],
            "vi_missing": [],
        },
        {
            "zh": "让气候机关闭. 继续运行空气.",
            "vi": (
                "Đừng tắt máy thông gió. "
                "Hãy tiếp tục hoạt động máy thông gió."
            ),
            "zh_missing": ["keep_ventilation_on"],
            "vi_missing": [],
        },
        {
            "zh": "现在,我们有了风险.",
            "vi": "Có nguy cơ bị viêm.",
            "zh_missing": ["electric_shock"],
            "vi_missing": ["electric_shock"],
        },
    ]

    for test in tests:

        result = apply_safety_fallback(
            chinese=test["zh"],
            vietnamese=test["vi"],
            zh_missing=test["zh_missing"],
            vi_missing=test["vi_missing"],
        )

        print("=" * 70)
        print("ZH :", result["zh"])
        print("VI :", result["vi"])
        print("ZH ADDED :", result["zh_added"])
        print("VI ADDED :", result["vi_added"])
        print("USED :", result["fallback_used"])
