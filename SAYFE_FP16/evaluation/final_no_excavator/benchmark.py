"""Compare current FP16 risk logic on calibrated synthetic board scenes.

The application directories are read only. A world scene is evaluated in three
modes: dual camera fusion, CAM1 only, and CAM2 only. All modes share the same
independent Ground XY truth.
"""
import argparse
import csv
import json
import math
import random
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parent
REPOS = {'FP16': ROOT.parent / 'SAYFE_yeongjun_FP16',
         'FP16_copy': ROOT.parent / 'SAYFE_yeongjun_FP16_copy'}
CAMERAS = ('CAM1', 'CAM2')
MODES = ('dual', 'CAM1', 'CAM2')
WORLD_SIZE = (.84, .60)
IMAGE_SIZE = (640, 480)
RADIUS_M = .25  # FP16_copy's Ground clearance, not the truth boundary.
FOOTPRINT_HALF_WIDTH_M = .11
FOOTPRINT_HALF_DEPTH_M = .07
RISK_OFFSET_PX = 35
SEED = 20261108
MISS_RATE = .05  # Independent detector miss per physically visible camera/person.
EXCAVATOR_MISS_RATE = .05  # Independent per camera; still physically blocks people.
NEAR_AXIS = {'CAM1': 0, 'CAM2': 1}  # X=0 and Y=0 are the respective near edges.


def actual_danger(scene, point):
    ex = scene['excavator_xy']
    return (abs(point[0] - ex[0]) <= FOOTPRINT_HALF_WIDTH_M and
            abs(point[1] - ex[1]) <= FOOTPRINT_HALF_DEPTH_M)


def generate_scenes(count, seed):
    rng = random.Random(seed)
    scenes = []
    for scene_index in range(count):
        excavator = [rng.uniform(.26, .58), rng.uniform(.19, .41)]
        person_count = rng.randint(1, 3)
        near_count = rng.randint(0, min(2, person_count))
        order = list(range(person_count))
        rng.shuffle(order)
        near = set(order[:near_count])
        people = []
        for index in range(person_count):
            for _ in range(10000):
                if index in near:
                    point = [excavator[0] + rng.uniform(-.095, .095),
                             excavator[1] + rng.uniform(-.055, .055)]
                else:
                    if rng.random() < .65:
                        distance = rng.uniform(.12, .30)
                        angle = rng.uniform(-math.pi, math.pi)
                        point = [excavator[0] + distance * math.cos(angle),
                                 excavator[1] + distance * math.sin(angle)]
                    else:
                        point = [rng.uniform(.06, .78), rng.uniform(.06, .54)]
                    if (not (.06 <= point[0] <= .78 and .06 <= point[1] <= .54)
                            or actual_danger({'excavator_xy': excavator}, point)):
                        continue
                if all(math.dist(point, other) >= .11 for other in people):
                    break
            else:
                raise RuntimeError(f'Could not place scene {scene_index + 1}')
            people.append(point)
        scenes.append({'id': scene_index + 1, 'excavator_xy': excavator,
                       'people_xy': people})
    return scenes


def image_box(xy, kind, inverse, ground):
    foot = ground.ground_xy(xy, inverse)
    span = .11 if kind == 'excavator' else .025
    left = ground.ground_xy([max(0., xy[0] - span), xy[1]], inverse)
    right = ground.ground_xy([min(WORLD_SIZE[0], xy[0] + span), xy[1]], inverse)
    if not all(point is not None for point in (foot, left, right)):
        raise RuntimeError(f'Undefined projection for {kind} at {xy}')
    width = abs(right[0] - left[0])
    if kind == 'excavator':
        width, height = min(180., max(70., width)), min(190., max(100., width * 1.15))
    else:
        width, height = min(55., max(14., width)), min(135., max(55., width * 3.2))
    x, y = foot
    box = [max(0., x - width / 2), max(0., y - height),
           min(639., x + width / 2), min(479., y)]
    if box[0] >= box[2] or box[1] >= box[3]:
        raise RuntimeError(f'Invalid {kind} box: {box}')
    return box


def depth_score(xy, inverse, ground):
    """Larger projected local area means closer to this camera."""
    x, y = xy
    origin = ground.ground_xy([x, y], inverse)
    x_step = ground.ground_xy([x + .01, y], inverse)
    y_step = ground.ground_xy([x, y + .01], inverse)
    dx = [x_step[k] - origin[k] for k in (0, 1)]
    dy = [y_step[k] - origin[k] for k in (0, 1)]
    return abs(dx[0] * dy[1] - dx[1] * dy[0])


def camera_visibility(scene, boxes, camera):
    points = [scene['excavator_xy'], *scene['people_xy']]
    all_boxes = [boxes['excavator'], *boxes['people']]
    distances = [point[NEAR_AXIS[camera]] for point in points]
    visible, occluded_fraction, blockers_by_person = [], [], []
    for index, person_box in enumerate(boxes['people'], start=1):
        x1, y1 = max(0, int(math.floor(person_box[0]))), max(0, int(math.floor(person_box[1])))
        x2, y2 = min(640, int(math.ceil(person_box[2]))), min(480, int(math.ceil(person_box[3])))
        mask = np.zeros((y2 - y1, x2 - x1), dtype=np.uint8)
        blockers = []
        for other_index, other_box in enumerate(all_boxes):
            # Only an object closer to this camera can hide the person behind it.
            if other_index == index or distances[other_index] >= distances[index] - .005:
                continue
            left = max(x1, int(math.floor(other_box[0]))) - x1
            top = max(y1, int(math.floor(other_box[1]))) - y1
            right = min(x2, int(math.ceil(other_box[2]))) - x1
            bottom = min(y2, int(math.ceil(other_box[3]))) - y1
            if left < right and top < bottom:
                mask[top:bottom, left:right] = 1
                blockers.append('excavator' if other_index == 0 else f'person{other_index}')
        fraction = float(mask.mean()) if mask.size else 0.
        occluded_fraction.append(fraction)
        visible.append(fraction < .55)
        blockers_by_person.append(blockers)
    return visible, occluded_fraction, blockers_by_person, distances


def camera_view(scene, camera, boxes, matrix, ground, risk, visible, excavator_detected):
    detections = ([{'class_name': 'excavator', 'bbox': boxes['excavator']}]
                  if excavator_detected else [])
    rows = []
    for index, box in enumerate(boxes['people']):
        if not visible[index]:
            continue
        detections.append({'class_name': 'person', 'bbox': box})
        anchor = ground.person_ground_anchor(box)
        rows.append({'observation_id': f'{camera}:1:{index + 1}', 'bbox': box,
                     'anchor': anchor, 'xy': ground.ground_xy(anchor, matrix),
                     'eligible': True, 'track_id': f'track{index + 1}',
                     'person_id': f'person{index + 1}'})
    danger_boxes = risk.expanded_excavator_boxes(detections, IMAGE_SIZE, RISK_OFFSET_PX)
    ground_result = {'camera_id': camera, 'frame_seq': 1, 'capture_ns': 1_000_000_000,
                     'valid': True, 'persons': rows}
    if excavator_detected and hasattr(ground, 'excavator_ground_position'):
        position = ground.excavator_ground_position(boxes['excavator'], matrix)
        ground_result['excavators'] = [{**position, 'within_calibration': True}]
    assessment = risk.assess_camera(ground_result, danger_boxes)
    return {'view': {'valid': True, 'state': assessment['state'],
                    'reasons': assessment['reasons'], 'assessment': assessment,
                    'ground': ground_result, 'frame_seq': 1, 'capture_ns': 1_000_000_000},
            'camera_person_states': {int(row['track_id'].removeprefix('track')) - 1: row['state']
                                     for row in assessment['persons']},
            'danger_bbox': danger_boxes[0]['bbox'] if danger_boxes else None}


def fused_predictions(decision, person_count):
    predictions = [{'state': 'UNKNOWN', 'CAM1': 'UNKNOWN', 'CAM2': 'UNKNOWN'}
                   for _ in range(person_count)]
    identity_merges = 0
    for fused in decision['persons']:
        indices = {int(row['track_id'].removeprefix('track')) - 1
                   for row in fused['observations'].values()}
        identity_merges += len(indices) > 1
        for camera, observation in fused['observations'].items():
            index = int(observation['track_id'].removeprefix('track')) - 1
            if fused['state'] == 'DANGER' or predictions[index]['state'] != 'DANGER':
                predictions[index]['state'] = fused['state']
            predictions[index][camera] = observation['state']
    return predictions, identity_merges


def worker(repo, scenes_path, output_path):
    sys.path.insert(0, str(repo))
    import ground
    import risk

    calibration = {}
    physical_calibration = {}
    for camera in CAMERAS:
        data = json.loads((repo / 'calibration' / f'{camera}.json').read_text())
        matrix = ground.make_homography(data['image_points'], IMAGE_SIZE)
        calibration[camera] = {'id': data['calibration_id'], 'image_points': data['image_points'],
                               'matrix': matrix, 'inverse': np.linalg.inv(matrix)}
        physical_data = json.loads((REPOS['FP16_copy'] / 'calibration' / f'{camera}.json').read_text())
        physical_matrix = ground.make_homography(physical_data['image_points'], IMAGE_SIZE)
        physical_calibration[camera] = {'id': physical_data['calibration_id'],
                                        'image_points': physical_data['image_points'],
                                        'inverse': np.linalg.inv(physical_matrix)}
    output = []
    for scene in json.loads(scenes_path.read_text()):
        person_count = len(scene['people_xy'])
        boxes = {camera: {'excavator': image_box(scene['excavator_xy'], 'excavator',
                                                  physical_calibration[camera]['inverse'], ground),
                          'people': [image_box(xy, 'person', physical_calibration[camera]['inverse'], ground)
                                     for xy in scene['people_xy']]}
                 for camera in CAMERAS}
        visibility, detection, occlusion_fraction, occlusion_blockers, camera_distances = {}, {}, {}, {}, {}
        excavator_detection = {}
        for camera in CAMERAS:
            visible, fractions, blockers, distances = camera_visibility(scene, boxes[camera], camera)
            visibility[camera] = visible
            detection[camera] = [is_visible and random.Random(
                f'{SEED}:{scene.get("candidate_id", scene["id"])}:{camera}:{i}').random() >= MISS_RATE
                for i, is_visible in enumerate(visible)]
            excavator_detection[camera] = random.Random(
                f'{SEED}:{scene.get("candidate_id", scene["id"])}:{camera}:excavator').random() >= EXCAVATOR_MISS_RATE
            occlusion_fraction[camera] = fractions
            occlusion_blockers[camera] = blockers
            camera_distances[camera] = distances
        camera_results = {camera: camera_view(scene, camera, boxes[camera],
                                               calibration[camera]['matrix'], ground, risk,
                                               detection[camera], excavator_detection[camera]) for camera in CAMERAS}
        decision = risk.RiskEngine(CAMERAS).project(
            {camera: camera_results[camera]['view'] for camera in CAMERAS},
            1_000_000_000, include_history=False)
        dual_people, identity_merges = fused_predictions(decision, person_count)
        modes = {'dual': {'site': decision['site_state'], 'people': dual_people,
                          'identity_merges': identity_merges}}
        for camera in CAMERAS:
            assessment = camera_results[camera]['view']['assessment']
            states = camera_results[camera]['camera_person_states']
            modes[camera] = {'site': assessment['state'],
                             'people': [{'state': states.get(i, 'UNKNOWN'),
                                         'observed': detection[camera][i]}
                                        for i in range(person_count)]}
        output.append({'id': scene['id'],
                       'visibility': visibility,
                       'detection': detection,
                       'excavator_detection': excavator_detection,
                       'occlusion_fraction': occlusion_fraction,
                       'occlusion_blockers': occlusion_blockers,
                       'camera_distances': camera_distances,
                       'calibration': {camera: {'id': calibration[camera]['id'],
                                                'image_points': calibration[camera]['image_points']}
                                       for camera in CAMERAS},
                       'board_calibration': {camera: {'id': physical_calibration[camera]['id'],
                                                      'image_points': physical_calibration[camera]['image_points']}
                                             for camera in CAMERAS},
                       'boxes': {camera: {**boxes[camera],
                                          'danger_bbox': camera_results[camera]['danger_bbox'],
                                          'dual_camera_states': camera_results[camera]['camera_person_states']}
                                 for camera in CAMERAS},
                       'modes': modes})
    output_path.write_text(json.dumps(output, indent=2))


def outcome(truth, predicted):
    return 'TP' if truth and predicted else 'FN' if truth else 'FP' if predicted else 'TN'


def summarize(rows):
    counts = {key: sum(row['outcome'] == key for row in rows) for key in ('TP', 'FN', 'FP', 'TN')}
    counts['total'] = len(rows)
    positives = counts['TP'] + counts['FN']
    negatives = counts['TN'] + counts['FP']
    counts['recall'] = counts['TP'] / positives if positives else None
    counts['specificity'] = counts['TN'] / negatives if negatives else None
    return counts


def ground_panel(canvas, scene):
    origin, scale = (28, 52), 455
    left, top = origin
    right, bottom = left + round(WORLD_SIZE[0] * scale), top + round(WORLD_SIZE[1] * scale)
    cv2.rectangle(canvas, (left, top), (right, bottom), (171, 181, 191), 2)
    def point(xy):
        return (round(left + xy[0] * scale), round(top + (WORLD_SIZE[1] - xy[1]) * scale))
    ex = point(scene['excavator_xy'])
    overlay = canvas.copy()
    p1 = point([scene['excavator_xy'][0] - FOOTPRINT_HALF_WIDTH_M,
                scene['excavator_xy'][1] + FOOTPRINT_HALF_DEPTH_M])
    p2 = point([scene['excavator_xy'][0] + FOOTPRINT_HALF_WIDTH_M,
                scene['excavator_xy'][1] - FOOTPRINT_HALF_DEPTH_M])
    cv2.rectangle(overlay, p1, p2, (90, 145, 220), -1)
    cv2.addWeighted(overlay, .30, canvas, .70, 0, canvas)
    cv2.rectangle(canvas, p1, p2, (50, 90, 175), 2)
    # Context only: the copy's 25 cm Ground check is intentionally wider than truth.
    for angle in range(0, 360, 20):
        start = math.radians(angle)
        end = math.radians(angle + 10)
        a = (round(ex[0] + RADIUS_M * scale * math.cos(start)),
             round(ex[1] - RADIUS_M * scale * math.sin(start)))
        b = (round(ex[0] + RADIUS_M * scale * math.cos(end)),
             round(ex[1] - RADIUS_M * scale * math.sin(end)))
        cv2.line(canvas, a, b, (150, 165, 180), 1)
    cv2.circle(canvas, ex, 7, (0, 105, 210), -1)
    for i, xy in enumerate(scene['people_xy']):
        danger = actual_danger(scene, xy)
        color = (35, 45, 210) if danger else (45, 145, 55)
        p = point(xy)
        cv2.circle(canvas, p, 7, color, -1)
        cv2.putText(canvas, f'P{i + 1}', (p[0] + 7, p[1] - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
    cv2.putText(canvas, 'Ground XY / excavator footprint truth', (28, 30),
                cv2.FONT_HERSHEY_SIMPLEX, .58, (30, 30, 30), 1)
    cv2.putText(canvas, 'A', (left - 14, top - 6), cv2.FONT_HERSHEY_SIMPLEX, .5, (60, 60, 60), 1)
    cv2.putText(canvas, 'B', (right + 5, top - 6), cv2.FONT_HERSHEY_SIMPLEX, .5, (60, 60, 60), 1)
    cv2.putText(canvas, 'C', (right + 5, bottom + 17), cv2.FONT_HERSHEY_SIMPLEX, .5, (60, 60, 60), 1)
    cv2.putText(canvas, 'D', (left - 14, bottom + 17), cv2.FONT_HERSHEY_SIMPLEX, .5, (60, 60, 60), 1)


def camera_panel(frame, scene, result, camera, mode):
    frame[:] = (222, 229, 236)
    boxes = result['boxes'][camera]
    image_points = np.asarray(result['board_calibration'][camera]['image_points'], np.float32)
    cv2.fillConvexPoly(frame, np.round(image_points).astype(np.int32), (172, 199, 219))
    cv2.polylines(frame, [np.round(image_points).astype(np.int32)], True, (93, 124, 153), 2)
    world_corners = np.float32([[0, .60], [.84, .60], [.84, 0], [0, 0]])
    inverse = cv2.getPerspectiveTransform(world_corners, image_points)
    def image_point(xy):
        value = cv2.perspectiveTransform(np.asarray([[xy]], np.float32), inverse)[0, 0]
        return tuple(np.round(value).astype(int))
    for x in np.linspace(0, .84, 8):
        cv2.line(frame, image_point([float(x), 0]), image_point([float(x), .60]), (154, 179, 198), 1)
    for y in np.linspace(0, .60, 7):
        cv2.line(frame, image_point([0, float(y)]), image_point([.84, float(y)]), (154, 179, 198), 1)
    for label, image_xy in zip('ABCD', image_points):
        x, y = np.round(image_xy).astype(int)
        cv2.putText(frame, label, (max(0, min(618, x + 3)), max(16, min(470, y - 5))),
                    cv2.FONT_HERSHEY_SIMPLEX, .6, (40, 65, 90), 2)
    zone = boxes['danger_bbox']
    if zone is not None:
        cv2.rectangle(frame, (round(zone[0]), round(zone[1])),
                      (round(zone[2]), round(zone[3])), (48, 90, 185), 2)
    objects = [boxes['excavator'], *boxes['people']]
    for index in sorted(range(len(objects)), key=lambda i: result['camera_distances'][camera][i], reverse=True):
        if index and not result['visibility'][camera][index - 1]:
            continue
        x1, y1, x2, y2 = (round(v) for v in objects[index])
        foot = ((x1 + x2) // 2, y2)
        cv2.ellipse(frame, foot, (max(5, (x2 - x1) // 2), 5), 0, 0, 360, (110, 120, 130), -1)
        if index == 0:
            missed = not result['excavator_detection'][camera]
            body_color = (130, 130, 130) if missed else (35, 125, 205)
            cv2.rectangle(frame, (x1 + 2, y1 + 5), (x2 - 2, y2 - 9), body_color, -1)
            cv2.line(frame, (x2 - 16, y1 + 30), (x2 + 12, y1 + 2), body_color, 8)
            cv2.circle(frame, foot, 5, body_color, -1)
        else:
            missed = not result['detection'][camera][index - 1]
            body_color = (130, 130, 130) if missed else (80, 155, 85)
            cv2.rectangle(frame, (x1 + 1, y1 + 11), (x2 - 1, y2 - 3), body_color, -1)
            cv2.circle(frame, ((x1 + x2) // 2, y1 + 8), max(4, (x2 - x1) // 3), body_color, -1)
    ex = boxes['excavator']
    ex_color = ((0, 115, 220) if result['excavator_detection'][camera]
                else (110, 110, 110))
    cv2.rectangle(frame, (round(ex[0]), round(ex[1])),
                  (round(ex[2]), round(ex[3])), ex_color, 2)
    if not result['excavator_detection'][camera]:
        cv2.putText(frame, 'EXCAVATOR MISSED', (round(ex[0]), max(18, round(ex[1]) - 7)),
                    cv2.FONT_HERSHEY_SIMPLEX, .45, ex_color, 1)
    for i, box in enumerate(boxes['people']):
        if not result['visibility'][camera][i]:
            continue
        missed = not result['detection'][camera][i]
        state = (boxes['dual_camera_states'].get(str(i), 'UNKNOWN') if mode == 'dual'
                 else result['modes'][mode]['people'][i]['state'])
        color = (115, 115, 115) if missed else (35, 45, 210) if state == 'DANGER' else (45, 145, 55)
        x1, y1, x2, y2 = (round(v) for v in box)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        cv2.putText(frame, f'P{i + 1} {"MISSED" if missed else ""}', (x1, max(15, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, .42, color, 1)


def render(scene, predictions, mode, target):
    dual = mode == 'dual'
    height = 1060 if dual else 570
    canvas = np.full((height, 1720, 3), (246, 248, 250), dtype=np.uint8)
    ground_panel(canvas, scene)
    for version_index, (name, result) in enumerate(predictions.items()):
        for camera_index, camera in enumerate(CAMERAS if dual else (mode,)):
            x = 430 + version_index * 640
            y = 28 + camera_index * 500
            camera_panel(canvas[y:y + 480, x:x + 640], scene, result, camera, mode)
            cv2.putText(canvas, f'{name} / {camera}', (x + 8, y - 7),
                        cv2.FONT_HERSHEY_SIMPLEX, .58, (28, 28, 28), 1)
    truth = [actual_danger(scene, xy) for xy in scene['people_xy']]
    cv2.putText(canvas, f'SCENE {scene["id"]:04d} / {mode} / truth: ' +
                ' '.join(f'P{i + 1}={"D" if value else "S"}' for i, value in enumerate(truth)),
                (24, height - 36), cv2.FONT_HERSHEY_SIMPLEX, .56, (25, 25, 25), 1)
    for version_index, (name, result) in enumerate(predictions.items()):
        prediction = result['modes'][mode]
        label = ' '.join(f'P{i + 1}={row["state"][0]}' for i, row in enumerate(prediction['people']))
        cv2.putText(canvas, f'{name}: {label} SITE={prediction["site"][0]}',
                    (430 + version_index * 640, height - 15),
                    cv2.FONT_HERSHEY_SIMPLEX, .52, (25, 25, 25), 1)
    cv2.imwrite(str(target), canvas, [cv2.IMWRITE_JPEG_QUALITY, 82])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--count', type=int, default=1000)
    parser.add_argument('--seed', type=int, default=SEED)
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--scenes', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.scenes, args.output)
        return
    if args.count <= 0:
        parser.error('--count must be positive')
    for repo in REPOS.values():
        for camera in CAMERAS:
            if not (repo / 'calibration' / f'{camera}.json').is_file():
                parser.error(f'Missing calibration: {repo} {camera}')
    # Reuse the exact same accepted world scenes, person visibility and person misses
    # as final_final_eval3. The new variable is excavator detection only.
    source = ROOT.parent / 'final_final_eval3' / 'scenes.json'
    scenes = json.loads(source.read_text())
    if args.count != len(scenes) or args.seed != SEED:
        parser.error(f'This paired comparison requires --count {len(scenes)} --seed {SEED}')
    source_report = json.loads((source.parent / 'report.json').read_text())
    candidates_considered = source_report['candidates_considered']
    scenes_path = ROOT / 'scenes.json'
    scenes_path.write_text(json.dumps(scenes, indent=2))
    predictions = {}
    for name, repo in REPOS.items():
        path = ROOT / f'{name}_predictions.json'
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(repo),
                        '--scenes', str(scenes_path), '--output', str(path)], check=True)
        predictions[name] = {row['id']: row for row in json.loads(path.read_text())}
    person_rows, site_rows = [], []
    for mode in MODES:
        (ROOT / 'images' / mode).mkdir(parents=True, exist_ok=True)
    for scene in scenes:
        truth = [actual_danger(scene, xy) for xy in scene['people_xy']]
        physical = predictions['FP16_copy'][scene['id']]
        for name in REPOS:
            result = predictions[name][scene['id']]
            for mode in MODES:
                predicted = result['modes'][mode]
                for index, actual in enumerate(truth):
                    state = predicted['people'][index]['state']
                    person_rows.append({'scene': scene['id'], 'mode': mode, 'version': name,
                                        'person': index + 1,
                                        'cam1_visible': physical['visibility']['CAM1'][index],
                                        'cam2_visible': physical['visibility']['CAM2'][index],
                                        'cam1_detected': physical['detection']['CAM1'][index],
                                        'cam2_detected': physical['detection']['CAM2'][index],
                                        'cam1_missed': physical['visibility']['CAM1'][index] and not physical['detection']['CAM1'][index],
                                        'cam2_missed': physical['visibility']['CAM2'][index] and not physical['detection']['CAM2'][index],
                                        'cam1_occluded_fraction': round(physical['occlusion_fraction']['CAM1'][index], 3),
                                        'cam2_occluded_fraction': round(physical['occlusion_fraction']['CAM2'][index], 3),
                                        'distance_m': round(math.dist(scene['people_xy'][index], scene['excavator_xy']), 4),
                                        'truth': 'DANGER' if actual else 'SAFE', 'prediction': state,
                                        'outcome': outcome(actual, state == 'DANGER')})
                site_rows.append({'scene': scene['id'], 'mode': mode, 'version': name,
                                  'truth': 'DANGER' if any(truth) else 'SAFE',
                                  'prediction': predicted['site'],
                                  'outcome': outcome(any(truth), predicted['site'] == 'DANGER')})
        for mode in MODES:
            render(scene, {name: predictions[name][scene['id']] for name in REPOS}, mode,
                   ROOT / 'images' / mode / f"scene_{scene['id']:04d}.jpg")
    for filename, rows in (('person_results.csv', person_rows), ('site_results.csv', site_rows)):
        with (ROOT / filename).open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    visibility_counts = {label: 0 for label in ('both', 'CAM1', 'CAM2', 'none')}
    detection_counts = {label: 0 for label in ('both', 'CAM1', 'CAM2', 'none')}
    visible_missed = {camera: 0 for camera in CAMERAS}
    hidden_by = {'excavator': 0, 'person': 0}
    for result in predictions['FP16_copy'].values():
        for i in range(len(result['visibility']['CAM1'])):
            cam1, cam2 = result['visibility']['CAM1'][i], result['visibility']['CAM2'][i]
            label = 'both' if cam1 and cam2 else 'CAM1' if cam1 else 'CAM2' if cam2 else 'none'
            visibility_counts[label] += 1
            det1, det2 = result['detection']['CAM1'][i], result['detection']['CAM2'][i]
            detection_counts['both' if det1 and det2 else 'CAM1' if det1 else 'CAM2' if det2 else 'none'] += 1
            for camera in CAMERAS:
                if result['detection'][camera][i] and not result['visibility'][camera][i]:
                    raise RuntimeError('Occluded person was detected')
                visible_missed[camera] += result['visibility'][camera][i] and not result['detection'][camera][i]
                if not result['visibility'][camera][i]:
                    blockers = result['occlusion_blockers'][camera][i]
                    hidden_by['excavator'] += 'excavator' in blockers
                    hidden_by['person'] += any(blocker.startswith('person') for blocker in blockers)
    if visibility_counts['none']:
        raise RuntimeError('A person is hidden from both cameras in an accepted scene')
    report = {'seed': args.seed, 'world_scenes': args.count, 'evaluations_per_version': args.count * 3,
              'coverage_rule': 'every person visible in CAM1 or CAM2',
              'candidates_considered': candidates_considered,
              'scenes_rejected_for_no_camera_visibility': candidates_considered - args.count,
              'people_per_scene': {str(n): sum(len(scene['people_xy']) == n for scene in scenes)
                                   for n in (1, 2, 3)},
              'visibility': visibility_counts,
              'detection': detection_counts,
              'excavator_detection': {key: sum(row['excavator_detection'][key]
                                                for row in predictions['FP16_copy'].values())
                                        for key in CAMERAS},
              'excavator_both_missed_scenes': sum(not any(row['excavator_detection'].values())
                                                 for row in predictions['FP16_copy'].values()),
              'excavator_miss_rate_per_camera_observation': EXCAVATOR_MISS_RATE,
              'paired_scene_source': str(source),
              'visible_but_missed_by_camera': visible_missed,
              'miss_rate_per_visible_camera_observation': MISS_RATE,
              'miss_seed': SEED,
              'camera_near_edges': {'CAM1': 'Ground X=0; larger X is farther',
                                    'CAM2': 'Ground Y=0; larger Y is farther'},
              'hidden_camera_observations_by_blocker': hidden_by,
              'occlusion_threshold_fraction': .55,
              'truth': 'Ground XY inside excavator footprint rectangle: +/-0.11 m X, +/-0.07 m Y',
              'risk_box_offset_px': RISK_OFFSET_PX,
              'copy_ground_clearance_radius_m': RADIUS_M,
              'shared_board_calibration_ids': {camera: predictions['FP16_copy'][1]['board_calibration'][camera]['id']
                                               for camera in CAMERAS},
              'calibration_ids': {name: {camera: predictions[name][1]['calibration'][camera]['id']
                                        for camera in CAMERAS} for name in REPOS},
              'identity_merge_scenes': {name: sum(row['modes']['dual']['identity_merges'] > 0
                                                  for row in predictions[name].values()) for name in REPOS},
              'results': {mode: {name: {'person': summarize([row for row in person_rows
                                                            if row['mode'] == mode and row['version'] == name]),
                                        'site': summarize([row for row in site_rows
                                                           if row['mode'] == mode and row['version'] == name])}
                                  for name in REPOS} for mode in MODES}}
    (ROOT / 'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
