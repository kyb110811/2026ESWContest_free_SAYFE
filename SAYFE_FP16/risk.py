from copy import deepcopy
import math
import uuid


STATES = ('SAFE', 'DANGER', 'UNKNOWN')
# Rows = CAM1, columns = CAM2. One UNKNOWN defers to the other observation.
FUSION_TABLE = {
    'SAFE': {'SAFE': 'SAFE', 'DANGER': 'SAFE', 'UNKNOWN': 'SAFE'},
    'DANGER': {'SAFE': 'SAFE', 'DANGER': 'DANGER', 'UNKNOWN': 'DANGER'},
    'UNKNOWN': {'SAFE': 'SAFE', 'DANGER': 'DANGER', 'UNKNOWN': 'SAFE'},
}
EXCAVATOR_GROUND_RADIUS_M = .25


def fuse_states(left, right):
    return FUSION_TABLE[left][right]


def _finite_ground_point(point):
    return (isinstance(point, (list, tuple)) and len(point) == 2
            and all(isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) for value in point))


def _mapped_ground_point(point):
    return _finite_ground_point(point) and 0 <= point[0] <= .84 and 0 <= point[1] <= .60


def _visible_excavator(views):
    return any(view.get('valid') and (view.get('raw_assessment') or view.get('assessment') or {}).get('danger_boxes')
               for view in views.values())


def _excavator_position(view):
    ground = view.get('ground') or {}
    if not view.get('valid') or not ground.get('valid'):
        return None
    return next((row['xy'] for row in ground.get('excavators', [])
                 if row.get('within_calibration') and _mapped_ground_point(row.get('xy'))), None)


def _calibrated_axis(view):
    ground = view.get('ground') or {}
    if not view.get('valid') or not ground.get('valid'):
        return None
    points = (ground.get('calibration') or {}).get('image_points')
    # Saved image_points are A, B, C, D; D -> C defines the physical X edge.
    if not isinstance(points, (list, tuple)) or len(points) != 4:
        return None
    c, d = points[2], points[3]
    if not _finite_ground_point(c) or not _finite_ground_point(d):
        return None
    dx, dy = abs(c[0] - d[0]), abs(c[1] - d[1])
    return 'x' if dx > dy else 'y' if dy > dx else None


def _axis_cameras(views, last_axes):
    axes = {}
    for cid in ('CAM1', 'CAM2'):
        view = views.get(cid, {})
        if 'CALIBRATION_CHANGED' in view.get('reasons', []):
            return None
        ground = view.get('ground') or {}
        axis = (_calibrated_axis(view) if view.get('valid') and ground.get('valid')
                else last_axes.get(cid))
        if axis is None or axis in axes:
            return None
        axes[axis] = cid
    return axes if set(axes) == {'x', 'y'} else None


def _combined_excavator_xy(views, last_positions, last_calibrations, axes):
    if axes is None:
        return None
    positions = {}
    for cid in axes.values():
        view = views.get(cid, {})
        position = _excavator_position(view)
        ground = view.get('ground') or {}
        if position is None and 'CALIBRATION_CHANGED' not in view.get('reasons', []):
            calibration = ground.get('calibration') or {}
            identity = (calibration.get('calibration_id'), calibration.get('revision'))
            if not (view.get('valid') and ground.get('valid')) or last_calibrations.get(cid) == identity:
                position = last_positions.get(cid)
        positions[cid] = position
        if positions[cid] is None:
            return None
    return [positions[axes['x']][0], positions[axes['y']][1]]


def _person_excavator_ground_distance(rows, views, last_positions, last_calibrations, last_axes):
    axes = _axis_cameras(views, last_axes)
    excavator_xy = _combined_excavator_xy(views, last_positions, last_calibrations, axes)
    if excavator_xy is None:
        return None
    positions = {}
    for cid in ('CAM1', 'CAM2'):
        if cid not in rows:
            continue
        view = views.get(cid, {})
        if not view.get('valid') or not (view.get('ground') or {}).get('valid'):
            continue
        row = rows[cid]
        if 'CAMERA_STATE_HOLD' in view.get('reasons', []):
            current = (view.get('raw_assessment') or {}).get('persons', [])
            row = next((person for person in current
                        if person.get('track_id') == row.get('track_id')), None)
        if row and _mapped_ground_point(row.get('xy')):
            positions[cid] = row['xy']
    if axes['x'] in positions and axes['y'] in positions:
        person_xy = [positions[axes['x']][0], positions[axes['y']][1]]
    elif len(positions) == 1:
        person_xy = next(iter(positions.values()))
    else:
        return None
    return math.dist(person_xy, excavator_xy)


def valid_bbox(box):
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in box)
            and box[0] < box[2] and box[1] < box[3])


def expanded_excavator_boxes(detections, size, offset_px=23.):
    width, height = size
    boxes = []
    for index, detection in enumerate(detections):
        box = detection.get('bbox')
        if detection.get('class_name') != 'excavator' or not valid_bbox(box):
            continue
        x1, y1, x2, y2 = box
        expanded = [max(0., x1-offset_px), max(0., y1-offset_px),
                    min(float(width), x2+offset_px), min(float(height), y2+offset_px)]
        if valid_bbox(expanded):
            boxes.append({'detection_index': index, 'bbox': expanded, 'excavator_bbox': list(box)})
    return boxes


def assess_camera(ground, danger_boxes):
    persons = []
    for row in ground['persons']:
        box = row.get('bbox')
        known = bool(danger_boxes and valid_bbox(box))
        # Touching the boundary, or entering with any part of a person box, is inside.
        inside = any(box[0] <= z['bbox'][2] and box[2] >= z['bbox'][0]
                     and box[1] <= z['bbox'][3] and box[3] >= z['bbox'][1]
                     for z in danger_boxes) if known else None
        persons.append({**deepcopy(row), 'zone_inside': inside,
                        'state': ('DANGER' if inside else 'SAFE') if known else 'UNKNOWN'})
    intrusion = any(p['state'] == 'DANGER' for p in persons)
    state = ('DANGER' if intrusion else 'UNKNOWN' if not persons or any(
        p['state'] == 'UNKNOWN' for p in persons) else 'SAFE')
    reasons = (['PERSON_NOT_DETECTED'] if not persons else
               ['EXCAVATOR_NOT_DETECTED'] if not danger_boxes else
               ['PERSON_IN_EXCAVATOR_BOX'] if intrusion else
               ['INVALID_PERSON_BBOX'] if state == 'UNKNOWN' else ['PERSON_OUTSIDE_EXCAVATOR_BOX'])
    return {'camera_id': ground['camera_id'], 'frame_seq': ground['frame_seq'],
            'state': state, 'reasons': reasons, 'persons': persons, 'intrusion': intrusion,
            'valid_person_count': sum(p['state'] != 'UNKNOWN' for p in persons),
            'invalid_person_count': sum(p['state'] == 'UNKNOWN' for p in persons),
            'danger_boxes': deepcopy(danger_boxes), 'risk_method': 'expanded_excavator_bbox'}


class RiskEngine:
    def __init__(self, camera_ids, confirm_frames=1, tracking_settings=None,
                 observation_gap_seconds=1., camera_state_hold_seconds=0.):
        from tracking import PersonTracker
        self.camera_ids = list(camera_ids)
        self.confirm_frames = confirm_frames
        self.tracker = PersonTracker(**(tracking_settings or {}))
        self.last_seq = dict.fromkeys(self.camera_ids, -1)
        self.streak = dict.fromkeys(self.camera_ids, 0)
        self.person_streak = {}
        self.latched = False
        self.episode_id = None
        self.danger_event_id = None
        self.trigger_evidence = {}
        self.last_danger_evidence = {}
        self.signature = None
        self.revision = 0
        self.last_update_ns = None
        self.observation_gap_ns = int(observation_gap_seconds * 1e9)
        self.camera_state_hold_ns = int(camera_state_hold_seconds * 1e9)
        self._stable_views = {}
        self._pending_views = {}
        self.last_excavator_xy = {}
        self.last_excavator_calibration = {}
        self.last_excavator_axis = {}

    def _remember_excavator_xy(self, views):
        for cid in ('CAM1', 'CAM2'):
            view = views.get(cid, {})
            if 'CALIBRATION_CHANGED' in view.get('reasons', []):
                self.last_excavator_xy.pop(cid, None)
                self.last_excavator_calibration.pop(cid, None)
                self.last_excavator_axis.pop(cid, None)
                continue
            ground = view.get('ground') or {}
            if not view.get('valid') or not ground.get('valid'):
                continue
            calibration = ground.get('calibration') or {}
            identity = (calibration.get('calibration_id'), calibration.get('revision'))
            if self.last_excavator_calibration.get(cid) != identity:
                self.last_excavator_xy.pop(cid, None)
                self.last_excavator_calibration[cid] = identity
            axis = _calibrated_axis(view)
            if axis is None:
                self.last_excavator_axis.pop(cid, None)
            else:
                self.last_excavator_axis[cid] = axis
            position = _excavator_position(view)
            if position is not None:
                self.last_excavator_xy[cid] = list(position)

    def _debounced_views(self, views, now_ns, advance=False):
        if not self.camera_state_hold_ns:
            return views
        effective = {}
        for cid in self.camera_ids:
            raw = views.get(cid, {})
            if not raw.get('valid') or not raw.get('assessment'):
                if advance:
                    self._stable_views.pop(cid, None)
                    self._pending_views.pop(cid, None)
                effective[cid] = raw
                continue
            people = raw['assessment']['persons']
            signature = (raw['state'], tuple(sorted(
                (str(p.get('track_id') or p.get('person_id') or ''), p['state']) for p in people)))
            stable = self._stable_views.get(cid)
            pending = self._pending_views.get(cid)
            if advance and (stable is None or signature != stable['signature']):
                seq = raw.get('frame_seq', -1)
                if (pending is None or pending['signature'] != signature or
                        now_ns - pending['last_at'] > self.observation_gap_ns):
                    self._pending_views[cid] = {'signature': signature, 'since': now_ns,
                                                'last_at': now_ns, 'last_seq': seq}
                elif seq > pending['last_seq']:
                    pending['last_at'], pending['last_seq'] = now_ns, seq
                    if now_ns - pending['since'] >= self.camera_state_hold_ns:
                        self._stable_views[cid] = {'signature': signature,
                                                   'assessment': deepcopy(raw['assessment'])}
                        self._pending_views.pop(cid, None)
            elif advance:
                self._pending_views.pop(cid, None)
                self._stable_views[cid] = {'signature': signature,
                                           'assessment': deepcopy(raw['assessment'])}
            stable = self._stable_views.get(cid)
            if stable is None:
                effective[cid] = {**raw, 'state': 'UNKNOWN',
                                  'assessment': {**raw['assessment'], 'persons': [], 'state': 'UNKNOWN',
                                                 'intrusion': False},
                                  'reasons': ['CAMERA_STATE_HOLD']}
            elif stable['signature'] == signature:
                effective[cid] = raw
            else:
                effective[cid] = {**raw, 'state': stable['signature'][0],
                                  'assessment': stable['assessment'],
                                  'raw_assessment': raw['assessment'],
                                  'reasons': ['CAMERA_STATE_HOLD']}
        return effective

    def _release_conditions(self, views, decision):
        if decision['site_state'] != 'SAFE':
            return False, 'SITE_DANGER'
        return True, 'SITE_SAFE'

    def release_check(self, views, now_ns, decision=None):
        """A latched hazard can be reset whenever the current SITE is SAFE."""
        if not self.latched:
            return False, 'NO_CURRENT_LATCH'
        decision = decision if decision is not None else self.project(views, now_ns, include_history=False)
        allowed, reason = self._release_conditions(views, decision)
        if not allowed:
            return False, reason
        return True, 'SITE_SAFE'

    def _capture_danger_evidence(self, views, fused_persons):
        """Freeze exactly the people dangerous at this latch, not older candidates."""
        dangerous = [p for p in fused_persons if p['state'] == 'DANGER']
        evidence = {}
        for cid in self.camera_ids:
            view = views.get(cid, {})
            if not view.get('valid') or not view.get('assessment'):
                continue
            current = [p for p in dangerous if cid in p['observations']]
            people = [{**deepcopy(p['observations'][cid]),'fusion_track_id':p['track_id']} for p in current]
            if people:
                evidence[cid] = {'camera_id': cid, 'frame_seq': view['frame_seq'],
                                 'capture_ns': view['capture_ns'], 'persons': people,
                                 'fused_persons': deepcopy(current)}
        return evidence

    def _apply_history(self, result):
        site = result['site_state']
        release, release_reason = self.release_check(result.get('_views', {}), result.get('_now_ns', 0), result) if self.latched else (False, 'NO_CURRENT_LATCH')
        result.pop('_views', None)
        result.pop('_now_ns', None)
        # A past danger episode is retained for manual RESET, but it must not
        # override the current SITE assessment.
        final = site
        result.update(risk=final, restriction_required=final == 'DANGER',
                      hazard_latched=self.latched, danger_streak=dict(self.streak),
                      release_candidate=bool(release), reset_allowed=bool(release),
                      reset_block_reason=release_reason,
                      episode_id=self.episode_id, decision_ns=self.last_update_ns,
                      danger_event_id=self.danger_event_id if final == 'DANGER' else None,
                      trigger_evidence=deepcopy(self.trigger_evidence),
                      latest_danger_evidence=deepcopy(self.last_danger_evidence))
        if release:
            result['reasons'].append('ZONE_CLEAR_RESET_CANDIDATE')
        return result

    def project(self, views, now_ns, include_history=True):
        views = self._debounced_views(views, now_ns)
        # Shared labels come from cross-camera Ground correspondence. Local
        # arrival order can be opposite and must not define fusion identity.
        observations = {}
        label_maps = self.tracker.shared_label_maps(views)
        for cid in self.camera_ids:
            view = views.get(cid, {})
            if view.get('valid') and view.get('assessment'):
                rows = view['assessment']['persons']
                labels = label_maps.get(cid, {})
                for row in rows:
                    tid = row.get('track_id') or row.get('person_id')
                    label = labels.get(tid,row.get('person_id'))
                    if label and tid:
                        observations.setdefault(label,{})[cid] = {
                            **deepcopy(row),'person_id':label,'track_id':tid}
        persons = []
        for label,rows in observations.items():
            states = {cid: rows.get(cid, {}).get('state', 'UNKNOWN') for cid in self.camera_ids}
            track_ids = {cid:p['track_id'] for cid,p in rows.items()}
            # Membership, not the reusable display number, owns confirmation
            # history. A new person1 must not inherit the old person's streak.
            unique = set(track_ids.values())
            binding = (next(iter(unique)) if len(unique)==1 else
                       'fusion:'+ '|'.join(f'{cid}={track_ids[cid]}' for cid in self.camera_ids if cid in track_ids))
            fused = fuse_states(*(states[cid] for cid in self.camera_ids))
            ground_distance = (_person_excavator_ground_distance(rows, views,
                               self.last_excavator_xy, self.last_excavator_calibration,
                               self.last_excavator_axis)
                               if fused == 'DANGER' and set(states.values()) == {'DANGER', 'UNKNOWN'} else None)
            ground_clearance_override = ground_distance is not None and ground_distance > EXCAVATOR_GROUND_RADIUS_M
            if ground_clearance_override:
                fused = 'SAFE'
            persons.append({'person_id': label, 'track_id': binding, 'track_ids':track_ids,'camera_states': states,
                            'state': fused, 'judged': fused is not None,
                            'ground_clearance_override': ground_clearance_override,
                            'ground_distance_m': ground_distance,
                            'camera_person_ids': {cid:label for cid in rows},
                            'observations': rows})
        persons.sort(key=lambda p: int(p['person_id'].removeprefix('person')))
        excavator_visible = _visible_excavator(views)
        if not excavator_visible:
            for person in persons:
                person['state'] = 'UNKNOWN'
                person['judged'] = False
                person['ground_clearance_override'] = False
                person['ground_distance_m'] = None
                person['camera_states'] = dict.fromkeys(self.camera_ids, 'UNKNOWN')
        incomplete = any(not views.get(cid, {}).get('valid') for cid in self.camera_ids)
        intrusion = any(p['state'] == 'DANGER' for p in persons)
        judged = [p for p in persons if p['judged']]
        unjudged = len(judged) != len(persons)
        site = 'UNKNOWN' if not excavator_visible else 'DANGER' if intrusion else 'SAFE'
        reasons = ['EXCAVATOR_NOT_DETECTED'] if not excavator_visible else ['FUSED_PERSON_DANGER'] if intrusion else ['FUSED_PERSON_SAFE'] if judged else ['NO_JUDGED_PERSONS']
        result = {'site_state': site, 'risk': site,
                'risk_implemented': True, 'persons': persons, 'fusion_table': deepcopy(FUSION_TABLE),
                'person_matching': 'shared_ground_identity',
                'risk_method': 'expanded_excavator_bbox_with_ground_clearance',
                'camera_states': {cid: views.get(cid, {}).get('state', 'UNKNOWN')
                                  if excavator_visible and views.get(cid, {}).get('valid') else 'UNKNOWN'
                                  for cid in self.camera_ids},
                'camera_reasons': {cid: views.get(cid, {}).get('reasons', []) for cid in self.camera_ids},
                'observation_fault': incomplete or unjudged or not excavator_visible,
                'judged_person_count': len(judged), 'unjudged_person_count': len(persons)-len(judged),
                'intrusion_detected': intrusion,
                'revision': self.revision, 'decision_ns': self.last_update_ns,
                'reasons': reasons, 'restriction_required': site == 'DANGER',
                'control_status': 'UNVERIFIED', 'control_connected': False}
        if include_history:
            result['_views'], result['_now_ns'] = views, now_ns
            return self._apply_history(result)
        return result

    def reset(self, views, now_ns, episode_id, operator_confirmed, ble_write_completed=False):
        if operator_confirmed is not True:
            raise ValueError('모든 작업자의 위험영역 이탈을 관리자가 확인해야 합니다.')
        if not self.latched or episode_id != self.episode_id:
            raise ValueError('위험 이력이 변경됐습니다. 현재 상태를 확인하세요.')
        allowed, reason = self.release_check(views, now_ns)
        if not allowed:
            raise ValueError('RESET 안전 조건 미충족: ' + reason)
        event = {'kind': 'hazard_reset', 'event_id': self.episode_id,
                 'operator_confirmed': True, 'scope': 'VISION_AND_BLE_WRITE' if ble_write_completed else 'VISION_LATCH_ONLY',
                 'control_sent': ble_write_completed, 'device_ack': 'UNVERIFIED',
                 'control_applied': 'UNVERIFIED',
                 'trigger_evidence': deepcopy(self.trigger_evidence),
                 'clear_observations': {cid: {'frame_seq': v.get('frame_seq'), 'capture_ns': v.get('capture_ns'),
                                             'assessment': deepcopy(v.get('assessment'))} for cid, v in views.items()}}
        self.latched = False
        self.episode_id = None
        self.danger_event_id = None
        self.trigger_evidence = {}
        self.last_danger_evidence = {}
        self.streak = dict.fromkeys(self.camera_ids, 0)
        self.person_streak = {}
        self.signature = None
        result, events = self.update(views, now_ns)
        return result, [event, *events]

    def update(self, views, now_ns):
        events = []
        self._remember_excavator_xy(views)
        self._debounced_views(views, now_ns, advance=True)
        views = self._debounced_views(views, now_ns)
        result = self.project(views, now_ns, include_history=False)
        if result['site_state'] == 'DANGER':
            if self.danger_event_id is None:
                self.danger_event_id = uuid.uuid4().hex
        else:
            self.danger_event_id = None
        dangerous = {p['track_id'] for p in result['persons'] if p['state'] == 'DANGER'}
        self.person_streak = {key: count for key, count in self.person_streak.items() if key[1] in dangerous}
        self.streak = {cid: max((count for (camera, _), count in self.person_streak.items()
                                if camera == cid), default=0) for cid in self.camera_ids}
        for cid in self.camera_ids:
            view = views.get(cid, {})
            if not view.get('valid'):
                self.streak[cid] = 0
                self.person_streak = {key: count for key, count in self.person_streak.items() if key[0] != cid}
                continue
            seq = view.get('frame_seq', -1)
            if seq <= self.last_seq[cid]:
                continue
            self.last_seq[cid] = seq
            current = [p for p in result['persons'] if p['track_id'] in dangerous and cid in p['observations']]
            people = [{**deepcopy(p['observations'][cid]),'fusion_track_id':p['track_id']} for p in current]
            current_ids = {p['track_id'] for p in current}
            self.person_streak = {key: count for key, count in self.person_streak.items()
                                  if key[0] != cid or key[1] in current_ids}
            for pid in current_ids:
                key = (cid, pid)
                self.person_streak[key] = self.person_streak.get(key, 0) + 1
            self.streak[cid] = max((self.person_streak[(cid, pid)] for pid in current_ids), default=0)
            if people:
                evidence = {'camera_id': cid, 'frame_seq': seq, 'capture_ns': view['capture_ns'],
                            'persons': deepcopy(people),
                            'fused_persons': [deepcopy(p) for p in result['persons'] if p['track_id'] in current_ids]}
                self.last_danger_evidence[cid] = evidence
                if self.episode_id is None:
                    self.episode_id = uuid.uuid4().hex
                    events.append({'kind': 'risk_candidate', 'event_id': self.episode_id, 'evidence': evidence})
                if not self.latched and self.streak[cid] >= self.confirm_frames:
                    self.latched = True
                    self.trigger_evidence = self._capture_danger_evidence(views, result['persons'])
                    events.append({'kind': 'hazard_latched', 'event_id': self.episode_id,
                                   'trigger_evidence': deepcopy(self.trigger_evidence)})
        if not self.latched and not dangerous:
            self.episode_id = None
            self.last_danger_evidence = {}
        self.last_update_ns = now_ns
        result['_views'], result['_now_ns'] = views, now_ns
        self._apply_history(result)
        signature = (result['site_state'], result['risk'], self.latched, result['release_candidate'],
                     tuple(result['camera_states'].values()), result['observation_fault'],
                     tuple((p['track_id'], p['person_id'], p['state'], tuple(p['camera_states'].values()),
                            tuple(p['camera_person_ids'].items())) for p in result['persons']))
        if signature != self.signature:
            self.signature = signature
            self.revision += 1
            result['revision'] = self.revision
            fields = {k: deepcopy(result[k]) for k in ('risk', 'site_state', 'persons', 'camera_states', 'camera_reasons',
                      'hazard_latched', 'release_candidate', 'reasons', 'revision')}
            events.append({'kind': 'vision_risk_changed', **fields, 'episode_id': self.episode_id,
                           'danger_event_id': self.danger_event_id,
                           **({'event_id': self.danger_event_id} if self.danger_event_id else {})})
        return result, events
