"""Host slot identity is independent of language; no hardware/model imports."""
from dataclasses import dataclass
import os

from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status

KOREAN = "KOREAN"
FOREIGN_A = "FOREIGN_A"
FOREIGN_B = "FOREIGN_B"
FOREIGN_SLOTS = (FOREIGN_A, FOREIGN_B)
# Physical outputs never depend on language selection.
SLOT_OUTPUTS = {KOREAN: "BTD700", FOREIGN_A: "LEFT", FOREIGN_B: "RIGHT"}
KOREAN_LANGUAGE = "ko"


@dataclass(frozen=True)
class ForeignSlotAssignment:
    foreign_a: str = "zh"
    foreign_b: str = "vi"

    def as_dict(self):
        return {FOREIGN_A: self.foreign_a, FOREIGN_B: self.foreign_b}

    def language_for(self, slot):
        return self.as_dict()[slot]

    def slot_for(self, language):
        matches = [slot for slot, value in self.as_dict().items() if value == language]
        if len(matches) != 1:
            raise ValueError(f"Language has no unique foreign slot: {language}")
        return matches[0]


DEFAULT_FOREIGN_SLOTS = ForeignSlotAssignment()


def assignment_error(assignment, *, require_default=False):
    languages = (assignment.foreign_a, assignment.foreign_b)
    if any(not isinstance(lang, str) for lang in languages):
        return _error("invalid_slot_assignment", "슬롯 언어 코드가 올바르지 않습니다.")
    if blocked_broadcast_languages(languages):
        return broadcast_block_status(languages)
    if any(lang not in ("zh", "vi") for lang in languages):
        return _error("invalid_slot_assignment", "지원하지 않는 방송 언어입니다.")
    if languages[0] == languages[1]:
        return _error("duplicate_language", "FOREIGN A/B에 같은 언어를 중복 지정할 수 없습니다.")
    if require_default and assignment != DEFAULT_FOREIGN_SLOTS:
        return _error("unsupported_slot_assignment", "현재 방송 이름과의 호환을 위해 A=ZH/B=VI만 활성화되어 있습니다.")
    return None


def _error(status, message):
    return {"ok": False, "status": status, "all_safe": False, "error": message}


def runtime_assignment(environ=None):
    env = os.environ if environ is None else environ
    assignment = ForeignSlotAssignment(
        env.get("SAYFE_FOREIGN_A", DEFAULT_FOREIGN_SLOTS.foreign_a),
        env.get("SAYFE_FOREIGN_B", DEFAULT_FOREIGN_SLOTS.foreign_b),
    )
    return assignment, assignment_error(assignment, require_default=True)


def request_assignment(value=None):
    """Validate the optional API object before exporting a runtime assignment."""
    if value is None:
        return DEFAULT_FOREIGN_SLOTS, None
    if not isinstance(value, dict) or set(value) != set(FOREIGN_SLOTS):
        return None, _error("invalid_slot_assignment", "FOREIGN_A와 FOREIGN_B를 모두 지정해주세요.")
    assignment = ForeignSlotAssignment(value[FOREIGN_A], value[FOREIGN_B])
    return assignment, assignment_error(assignment, require_default=True)
