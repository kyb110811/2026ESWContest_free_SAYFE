from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PersonObservation:
    observation_id: str
    camera_id: str
    frame_seq: int
    capture_ns: int
    calibration_id: str | None
    calibration_revision: int
    bbox: tuple[float, float, float, float] | None
    confidence: float | None
    foot_anchor_px: tuple[float, float] | None
    ground_xy: tuple[float, float] | None
    position_reliability: str
    eligible: bool
    reasons: tuple[str, ...]
    zone_inside: bool | None
    state: str | None
    person_id: str | None = None
    track_id: str | None = None


@dataclass(frozen=True, slots=True)
class FrameObservation:
    camera_id: str
    frame_seq: int
    capture_ns: int
    calibration_id: str | None
    calibration_revision: int
    persons: tuple[PersonObservation, ...]


def build_frame_observation(ground, assessment):
    calibration = ground['calibration']
    context = {'camera_id': ground['camera_id'], 'frame_seq': ground['frame_seq'],
               'capture_ns': ground['capture_ns'], 'calibration_id': calibration.get('calibration_id'),
               'calibration_revision': calibration['revision']}
    risks = {row['observation_id']: row for row in assessment['persons']}
    def point(value):
        return tuple(value) if value is not None else None
    persons = tuple(PersonObservation(
        **context, observation_id=row['observation_id'], bbox=point(row['bbox']),
        confidence=row.get('confidence'), foot_anchor_px=point(row['anchor']),
        ground_xy=point(row['xy']), position_reliability=row['reliability'],
        eligible=row['eligible'], reasons=tuple(row['reasons']),
        zone_inside=risks[row['observation_id']]['zone_inside'],
        state=risks[row['observation_id']]['state'],
        person_id=risks[row['observation_id']].get('person_id'),
        track_id=risks[row['observation_id']].get('track_id')) for row in ground['persons'])
    return FrameObservation(**context, persons=persons)
