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
RADIUS_M = .25
SEED = 20261108


def generate_scenes(count, seed):
    rng = random.Random(seed)
    scenes = []
    for scene_index in range(count):
        # Keep the full 25 cm circle on the calibrated board.
        excavator = [rng.uniform(.26, .58), rng.uniform(.26, .34)]
        person_count = rng.randint(1, 3)
        near_count = rng.randint(0, person_count)
        order = list(range(person_count))
        rng.shuffle(order)
        near = set(order[:near_count])
        people = []
        for index in range(person_count):
            for _ in range(10000):
                if index in near:
                    distance = rng.uniform(.05, .23)
                    angle = rng.uniform(-math.pi, math.pi)
                    point = [excavator[0] + distance * math.cos(angle),
                             excavator[1] + distance * math.sin(angle)]
                    if not (.06 <= point[0] <= .78 and .06 <= point[1] <= .54):
                        continue
                else:
                    point = [rng.uniform(.06, .78), rng.uniform(.06, .54)]
                    if math.dist(point, excavator) <= .28:
                        continue
                if all(math.dist(point, other) >= .16 for other in people):
                    break
            else:
                raise RuntimeError(f'Could not place scene {scene_index + 1}')
            people.append(point)
        visibility = rng.choices(('both', 'CAM1', 'CAM2'), weights=(.5, .25, .25), k=person_count)
        scenes.append({'id': scene_index + 1, 'excavator_xy': excavator,
                       'people_xy': people, 'dual_visibility': visibility})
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


def calibrated_danger_box(center_xy, inverse, ground):
    """Pixel rectangle enclosing the projected 25 cm Ground circle."""
    perimeter = [ground.ground_xy([center_xy[0] + RADIUS_M * math.cos(i * math.tau / 180),
                                   center_xy[1] + RADIUS_M * math.sin(i * math.tau / 180)], inverse)
                 for i in range(180)]
    if any(point is None for point in perimeter):
        raise RuntimeError('Undefined projected danger circle')
    xs, ys = [point[0] for point in perimeter], [point[1] for point in perimeter]
    bounds = [max(0., min(xs)), max(0., min(ys)),
              min(640., max(xs)), min(480., max(ys))]
    if any(point[0] < bounds[0] - 1e-6 or point[0] > bounds[2] + 1e-6 or
           point[1] < bounds[1] - 1e-6 or point[1] > bounds[3] + 1e-6 for point in perimeter):
        raise RuntimeError('Projected circle was clipped by the image')
    polygon = np.asarray(perimeter, dtype=np.float64)
    circle_area = .5 * abs(np.dot(polygon[:, 0], np.roll(polygon[:, 1], -1)) -
                           np.dot(polygon[:, 1], np.roll(polygon[:, 0], -1)))
    rectangle_area = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])
    return bounds, rectangle_area / circle_area


def camera_view(scene, camera, boxes, matrix, ground, risk, visible):
    detections = [{'class_name': 'excavator', 'bbox': boxes['excavator']}]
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
    danger_boxes = [{'detection_index': 0, 'bbox': boxes['danger_bbox'],
                     'excavator_bbox': boxes['excavator']}]
    ground_result = {'camera_id': camera, 'frame_seq': 1, 'capture_ns': 1_000_000_000,
                     'valid': True, 'persons': rows}
    if hasattr(ground, 'excavator_ground_position'):
        position = ground.excavator_ground_position(boxes['excavator'], matrix)
        ground_result['excavators'] = [{**position, 'within_calibration': True}]
    assessment = risk.assess_camera(ground_result, danger_boxes)
    return {'view': {'valid': True, 'state': assessment['state'],
                    'reasons': assessment['reasons'], 'assessment': assessment,
                    'ground': ground_result, 'frame_seq': 1, 'capture_ns': 1_000_000_000},
            'camera_person_states': {int(row['track_id'].removeprefix('track')) - 1: row['state']
                                     for row in assessment['persons']},
            'danger_bbox': danger_boxes[0]['bbox']}


def fused_predictions(decision, person_count):
    predictions = [{'state': 'SAFE', 'CAM1': 'UNKNOWN', 'CAM2': 'UNKNOWN'}
                   for _ in range(person_count)]
    identity_merges = 0
    for fused in decision['persons']:
        indices = {int(row['track_id'].removeprefix('track')) - 1
                   for row in fused['observations'].values()}
        identity_merges += len(indices) > 1
        for camera, observation in fused['observations'].items():
            index = int(observation['track_id'].removeprefix('track')) - 1
            if fused['state'] == 'DANGER':
                predictions[index]['state'] = 'DANGER'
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
        boxes = {}
        for camera in CAMERAS:
            inverse = physical_calibration[camera]['inverse']
            danger_bbox, area_ratio = calibrated_danger_box(scene['excavator_xy'], inverse, ground)
            boxes[camera] = {'excavator': image_box(scene['excavator_xy'], 'excavator', inverse, ground),
                             'people': [image_box(xy, 'person', inverse, ground)
                                        for xy in scene['people_xy']],
                             'danger_bbox': danger_bbox, 'rectangle_circle_area_ratio': area_ratio}
        full = {camera: camera_view(scene, camera, boxes[camera],
                                    calibration[camera]['matrix'], ground, risk,
                                    [True] * person_count) for camera in CAMERAS}
        dual = {camera: camera_view(scene, camera, boxes[camera],
                                    calibration[camera]['matrix'], ground, risk,
                                    [visibility in ('both', camera)
                                     for visibility in scene['dual_visibility']]) for camera in CAMERAS}
        decision = risk.RiskEngine(CAMERAS).project(
            {camera: dual[camera]['view'] for camera in CAMERAS},
            1_000_000_000, include_history=False)
        dual_people, identity_merges = fused_predictions(decision, person_count)
        modes = {'dual': {'site': decision['site_state'], 'people': dual_people,
                          'identity_merges': identity_merges}}
        for camera in CAMERAS:
            assessment = full[camera]['view']['assessment']
            modes[camera] = {'site': assessment['state'],
                             'people': [{'state': row['state']} for row in assessment['persons']]}
        output.append({'id': scene['id'],
                       'calibration': {camera: {'id': calibration[camera]['id'],
                                                'image_points': calibration[camera]['image_points']}
                                       for camera in CAMERAS},
                       'board_calibration': {camera: {'id': physical_calibration[camera]['id'],
                                                      'image_points': physical_calibration[camera]['image_points']}
                                             for camera in CAMERAS},
                       'boxes': {camera: {**boxes[camera],
                                          'danger_bbox': full[camera]['danger_bbox'],
                                          'dual_camera_states': dual[camera]['camera_person_states']}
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
    cv2.circle(overlay, ex, round(RADIUS_M * scale), (90, 145, 220), -1)
    cv2.addWeighted(overlay, .20, canvas, .80, 0, canvas)
    cv2.circle(canvas, ex, round(RADIUS_M * scale), (65, 100, 185), 2)
    cv2.circle(canvas, ex, 7, (0, 105, 210), -1)
    for i, xy in enumerate(scene['people_xy']):
        danger = math.dist(xy, scene['excavator_xy']) <= RADIUS_M
        color = (35, 45, 210) if danger else (45, 145, 55)
        p = point(xy)
        cv2.circle(canvas, p, 7, color, -1)
        cv2.putText(canvas, f'P{i + 1}', (p[0] + 7, p[1] - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
    cv2.putText(canvas, 'Ground XY / 25 cm truth', (28, 30),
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
    cv2.rectangle(frame, (round(zone[0]), round(zone[1])),
                  (round(zone[2]), round(zone[3])), (48, 90, 185), 2)
    ex = boxes['excavator']
    x1, y1, x2, y2 = (round(v) for v in ex)
    foot = ((x1 + x2) // 2, y2)
    cv2.ellipse(frame, foot, (max(10, (x2 - x1) // 2), 8), 0, 0, 360, (95, 111, 127), -1)
    cv2.rectangle(frame, (x1 + 6, y1 + (y2 - y1) // 3), (x2 - 6, y2 - 13), (35, 125, 205), -1)
    cv2.line(frame, (x2 - 16, y1 + 30), (x2 + 12, y1 + 2), (30, 95, 170), 8)
    cv2.circle(frame, foot, 5, (0, 85, 180), -1)
    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 115, 220), 2)
    for i, box in enumerate(boxes['people']):
        x1, y1, x2, y2 = (round(v) for v in box)
        visible = mode != 'dual' or scene['dual_visibility'][i] in ('both', camera)
        if mode == 'dual':
            state = boxes['dual_camera_states'].get(str(i), 'UNKNOWN')
        else:
            state = result['modes'][mode]['people'][i]['state']
        color = (35, 45, 210) if state == 'DANGER' else (45, 145, 55) if visible else (130, 130, 130)
        foot = ((x1 + x2) // 2, y2)
        cv2.ellipse(frame, foot, (max(5, (x2 - x1) // 2), 4), 0, 0, 360, (110, 120, 130), -1)
        head = ((x1 + x2) // 2, min(y2 - 15, y1 + 9))
        cv2.circle(frame, head, max(4, (x2 - x1) // 4), color, -1)
        cv2.line(frame, (head[0], head[1] + 6), foot, color, 4)
        cv2.circle(frame, foot, 4, color, -1)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        cv2.putText(frame, f'P{i + 1}' + (' missed' if not visible else ''),
                    (x1, max(15, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, .42, color, 1)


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
    truth = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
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
    scenes = generate_scenes(args.count, args.seed)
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
        truth = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
        for name in REPOS:
            result = predictions[name][scene['id']]
            for mode in MODES:
                predicted = result['modes'][mode]
                for index, actual in enumerate(truth):
                    state = predicted['people'][index]['state']
                    person_rows.append({'scene': scene['id'], 'mode': mode, 'version': name,
                                        'person': index + 1, 'visibility': scene['dual_visibility'][index],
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
    report = {'seed': args.seed, 'world_scenes': args.count, 'evaluations_per_version': args.count * 3,
              'people_per_scene': {str(n): sum(len(scene['people_xy']) == n for scene in scenes)
                                   for n in (1, 2, 3)},
              'dual_visibility': {label: sum(scene['dual_visibility'].count(label) for scene in scenes)
                                  for label in ('both', 'CAM1', 'CAM2')},
              'truth': 'Ground XY distance to excavator center <= 0.25 m',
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
