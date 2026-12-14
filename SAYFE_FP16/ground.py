"""Ground-plane geometry adapted from model_test/ground_xy_test.py."""
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import threading
import uuid

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
WORLD = np.array([[0, .60], [.84, .60], [.84, 0], [0, 0]], dtype=np.float64)
LEGACY_WORLD = np.array([[0, 0], [.84, 0], [.84, .60], [0, .60]], dtype=np.float64)
COORDINATE_SYSTEM = 'D_X_RIGHT_Y_TO_A_METRES'
PROFILE_VERSION = 3


def person_ground_anchor(bbox):
    x1, _, x2, y2 = bbox
    return [(x1 + x2) / 2, y2]


def excavator_ground_position(bbox, matrix):
    """Project the bbox bottom center, as for a person."""
    anchor = person_ground_anchor(bbox)
    return {'anchor': anchor, 'xy': ground_xy(anchor, matrix) if matrix is not None else None}


def make_homography(points, size):
    points = np.asarray(points, dtype=np.float64)
    width, height = size
    if points.shape != (4, 2) or not np.isfinite(points).all():
        raise ValueError('Four finite A/B/C/D coordinates are required')
    if (points < 0).any() or (points[:, 0] >= width).any() or (points[:, 1] >= height).any():
        raise ValueError('Calibration corners must be inside the image')
    contour = points.astype(np.float32)
    if not cv2.isContourConvex(contour) or abs(cv2.contourArea(contour)) < 100:
        raise ValueError('Calibration corners must form a convex quadrilateral')
    matrix = cv2.getPerspectiveTransform(contour, WORLD.astype(np.float32))
    if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        raise ValueError('Degenerate calibration')
    return matrix


def ground_xy(anchor, matrix):
    point = matrix @ np.array([anchor[0], anchor[1], 1.0])
    if not np.isfinite(point).all() or abs(point[2]) < 1e-9:
        return None
    xy = point[:2] / point[2]
    return xy.tolist() if np.isfinite(xy).all() else None


def point_residuals(points, matrix, used=None):
    rows = []
    for index, point in enumerate(points):
        predicted = ground_xy(point['image_xy'], matrix)
        if predicted is None:
            raise ValueError('Calibration point has an undefined projection')
        error = math.dist(predicted, point['ground_xy_m'])
        if not math.isfinite(error):
            raise ValueError('Nonfinite calibration error')
        row = {'image_xy': list(point['image_xy']), 'predicted_ground_xy': predicted,
               'true_ground_xy': list(point['ground_xy_m']), 'error_m': error}
        if used is not None:
            row['used_for_estimation'] = bool(used[index])
        rows.append(row)
    errors = np.array([row['error_m'] for row in rows], dtype=np.float64)
    return {'point_count': len(rows), 'mean_error_m': float(errors.mean()) if rows else None,
            'rmse_m': float(np.sqrt(np.mean(errors ** 2))) if rows else None,
            'max_error_m': float(errors.max()) if rows else None, 'residuals': rows}


def _profile_points(points, size, minimum):
    if not isinstance(points, list) or len(points) < minimum:
        raise ValueError(f'At least {minimum} point correspondences are required')
    result, seen, ground_seen = [], set(), set()
    for point in points:
        if not isinstance(point, dict) or set(point) != {'image_xy', 'ground_xy_m'}:
            raise ValueError('Each correspondence needs image_xy and ground_xy_m')
        values = {}
        for key in ('image_xy', 'ground_xy_m'):
            value = point[key]
            if (not isinstance(value, (list, tuple)) or len(value) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float))
                           or not math.isfinite(v) for v in value)):
                raise ValueError('Point coordinates must be finite numbers')
            values[key] = [float(v) for v in value]
        x, y = values['image_xy']
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            raise ValueError('Correspondence must be inside the image')
        if (x, y) in seen:
            raise ValueError('Duplicate image correspondence')
        ground_point = tuple(values['ground_xy_m'])
        if ground_point in ground_seen:
            raise ValueError('Duplicate ground correspondence')
        seen.add((x, y))
        ground_seen.add(ground_point)
        result.append(values)
    return result


def evaluate_profile(data, size):
    boundary = data.get('board_boundary')
    if not isinstance(boundary, dict) or boundary.get('ground_points_m') != WORLD.tolist():
        raise ValueError('Board boundary coordinates mismatch')
    make_homography(boundary.get('image_points'), size)
    calibration = _profile_points(data.get('calibration_points'), size, 4)
    validation = _profile_points(data.get('validation_points', []), size, 0)
    for key in ('image_xy', 'ground_xy_m'):
        if {tuple(p[key]) for p in calibration} & {tuple(p[key]) for p in validation}:
            raise ValueError('Validation points must be independent of calibration points')
    estimation = data.get('estimation', {'method': 'direct'})
    if not isinstance(estimation, dict):
        raise ValueError('Invalid estimation options')
    method = estimation.get('method')
    if method == 'direct' and set(estimation) == {'method'}:
        options = {'method': 0}
    elif method == 'ransac' and set(estimation) == {'method', 'ransac_threshold_m'}:
        threshold = estimation['ransac_threshold_m']
        if (isinstance(threshold, bool) or not isinstance(threshold, (float, int))
                or not math.isfinite(threshold) or threshold <= 0):
            raise ValueError('An explicit positive RANSAC threshold in metres is required')
        # findHomography measures residuals in destination coordinates, here metres.
        options = {'method': cv2.RANSAC, 'ransacReprojThreshold': threshold}
    else:
        raise ValueError('Unsupported estimation method or options')
    source = np.array([p['image_xy'] for p in calibration], dtype=np.float64)
    target = np.array([p['ground_xy_m'] for p in calibration], dtype=np.float64)
    if any(np.linalg.matrix_rank(points - points.mean(axis=0)) < 2 for points in (source, target)):
        raise ValueError('Degenerate calibration correspondences')
    try:
        matrix, mask = cv2.findHomography(source, target, **options)
    except cv2.error as exc:
        raise ValueError('Homography estimation failed') from exc
    if matrix is None or not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        raise ValueError('Degenerate calibration')
    used = mask.ravel().astype(bool) if mask is not None else np.ones(len(calibration), dtype=bool)
    if used.sum() < 4:
        raise ValueError('Insufficient usable calibration points')
    quality = {'calibration': point_residuals(calibration, matrix, used),
               'validation': point_residuals(validation, matrix)}
    return {'matrix': matrix.tolist(), 'transform_valid': True,
            'quality_evaluated': bool(validation), 'quality_approved': False,
            'quality_approval': 'PENDING', 'method': method,
            'calibration_point_count': len(calibration), 'used_point_count': int(used.sum()),
            'validation_point_count': len(validation), 'quality': quality,
            'mean_error_m': quality['validation']['mean_error_m'],
            'rmse_m': quality['validation']['rmse_m'], 'max_error_m': quality['validation']['max_error_m']}


def validate_settings(settings, cameras):
    if not isinstance(settings.get('enabled', False), bool):
        raise ValueError('homography.enabled must be boolean')
    if not settings.get('enabled', False):
        return
    directory = (ROOT / settings['directory']).resolve()
    if not directory.is_relative_to(ROOT / 'calibration'):
        raise ValueError('Calibration storage must be under calibration/')
    for key in ['min_confidence', 'min_person_height_px', 'min_upright_ratio', 'overlap_limit']:
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid ground reliability setting: ' + key)
    if settings['min_confidence'] > 1 or settings['overlap_limit'] > 1:
        raise ValueError('Confidence and overlap must be at most 1')
    for camera in cameras:
        legacy = settings.get('legacy', {}).get(camera['id'])
        if legacy and legacy['device_id'] != Path(camera['source']).name:
            raise ValueError('Legacy calibration device identity mismatch')


class CalibrationStore:
    def __init__(self, cameras, settings):
        self.specs = {c['id']: c for c in cameras}
        self.settings = settings
        self.enabled = settings.get('enabled', False)
        self.directory = ROOT / settings.get('directory', 'calibration')
        self.lock = threading.RLock()
        self.records = {}
        self.revisions = {cid: 0 for cid in self.specs}
        for cid in self.specs:
            self.reload(cid)

    def _path(self, cid):
        if cid not in self.specs:
            raise ValueError('Unknown camera')
        return self.directory / (cid + '.json')

    def _decode(self, cid, data, legacy=False):
        if not isinstance(data, dict):
            raise ValueError('Calibration must be a JSON object')
        spec = self.specs[cid]
        size = [spec['width'], spec['height']]
        if data.get('image_size') != size:
            raise ValueError('Calibration resolution mismatch')
        if legacy:
            expected = self.settings['legacy'][cid]
            if data.get('version') != 1 or data.get('camera') != expected['camera']:
                raise ValueError('Legacy camera identity mismatch')
            if Path(spec['source']).name != expected['device_id']:
                raise ValueError('Legacy device mismatch')
            if data.get('device_id', expected['device_id']) != expected['device_id']:
                raise ValueError('Legacy device mismatch')
            if data.get('world_xy_m') != LEGACY_WORLD.tolist():
                raise ValueError('Legacy board coordinates mismatch')
        elif (data.get('version') != 2 or data.get('camera_id') != cid
              or data.get('device_id') != Path(spec['source']).name
              or data.get('coordinate_system') != COORDINATE_SYSTEM):
            raise ValueError('Calibration identity or coordinate system mismatch')
        if data.get('disabled'):
            return {'status': 'RESET', 'reasons': ['CALIBRATION_RESET']}
        if not legacy and data.get('world_xy_m') != WORLD.tolist():
            raise ValueError('Board coordinates mismatch')
        # Recompute from corners so saved matrices cannot introduce a second Y flip.
        matrix = make_homography(data['image_points'], size)
        return {'status': 'READY', 'reasons': [], 'matrix': matrix,
                'corners': np.asarray(data['image_points'], np.float32),
                'calibration_id': data.get('calibration_id', 'legacy-' + cid),
                'version': data['version'],
                'imported_legacy': legacy}

    def reload(self, cid):
        with self.lock:
            path = self._path(cid)
            self.revisions[cid] += 1
            record = {'status': 'DISABLED', 'reasons': ['HOMOGRAPHY_DISABLED']}
            if self.enabled:
                try:
                    legacy = not path.exists()
                    source = ROOT / self.settings['legacy'][cid]['path'] if legacy else path
                    record = self._decode(cid, json.loads(source.read_text()), legacy)
                except (OSError, ValueError, KeyError, TypeError, cv2.error) as exc:
                    record = {'status': 'INVALID', 'reasons': ['CALIBRATION_UNAVAILABLE'], 'error': str(exc)}
            self.records[cid] = record
            return self.status(cid)

    def identity(self, cid):
        """Cheap revision check for the frame and scheduler hot paths."""
        with self.lock:
            return self.revisions[cid], self.records[cid].get('calibration_id')

    def status(self, cid):
        with self.lock:
            record = self.records[cid]
            spec = self.specs[cid]
            return {k: deepcopy(v) for k, v in {
                'status': record['status'], 'reasons': record['reasons'], 'error': record.get('error'),
                'revision': self.revisions[cid], 'calibration_id': record.get('calibration_id'),
                'imported_legacy': record.get('imported_legacy', False), 'origin': 'D',
                'coordinate_system': COORDINATE_SYSTEM, 'world_xy_m': WORLD.tolist(),
                'image_size': [spec['width'], spec['height']],
                'image_points': record['corners'].tolist() if 'corners' in record else None,
                'physical_alignment_verified': False,
                'profile_id': 'legacy', 'version': record.get('version'),
                'method': 'getPerspectiveTransform',
                'transform_valid': record['status'] == 'READY',
                'quality_evaluated': False, 'quality_approved': False,
                'quality_approval': 'LEGACY_UNVERIFIED',
                'calibration_point_count': 4 if 'corners' in record else 0,
                'used_point_count': 4 if 'corners' in record else 0,
                'validation_point_count': 0,
                'mean_error_m': None, 'rmse_m': None, 'max_error_m': None,
            }.items()}

    def _profile_path(self, cid, profile_id):
        self._path(cid)
        if not isinstance(profile_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', profile_id):
            raise ValueError('Invalid calibration profile ID')
        path = self.directory / 'profiles' / cid / (profile_id + '.json')
        if not path.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError('Calibration profile storage must stay inside its directory')
        return path

    def preview_profile(self, cid, data):
        with self.lock:
            if not self.enabled:
                raise ValueError('Homography is disabled')
            if not isinstance(data, dict):
                raise ValueError('Calibration profile must be a JSON object')
            self._profile_path(cid, data.get('profile_id'))
            spec = self.specs[cid]
            if (data.get('version') != PROFILE_VERSION or data.get('camera_id') != cid
                    or data.get('device_id') != Path(spec['source']).name
                    or data.get('coordinate_system') != COORDINATE_SYSTEM
                    or data.get('image_size') != [spec['width'], spec['height']]):
                raise ValueError('Calibration profile identity or resolution mismatch')
            report = evaluate_profile(data, data['image_size'])
            definition = {key: deepcopy(data[key]) for key in (
                'version', 'camera_id', 'device_id', 'coordinate_system', 'image_size',
                'profile_id', 'board_boundary', 'calibration_points')}
            definition['validation_points'] = deepcopy(data.get('validation_points', []))
            definition['estimation'] = deepcopy(data.get('estimation', {'method': 'direct'}))
            return {**definition, **report, 'revision': data.get('revision', 0),
                    'calibration_id': data.get('calibration_id'), 'active': False,
                    'diagnostic_only': True, 'physical_alignment_verified': False}

    def load_profile(self, cid, profile_id):
        with self.lock:
            data = json.loads(self._profile_path(cid, profile_id).read_text())
            if not isinstance(data, dict) or data.get('profile_id') != profile_id:
                raise ValueError('Calibration profile ID mismatch')
            revision = data.get('revision')
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                raise ValueError('Invalid calibration profile revision')
            return self.preview_profile(cid, data)

    def list_profiles(self, cid):
        directory = self._profile_path(cid, 'index').parent
        return sorted(path.stem for path in directory.glob('*.json'))

    def save_profile(self, cid, data, expected_revision):
        with self.lock:
            if (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                    or expected_revision < 0):
                raise ValueError('Calibration profile revision required')
            report = self.preview_profile(cid, data)
            path = self._profile_path(cid, report['profile_id'])
            current = self.load_profile(cid, report['profile_id'])['revision'] if path.exists() else 0
            if current != expected_revision:
                raise ValueError('Calibration profile changed; reload profile')
            definition = {key: report[key] for key in (
                'version', 'camera_id', 'device_id', 'coordinate_system', 'image_size', 'profile_id',
                'board_boundary', 'calibration_points', 'validation_points', 'estimation')}
            definition.update(revision=current + 1, calibration_id=uuid.uuid4().hex)
            self._write_json(path, definition)
            return {**report, 'revision': definition['revision'], 'calibration_id': definition['calibration_id']}

    def _write(self, cid, data):
        self._write_json(self._path(cid), data)

    @staticmethod
    def _write_json(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def save(self, cid, points, expected_revision):
        with self.lock:
            if not self.enabled:
                raise ValueError('Homography is disabled')
            if self.revisions[cid] != expected_revision:
                raise ValueError('Calibration changed; freeze a new frame')
            spec = self.specs[cid]
            data = {'version': 2, 'camera_id': cid, 'device_id': Path(spec['source']).name,
                    'coordinate_system': COORDINATE_SYSTEM, 'image_size': [spec['width'], spec['height']],
                    'world_xy_m': WORLD.tolist(), 'image_points': points,
                    'calibration_id': uuid.uuid4().hex}
            self._decode(cid, data)
            self._write(cid, data)
            return self.reload(cid)

    def reset(self, cid, expected_revision):
        with self.lock:
            if not self.enabled:
                raise ValueError('Homography is disabled')
            if self.revisions[cid] != expected_revision:
                raise ValueError('Calibration changed; reload status')
            spec = self.specs[cid]
            self._write(cid, {'version': 2, 'camera_id': cid,
                'device_id': Path(spec['source']).name, 'coordinate_system': COORDINATE_SYSTEM,
                'image_size': [spec['width'], spec['height']], 'disabled': True})
            return self.reload(cid)

    def project(self, cid, detections, frame_seq, capture_ns, size, zone_polygon=None, danger_boxes=None):
        with self.lock:
            status = self.status(cid)
            record = self.records[cid]
            ready = status['status'] == 'READY' and list(size) == status['image_size']
            rows, excavators = [], []
            danger_by_index = {zone['detection_index']: zone['bbox'] for zone in (danger_boxes or [])}
            for index, detection in enumerate(detections):
                kind = detection.get('class_name')
                if kind == 'excavator':
                    try:
                        box = np.asarray(detection['bbox'], dtype=float)
                        if (box.shape != (4,) or not np.isfinite(box).all()
                                or box[2] <= box[0] or box[3] <= box[1]):
                            continue
                    except (ValueError, TypeError, KeyError):
                        continue
                    position = excavator_ground_position(box.tolist(), record['matrix'] if ready else None)
                    inside = bool(ready and position['xy'] is not None and
                                  cv2.pointPolygonTest(record['corners'], tuple(position['anchor']), False) >= 0)
                    excavator = {'observation_id': f'{cid}:{frame_seq}:{index}',
                                 'bbox': box.tolist(), **position,
                                 'within_calibration': inside}
                    danger_box = danger_by_index.get(index)
                    if danger_box is not None:
                        x1, y1, x2, y2 = danger_box
                        corners = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
                        excavator['danger_corner_anchors'] = corners
                        excavator['danger_corner_xy'] = [ground_xy(corner, record['matrix'])
                                                         for corner in corners] if ready else [None] * 4
                    excavators.append(excavator)
                    continue
                if kind != 'person' or detection.get('risk_ignored'):
                    continue
                row = {'observation_id': f'{cid}:{frame_seq}:{index}', 'kind': kind,
                       'bbox': None, 'anchor': None, 'xy': None, 'eligible': False,
                       'reliability': 'UNAVAILABLE', 'reasons': [], 'warnings': []}
                rows.append(row)
                try:
                    box = np.asarray(detection['bbox'], dtype=float)
                    confidence = float(detection['confidence'])
                    if box.shape != (4,) or not np.isfinite(box).all() or not math.isfinite(confidence):
                        raise ValueError('Nonfinite bbox or confidence')
                    x1, y1, x2, y2 = box.tolist()
                    if x2 <= x1 or y2 <= y1:
                        raise ValueError('Invalid bbox')
                    box = box.tolist()
                    anchor = person_ground_anchor(box)
                    row.update(bbox=box, anchor=anchor, confidence=confidence)
                except (ValueError, TypeError, KeyError):
                    row['reasons'].append('INVALID_DETECTION')
                    continue
                if not ready:
                    row['reasons'].append('RESOLUTION_MISMATCH' if status['status'] == 'READY' else 'CALIBRATION_UNAVAILABLE')
                else:
                    row['xy'] = ground_xy(row['anchor'], record['matrix'])
                    if row['xy'] is None:
                        row['reasons'].append('UNDEFINED_TRANSFORM')
                    elif cv2.pointPolygonTest(record['corners'], tuple(row['anchor']), False) < 0:
                        row['reasons'].append('OUTSIDE_CALIBRATED_GROUND')
                if x1 <= 1 or y1 <= 1 or x2 >= size[0] - 2 or y2 >= size[1] - 2:
                    row['reasons'].append('CLIPPED_BBOX')
                if not self.settings.get('min_confidence', .5) <= confidence <= 1:
                    row['reasons'].append('LOW_POSITION_CONFIDENCE')
                if y2 - y1 < self.settings.get('min_person_height_px', 20):
                    row['reasons'].append('PERSON_TOO_SMALL')
                if (y2 - y1) / (x2 - x1) < self.settings.get('min_upright_ratio', 1.4):
                    row['reasons'].append('NON_UPRIGHT_OR_PARTIAL_PERSON')
                if detection.get('occluded') or detection.get('truncated') or detection.get('pose') in {'lying', 'unknown'}:
                    row['reasons'].append('FOOT_LOCATION_UNCERTAIN')
                row['warnings'].append('BBOX_FOOT_CONTACT_UNVERIFIED')
            for row in rows:
                if row['kind'] != 'person' or row['bbox'] is None:
                    continue
                x1, y1, x2, y2 = row['bbox']
                area = (x2 - x1) * (y2 - y1)
                for other in rows:
                    if other is row or other['bbox'] is None:
                        continue
                    a, b, c, d = other['bbox']
                    overlap = max(0, min(x2, c) - max(x1, a)) * max(0, min(y2, d) - max(y1, b))
                    if overlap / area > self.settings.get('overlap_limit', .2):
                        row['reasons'].append('POSSIBLE_OCCLUSION')
                        break
                row['eligible'] = not row['reasons'] and row['xy'] is not None
                row['reliability'] = 'PROVISIONAL' if row['eligible'] else 'UNRELIABLE'
            zone_pixels = None
            if ready and zone_polygon is not None:
                inverse = np.linalg.inv(record['matrix'])
                projected = [ground_xy(point, inverse) for point in zone_polygon]
                if all(point is not None for point in projected):
                    zone_pixels = projected
            return {'camera_id': cid, 'frame_seq': frame_seq, 'capture_ns': capture_ns,
                    'calibration': status, 'valid': ready, 'persons': rows, 'excavators': excavators,
                    'danger_zone_image_px': zone_pixels}
