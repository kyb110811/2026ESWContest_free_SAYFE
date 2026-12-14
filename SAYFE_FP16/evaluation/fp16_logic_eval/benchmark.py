"""Read-only synthetic comparison of FP16 and FP16_copy risk logic.

Every scene contains one excavator and three people. CAM2 misses one person's
detection in some scenes to exercise DANGER + UNKNOWN fusion. No source files in
either application are written or imported in the same interpreter.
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
RADIUS_M = .25
IMAGE_SIZE = (640, 480)
CAMERAS = {'CAM1': (40., 440., 640., 600.), 'CAM2': (50., 435., 620., 580.)}


def pixel_xy(xy, camera):
    ox, bottom, sx, sy = CAMERAS[camera]
    return [ox + xy[0] * sx, bottom - xy[1] * sy]


def box(xy, camera, kind):
    x, y = pixel_xy(xy, camera)
    width, height = (112., 145.) if kind == 'excavator' else (26., 86.)
    return [x - width / 2, y - height, x + width / 2, y]


def samples(count, seed):
    rng = random.Random(seed)
    result = []
    for index in range(count):
        excavator = [rng.uniform(.24, .60), rng.uniform(.18, .42)]
        near_count = index % 4
        order = list(range(3))
        rng.shuffle(order)
        near = set(order[:near_count])
        people = []
        for person_index in range(3):
            if person_index in near:
                distance = rng.uniform(.01, .22)
                angle = rng.uniform(-math.pi, math.pi)
                point = [excavator[0] + distance * math.cos(angle),
                         excavator[1] + distance * math.sin(angle)]
                point = [min(.79, max(.05, point[0])), min(.55, max(.05, point[1]))]
            else:
                while True:
                    point = [rng.uniform(.05, .79), rng.uniform(.05, .55)]
                    if math.dist(point, excavator) > .28:
                        break
            people.append(point)
        hidden = rng.randrange(3) if rng.random() < .5 else None
        result.append({'id': index + 1, 'excavator_xy': excavator,
                       'people_xy': people, 'cam2_hidden_person': hidden})
    return result


def worker(repo, data_path, output_path):
    sys.path.insert(0, str(repo))
    import ground
    import risk

    rows = []
    for scene in json.loads(data_path.read_text()):
        views = {}
        for cid in CAMERAS:
            ex_box = box(scene['excavator_xy'], cid, 'excavator')
            detections = [{'class_name': 'excavator', 'bbox': ex_box}]
            person_rows = []
            ox, bottom, sx, sy = CAMERAS[cid]
            matrix = np.array([[1 / sx, 0, -ox / sx], [0, -1 / sy, bottom / sy], [0, 0, 1.]])
            for person_index, person_xy in enumerate(scene['people_xy']):
                if cid == 'CAM2' and scene['cam2_hidden_person'] == person_index:
                    continue
                person_box = box(person_xy, cid, 'person')
                detections.append({'class_name': 'person', 'bbox': person_box})
                anchor = ground.person_ground_anchor(person_box)
                person_rows.append({'observation_id': f'{cid}:1:{person_index + 1}',
                                    'bbox': person_box, 'anchor': anchor,
                                    'xy': ground.ground_xy(anchor, matrix),
                                    'eligible': True, 'track_id': f'track{person_index + 1}',
                                    'person_id': f'person{person_index + 1}'})
            danger_boxes = risk.expanded_excavator_boxes(detections, IMAGE_SIZE)
            ground_result = {'camera_id': cid, 'frame_seq': 1, 'capture_ns': 1_000_000_000,
                             'valid': True, 'persons': person_rows}
            if hasattr(ground, 'excavator_ground_position'):
                position = ground.excavator_ground_position(ex_box, matrix)
                ground_result['excavators'] = [{**position, 'within_calibration': True}]
            assessment = risk.assess_camera(ground_result, danger_boxes)
            views[cid] = {'valid': True, 'state': assessment['state'],
                          'reasons': assessment['reasons'], 'assessment': assessment,
                          'ground': ground_result, 'frame_seq': 1, 'capture_ns': 1_000_000_000}
        decision = risk.RiskEngine(['CAM1', 'CAM2']).project(views, 1_000_000_000, include_history=False)
        predictions = {}
        for person in decision['persons']:
            cam1 = person['observations'].get('CAM1')
            if cam1:
                index = int(cam1['track_id'].removeprefix('track')) - 1
                predictions[index] = {'state': person['state'],
                                      'cam1': person['camera_states']['CAM1'],
                                      'cam2': person['camera_states']['CAM2']}
        if len(predictions) != 3:
            raise RuntimeError(f"Scene {scene['id']}: expected 3 fused people, got {predictions}")
        rows.append({'id': scene['id'], 'site': decision['site_state'],
                     'people': [predictions[i] for i in range(3)]})
    output_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2))


def tally(truth, prediction):
    if truth and prediction:
        return 'TP'
    if truth:
        return 'FN'
    if prediction:
        return 'FP'
    return 'TN'


def summary(rows):
    counts = {key: 0 for key in ('TP', 'FN', 'FP', 'TN')}
    for row in rows:
        counts[row['outcome']] += 1
    positive = counts['TP'] + counts['FN']
    negative = counts['TN'] + counts['FP']
    counts.update(total=len(rows), recall=counts['TP'] / positive if positive else None,
                  precision=counts['TP'] / (counts['TP'] + counts['FP']) if counts['TP'] + counts['FP'] else None,
                  specificity=counts['TN'] / negative if negative else None,
                  accuracy=(counts['TP'] + counts['TN']) / len(rows) if rows else None)
    return counts


def draw_scene(scene, by_version, target):
    canvas = np.full((570, 1280, 3), 248, np.uint8)
    for cam_index, cid in enumerate(CAMERAS):
        left = cam_index * 640
        cv2.rectangle(canvas, (left, 0), (left + 639, 479), (230, 236, 242), -1)
        ex = box(scene['excavator_xy'], cid, 'excavator')
        cv2.rectangle(canvas, (left + round(ex[0]), round(ex[1])),
                      (left + round(ex[2]), round(ex[3])), (0, 145, 230), 3)
        cv2.putText(canvas, f'{cid} EX', (left + round(ex[0]), max(18, round(ex[1]) - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 105, 185), 2)
        for i, xy in enumerate(scene['people_xy']):
            person = box(xy, cid, 'person')
            hidden = cid == 'CAM2' and scene['cam2_hidden_person'] == i
            color = (150, 150, 150) if hidden else (70, 160, 50)
            cv2.rectangle(canvas, (left + round(person[0]), round(person[1])),
                          (left + round(person[2]), round(person[3])), color, 2)
            cv2.putText(canvas, f'P{i + 1}' + (' missed' if hidden else ''),
                        (left + round(person[0]), max(18, round(person[1]) - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, .42, color, 1)
    truth = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
    cv2.putText(canvas, f"SCENE {scene['id']:04d}  truth: " + ' '.join(
        f'P{i+1}={"D" if value else "S"}' for i, value in enumerate(truth)),
        (14, 505), cv2.FONT_HERSHEY_SIMPLEX, .55, (30, 30, 30), 1)
    for version_index, version in enumerate(REPOS):
        row = by_version[version][scene['id']]
        labels = ' '.join(f'P{i+1}={person["state"][0]}' for i, person in enumerate(row['people']))
        cv2.putText(canvas, f'{version}: {labels}  SITE={row["site"][0]}',
                    (14 + version_index * 640, 540), cv2.FONT_HERSHEY_SIMPLEX, .55, (30, 30, 30), 1)
    cv2.imwrite(str(target), canvas, [cv2.IMWRITE_JPEG_QUALITY, 88])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--count', type=int, default=200)
    parser.add_argument('--seed', type=int, default=20261105)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.data, args.output)
        return
    if args.count <= 0:
        parser.error('--count must be positive')
    for repo in REPOS.values():
        if not (repo / 'risk.py').is_file():
            parser.error(f'Missing source: {repo}')
    ROOT.mkdir(exist_ok=True)
    image_dir = ROOT / 'images'
    image_dir.mkdir(exist_ok=True)
    scenes = samples(args.count, args.seed)
    data_path = ROOT / 'scenes.json'
    data_path.write_text(json.dumps(scenes, indent=2))
    by_version = {}
    for name, repo in REPOS.items():
        output_path = ROOT / f'{name}_predictions.json'
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(repo),
                        '--data', str(data_path), '--output', str(output_path)], check=True)
        by_version[name] = {row['id']: row for row in json.loads(output_path.read_text())}
    detail = []
    site_detail = []
    site_rows = {name: [] for name in REPOS}
    person_rows = {name: [] for name in REPOS}
    for scene in scenes:
        actual = [math.dist(xy, scene['excavator_xy']) <= RADIUS_M for xy in scene['people_xy']]
        for name in REPOS:
            prediction = by_version[name][scene['id']]
            site_result = {'scene': scene['id'], 'version': name,
                           'cam2_missed_person': scene['cam2_hidden_person'] is not None,
                           'truth': 'DANGER' if any(actual) else 'SAFE',
                           'prediction': prediction['site'],
                           'outcome': tally(any(actual), prediction['site'] == 'DANGER')}
            site_rows[name].append(site_result)
            site_detail.append(site_result)
            for index, person in enumerate(prediction['people']):
                outcome = tally(actual[index], person['state'] == 'DANGER')
                person_rows[name].append({'outcome': outcome})
                detail.append({'scene': scene['id'], 'version': name, 'person': index + 1,
                               'distance_m': round(math.dist(scene['people_xy'][index], scene['excavator_xy']), 4),
                               'cam2_missed': scene['cam2_hidden_person'] == index,
                               'truth': 'DANGER' if actual[index] else 'SAFE',
                               'cam1': person['cam1'], 'cam2': person['cam2'],
                               'prediction': person['state'], 'outcome': outcome})
        draw_scene(scene, by_version, image_dir / f"scene_{scene['id']:04d}.jpg")
    with (ROOT / 'person_results.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=detail[0].keys())
        writer.writeheader()
        writer.writerows(detail)
    with (ROOT / 'site_results.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=site_detail[0].keys())
        writer.writeheader()
        writer.writerows(site_detail)
    report = {'seed': args.seed, 'scenes': args.count, 'people_per_scene': 3,
              'ground_truth': 'person ground-point distance <= 0.25 m from excavator ground point',
              'cam2_missed_scenes': sum(scene['cam2_hidden_person'] is not None for scene in scenes),
              'versions': {name: {'person': summary(person_rows[name]), 'site': summary(site_rows[name]),
                                  'site_cam2_missed': summary([row for row in site_rows[name]
                                                               if row['cam2_missed_person']]),
                                  'site_all_visible': summary([row for row in site_rows[name]
                                                               if not row['cam2_missed_person']])}
                           for name in REPOS}}
    (ROOT / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
