import json
from unittest.mock import Mock

from src.events.bluetooth_event_listener import (
    FAST_PATH_EVENT,
    NewlineJsonDecoder,
    dispatch_vision_event,
)


VISION_EVENT = "WORKER_NEAR_MOVING_EXCAVATOR"


def encoded(event):
    return (json.dumps({"event": event}) + "\n").encode()


def test_one_newline_json():
    decoder = NewlineJsonDecoder()
    assert decoder.feed(encoded(VISION_EVENT)) == [{"event": VISION_EVENT}]


def test_two_json_objects_in_one_recv():
    decoder = NewlineJsonDecoder()
    assert decoder.feed(encoded(VISION_EVENT) + encoded("OTHER")) == [
        {"event": VISION_EVENT}, {"event": "OTHER"}
    ]


def test_json_split_across_two_recv_calls():
    decoder = NewlineJsonDecoder()
    payload = encoded(VISION_EVENT)
    assert decoder.feed(payload[:9]) == []
    assert decoder.feed(payload[9:]) == [{"event": VISION_EVENT}]


def test_malformed_json_is_ignored_and_decoder_continues():
    decoder = NewlineJsonDecoder()
    assert decoder.feed(b"{bad json}\n" + encoded(VISION_EVENT)) == [
        {"event": VISION_EVENT}
    ]


def test_other_event_does_not_trigger_fast_path():
    calls = []
    assert dispatch_vision_event({"event": "OTHER"}, calls.append) is False
    assert calls == []


def test_vision_event_maps_to_existing_equipment_zone_fast_path():
    calls = []
    assert dispatch_vision_event({"event": VISION_EVENT}, calls.append) is True
    assert calls == [FAST_PATH_EVENT]


def test_vision_event_forwards_normalized_a_b_zone_to_fast_path():
    trigger = Mock()
    assert dispatch_vision_event(
        {"event": VISION_EVENT, "zone": " b "}, trigger
    ) is True
    trigger.assert_called_once_with(FAST_PATH_EVENT, zone="B")


def test_invalid_zone_uses_three_language_fail_safe_call():
    trigger = Mock()
    assert dispatch_vision_event(
        {"event": VISION_EVENT, "zone": "C"}, trigger
    ) is True
    trigger.assert_called_once_with(FAST_PATH_EVENT)
