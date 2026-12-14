"""Single-camera bbox risk versus 2D Ground truth using each app's calibration."""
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
WORLD_WIDTH, WORLD_HEIGHT, RADIUS_M = .84, .60, .25
IMAGE_SIZE = (640, 480)


def samples(count, seed):
    rng = random.Random(seed)
    scenes = []
    for index in range(count):
        excavator = [rng.uniform(.26, .58), rng.uniform(.19, .41)]
        person_count = rng.randint(1, 3)
        near_count = rng.randint(0, person_count)
        indices = list(range(person_count))
        rng.shuffle(indices)
        near = set(indices[:near_count])
        people = []
        for person_index in range(person_count):
            for _ in range(10000):
                if person_index in near:
                    distance = rng.uniform(.03, .23)
                    angle = rng.uniform(-math.pi, math.pi)
                    xy = [excavator[0] + distance * math.cos(angle),
                          excavator[1] + distance * math.sin(angle)]
                    if not (.06 <= xy[0] <= .78 and .06 <= xy[1] <= .54):
                        continue
                else:
                    xy = [rng.uniform(.06, .78), rng.uniform(.06, .54)]
                    if math.dist(xy, excavator) <= .27:
                        continue
                if all(math.dist(xy, other) >= .12 for other in people):
                    break
            else:
                raise RuntimeError(f'Cannot place scene {index + 1}')
            people.append(xy)
        scenes.append({'id': index + 1, 'camera': rng.choice(('CAM1', 'CAM2')),
                       'excavator_xy': excavator, 'people_xy': people})
    return scenes


def project_box(xy, kind, inverse, ground_module):
    image_xy = ground_module.ground_xy(xy, inverse)
    if image_xy is None:
        raise RuntimeError(f'Undefined world projection: {xy}')
    span = .11 if kind == 'excavator' else .025
    left = ground_module.ground_xy([max(0, xy[0] - span), xy[1]], inverse)
    right = ground_module.ground_xy([min(WORLD_WIDTH, xy[0] + span), xy[1]], inverse)
    width = abs(right[0] - left[0])
    if kind == 'excavator':
        width = min(180, max(70, width))
        height = min(190, max(100, width * 1.15))
    else:
        width = min(55, max(14, width))
        height = min(135, max(55, width * 3.2))
    x, y = image_xy
    box = [max(0., x - width / 2), max(0., y - height),
           min(639., x + width / 2), min(479., y)]
    if box[0] >= box[2] or box[1] >= box[3]:
        raise RuntimeError(f'Invalid projected box: {box}')
    return box


def worker(repo, data_path, output_path):
    sys.path.insert(0, str(repo))
    import ground
    import risk

    inverses = {}
    calibration_ids = {}
    for camera in ('CAM1', 'CAM2'):
        calibration = json.loads((repo / 'calibration' / f'{camera}.json').read_text())
        matrix = ground.make_homography(calibration['image_points'], IMAGE_SIZE)
        inverses[camera] = np.linalg.inv(matrix)
        calibration_ids[camera] = calibration.get('calibration_id')
    output = []
    for scene in json.loads(data_path.read_text()):
        inverse = inverses[scene['camera']]
        ex_box = project_box(scene['excavator_xy'], 'excavator', inverse, ground)
        person_boxes = [project_box(xy, 'person', inverse, ground) for xy in scene['people_xy']]
        detections = [{'class_name': 'excavator', 'bbox': ex_box}]
        detections.extend({'class_name': 'person', 'bbox': box} for box in person_boxes)
        zones = risk.expanded_excavator_boxes(detections, IMAGE_SIZE, 23)
        ground_input = {'camera_id': scene['camera'], 'frame_seq': scene['id'],
                        'persons': [{'bbox': box} for box in person_boxes]}
        assessment = risk.assess_camera(ground_input, zones)
        output.append({'id': scene['id'], 'camera': scene['camera'],
                       'calibration_id': calibration_ids[scene['camera']],
                       'excavator_bbox': ex_box, 'person_bboxes': person_boxes,
                       'danger_bbox': zones[0]['bbox'],
                       'people': [row['state'] for row in assessment['persons']],
                       'site': assessment['state']})
    output_path.write_text(json.dumps(output, indent=2))


def outcome(truth, prediction):
    return 'TP' if truth and prediction else 'FN' if truth else 'FP' if prediction else 'TN'


def summarize(rows):
    counts = {key: sum(row['outcome'] == key for row in rows) for key in ('TP', 'FN', 'FP', 'TN')}
    counts['total'] = len(rows)
    return counts


def draw(scene, predictions, target):
    canvas = np.full((590, 1710, 3), (244, 246, 249), dtype=np.uint8)
    # Ground panel: the independent 2D truth and its 25 cm circle.
    x0, y0, scale = 35, 35, 485
    cv2.rectangle(canvas, (x0, y0), (x0 + round(WORLD_WIDTH * scale),
                                    y0 + round(WORLD_HEIGHT * scale)), (160, 175, 190), 2)
    def ground_pixel(xy):
        return (round(x0 + xy[0] * scale), round(y0 + (WORLD_HEIGHT - xy[1]) * scale))
    ex_point = ground_pixel(scene['excavator_xy'])
    overlay = canvas.copy()
    cv2.circle(overlay, ex_point, round(RADIUS_M * scale), (90, 130, 230), -1)
    cv2.addWeighted(overlay, .18, canvas, .82, 0, canvas)
    cv2.circle(canvas, ex_point, round(RADIUS_M * scale), (50, 85, 170), 2)
    cv2.circle(canvas, ex_point, 7, (0, 110, 220), -1)
    truth = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
    for i, xy in enumerate(scene['people_xy']):
        point = ground_pixel(xy)
        color = (30, 40, 220) if truth[i] else (40, 150, 45)
        cv2.circle(canvas, point, 6, color, -1)
        cv2.putText(canvas, f'P{i + 1}', (point[0] + 8, point[1] - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, .48, color, 1)
    cv2.putText(canvas, 'GROUND XY: 25 cm TRUTH', (35, 360),
                cv2.FONT_HERSHEY_SIMPLEX, .57, (30, 30, 30), 1)
    for version_index, (name, row) in enumerate(predictions.items()):
        left = 440 + version_index * 620
        frame = canvas[28:508, left:left + 640]
        frame[:] = (236, 239, 242)
        zone = row['danger_bbox']
        overlay = frame.copy()
        cv2.rectangle(overlay, (round(zone[0]), round(zone[1])),
                      (round(zone[2]), round(zone[3])), (80, 140, 230), -1)
        cv2.addWeighted(overlay, .16, frame, .84, 0, frame)
        cv2.rectangle(frame, (round(zone[0]), round(zone[1])),
                      (round(zone[2]), round(zone[3])), (50, 90, 180), 2)
        ex = row['excavator_bbox']
        cv2.rectangle(frame, (round(ex[0]), round(ex[1])), (round(ex[2]), round(ex[3])),
                      (0, 120, 220), 3)
        for i, box in enumerate(row['person_bboxes']):
            color = (30, 40, 220) if row['people'][i] == 'DANGER' else (40, 150, 45)
            cv2.rectangle(frame, (round(box[0]), round(box[1])),
                          (round(box[2]), round(box[3])), color, 2)
            cv2.putText(frame, f'P{i + 1}', (round(box[0]), max(18, round(box[1]) - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
        cv2.putText(canvas, f'{name} / {scene["camera"]}', (left + 6, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, .58, (25, 25, 25), 1)
    cv2.putText(canvas, f'SCENE {scene["id"]:04d}  TRUTH: ' +
                ' '.join(f'P{i + 1}={"D" if value else "S"}' for i, value in enumerate(truth)),
                (35, 535), cv2.FONT_HERSHEY_SIMPLEX, .58, (20, 20, 20), 1)
    for version_index, (name, row) in enumerate(predictions.items()):
        cv2.putText(canvas, f'{name}: ' + ' '.join(f'P{i + 1}={state[0]}'
                    for i, state in enumerate(row['people'])) + f' SITE={row["site"][0]}',
                    (440 + version_index * 620, 565), cv2.FONT_HERSHEY_SIMPLEX, .55, (20, 20, 20), 1)
    cv2.imwrite(str(target), canvas, [cv2.IMWRITE_JPEG_QUALITY, 88])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--count', type=int, default=500)
    parser.add_argument('--seed', type=int, default=20261107)
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.data, args.output)
        return
    if args.count <= 0:
        parser.error('--count must be positive')
    scenes = samples(args.count, args.seed)
    data_path = ROOT / 'scenes.json'
    data_path.write_text(json.dumps(scenes, indent=2))
    by_version = {}
    for name, repo in REPOS.items():
        output_path = ROOT / f'{name}_predictions.json'
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(repo),
                        '--data', str(data_path), '--output', str(output_path)], check=True)
        by_version[name] = {row['id']: row for row in json.loads(output_path.read_text())}
    person_rows, site_rows = [], []
    image_dir = ROOT / 'images'
    image_dir.mkdir(exist_ok=True)
    for scene in scenes:
        truth = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
        for name in REPOS:
            prediction = by_version[name][scene['id']]
            for i, actual in enumerate(truth):
                state = prediction['people'][i]
                person_rows.append({'scene': scene['id'], 'camera': scene['camera'],
                                    'version': name, 'person': i + 1,
                                    'distance_m': round(math.dist(scene['people_xy'][i], scene['excavator_xy']), 4),
                                    'truth': 'DANGER' if actual else 'SAFE', 'prediction': state,
                                    'outcome': outcome(actual, state == 'DANGER')})
            site_rows.append({'scene': scene['id'], 'camera': scene['camera'], 'version': name,
                              'truth': 'DANGER' if any(truth) else 'SAFE',
                              'prediction': prediction['site'],
                              'outcome': outcome(any(truth), prediction['site'] == 'DANGER')})
        draw(scene, {name: by_version[name][scene['id']] for name in REPOS},
             image_dir / f"scene_{scene['id']:04d}.jpg")
    for filename, rows in (('person_results.csv', person_rows), ('site_results.csv', site_rows)):
        with (ROOT / filename).open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    report = {'seed': args.seed, 'scenes': args.count,
              'calibration_ids': {name: {cid: next(row['calibration_id'] for row in by_version[name].values()
                                                           if row['camera'] == cid)
                                        for cid in ('CAM1', 'CAM2')} for name in REPOS},
              'camera_distribution': {cid: sum(scene['camera'] == cid for scene in scenes)
                                      for cid in ('CAM1', 'CAM2')},
              'person_count_distribution': {str(n): sum(len(scene['people_xy']) == n for scene in scenes)
                                            for n in (1, 2, 3)},
              'truth_rule': '2D Ground distance from excavator center <= 0.25 m',
              'prediction_rule': 'one camera: 23 px expanded excavator bbox touches person bbox',
              'versions': {name: {'person': summarize([row for row in person_rows if row['version'] == name]),
                                  'site': summarize([row for row in site_rows if row['version'] == name]),
                                  'by_camera': {cid: {'person': summarize([row for row in person_rows
                                                                          if row['version'] == name and row['camera'] == cid]),
                                                      'site': summarize([row for row in site_rows
                                                                         if row['version'] == name and row['camera'] == cid])}
                                                for cid in ('CAM1', 'CAM2')}} for name in REPOS}}
    (ROOT / 'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
