"""Conservative, source-bound semantic grammars for the field glossary.

Each grammar binds roles inside clauses and preserves clause order/conditions.
Full matching is intentional: an extra permission, negation or state must not
pass just because the expected words also occur. Unrecognised paraphrases are
reported as unverified, never silently accepted. This is not a general parser.
The unresolved meaning of 가네 retains its existing translation.  Gold 2 uses
the field-confirmed compound 나라시까기 for surface leveling.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher


# A role may contain a complete predicate (e.g. the conditional negative in
# suspended_scaffold). This binds the negation to its action, unlike bag-of-word
# checks. Punctuation and case are handled separately, question marks retained.
FIELD_GRAMMARS = {
    "concrete_alignment": (
        "오늘 공구리 치니까 가네 먼저 잡아라.",
        r"(?P<condition>今天要浇筑混凝土)(?P<order>先)把(?P<object>直角和位置)(?P<action>校准好)",
        r"(?P<condition>hôm nay sẽ đổ bê tông) (?P<order>trước tiên) hãy (?P<action>căn chỉnh) (?P<object>góc vuông và vị trí) cho chính xác",
    ),
    "leveling_again": (
        "나라시까기 덜 됐어, 다시 한 번 밀어.",
        r"(?P<object>表面找平)(?P<condition>还没做好)(?P<action>再找平一遍)",
        r"(?P<condition>bề mặt vẫn chưa được làm phẳng đạt yêu cầu) hãy (?P<action>làm phẳng lại một lượt nữa)",
    ),
    "finishing_after_work": (
        "일 빨리 끝내고 야리끼리하자",
        r"(?P<action>抓紧把活干完)(?P<order>然后)做(?P<object>收尾处理)",
        r"(?P<action>nhanh chóng làm xong công việc) (?P<order>rồi) tiến hành (?P<object>hoàn thiện cuối)",
    ),
    "bring_sledgehammer": (
        "이거 안 깨지니까 오함마 가져와.",
        r"(?P<condition>这个砸不碎)把(?P<object>大锤)(?P<action>拿来)",
        r"(?P<condition>cái này đập không vỡ) (?P<action>mang) (?P<object>búa tạ) lại đây",
    ),
    "scaffold_before_work_above": (
        "아시바 먼저 놓고 위에서 작업해",
        r"(?:请)?(?P<order>先)把(?P<object>脚手架)(?P<action>搭好)再到(?P<location>上面|上方)作业",
        r"(?P<action>lắp) (?P<object>giàn giáo) (?P<order>trước rồi mới) làm việc ở (?P<location>phía trên|bên trên)",
    ),
    "crowbar_alignment": (
        "덴고로 조금만 들어서 맞춰봐",
        r"用(?P<object>撬棍)(?P<action>稍微(?:抬起|撬起)一点)(?P<order>再)对准位置",
        r"dùng (?P<object>xà beng) (?P<action>nâng lên một chút) (?P<order>rồi) căn chỉnh cho đúng vị trí",
    ),
    "fitting_condition": (
        "취부 안 맞으면 다음 공정 다 틀어진다.",
        r"(?P<object>定位安装)(?P<condition>不准确)(?P<consequence>后续工序都会出问题)",
        r"(?P<condition>nếu lắp đặt căn chỉnh không chính xác) (?P<consequence>các công đoạn sau đều sẽ bị sai)",
    ),
    "mobile_scaffold_no_hanging": (
        "이 높이는 말비계면 충분해, 괜히 달지마",
        r"(?P<location>这个高度)使用(?P<object>移动式脚手架)(?P<condition>就足够了)(?P<polarity>不要)无谓地(?P<action>悬挂脚手架)",
        r"(?P<location>ở độ cao này) dùng (?P<object>giàn giáo di động) (?P<condition>là đủ) (?P<polarity>đừng) (?P<action>treo giàn giáo) khi không cần thiết",
    ),
    "suspended_scaffold_required": (
        "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다.",
        r"(?P<location>这里没有落脚的地方)(?P<condition>不使用吊脚手架)(?P<polarity>就不能作业)",
        r"(?P<location>ở đây không có chỗ đặt chân) (?P<condition>nếu không dùng giàn giáo treo) (?P<polarity>thì không được làm việc)",
    ),
    "wall_net_before_work": (
        "벽린제 먼저 치고 외벽 작업 들어가",
        r"(?P<order>先)(?P<action>安装)(?P<object>外墙防护网)再进行(?P<location>外墙)作业",
        r"(?P<action>lắp) (?P<object>lưới an toàn tường) (?P<order>trước sau đó mới) tiến hành công việc (?P<location>tường ngoài)",
    ),
    "lower_panels_again": (
        "판넬 순서 잘못 올라갔어, 다시 내려.",
        r"(?P<object>面板)(?P<condition>吊装顺序错了)(?P<action>重新放下来)",
        r"(?P<condition>thứ tự nâng các tấm panel lên bị sai) hãy (?P<action>hạ xuống lại)",
    ),
    "stop_everyone": (
        "위험하니까 전부 작업중지해",
        r"(?P<condition>有危险)(?P<object>所有人员)(?P<action>停止作业)",
        r"(?P<condition>có nguy hiểm) (?P<object>tất cả mọi người) phải (?P<action>dừng công việc)",
    ),
    "entry_prohibited": (
        "여긴 접근금지니까 절대 들어오지 마.",
        r"(?P<location>这里)(?P<condition>禁止进入)(?P<polarity>绝对不要)(?P<action>进去)",
        r"(?P<location>khu vực này) (?P<condition>cấm vào) (?P<polarity>tuyệt đối không được) (?P<action>đi vào)",
    ),
    "ppe_first": (
        "헬멧이랑 안전화, 보호구 착용부터 해",
        r"(?P<order>先)(?P<action>佩戴)(?P<object>安全帽安全鞋及其他防护用品)",
        r"(?P<order>trước tiên) phải (?P<action>đội mũ bảo hộ mang giày bảo hộ và các trang bị bảo hộ khác)",
    ),
    "fall_handrail_moving": (
        "여기 추락주의니까 난간 잡고 이동해.",
        r"这里(?P<condition>有坠落危险)(?P<action>移动时要抓稳)(?P<object>护栏)",
        r"khu vực này (?P<condition>có nguy cơ rơi ngã) hãy (?P<action>bám chắc) (?P<object>lan can) khi di chuyển",
    ),
    "live_power_shock": (
        "전원 살아 있어, 감전에 주의해.",
        r"(?P<object>电源)(?P<condition>仍然带电)(?P<action>注意触电)",
        r"(?P<object>nguồn điện) (?P<condition>vẫn đang có điện) (?P<action>chú ý nguy cơ điện giật)",
    ),
    "no_open_flame": (
        "여기 화기엄금이니까 불 사용 금지야.",
        r"(?P<location>此处)(?P<condition>严禁明火)(?P<polarity>禁止)(?P<action>使用火源)",
        r"(?P<location>khu vực này) (?P<condition>cấm lửa) (?P<polarity>không được) (?P<action>sử dụng nguồn lửa)",
    ),
    "welding_recheck_fitting": (
        "용접 들어가면 수정 안 돼, 취부 다시 확인해.",
        r"(?P<condition>一旦开始焊接)(?P<polarity>就不能再修改)(?P<action>重新确认)(?P<object>定位安装)是否正确",
        r"(?P<condition>một khi bắt đầu hàn) (?P<polarity>sẽ không thể sửa lại) hãy (?P<action>kiểm tra lại) việc (?P<object>lắp đặt căn chỉnh)",
    ),
    "pouring_readiness_question": (
        "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?",
        r"(?P<condition>现在开始浇筑混凝土后)(?P<polarity>就无法返工)(?P<question>准备工作都完成了吗\?)",
        r"(?P<condition>nếu bắt đầu đổ bê tông bây giờ) (?P<polarity>thì sẽ không thể làm lại) (?P<question>mọi công tác chuẩn bị đã hoàn tất chưa\?)",
    ),
    "lifting_clear_below": (
        "양중 중이니까 아래 전부 비워",
        r"(?P<condition>正在进行吊装作业)(?P<location>下面区域|下方区域)(?P<object>所有人员)(?P<action>撤离|离开)",
        r"(?P<condition>đang thực hiện công việc nâng hạ) (?P<object>tất cả mọi người) phải (?P<action>rời khỏi) khu vực (?P<location>phía dưới|bên dưới)",
    ),
    "assembly_order_condition": (
        "조립 순서 바뀌면 다시 풀어야 돼.",
        r"(?P<condition>(?:如果|若)组装顺序改变)(?P<polarity>就必须)(?P<action>重新拆开)",
        r"(?P<condition>nếu thay đổi (?:trình tự|thứ tự) lắp ráp) (?P<polarity>thì phải) (?P<action>tháo ra một lần nữa)",
    ),
    "dismantle_top_down": (
        "해체는 위에서부터, 순서 절대 바꾸지 마.",
        r"(?P<object>拆除作业)必须(?P<location>从上往下|自上而下)进行(?P<polarity>绝对不得)(?P<action>改变作业顺序)",
        r"(?P<object>công việc tháo dỡ) phải thực hiện (?P<location>từ trên xuống dưới) (?P<polarity>tuyệt đối không được) (?P<action>thay đổi trình tự thi công)",
    ),
}


def _target(text: str, language: str) -> str:
    text = text.lower().replace("？", "?")
    text = re.sub(r"[，,。.;；!！、]", " " if language == "vi" else "", text)
    return " ".join(text.split()) if language == "vi" else re.sub(r"\s+", "", text)


def field_contract(source: str):
    from src.translation.verified_site_translations import match_verified_translation

    match = match_verified_translation(source)
    if match:
        for name, (canonical, zh, vi) in FIELD_GRAMMARS.items():
            if canonical == match["canonical"]:
                return name, zh, vi
    return None


def validate_field_translation(source: str, chinese: str, vietnamese: str):
    contract = field_contract(source)
    if contract is None:
        return None
    name, zh, vi = contract
    zh_match = re.fullmatch(zh, _target(chinese, "zh"))
    vi_match = re.fullmatch(vi, _target(vietnamese, "vi"))
    concept = "field_" + name
    return {
        "required_concepts": [concept], "checked": True,
        "zh_safe": bool(zh_match), "vi_safe": bool(vi_match),
        "all_safe": bool(zh_match and vi_match),
        "zh_missing": [] if zh_match else [concept],
        "vi_missing": [] if vi_match else [concept],
        "details": [{"concept": concept, "zh_ok": bool(zh_match), "vi_ok": bool(vi_match),
                     "zh_roles": zh_match.groupdict() if zh_match else {},
                     "vi_roles": vi_match.groupdict() if vi_match else {}}],
        "pending_terms": {"concrete_alignment": ["가네"]}.get(name, []),
    }


def field_source_in_scope(source: str) -> bool:
    """Reject unmodelled field instructions instead of calling them checked."""
    return bool(re.search(
        r"공구리|콘크리트|가네|나라[기시]|야리끼리|마무리 작업|오함마|대형 망치|아시바|비계|"
        r"덴고|쇠지렛대|취부|부재 위치 맞춤|벽린제|외벽 추락방지망|판넬|패널|"
        r"작업\s*중지|접근|헬멧|안전화|보호구|추락\s*주의|감전|"
        r"화기\s*엄금|불\s*사용|용접|타설|양중|조립|해체", source))


def changed_field_instruction(source: str) -> bool:
    """Similarity may require review, but must never select an answer."""
    if not field_source_in_scope(source):
        return False
    from src.translation.verified_site_translations import _normalize, _source_forms
    observed = _normalize(source)
    return any(
        SequenceMatcher(None, observed, form).ratio() >= 0.65
        for canonical, _, _ in FIELD_GRAMMARS.values()
        for form in _source_forms(canonical)
    )
