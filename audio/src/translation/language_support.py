"""Language capabilities and independent broadcast gates; no model/device loading."""

TEXT_ONLY_LANGUAGES = ()
BROADCAST_DISABLED_LANGUAGES = ("ru", "th")
SUPPORTED_LANGUAGES = ("ko", "zh", "vi", "ru", "th")


def invalid_language_status(languages, supported=SUPPORTED_LANGUAGES):
    """Reject unknown codes instead of silently dropping a requested language."""
    if not isinstance(languages, (list, tuple, set, frozenset)) or any(
        not isinstance(lang, str) or lang not in supported for lang in languages
    ):
        return {"ok": False, "status": "unsupported_language", "all_safe": False,
                "error": "지원하지 않는 언어 요청입니다."}
    return None


def unsupported_tts_languages(languages):
    return sorted(set(languages).intersection(TEXT_ONLY_LANGUAGES))


def unsupported_tts_status(languages):
    return {
        "ok": False,
        "status": "unsupported_tts",
        "unsupported_languages": unsupported_tts_languages(languages),
        "all_safe": False,
        "error": "요청 언어는 현재 Piper TTS를 지원하지 않습니다.",
    }


def get_language_capabilities(language):
    """Standalone WAV availability is independent of broadcast authorization."""
    return {
        "translation_supported": language in ("zh", "vi", "ru", "th"),
        "tts_supported": language in ("zh", "vi", "ru", "th"),
        "broadcast_supported": language in ("ko", "zh", "vi"),
    }


def blocked_broadcast_languages(languages):
    return sorted(set(languages).intersection(BROADCAST_DISABLED_LANGUAGES))


def broadcast_block_status(languages):
    unsupported = unsupported_tts_languages(languages)
    if unsupported:
        return unsupported_tts_status(unsupported)
    return {
        "ok": False, "status": "broadcast_pending", "all_safe": False,
        "unsupported_languages": blocked_broadcast_languages(languages),
        "error": "독립 WAV 생성만 지원합니다. 안전 검증 및 Auracast 방송 연결은 대기 중입니다.",
    }
