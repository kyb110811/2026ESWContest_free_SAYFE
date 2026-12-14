from __future__ import annotations

import re
from typing import Any


# =========================================================
# Safety Semantic Guard
# =========================================================
#
# 목적
# - NLLB 번역에서 안전 핵심 의미가 누락되었는지 검사
# - 평가문장 전체를 1:1 매핑하지 않음
# - 위험/행동/금지/보호구 등의 의미 단위를 검사
#
# 주의
# - 이것은 완전한 의미 이해 모델이 아니라
#   안전 핵심 의미 보존 여부를 확인하는 rule-based guard
# =========================================================


SAFETY_CONCEPTS = {

    # -----------------------------------------------------
    # 작업 / 장비 즉시 정지
    # -----------------------------------------------------
    "stop": {
        "ko": [
            "멈추십시오",
            "작업을 멈추",
            "작업을 중단",
            "장비를 정지",
        ],
        "zh": [
            "停止",
            "停下",
        ],
        "vi": [
            "dừng",
            "ngừng",
        ],
    },

    # -----------------------------------------------------
    # 대피
    # -----------------------------------------------------
    "evacuate": {
        "ko": [
            "대피",
        ],
        "zh": [
            "撤离",
            "疏散",
            "离开",
            "逃离",
            "逃到",
        ],
        "vi": [
            "sơ tán",
            "rời",
            "thoát",
            "chạy trốn",
        ],
    },

    # -----------------------------------------------------
    # 접근 / 진입 / 통행 금지
    # -----------------------------------------------------
    "no_entry": {
        "ko": [
            "들어가지 마십시오",
            "들어오지 마십시오",
            "접근하지 마십시오",
            "통행하지 마십시오",
            "지나가지 마십시오",

            "들어가지 마세요",
            "들어오지 마세요",
            "접근하지 마세요",
            "다니지 마세요",
            "지나가지 마세요",
        ],
        "zh": [
            "不要进入",
            "禁止进入",
            "严禁进入",
            "不得进入",
            "禁止靠近",
            "别进入",
            "请勿进入",
            "不要靠近",
            "请勿靠近",
            "不要接近",
            "请勿接近",
            "不要通过",
            "请勿通过",
            "不要走",
            "别走",
            "不要过",
            "别过",
        ],
        "vi": [
            "đừng vào",
            "cấm đi vào",
            "cấm vào",
            "cấm tiếp cận",
            "không được vào",
            "đừng tiếp cận",
            "không được tiếp cận",
            "đừng đi",
            "không được đi",
        ],
    },

    # -----------------------------------------------------
    # 전원 차단
    # -----------------------------------------------------
    "power_off": {
        "ko": [
            "전원을 완전히 차단",
            "전원을 차단",
        ],
        "zh": [
            "切断电源",
            "关闭电源",
            "断电",
        ],
        "vi": [
            "tắt điện",
            "ngắt điện",
            "ngắt nguồn",
        ],
    },

    # -----------------------------------------------------
    # 감전
    # -----------------------------------------------------
    "electric_shock": {
        "ko": [
            "감전",
        ],
        "zh": [
            "触电",
            "电击",
        ],
        "vi": [
            "điện giật",
        ],
    },

    # -----------------------------------------------------
    # 유해가스 / 가스누출
    # -----------------------------------------------------
    "gas": {
        "ko": [
            "유해가스",
            "유해 가스",
            "해로운 가스",
            "가스 누출",
        ],
        "zh": [
            "有害气体",
            "危害气体",
            "气体泄漏",
            "气体泄露",
        ],
        "vi": [
            "khí độc",
            "khí có hại",
            "khí gây hại",
            "rò rỉ khí",
        ],
    },

    # -----------------------------------------------------
    # 가스가 새고 있다는 상황 설명 (번역문 의미 검증 전용)
    # "가스 누출"은 위의 gas가 담당한다. 여기서는 "가스가 새고 있습니다"처럼
    # gas에 걸리지 않던 서술이 오역(예: "끓고 있다")된 채 통과하는 것만 막는다.
    # 대체문(SAFETY_FALLBACKS)은 의도적으로 두지 않아 오역 시 방송을 보류한다.
    # -----------------------------------------------------
    "gas_leak": {
        "ko": [
            "가스가 새고",
            "가스가 새는",
            "가스가 새어",
            "가스가 새서",
            "가스가 샙니다",
            "가스가 샌다",
            "가스가 샐",
            "가스가 샜",
            "가스 새고",
        ],
        "zh": [
            "气体泄漏", "气体泄露", "气体在泄漏", "气体在泄露",
            "气体正在泄漏", "气体正在泄露", "气体外泄", "气体漏出",
            "煤气泄漏", "煤气泄露", "煤气在泄漏", "煤气正在泄漏",
            "燃气泄漏", "燃气泄露", "燃气在泄漏", "燃气正在泄漏",
            "瓦斯泄漏", "瓦斯泄露", "漏气",
        ],
        "vi": [
            "rò rỉ khí", "khí rò rỉ", "khí bị rò rỉ", "khí đang rò rỉ",
            "khí đang bị rò rỉ", "rò rỉ gas", "gas rò rỉ", "gas bị rò rỉ",
            "gas đang rò rỉ", "rò rỉ ga", "ga rò rỉ", "ga bị rò rỉ",
            "ga đang rò rỉ", "khí thoát ra", "gas thoát ra", "ga thoát ra",
            "khí bị rò", "khí đang rò", "rò khí", "rò gas",
        ],
    },

    # -----------------------------------------------------
    # 저산소
    # -----------------------------------------------------
    "low_oxygen": {
        "ko": [
            "산소 농도가 낮",
            "산소가 부족",
        ],
        "zh": [
            "氧气低",
            "氧气浓度低",
            "氧气浓度过低",
            "氧气含量低",
            "氧气含量过低",
            "低氧",
            "缺氧",
        ],
        "vi": [
            "oxy thấp",
            "thiếu oxy",
        ],
    },

    # -----------------------------------------------------
    # 환기 일반
    # -----------------------------------------------------
    "ventilation": {
        "ko": [
            "환기",
            "환기 장치",
        ],
        "zh": [
            "通风",
            "换气",
            "空气",
        ],
        "vi": [
            "thông gió",
        ],
    },

    # -----------------------------------------------------
    # 환기장치 정지 금지
    # "끄지 마십시오"의 부정 명령까지 확인
    # -----------------------------------------------------
    "keep_ventilation_on": {
        "ko": [
            "환기 장치를 끄지 마십시오",
            "환풍기 끄지 말고",
        ],
        "zh": [
            "请勿关闭",
            "不要关闭",
            "不要关",
            "别关闭",
            "别关",
        ],
        "vi": [
            "đừng tắt",
            "không tắt",
        ],
    },

    # -----------------------------------------------------
    # 환기장치 계속 운전
    # -----------------------------------------------------
    "keep_ventilation_running": {
        "ko": [
            "환기 장치를 계속 작동",
            "환풍기 계속 돌",
        ],
        "zh": [
            "继续运行",
            "继续通风",
            "保持通风",
        ],
        "vi": [
            "tiếp tục hoạt động",
            "tiếp tục thông gió",
            "duy trì thông gió",
            "hoạt động liên tục",
            "giữ thiết bị thông gió hoạt động liên tục",
        ],
    },

    # -----------------------------------------------------
    # 안전거리 확보
    # -----------------------------------------------------
    "safe_distance": {
        "ko": [
            "안전거리를 확보",
            "안전 거리",
        ],
        "zh": [
            "安全距离",
            "安全空间",
        ],
        "vi": [
            "khoảng cách an toàn",
        ],
    },

    # -----------------------------------------------------
    # 추락방지 안전대
    # -----------------------------------------------------
    "fall_protection": {
        "ko": [
            "안전대를 착용",
            "추락 방지용 안전대",
        ],
        "zh": [
            "安全带",
        ],
        "vi": [
            "dây an toàn",
            "dây đai an toàn",
        ],
    },

    # -----------------------------------------------------
    # 안전모
    # -----------------------------------------------------
    "helmet": {
        "ko": [
            "안전모",
            "하이바",
        ],
        "zh": [
            "安全帽",
        ],
        "vi": [
            "mũ bảo hộ",
            "mũ an toàn",
        ],
    },

    # -----------------------------------------------------
    # 가연물 제거
    # -----------------------------------------------------
    "remove_flammable": {
        "ko": [
            "가연물을 제거",
            "가연물 제거",
        ],
        "zh": [
            "易燃",
            "可燃",
            "清除",
            "移除",
        ],
        "vi": [
            "vật liệu dễ cháy",
            "chất dễ cháy",
            "loại bỏ",
        ],
    },

    # -----------------------------------------------------
    # 장비 조작 금지
    # -----------------------------------------------------
    "no_operation": {
        "ko": [
            "장비를 조작하지",
        ],
        "zh": [
            "不要操纵",
            "不要操作",
            "不得操作",
        ],
        "vi": [
            "không được điều khiển",
            "không điều khiển",
            "đừng điều khiển",
            "không được vận hành",
        ],
    },

    # -----------------------------------------------------
    # 위험부 손 투입 금지
    # -----------------------------------------------------
    "hands_off": {
        "ko": [
            "손을 넣지",
            "손을 대지",
        ],
        "zh": [
            "不要把手",
            "不要伸手",
            "别把手",
            "别伸手",
            "请勿将手伸入",
        ],
        "vi": [
            "đừng đưa tay",
            "không đưa tay",
            "không được đưa tay",
            "đừng chạm",
            "không chạm",
        ],
    },

    # -----------------------------------------------------
    # 자재 적치 금지
    # -----------------------------------------------------
    "no_material_storage": {
        "ko": [
            "자재 두지",
            "자재를 두지",
            "자재 쌓아두지",
            "자재를 쌓아두지",
        ],
        "zh": [
            "不要把材料",
            "不要堆",
            "不得堆",
            "不能放",
            "请勿在该区域堆放材料",
        ],
        "vi": [
            "đừng để vật liệu",
            "không để vật liệu",
            "không được để vật liệu",
            "đừng chất vật liệu",
            "không chất vật liệu",
        ],
    },

    # -----------------------------------------------------
    # 접촉 금지
    # -----------------------------------------------------
    "no_touch": {
        "ko": [
            "만지지 마십시오",
            "건드리지 마세요",
        ],
        "zh": [
            "不要碰",
            "别碰",
            "不要触摸",
            "请勿触摸",
        ],
        "vi": [
            "đừng chạm",
            "không chạm",
            "không được chạm",
            "không được chạm vào",
            "đừng sờ",
        ],
    },

    # -----------------------------------------------------
    # 작업 준비 완료 후 작업 시작
    # -----------------------------------------------------
    "start_work_after_prepare": {
        "ko": [
            "작업 준비가 끝나면 작업을 시작",
            "작업 준비 후 작업을 시작",
        ],
        "zh": [
            "准备完成后",
            "准备好后",
            "准备工作完成后",
            "开始工作",
        ],
        "vi": [
            "sau khi chuẩn bị",
            "sau khi chuẩn bị xong",
            "khi chuẩn bị xong",
            "bắt đầu công việc",
        ],
    },

    # -----------------------------------------------------
    # 콘크리트 타설
    # -----------------------------------------------------
    "concrete_pouring": {
        "ko": [
            "콘크리트를 타설",
            "콘크리트 타설",
        ],
        "zh": [
            "浇筑混凝土",
            "混凝土浇筑",
        ],
        "vi": [
            "đổ bê tông",
            "thi công bê tông",
        ],
    },

    # -----------------------------------------------------
    # 바닥 평탄화 작업 시작
    # -----------------------------------------------------
    "floor_leveling_start": {
        "ko": [
            "바닥을 평평하게 고르는 작업을 시작",
            "바닥 평탄화 작업을 시작",
        ],
        "zh": [
            "地面",
            "平整",
            "开始",
        ],
        "vi": [
            "sàn",
            "san phẳng",
            "bắt đầu",
        ],
    },

    # -----------------------------------------------------
    # 벽면 시멘트 풀 바르기 작업 시작
    # -----------------------------------------------------
    "cement_wall_coating_start": {
        "ko": [
            "시멘트 풀을 벽면에 바르는 작업",
            "벽면에 시멘트 풀을 바르는 작업",
        ],
        "zh": [
            "水泥浆",
            "墙面",
            "涂",
            "开始",
        ],
        "vi": [
            "hồ xi măng",
            "tường",
            "bôi",
            "bắt đầu",
        ],
    },

    # -----------------------------------------------------
    # 자재를 벽체 쪽으로 운반
    # -----------------------------------------------------
    "material_move_to_wall": {
        "ko": [
            "자재를 저쪽 벽체 쪽으로 운반",
            "벽체 쪽으로 자재 운반",
        ],
        "zh": [
            "材料",
            "墙",
            "运送",
            "运输",
        ],
        "vi": [
            "vật liệu",
            "tường",
            "vận chuyển",
        ],
    },

    # -----------------------------------------------------
    # 자재 운반 후 통로 정리
    # -----------------------------------------------------
    "clear_path_after_transport": {
        "ko": [
            "자재 운반이 끝나면 통로를 정리",
            "자재 운반 끝나면 통로 정리",
        ],
        "zh": [
            "运输",
            "通道",
            "清理",
            "整理",
        ],
        "vi": [
            "vận chuyển",
            "lối đi",
            "dọn",
        ],
    },

    # -----------------------------------------------------
    # 콘크리트 작업 전 주변 정리
    # -----------------------------------------------------
    "clear_area_for_concrete": {
        "ko": [
            "콘크리트 작업이 있으므로 작업 구역 주변을 정리",
            "콘크리트 작업 전에 주변을 정리",
        ],
        "zh": [
            "混凝土",
            "周围",
            "清理",
            "整理",
        ],
        "vi": [
            "bê tông",
            "khu vực",
            "dọn",
        ],
    },

    # -----------------------------------------------------
    # 콘크리트 작업 전 준비
    # -----------------------------------------------------
    "prepare_before_concrete": {
        "ko": [
            "콘크리트 작업을 시작하기 전에 작업 준비를 완료",
            "콘크리트 작업 전에 작업 준비",
        ],
        "zh": [
            "混凝土",
            "准备",
        ],
        "vi": [
            "bê tông",
            "chuẩn bị",
        ],
    },

    # -----------------------------------------------------
    # 콘크리트 틀 작업 전 준비
    # -----------------------------------------------------
    "prepare_before_formwork": {
        "ko": [
            "콘크리트 틀 작업을 시작하기 전에 작업 준비를 완료",
            "틀 작업 전에 작업 준비",
        ],
        "zh": [
            "模板",
            "准备",
        ],
        "vi": [
            "cốp pha",
            "ván khuôn",
            "chuẩn bị",
        ],
    },

    # -----------------------------------------------------
    # 작업용 발판 이동 전 준비
    # -----------------------------------------------------
    "prepare_before_scaffold_move": {
        "ko": [
            "작업용 발판을 이동하기 전에 작업 준비를 완료",
            "작업용 발판 옮길 작업 준비",
            "비계(작업용 발판) 옮길 작업 준비",
        ],
        "zh": [
            "脚手架",
            "移动",
            "准备",
        ],
        "vi": [
            "giàn giáo",
            "di chuyển",
            "chuẩn bị",
        ],
    },

    # -----------------------------------------------------
    # 바닥 평탄화 전 바닥 상태 확인
    # -----------------------------------------------------
    "check_floor_before_leveling": {
        "ko": [
            "바닥 평탄화 작업을 시작하기 전에 바닥 상태를 확인",
            "바닥을 평평하게 고르기 전에 바닥 확인",
        ],
        "zh": [
            "地面",
            "找平",
            "检查",
            "确认",
        ],
        "vi": [
            "sàn",
            "san phẳng",
            "kiểm tra",
        ],
    },

    # -----------------------------------------------------
    # 자재 운반 후 바닥 평탄화 준비
    # -----------------------------------------------------
    "prepare_leveling_after_transport": {
        "ko": [
            "자재 운반이 끝나면 바닥 평탄화 작업을 준비",
            "자재 운반 끝나면 바닥 평탄화 작업 준비",
        ],
        "zh": [
            "运输",
            "地面",
            "找平",
            "准备",
        ],
        "vi": [
            "vận chuyển",
            "sàn",
            "san phẳng",
            "chuẩn bị",
        ],
    },

    # -----------------------------------------------------
    # 작업구역 인원 확인
    # -----------------------------------------------------
    "person_check": {
        "ko": [
            "사람이 있는지 확인",
            "사람이 없는지 확인",
        ],
        "zh": [
            "检查",
            "确认",
            "有人",
            "没有人",
        ],
        "vi": [
            "kiểm tra",
            "xem có ai",
            "không có người",
        ],
    },

    # -----------------------------------------------------
    # 주변 / 아래쪽 비우기
    # -----------------------------------------------------
    "keep_clear": {
        "ko": [
            "사람과 물건을 치우십시오",
            "통로 비워",
            "아래쪽 비워",
        ],
        "zh": [
            "清除",
            "搬走",
            "移开",
        ],
        "vi": [
            "dọn",
            "di chuyển người",
            "đưa người",
        ],
    },
}


def _contains_any(
    text: str,
    keywords: list[str],
) -> bool:
    lowered = text.lower()

    return any(
        keyword.lower() in lowered
        for keyword in keywords
    )


# Source-specific sentence answers are deliberately not stored here.  These are
# reusable construction *meaning bundles*: the source clues select a bundle and
# every listed target-language unit must survive.  A bundle prevents a single
# word such as 安全帽 from incorrectly passing a transport instruction.
SEMANTIC_CONCEPTS: dict[str, dict[str, list[str]]] = {
    "excavator_moving_keep_out": {
        "ko": ["굴착기", "이동 중", "작업 반경"],
        "zh": ["挖掘机", "移动", "作业半径", "请勿进入"],
        "vi": ["máy xúc", "di chuyển", "bán kính", "không được vào"],
    },
    "excavator_rear_keep_out": {
        "ko": ["굴착기", "후방", "접근하지"],
        "zh": ["挖掘机", "后方", "请勿靠近"],
        "vi": ["máy xúc", "phía sau", "không được tiếp cận"],
    },
    "ventilate_before_entry": {
        "ko": ["밀폐 공간", "들어가기", "환기"],
        "zh": ["密闭空间", "进入", "充分通风"],
        "vi": ["không gian kín", "vào", "thông gió đầy đủ"],
    },
    "gas_oxygen_measurement": {
        "ko": ["산소", "가스 농도", "측정"],
        "zh": ["氧气浓度", "有害气体浓度", "测量"],
        "vi": ["nồng độ oxy", "khí độc", "đo"],
    },
    "gas_leak_evacuate_safe_area": {
        "ko": ["가스 누출", "안전구역", "대피"],
        "zh": ["气体泄漏", "安全区域", "撤离"],
        "vi": ["rò rỉ khí", "khu vực an toàn", "sơ tán"],
    },
    "electric_shock_power_off_before_work": {
        "ko": ["감전", "전원", "차단", "후 작업"],
        "zh": ["触电", "切断电源", "后", "作业"],
        "vi": ["điện giật", "ngắt nguồn", "sau khi", "làm việc"],
    },
    "welding_remove_flammable": {
        "ko": ["용접", "가연물", "제거"],
        "zh": ["焊接", "易燃物", "清除"],
        "vi": ["hàn", "vật liệu dễ cháy", "loại bỏ"],
    },
    "formwork_prepare_recheck_before_pouring": {
        "ko": ["타설", "거푸집", "준비", "다시 확인"],
        "zh": ["浇筑混凝土", "模板", "准备", "再次检查", "前"],
        "vi": ["đổ bê tông", "cốp pha", "chuẩn bị", "kiểm tra lại", "trước khi"],
    },
    "material_transport_helmet_passage_move": {
        "ko": ["자재를 운반", "작업자", "안전모", "통로", "이동"],
        "zh": ["材料", "运输", "工人", "安全帽", "通道", "移动"],
        "vi": ["vật liệu", "vận chuyển", "công nhân", "mũ bảo hộ", "lối đi", "di chuyển"],
    },
    "formwork_dismantle_scaffold_person_check": {
        "ko": ["거푸집", "해체", "비계", "사람이 없는지", "확인"],
        "zh": ["模板", "拆除", "脚手架", "无人", "确认"],
        "vi": ["cốp pha", "tháo dỡ", "giàn giáo", "không có người", "kiểm tra"],
    },
    "floor_leveling_no_pass": {
        "ko": ["바닥", "평평하게", "통행하지"],
        "zh": ["地面找平", "通行", "请勿"],
        "vi": ["san phẳng mặt sàn", "đi qua", "không được"],
    },
    "formwork_dismantle_clear_below": {
        "ko": ["거푸집", "해체", "아래쪽", "사람과 물건"],
        "zh": ["模板", "拆除", "下方", "清除"],
        "vi": ["cốp pha", "tháo dỡ", "phía dưới", "dọn"],
    },
    "scaffold_helmet_check_before_climb": {
        "ko": ["비계", "안전모", "올라가기", "확인"],
        "zh": ["脚手架", "安全帽", "攀登", "确认"],
        "vi": ["giàn giáo", "mũ bảo hộ", "leo", "kiểm tra"],
    },
    "ventilation_device_start_for_gas": {
        "ko": ["가스 위험", "환기 장치", "먼저", "작동"],
        "zh": ["气体", "通风设备", "先", "启动"],
        "vi": ["nguy cơ khí", "thiết bị thông gió", "trước", "khởi động"],
    },
    "keep_ventilation_until_work_end": {
        "ko": ["작업이 끝날 때까지", "환기 장치", "계속 작동"],
        "zh": ["作业结束", "通风设备", "持续运行"],
        "vi": ["kết thúc công việc", "thiết bị thông gió", "hoạt động liên tục"],
    },
    "check_floor_before_leveling_profile": {
        "ko": ["바닥 평탄화", "전에", "바닥 상태", "확인"],
        "zh": ["地面找平", "前", "地面状况", "检查"],
        "vi": ["san phẳng mặt sàn", "trước khi", "tình trạng sàn", "kiểm tra"],
    },
    "cement_coating_do_not_touch_wall": {
        "ko": ["시멘트 풀", "벽면", "바르는 중", "만지지"],
        "zh": ["水泥浆", "墙面", "涂抹", "请勿触摸"],
        "vi": ["hồ xi măng", "tường", "bôi", "không được chạm"],
    },
}


def _all_source_clues(text: str, clues: list[str]) -> bool:
    return all(clue in text for clue in clues)


# High-confidence role grammar for construction safety commands. This is
# intentionally bounded: unsupported safety structures fail closed instead of
# pretending that keyword presence proves semantic equivalence.
_ROLE_ENTITIES: dict[str, dict[str, list[str]]] = {
    "concrete": {"ko": ["콘크리트", "타설"], "zh": ["混凝土", "浇筑"], "vi": ["bê tông"]},
    "formwork": {"ko": ["거푸집", "틀 작업", "틀,"], "zh": ["模板"], "vi": ["cốp pha", "ván khuôn"]},
    # A bare Korean "틀" may mean a frame or concrete formwork.  Only use
    # this bounded category when it is explicitly the location of a person
    # check; accepting both families avoids inventing a narrower source noun.
    "frame_formwork": {
        "ko": ["틀 주변", "틀 주위", "틀 근처", "거푸집 주변", "거푸집 주위", "거푸집 근처"],
        "zh": ["框架", "模板"],
        "vi": ["khung", "cốp pha", "ván khuôn"],
    },
    "heavy_equipment_work": {
        "ko": ["중장비 작업", "대형 건설 장비 작업"],
        "zh": ["大型建筑设备工作", "大型施工设备作业", "重型设备作业"],
        "vi": ["công việc của thiết bị hạng nặng", "hoạt động của máy móc hạng nặng"],
    },
    # The suspended/lifted state is part of the hazard target. A generic
    # lower area is not equivalent to the area below a lifted load.
    "lifted_load": {
        "ko": [
            "인양 중인 하중", "인양중인 하중", "인양 중인 화물",
            "들어 올리고 있는 화물", "들어 올리는 하중", "매달린 하중",
        ],
        "zh": [
            "起吊中的载荷", "吊起的载荷", "悬吊载荷", "正在吊运的载荷",
            "正在吊起的货物", "上升的货物",
        ],
        "vi": [
            "tải đang được nâng", "tải trọng đang được nâng",
            "vật đang được nâng", "hàng đang được nâng",
            "vật nâng đang treo", "tải treo",
            "những thứ đang được nâng",
        ],
    },
    "worksite": {"ko": ["작업장", "작업 현장"], "zh": ["作业区域", "作业场所", "施工现场", "工作场所"], "vi": ["khu vực làm việc", "công trường", "nơi làm việc"]},
    "preparation": {"ko": ["준비"], "zh": ["准备"], "vi": ["chuẩn bị"]},
    "guardrail": {"ko": ["안전난간"], "zh": ["护栏", "栏杆"], "vi": ["lan can", "hàng rào"]},
    "excavator": {"ko": ["굴착기"], "zh": ["挖掘机", "挖土机"], "vi": ["máy đào", "máy xúc"]},
    "scaffold": {"ko": ["비계", "작업용 발판"], "zh": ["脚手架", "工作平台"], "vi": ["giàn giáo", "sàn công tác"]},
    "material_transport": {"ko": ["자재 운반"], "zh": ["材料运输", "搬运材料"], "vi": ["vận chuyển vật liệu"]},
    "floor_leveling": {"ko": ["바닥 고르", "바닥 평탄", "바닥을 평평"], "zh": ["地面找平", "地面平整"], "vi": ["san phẳng", "làm phẳng sàn"]},
    "ventilation_device": {"ko": ["환기 장치", "환풍기"], "zh": ["通风设备", "通风机"], "vi": ["thiết bị thông gió", "quạt thông gió"]},
}


def _source_entities(text: str) -> list[str]:
    return [
        name for name, terms in _ROLE_ENTITIES.items()
        if name != "frame_formwork" and _contains_any(text, terms["ko"])
    ]


def _source_around_entity(text: str) -> str | None:
    """Return a concrete entity that is explicitly governed by AROUND."""
    if re.search(r"(?:거푸집|(?<![가-힣A-Za-z0-9])틀)\s*(?:의\s*)?(?:주변|주위|근처)", text):
        return "frame_formwork"
    return None


def _role_requirement(kind: str, source_span: str, *, action: str,
                      target: list[str] | None = None, polarity: str = "positive",
                      clause_role: str = "command", location: str | None = None,
                      direction: str | None = None,
                      condition_sequence: str | None = None,
                      coverage: str = "resolved") -> dict[str, Any]:
    return {
        "id": f"role_{kind}", "kind": kind, "target": target or [],
        "action": action, "polarity": polarity, "clause_role": clause_role,
        "location": location, "direction": direction,
        "condition_sequence": condition_sequence, "source_span": source_span,
        "coverage": coverage,
    }


_CONDITIONAL_SOURCE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "gas_detected",
        "if",
        re.compile(
            r"(?:유해\s*)?가스(?:가|를)?\s*"
            r"(?:감지되면|감지된다면|감지될\s*경우|검출되면|검출될\s*경우)"
        ),
    ),
    (
        "not_ventilated",
        "unless",
        re.compile(
            r"환기(?:가)?\s*(?:되지\s*않으면|되지\s*않을\s*경우|"
            r"하지\s*않으면|하지\s*않을\s*경우|안\s*되면)"
        ),
    ),
    (
        "no_guardrail",
        "unless",
        re.compile(
            r"안전\s*난간(?:이|가)?\s*(?:없으면|없다면|없을\s*경우|"
            r"설치(?:되어)?\s*있지\s*않으면|설치(?:되어)?\s*있지\s*않을\s*경우)"
        ),
    ),
    (
        "power_not_off",
        "unless",
        re.compile(
            r"전원을?\s*(?:차단하지\s*않으면|차단하지\s*않을\s*경우|"
            r"끄지\s*않으면|끄지\s*않을\s*경우)"
        ),
    ),
)


def _source_command_after_condition(text: str, end: int) -> tuple[str, str] | None:
    """Return only the main-clause action/polarity after a known condition."""
    command = text[end:].lstrip(" ,，.。")
    if re.search(r"(?:즉시\s*)?대피(?:하|해|하세요|하십시오)", command):
        return "evacuate", "positive"
    if re.search(r"작업을?\s*시작하지\s*마", command):
        return "start_work", "prohibited"
    if re.search(r"작업(?:을)?\s*하지\s*마", command):
        return "work", "prohibited"
    if re.search(r"정비(?:를)?\s*하지\s*마", command):
        return "maintain", "prohibited"
    match = re.search(r"(들어가|들어오|접근하|통행하|지나가|다니)지\s*마", command)
    if match:
        action = "pass" if match.group(1) in ("통행하", "지나가", "다니") else "enter"
        return action, "prohibited"
    return None


def _extract_conditional_requirement(text: str) -> dict[str, Any] | None:
    """Extract a bounded IF/UNLESS relation without promoting its event."""
    for condition, sequence, pattern in _CONDITIONAL_SOURCE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        command = _source_command_after_condition(text, match.end())
        if command is None:
            return None
        action, polarity = command
        return _role_requirement(
            f"conditional_{condition}", text, action=action,
            polarity=polarity, clause_role="command",
            condition_sequence=sequence,
        )
    return None


def extract_source_requirements(korean_text: str) -> list[dict[str, Any]]:
    """Extract command/condition roles from a limited Korean safety grammar."""
    text = " ".join(korean_text.split())
    requirements: list[dict[str, Any]] = []
    from src.translation.command_semantics import command_roles
    for role in command_roles(text):
        requirements.append(_role_requirement(source_span=text, **role))
    conditional_requirement = _extract_conditional_requirement(text)
    if conditional_requirement:
        requirements.append(conditional_requirement)
    no_entry_match = re.search(r"(들어가|들어오|접근하|통행하|지나가|다니)지\s*마", text)
    if no_entry_match:
        sequence = ("until_complete" if "끝날 때까지" in text else
                    "during" if any(x in text for x in ("하는 동안", "작업 중", "중이니까")) else None)
        action = "pass" if no_entry_match.group(1) in ("통행하", "지나가", "다니") else "enter"
        requirements.append(_role_requirement(
            "no_entry", text, action=action, target=_source_entities(text),
            polarity="prohibited",
            location="below_area" if re.search(r"(?:아래(?:쪽|\s*구역)?|밑)(?:으로|에|에는|를)?", text) else None,
            condition_sequence=sequence,
        ))
    if re.search(r"(?:자재를?\s*)?(?:두|쌓아\s*두)지\s*마", text):
        requirements.append(_role_requirement(
            "no_storage", text, action="store", target=_source_entities(text),
            polarity="prohibited", location="below_area" if re.search(r"(?:밑|아래)", text) else None,
        ))
    match = re.search(r"사람이?\s*(있는지|없는지)\s*(?:다시\s*)?(?:확인|점검)", text)
    if match:
        around_entity = _source_around_entity(text[:match.end()])
        targets = ["person"] + ([around_entity] if around_entity else [])
        requirements.append(_role_requirement(
            "person_check", text if around_entity else match.group(0),
            action="check", target=targets,
            polarity="presence_absent" if match.group(1) == "없는지" else "presence_unknown",
            location="around_entity" if around_entity else None,
        ))
    pouring_then_leveling = re.search(
        r"(?:콘크리트|공구리)\s*치고|"
        r"콘크리트를?\s*타설(?:한)?\s*(?:후|뒤)",
        text,
    )
    leveling_start = re.search(
        r"(?:바닥(?:을\s*평평하게\s*고르|\s*고르|\s*평탄화)|"
        r"바닥\s*평탄화|나라시).{0,16}(?:시작|들어갑)",
        text,
    )
    if pouring_then_leveling and leveling_start and pouring_then_leveling.end() <= leveling_start.start():
        requirements.append(_role_requirement(
            "leveling_after_pouring", text, action="start_floor_leveling",
            target=["concrete", "floor_leveling"],
            condition_sequence="after_pouring",
        ))
    if re.search(r"(?:콘크리트\s*)?타설(?:하기)?\s*전에", text) and re.search(r"(?:다시\s*)?(?:확인|점검)", text):
        requirements.append(_role_requirement(
            "check_before_pouring", text, action="check", target=_source_entities(text),
            condition_sequence="before_pouring",
        ))
    if re.search(r"준비(?:를|가)?\s*(?:다시\s*)?(?:확인|점검)(?:한|하고)\s*(?:뒤|후|나서)", text) and re.search(r"타설(?:하|해)(?:세요|십시오|라)", text):
        requirements.append(_role_requirement(
            "pour_after_check", text, action="pour", target=_source_entities(text),
            condition_sequence="after_check",
        ))
    if re.search(r"타설(?:하지\s*마|을\s*금지)", text):
        requirements.append(_role_requirement(
            "no_pouring", text, action="pour", target=["concrete"], polarity="prohibited",
        ))
    match = re.search(r"(.+?)\s*(?:하기|기)\s*전에.+?전원을?\s*(?:완전히\s*)?차단", text)
    if match:
        event = match.group(1).split()[-1]
        covered = any(term in event for term in ("정비", "점검", "작업", "수리"))
        requirements.append(_role_requirement(
            "power_off_before_event", text, action="power_off", condition_sequence="before_event",
            coverage="resolved" if covered else "unresolved",
        ))
    if re.search(r"(?:작업\s*)?준비(?:가|를)?\s*끝나면", text) and re.search(r"작업을?\s*시작", text):
        requirements.append(_role_requirement(
            "start_after_preparation", text, action="start_work", target=_source_entities(text),
            condition_sequence="after_preparation_complete",
        ))
    return requirements


def _condition_relation_preserved(condition: str, text: str, language: str) -> bool:
    """Check a known condition in its clause, including negative polarity."""
    lower = text.lower()
    if condition == "gas_detected":
        if language == "zh":
            event = r"(?:检测到|发现|探测到|监测到)[^，。]{0,12}(?:气体|燃气|瓦斯)"
            passive = r"(?:气体|燃气|瓦斯)[^，。]{0,12}(?:被检测到|被发现)"
            return bool(re.search(rf"(?:如果|若|一旦)[^，。]{{0,24}}(?:{event}|{passive})", lower)
                        or re.search(rf"当[^，。]{{0,24}}(?:{event}|{passive})[^，。]{{0,6}}时", lower)
                        or re.search(rf"(?:{event}|{passive})[^，。]{{0,6}}时", lower))
        event = r"(?:phát hiện|dò thấy)[^,.]{0,16}(?:khí|gas)"
        passive = r"(?:khí|gas)[^,.]{0,16}(?:được phát hiện|bị phát hiện)"
        return bool(re.search(rf"(?:nếu|khi)[^,.]{{0,30}}(?:{event}|{passive})", lower))

    condition_terms = {
        "not_ventilated": {
            "zh": r"(?:通风|换气)",
            "vi": r"(?:thông gió)",
        },
        "no_guardrail": {
            "zh": r"(?:安全护栏|防护栏|栏杆)",
            "vi": r"(?:(?:lan can|hàng rào)(?: an toàn| bảo vệ)?)",
        },
        "power_not_off": {
            "zh": r"(?:切断电源|关闭电源|断电)",
            "vi": r"(?:ngắt nguồn|ngắt điện|cắt điện|tắt nguồn)",
        },
    }
    term = condition_terms[condition][language]
    if language == "zh":
        negative_if = rf"(?:如果|若)[^，。]{{0,18}}(?:不|未|没有)[^，。]{{0,18}}{term}"
        negative_if_reversed = rf"(?:如果|若)[^，。]{{0,18}}{term}[^，。]{{0,8}}(?:未|没有)"
        state_when = rf"(?:未|没有)[^，。]{{0,12}}{term}[^，。]{{0,8}}(?:时|情况下)"
        unless = rf"除非[^，。]{{0,24}}{term}"
        return bool(re.search(negative_if, lower)
                    or re.search(negative_if_reversed, lower)
                    or re.search(state_when, lower)
                    or re.search(unless, lower))
    negative_if = rf"(?:nếu|khi)\s+(?:không|chưa)[^,.]{{0,30}}{term}"
    negative_if_reversed = rf"(?:nếu|khi)[^,.]{{0,24}}{term}[^,.]{{0,8}}(?:không|chưa)"
    unless = rf"trừ khi[^,.]{{0,30}}{term}"
    return bool(re.search(negative_if, lower)
                or re.search(negative_if_reversed, lower)
                or re.search(unless, lower))


def _conditional_command_preserved(requirement: dict[str, Any], text: str,
                                   language: str) -> bool:
    lower = text.lower()
    action = requirement["action"]
    if language == "zh":
        action_terms = {
            "evacuate": r"(?:撤离|疏散|离开)",
            "enter": r"(?:进入|靠近|接近)",
            "pass": r"(?:通行|通过|走过)",
            "start_work": r"(?:开始工作|开始作业|开工)",
            "work": r"(?:工作|作业|施工)",
            "maintain": r"(?:维修|检修|维护|保养)",
        }
        prohibition = r"(?:请勿|不要|不得|禁止|不准|别)"
        if requirement["polarity"] == "prohibited":
            return bool(re.search(rf"{prohibition}[^，。]{{0,12}}{action_terms[action]}", lower))
        return bool(re.search(action_terms[action], lower)
                    and not re.search(rf"{prohibition}[^，。]{{0,12}}{action_terms[action]}", lower))
    action_terms = {
        "evacuate": r"(?:sơ tán|rời khỏi|thoát khỏi)",
        "enter": r"(?:đi vào|vào|tiếp cận)",
        "pass": r"(?:đi qua|qua lại)",
        "start_work": r"(?:bắt đầu công việc|bắt đầu làm việc|khởi công)",
        "work": r"(?:làm việc|công việc|thi công)",
        "maintain": r"(?:bảo trì|bảo dưỡng|sửa chữa)",
    }
    prohibition = r"(?:không được|đừng|cấm|không nên)"
    if requirement["polarity"] == "prohibited":
        return bool(re.search(rf"{prohibition}[^,.]{{0,24}}{action_terms[action]}", lower))
    return bool(re.search(action_terms[action], lower)
                and not re.search(rf"{prohibition}[^,.]{{0,24}}{action_terms[action]}", lower))


def _person_proposition_preserved(requirement: dict[str, Any], text: str,
                                  language: str) -> bool:
    if language == "zh":
        absent = _contains_any(text, ["无人", "没有人", "无人员"])
        if requirement["polarity"] == "presence_absent":
            return absent
        return not absent and _contains_any(text, ["是否有人", "有没有人", "有人吗"])
    absent = _contains_any(text, ["không có người", "không có ai"])
    if requirement["polarity"] == "presence_absent":
        return absent
    return not absent and _contains_any(text, ["có người", "có ai"])


def _person_location_preserved(requirement: dict[str, Any], text: str,
                               language: str) -> bool:
    if requirement["location"] != "around_entity":
        return True
    entity = next((target for target in requirement["target"] if target != "person"), None)
    if entity is None:
        return False
    entity_terms = _ROLE_ENTITIES[entity][language]
    around_terms = (["周围", "周边", "附近", "旁边"] if language == "zh" else
                    ["xung quanh", "quanh", "bên cạnh", "gần"])
    check_terms = (["检查", "确认", "查看"] if language == "zh" else
                   ["kiểm tra", "xác nhận", "xem"])
    clauses = re.split(r"[。！？!?；;\n]+", text)
    return any(
        _contains_any(clause, entity_terms)
        and _contains_any(clause, around_terms)
        and _contains_any(clause, check_terms)
        and _person_proposition_preserved(requirement, clause, language)
        for clause in clauses
    )


def _leveling_after_pouring_preserved(text: str, language: str) -> bool:
    """Validate only the bounded POUR(concrete) -> START(leveling) grammar."""
    if language == "zh":
        if re.search(r"(?:请|必须|立即)\s*(?:先\s*)?(?:浇筑混凝土|进行混凝土浇筑)", text):
            return False
        event = r"(?:浇筑混凝土|混凝土浇筑)"
        after = r"(?:完成|结束)?(?:后|之后|以后)"
        start_leveling = r"开始[^。]{0,16}(?:地面|地板)[^。]{0,10}(?:找平|平整|整平)"
        return bool(re.search(rf"{event}[^，。]{{0,10}}{after}[，,\s]*[^。]{{0,24}}{start_leveling}", text))
    if re.search(r"hãy\s+(?:đổ bê tông|thi công bê tông)", text):
        return False
    event = r"(?:đổ bê tông|thi công bê tông)"
    start_leveling = r"bắt đầu[^.]{0,24}(?:san phẳng|làm phẳng)[^.]{0,12}(?:sàn|mặt sàn)"
    after_first = rf"(?:sau khi|sau)\s+{event}[^,.]{{0,12}}[,\s]+[^.]{{0,20}}{start_leveling}"
    completed_first = rf"{event}[^,.]{{0,10}}(?:xong|hoàn thành)[,\s]+(?:rồi\s+)?[^.]{{0,20}}{start_leveling}"
    return bool(re.search(after_first, text) or re.search(completed_first, text))


def _until_completion_preserved(requirement: dict[str, Any], text: str,
                                language: str) -> bool:
    event_targets = [target for target in requirement["target"] if target != "person"]
    if language == "zh":
        completion = r"(?:完成前|完成之前|结束前|结束之前)"
        if not event_targets:
            return bool(re.search(rf"(?:直到[^，。]{{0,28}}(?:完成|结束)|{completion})", text))
        return any(
            bool(re.search(
                rf"(?:{'|'.join(map(re.escape, _ROLE_ENTITIES[target]['zh']))})"
                rf"[^，。]{{0,14}}{completion}",
                text,
            ) or re.search(
                rf"直到[^，。]{{0,24}}(?:{'|'.join(map(re.escape, _ROLE_ENTITIES[target]['zh']))})"
                rf"[^，。]{{0,14}}(?:完成|结束)",
                text,
            ))
            for target in event_targets
        )
    if not event_targets:
        return _contains_any(text, ["cho đến khi", "trước khi kết thúc", "đến khi"])
    return any(
        bool(re.search(
            rf"(?:cho đến khi|đến khi)[^,.]{{0,24}}"
            rf"(?:{'|'.join(map(re.escape, _ROLE_ENTITIES[target]['vi']))})"
            rf"[^,.]{{0,14}}(?:kết thúc|hoàn thành|xong)",
            text,
        ) or re.search(
            rf"(?:cho đến khi|đến khi)[^,.]{{0,10}}(?:hoàn thành|xong)"
            rf"[^,.]{{0,18}}(?:{'|'.join(map(re.escape, _ROLE_ENTITIES[target]['vi']))})",
            text,
        ) or re.search(
            rf"trước khi[^,.]{{0,18}}(?:{'|'.join(map(re.escape, _ROLE_ENTITIES[target]['vi']))})"
            rf"[^,.]{{0,12}}(?:kết thúc|hoàn thành)",
            text,
        ))
        for target in event_targets
    )


def _lifted_load_below_relation_preserved(text: str, language: str) -> bool:
    """Bind prohibition, passing below, and the lifted load in one clause."""
    clauses = re.split(r"[。.!！?？;；]", text.lower())
    for clause in clauses:
        if language == "zh":
            neg = _contains_any(clause, ["不要", "请勿", "禁止", "不得", "不准", "别"])
            passing = _contains_any(clause, ["通过", "走过", "经过", "穿过", "别过", "不要过"])
            below = _contains_any(clause, ["下方", "下面", "底下"])
        else:
            neg = _contains_any(clause, ["không được", "đừng", "cấm", "không nên"])
            passing = _contains_any(clause, ["đi qua", "đi dưới", "qua bên dưới", "qua phía dưới"])
            below = _contains_any(clause, ["phía dưới", "bên dưới", "ở dưới", "dưới"])
        target = _contains_any(clause, _ROLE_ENTITIES["lifted_load"][language])
        if neg and passing and below and target:
            return True
    return False


def _validate_role_requirement(requirement: dict[str, Any], text: str,
                               language: str) -> tuple[bool, str]:
    if requirement["coverage"] != "resolved":
        return False, "unresolved supported source condition"
    from src.translation.command_semantics import validate_command_role
    command_ok = validate_command_role(requirement, text, language)
    if command_ok is not None:
        return command_ok, "command action/object/polarity/order checked"
    lower = text.lower()
    zh = language == "zh"
    person_terms = {"zh": ["人", "人员"], "vi": ["người", "ai"]}
    for target in requirement["target"]:
        terms = person_terms if target == "person" else _ROLE_ENTITIES.get(target)
        if terms and not _contains_any(lower, terms[language]):
            return False, f"target missing: {target}"
    kind = requirement["kind"]
    neg = _contains_any(lower, ["不要", "请勿", "禁止", "不得", "不准", "别"] if zh else
                        ["không được", "đừng", "cấm", "không nên"])
    if kind.startswith("conditional_"):
        condition = kind.removeprefix("conditional_")
        relation = _condition_relation_preserved(condition, lower, language)
        command = _conditional_command_preserved(requirement, lower, language)
        ok = relation and command
        return ok, ("conditional command relation preserved" if ok else
                    f"{requirement['condition_sequence'].upper()} condition/main command relation missing or inverted")
    if kind == "no_entry":
        from src.translation.command_semantics import prohibited_action_preserved
        if not prohibited_action_preserved(text, language, requirement["action"]):
            return False, "negative marker does not govern entry/access action"
        if requirement["action"] == "pass":
            action = _contains_any(lower, ["通行", "通过", "走过", "别过", "不要过"] if zh else
                                   ["đi qua", "qua lại", "đi dưới"])
        else:
            action = _contains_any(lower, ["进入", "靠近", "接近"] if zh else
                                   ["đi vào", "vào", "tiếp cận"])
        if not (neg and action):
            return False, "prohibited entry/access command missing"
        if "lifted_load" in requirement["target"]:
            ok = _lifted_load_below_relation_preserved(lower, language)
            return ok, ("lifted-load/below/prohibited-passage relation preserved" if ok else
                        "lifted load or prohibited passage below that load missing")
        if requirement["location"] == "below_area":
            # Bind the location to the prohibited action in the SAME clause.
            # A separate mention of below cannot validate "do not go down".
            relation = (r"(?:不要|请勿|禁止|不得|不准|别)[^。.!！?？,，;；]{0,12}"
                        r"(?:进入|靠近|接近|通行|通过|走过|过)[^。.!！?？,，;；]{0,16}(?:下方|下面|底下)" if zh else
                        r"(?:không được|đừng|cấm)[^.!?,;]{0,16}(?:(?:đi vào|vào|tiếp cận|đi qua)"
                        r"[^.!?,;]{0,24}(?:phía dưới|bên dưới|ở dưới|dưới)|đi dưới)")
            if not re.search(relation, lower):
                return False, "prohibited action/below-area relation missing"
        if (requirement["condition_sequence"] == "until_complete"
                and not _until_completion_preserved(requirement, lower, language)):
            return False, "until-completion relation missing"
        if requirement["condition_sequence"] == "during" and not _contains_any(
                lower, ["期间", "正在", "作业中", "施工中"] if zh else ["trong khi", "đang", "trong quá trình"]):
            return False, "during-condition missing"
        return True, "role relation preserved"
    if kind == "no_storage":
        action = _contains_any(lower, ["放置", "堆放", "存放"] if zh else ["để", "đặt", "xếp", "lưu trữ"])
        if not (neg and action):
            return False, "prohibited storage command missing"
        if requirement["location"] == "below_area" and not _contains_any(
                lower, ["下方", "下面"] if zh else ["phía dưới", "bên dưới", "ở dưới"]):
            return False, "storage location missing"
        return True, "role relation preserved"
    if kind == "person_check":
        if _contains_any(lower, ["确保", "保证"] if zh else ["đảm bảo", "bảo đảm"]):
            return False, "CHECK proposition changed to ENSURE"
        check = _contains_any(lower, ["检查", "确认", "查看"] if zh else ["kiểm tra", "xác nhận", "xem"])
        proposition = _person_proposition_preserved(requirement, lower, language)
        location = _person_location_preserved(requirement, lower, language)
        ok = check and proposition and location
        return ok, "role relation preserved" if ok else "person proposition/check missing"
    if kind == "leveling_after_pouring":
        ok = _leveling_after_pouring_preserved(lower, language)
        return ok, ("role relation preserved" if ok else
                    "floor-leveling start / AFTER concrete-pouring relation missing or inverted")
    pour = _contains_any(lower, ["浇筑", "灌注混凝土"] if zh else ["đổ bê tông", "thi công bê tông"])
    check = _contains_any(lower, ["检查", "确认", "复查"] if zh else ["kiểm tra", "xác nhận"])
    before = _contains_any(lower, ["之前", "以前", "前"] if zh else ["trước khi"])
    after = _contains_any(lower, ["之后", "以后", "然后", "后"] if zh else ["sau khi", "sau đó", "rồi"])
    if kind == "check_before_pouring":
        ok = pour and check and before
        return ok, "role relation preserved" if ok else "command CHECK / BEFORE pouring relation missing"
    if kind == "pour_after_check":
        ok = pour and check and after
        return ok, "role relation preserved" if ok else "command POUR / AFTER check relation missing"
    if kind == "no_pouring":
        ok = pour and neg
        return ok, "role relation preserved" if ok else "pouring prohibition missing or inverted"
    if kind == "power_off_before_event":
        power = _contains_any(lower, ["切断电源", "关闭电源", "断电"] if zh else ["ngắt nguồn", "tắt nguồn", "cắt điện"])
        ok = power and before
        return ok, "role relation preserved" if ok else "power-off/before relation missing"
    if kind == "start_after_preparation":
        prep = _contains_any(lower, ["准备"] if zh else ["chuẩn bị"])
        complete = _contains_any(lower, ["完成", "结束"] if zh else ["hoàn tất", "hoàn thành", "xong"])
        start = _contains_any(lower, ["开始工作", "开始作业"] if zh else ["bắt đầu công việc", "bắt đầu làm việc"])
        ventilation = "ventilation_device" not in requirement["target"] or _contains_any(lower, _ROLE_ENTITIES["ventilation_device"][language])
        ok = prep and complete and start and after and ventilation
        return ok, "role relation preserved" if ok else "preparation-complete/start sequence missing"
    return True, "no additional role rule"


def detect_required_concepts(
    korean_text: str,
) -> list[str]:

    required = []

    for concept, languages in SAFETY_CONCEPTS.items():

        # "시작하기 전에" is a precondition, not an instruction to start.
        # Treating it as both made a correct "check before leveling" fallback
        # fail by demanding a newly invented start action.
        if (
            concept == "floor_leveling_start"
            and "시작하기 전에" in korean_text
        ):
            continue

        if _contains_any(
            korean_text,
            languages["ko"],
        ):
            required.append(concept)

    for concept, languages in SEMANTIC_CONCEPTS.items():
        if _all_source_clues(korean_text, languages["ko"]):
            required.append(concept)

    for requirement in extract_source_requirements(korean_text):
        if requirement["id"] not in required:
            required.append(requirement["id"])

    return required


def validate_translation(
    korean_text: str,
    chinese: str,
    vietnamese: str,
) -> dict[str, Any]:

    from src.stt.construction_stt_recovery import uncertain_safety_source
    if uncertain_safety_source(korean_text):
        concept = "source_corruption_unverified"
        return {
            "required_concepts": [concept], "checked": True,
            "zh_safe": False, "vi_safe": False, "all_safe": False,
            "zh_missing": [concept], "vi_missing": [concept],
            "details": [{"concept": concept, "zh_ok": False, "vi_ok": False}],
        }

    from src.translation.field_semantics import (
        changed_field_instruction, field_source_in_scope, validate_field_translation,
    )

    field_validation = validate_field_translation(korean_text, chinese, vietnamese)
    if field_validation is not None:
        return field_validation

    required = detect_required_concepts(
        korean_text
    )

    # A changed field instruction cannot inherit the canonical answer or pass
    # on a single remaining keyword. Leave it explicitly unsafe for review.
    if (changed_field_instruction(korean_text)
            or (not required and field_source_in_scope(korean_text))):
        concept = "field_unverified_instruction"
        return {
            "required_concepts": [concept], "checked": True,
            "zh_safe": False, "vi_safe": False, "all_safe": False,
            "zh_missing": [concept], "vi_missing": [concept],
            "details": [{"concept": concept, "zh_ok": False, "vi_ok": False}],
        }

    zh_missing = []
    vi_missing = []

    details = []

    for concept in required:

        if concept.startswith("role_"):
            continue

        rules = (
            SEMANTIC_CONCEPTS[concept]
            if concept in SEMANTIC_CONCEPTS
            else SAFETY_CONCEPTS[concept]
        )

        # 복합 의미는 핵심 의미들이 모두 보존되어야 통과
        if concept == "start_work_after_prepare":

            zh_prepare_ok = _contains_any(
                chinese,
                [
                    "准备",
                    "准备工作",
                ],
            )

            zh_start_ok = _contains_any(
                chinese,
                [
                    "开始工作",
                    "开始作业",
                ],
            )

            zh_ok = (
                zh_prepare_ok
                and zh_start_ok
            )

            vi_prepare_ok = _contains_any(
                vietnamese,
                [
                    "chuẩn bị",
                    "công tác chuẩn bị",
                ],
            )

            vi_start_ok = _contains_any(
                vietnamese,
                [
                    "bắt đầu",
                    "bắt đầu công việc",
                ],
            )

            vi_ok = (
                vi_prepare_ok
                and vi_start_ok
            )

        elif concept == "concrete_pouring":

            zh_ok = _contains_any(
                chinese,
                [
                    "浇筑混凝土",
                    "混凝土浇筑",
                ],
            )

            vi_ok = _contains_any(
                vietnamese,
                [
                    "đổ bê tông",
                    "thi công bê tông",
                ],
            )

        elif concept == "floor_leveling_start":

            zh_floor_ok = _contains_any(
                chinese,
                [
                    "地面",
                    "地板",
                ],
            )

            zh_level_ok = _contains_any(
                chinese,
                [
                    "平整",
                    "找平",
                    "整平",
                ],
            )

            zh_start_ok = _contains_any(
                chinese,
                [
                    "开始",
                ],
            )

            zh_ok = (
                zh_floor_ok
                and zh_level_ok
                and zh_start_ok
            )

            vi_floor_ok = _contains_any(
                vietnamese,
                [
                    "sàn",
                    "mặt sàn",
                ],
            )

            vi_level_ok = _contains_any(
                vietnamese,
                [
                    "san phẳng",
                    "làm phẳng",
                ],
            )

            vi_start_ok = _contains_any(
                vietnamese,
                [
                    "bắt đầu",
                ],
            )

            vi_ok = (
                vi_floor_ok
                and vi_level_ok
                and vi_start_ok
            )

        elif concept == "cement_wall_coating_start":

            zh_cement_ok = _contains_any(
                chinese,
                [
                    "水泥浆",
                ],
            )

            zh_wall_ok = _contains_any(
                chinese,
                [
                    "墙面",
                    "墙壁",
                ],
            )

            zh_apply_ok = _contains_any(
                chinese,
                [
                    "涂",
                    "涂抹",
                ],
            )

            zh_start_ok = _contains_any(
                chinese,
                [
                    "开始",
                ],
            )

            zh_ok = (
                zh_cement_ok
                and zh_wall_ok
                and zh_apply_ok
                and zh_start_ok
            )

            vi_cement_ok = _contains_any(
                vietnamese,
                [
                    "hồ xi măng",
                    "vữa xi măng",
                ],
            )

            vi_wall_ok = _contains_any(
                vietnamese,
                [
                    "tường",
                    "bề mặt tường",
                ],
            )

            vi_apply_ok = _contains_any(
                vietnamese,
                [
                    "bôi",
                    "trát",
                    "quét",
                ],
            )

            vi_start_ok = _contains_any(
                vietnamese,
                [
                    "bắt đầu",
                ],
            )

            vi_ok = (
                vi_cement_ok
                and vi_wall_ok
                and vi_apply_ok
                and vi_start_ok
            )

        elif concept == "material_move_to_wall":
            zh_ok = (
                _contains_any(chinese, ["材料", "物料"])
                and _contains_any(chinese, ["墙", "墙体", "墙面"])
                and _contains_any(chinese, ["运送", "运输", "搬运"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["vật liệu"])
                and _contains_any(vietnamese, ["tường"])
                and _contains_any(vietnamese, ["vận chuyển"])
            )

        elif concept == "clear_path_after_transport":
            zh_ok = (
                _contains_any(chinese, ["运输", "搬运"])
                and _contains_any(chinese, ["通道", "路线"])
                and _contains_any(chinese, ["清理", "整理"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["vận chuyển"])
                and _contains_any(vietnamese, ["lối đi", "đường đi"])
                and _contains_any(vietnamese, ["dọn"])
            )

        elif concept == "clear_area_for_concrete":
            zh_ok = (
                _contains_any(chinese, ["混凝土"])
                and _contains_any(chinese, ["周围", "区域"])
                and _contains_any(chinese, ["清理", "整理"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["bê tông"])
                and _contains_any(vietnamese, ["khu vực", "xung quanh"])
                and _contains_any(vietnamese, ["dọn"])
            )

        elif concept == "keep_ventilation_on":
            # "끄지 말 것"뿐 아니라 대상이 환기장치인지 함께 검증
            zh_ok = (
                _contains_any(
                    chinese,
                    ["通风设备", "通风装置", "换气设备"]
                )
                and _contains_any(
                    chinese,
                    ["请勿关闭", "不要关闭", "不要关", "别关闭", "别关"]
                )
            )

            vi_ok = (
                _contains_any(
                    vietnamese,
                    ["thiết bị thông gió", "máy thông gió"]
                )
                and _contains_any(
                    vietnamese,
                    ["đừng tắt", "không được tắt", "không tắt"]
                )
            )

        elif concept == "keep_ventilation_running":
            # "계속 작동"만으로 통과시키지 않고
            # 반드시 환기장치 + 지속운전 의미가 함께 있어야 함
            zh_ok = (
                _contains_any(
                    chinese,
                    ["通风设备", "通风装置", "换气设备"]
                )
                and _contains_any(
                    chinese,
                    ["持续运行", "继续运行", "保持运行"]
                )
            )

            vi_ok = (
                _contains_any(
                    vietnamese,
                    ["thiết bị thông gió", "máy thông gió"]
                )
                and _contains_any(
                    vietnamese,
                    [
                        "hoạt động liên tục",
                        "tiếp tục hoạt động",
                        "tiếp tục chạy",
                        "duy trì hoạt động",
                    ]
                )
            )

        elif concept == "prepare_before_concrete":
            zh_ok = (
                _contains_any(chinese, ["混凝土"])
                and _contains_any(chinese, ["准备"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["bê tông"])
                and _contains_any(vietnamese, ["chuẩn bị"])
            )

        elif concept == "prepare_before_formwork":
            zh_ok = (
                _contains_any(chinese, ["模板"])
                and _contains_any(chinese, ["准备"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["cốp pha", "ván khuôn"])
                and _contains_any(vietnamese, ["chuẩn bị"])
            )

        elif concept == "prepare_before_scaffold_move":
            zh_ok = (
                _contains_any(chinese, ["脚手架"])
                and _contains_any(chinese, ["移动"])
                and _contains_any(chinese, ["准备"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["giàn giáo"])
                and _contains_any(vietnamese, ["di chuyển"])
                and _contains_any(vietnamese, ["chuẩn bị"])
            )

        elif concept == "check_floor_before_leveling":
            zh_ok = (
                _contains_any(chinese, ["地面", "地板"])
                and _contains_any(chinese, ["找平", "平整"])
                and _contains_any(chinese, ["检查", "确认"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["sàn", "mặt sàn"])
                and _contains_any(vietnamese, ["san phẳng", "làm phẳng"])
                and _contains_any(vietnamese, ["kiểm tra"])
            )

        elif concept == "prepare_leveling_after_transport":
            zh_ok = (
                _contains_any(chinese, ["运输", "搬运"])
                and _contains_any(chinese, ["地面", "地板"])
                and _contains_any(chinese, ["找平", "平整"])
                and _contains_any(chinese, ["准备"])
            )
            vi_ok = (
                _contains_any(vietnamese, ["vận chuyển"])
                and _contains_any(vietnamese, ["sàn", "mặt sàn"])
                and _contains_any(vietnamese, ["san phẳng", "làm phẳng"])
                and _contains_any(vietnamese, ["chuẩn bị"])
            )

        elif concept in SEMANTIC_CONCEPTS:
            # All units are mandatory for a compound construction instruction.
            zh_ok = _all_source_clues(chinese, rules["zh"])
            vi_ok = _all_source_clues(vietnamese.lower(), [item.lower() for item in rules["vi"]])

        else:
            zh_ok = _contains_any(
                chinese,
                rules["zh"],
            )

            vi_ok = _contains_any(
                vietnamese,
                rules["vi"],
            )

        if not zh_ok:
            zh_missing.append(
                concept
            )

        if not vi_ok:
            vi_missing.append(
                concept
            )

        details.append({
            "concept": concept,
            "zh_ok": zh_ok,
            "vi_ok": vi_ok,
        })

    for requirement in extract_source_requirements(korean_text):
        zh_ok, zh_reason = _validate_role_requirement(requirement, chinese, "zh")
        vi_ok, vi_reason = _validate_role_requirement(requirement, vietnamese, "vi")
        if not zh_ok and requirement["id"] not in zh_missing:
            zh_missing.append(requirement["id"])
        if not vi_ok and requirement["id"] not in vi_missing:
            vi_missing.append(requirement["id"])
        details.append({
            "concept": requirement["id"], "zh_ok": zh_ok, "vi_ok": vi_ok,
            "zh_reason": zh_reason, "vi_reason": vi_reason,
            "requirement": requirement,
        })

    # 검사 개념 자체가 없는 경우를
    # "안전성 검증 성공"으로 오해하지 않도록 별도 표시
    checked = len(required) > 0

    return {
        "required_concepts": required,
        "checked": checked,

        "zh_safe": (
            len(zh_missing) == 0
            if checked
            else None
        ),

        "vi_safe": (
            len(vi_missing) == 0
            if checked
            else None
        ),

        "zh_missing": zh_missing,
        "vi_missing": vi_missing,

        "all_safe": (
            (
                len(zh_missing) == 0
                and len(vi_missing) == 0
            )
            if checked
            else None
        ),

        "details": details,
    }


if __name__ == "__main__":

    tests = [
        {
            "ko": "굴착 장비 후방에는 접근하지 마십시오.",
            "zh": "试着保持安全.",
            "vi": "Đừng tiếp cận các thiết bị đào phía sau.",
        },

        {
            "ko": "작업을 즉시 멈추십시오.",
            "zh": "现在就停止工作.",
            "vi": "Hãy dừng lại ngay lập tức.",
        },

        {
            "ko": "감전 위험이 있습니다.",
            "zh": "现在,我们有了风险.",
            "vi": "Có nguy cơ bị viêm.",
        },

        {
            "ko": (
                "환기 장치를 끄지 마십시오. "
                "환기 장치를 계속 작동하십시오."
            ),
            "zh": "让气候机关闭. 继续运行空气.",
            "vi": (
                "Đừng tắt máy thông gió. "
                "Hãy tiếp tục hoạt động máy thông gió."
            ),
        },

        {
            "ko": "작업용 발판 밑에는 자재 두지 마세요.",
            "zh": "没有任何东西可以在工作板下放.",
            "vi": "Đừng để tài liệu dưới bàn làm việc.",
        },
    ]

    for item in tests:

        result = validate_translation(
            item["ko"],
            item["zh"],
            item["vi"],
        )

        print("=" * 72)
        print("KO :", item["ko"])
        print("ZH :", item["zh"])
        print("VI :", item["vi"])
        print(
            "REQUIRED :",
            result["required_concepts"],
        )
        print(
            "CHECKED  :",
            result["checked"],
        )
        print(
            "ZH SAFE  :",
            result["zh_safe"],
        )
        print(
            "VI SAFE  :",
            result["vi_safe"],
        )
        print(
            "ZH MISS  :",
            result["zh_missing"],
        )
        print(
            "VI MISS  :",
            result["vi_missing"],
        )


# =========================================================
# EN/ZH/VI Triple Safety Guard
# Existing ZH/VI validate_translation() remains unchanged.
# =========================================================

ENGLISH_SAFETY_TERMS: dict[str, list[str]] = {
    "stop": ["stop", "halt", "cease"],
    "evacuate": ["evacuate", "leave", "exit"],
    "no_entry": [
        "do not enter", "don't enter",
        "do not approach", "keep out", "do not pass",
    ],
    "power_off": [
        "disconnect the power", "turn off the power",
        "cut off the power", "shut off the power",
    ],
    "electric_shock": ["electric shock", "electrocution"],
    "gas": ["harmful gas", "hazardous gas", "toxic gas"],
    "low_oxygen": [
        "low oxygen",
        "oxygen level is low",
        "oxygen concentration is low",
    ],
    "ventilation": [
        "ventilation", "ventilate",
        "air circulation", "fan",
    ],
    "keep_ventilation_on": [
        "do not turn off the ventilation",
        "keep the ventilation on",
        "keep the fan on",
    ],
    "keep_ventilation_running": [
        "keep the ventilation running",
        "keep the ventilation equipment running",
        "continue to operate the ventilation",
        "keep the fan on",
    ],
    "safe_distance": ["safe distance", "keep a distance"],
    "fall_protection": [
        "fall protection", "safety harness", "fall arrest",
    ],
    "helmet": ["safety helmet", "hard hat"],
    "remove_flammable": [
        "remove flammable", "remove combustible",
    ],
    "no_operation": [
        "do not operate", "must not operate",
        "without permission",
    ],
    "hands_off": [
        "do not put your hands",
        "keep your hands",
        "do not place your hands",
    ],
    "no_material_storage": [
        "do not store materials",
        "do not stack materials",
        "no material storage",
    ],
    "no_touch": ["do not touch", "don't touch"],
    "start_work_after_prepare": [
        "preparation", "start work",
    ],
    "concrete_pouring": [
        "pour concrete", "concrete pouring",
    ],
    "floor_leveling_start": [
        "level the floor", "floor leveling", "start leveling",
    ],
    "cement_wall_coating_start": [
        "cement paste", "wall", "start",
    ],
    "material_move_to_wall": [
        "materials", "wall", "move",
    ],
    "clear_path_after_transport": [
        "transport", "path", "clear",
    ],
    "clear_area_for_concrete": [
        "concrete", "area", "clear",
    ],
    "prepare_before_concrete": [
        "concrete", "prepare",
    ],
    "prepare_before_formwork": [
        "formwork", "prepare",
    ],
    "prepare_before_scaffold_move": [
        "scaffold", "move", "prepare",
    ],
    "check_floor_before_leveling": [
        "floor", "level", "check",
    ],
    "prepare_leveling_after_transport": [
        "transport", "floor", "level", "prepare",
    ],
    "person_check": [
        "check", "person", "people", "anyone",
    ],
    "keep_clear": [
        "keep clear", "clear the area", "remove people",
    ],
}


def _english_concept_ok(
    concept: str,
    english: str,
) -> bool:

    text = english.lower()
    terms = ENGLISH_SAFETY_TERMS.get(concept, [])

    # 영어 규칙이 아직 정의되지 않은 기존 concept는
    # 기존 ZH/VI 판정을 깨뜨리지 않기 위해 통과시킨다.
    if not terms:
        return True

    if concept in {
        "start_work_after_prepare",
        "cement_wall_coating_start",
        "material_move_to_wall",
        "clear_path_after_transport",
        "clear_area_for_concrete",
        "prepare_before_concrete",
        "prepare_before_formwork",
        "prepare_before_scaffold_move",
        "check_floor_before_leveling",
        "prepare_leveling_after_transport",
    }:
        return all(term in text for term in terms)

    return _contains_any(text, terms)


def validate_translation_triple(
    korean_text: str,
    english: str,
    chinese: str,
    vietnamese: str,
) -> dict[str, Any]:

    # 기존 ZH/VI Guard를 그대로 재사용
    dual = validate_translation(
        korean_text,
        chinese,
        vietnamese,
    )

    checked = dual["checked"]
    # New field grammars cover ZH/VI only. Do not convert an unknown English
    # concept into a successful validation via _english_concept_ok's legacy
    # default. EN model/output settings remain unchanged.
    en_checked = checked and not any(
        concept.startswith("field_") for concept in dual["required_concepts"]
    )

    en_missing = [
        concept
        for concept in dual["required_concepts"]
        if not _english_concept_ok(concept, english)
    ]

    details = []

    for item in dual["details"]:
        concept = item["concept"]
        details.append({
            **item,
            "en_ok": concept not in en_missing,
        })

    return {
        **dual,
        "en_safe":
            len(en_missing) == 0
            if en_checked else None,
        "en_checked": en_checked,
        "en_missing": en_missing,
        "all_safe":
            (
                len(en_missing) == 0
                and len(dual["zh_missing"]) == 0
                and len(dual["vi_missing"]) == 0
            )
            if en_checked else (False if dual["all_safe"] is False else None),
        "details": details,
    }
