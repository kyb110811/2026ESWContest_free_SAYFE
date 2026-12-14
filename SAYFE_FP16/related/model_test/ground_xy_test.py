"""Single C922 ground-plane test. Person/machinery anchor distances; no automatic hazard decisions.
Run: /home/user/venvs/sayfe_vision/bin/python ground_xy_test.py
"""
import argparse
import json
from pathlib import Path
import threading
import time

import cv2
from flask import Flask, Response, jsonify, request
import numpy as np

ROOT = Path(__file__).resolve().parent
WORLD = np.array([[0, 0], [0.84, 0], [0.84, 0.60], [0, 0.60]], np.float64)
CALIBRATION = ROOT / 'ground_xy_calibration.json'


def make_homography(points, size):
    p = np.asarray(points, dtype=np.float64)
    w, h = size
    if p.shape != (4, 2) or not np.isfinite(p).all():
        raise ValueError('Four finite A/B/C/D pixel coordinates are required')
    if (p < 0).any() or (p[:, 0] >= w).any() or (p[:, 1] >= h).any():
        raise ValueError('All corners must be inside the image')
    contour = p.astype(np.float32)
    if not cv2.isContourConvex(contour) or abs(cv2.contourArea(contour)) < 100:
        raise ValueError('Click four distinct corners around the board in A/B/C/D order')
    matrix = cv2.getPerspectiveTransform(contour, WORLD.astype(np.float32))
    if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix) != 3:
        raise ValueError('Degenerate calibration')
    return matrix


def ground_xy(anchor, matrix):
    v = matrix @ np.array([anchor[0], anchor[1], 1.0])
    if not np.isfinite(v).all() or abs(v[2]) < 1e-9:
        return None
    xy = v[:2] / v[2]
    return tuple(float(x) for x in xy) if np.isfinite(xy).all() else None


def observe_box(bbox, class_id, index, matrix, corners, size):
    """Geometry validity and anchor reliability are deliberately separate."""
    x1, y1, x2, y2 = map(float, bbox)
    w, h = size
    anchor = ((x1 + x2) / 2, y2)
    finite_box = np.isfinite([x1, y1, x2, y2]).all()
    invalid = not finite_box or x2 <= x1 or y2 <= y1
    clipped = finite_box and (x1 <= 0 or y1 <= 0 or x2 >= w-1 or y2 >= h-1)
    reliability = 'invalid bbox' if invalid else ('clipped: anchor unreliable' if clipped else 'contact unverified')
    xy = None
    transform = 'invalid bbox' if invalid else 'uncalibrated'
    if not invalid and matrix is not None:
        xy = ground_xy(anchor, matrix)
        transform = 'undefined' if xy is None else 'ok'
    outside = bool(xy is not None and corners is not None and cv2.pointPolygonTest(corners, anchor, False) < 0)
    return dict(id=('P' if class_id == 5 else 'M') + str(index), class_id=class_id,
                anchor=anchor if finite_box else None, xy=xy, transform=transform,
                reliability=reliability, outside=outside)


def pair_distances(observations):
    """All same-frame Person/Machinery pairs; IDs are frame-local, not tracks."""
    pairs = []
    for person in (o for o in observations if o['class_id'] == 5):
        for machine in (o for o in observations if o['class_id'] == 8):
            distance = None
            if person['xy'] is not None and machine['xy'] is not None:
                distance = float(np.linalg.norm(np.array(person['xy']) - machine['xy']))
                if not np.isfinite(distance):
                    distance = None
            notes = [f"{o['id']}: {o['reliability']}" for o in (person, machine)]
            notes += [f"{o['id']}: XY {o['transform']}" for o in (person, machine) if o['transform'] != 'ok']
            if person['outside'] or machine['outside']:
                notes.append('outside calibration: extrapolated')
            pairs.append(dict(person=person['id'], machinery=machine['id'], distance_m=distance,
                              notes='; '.join(notes)))
    return pairs


PAGE = r'''<!doctype html><html lang="ko"><meta charset="utf-8">
<title>SAYFE Ground XY test</title>
<style>body{background:#161a20;color:#eee;font:16px sans-serif;margin:20px}
img,canvas{max-width:100%;height:auto}canvas{cursor:crosshair}button{padding:10px;margin:5px}
#cal{display:none}#message{white-space:pre-wrap}</style>
<h2>C922 · Person / Machinery Ground XY & distance (m)</h2>
<p>A=(0,0), B=(0.84,0), C=(0.84,0.60), D=(0,0.60). 영상에서 해당 꼭짓점을 A→B→C→D 순서로 클릭하세요.</p>
<p>Person의 빨간 점과 Machinery의 자홍색 십자는 bbox bottom-center입니다.
Machinery 십자가 실제 차체 접지점인지 영상으로 확인하세요. 두 anchor 모두 접지 정확도는 미검증입니다.
clipped는 영상 경계 잘림으로 anchor 부정확 가능, uncalibrated/undefined는 좌표변환 불가입니다.
판 밖 좌표와 거리는 외삽입니다. 거리는 두 기준점 사이 거리이며 장비 외곽 안전거리가 아닙니다.
P/M 번호는 프레임마다 부여되며 추적 ID가 아닙니다. 자동 위험판정은 하지 않습니다.
카메라 위치·방향·줌 또는 목업판 위치가 바뀌면 다시 보정하세요.</p>
<p id="status">준비 중</p><button id="start">보정 프레임 고정</button>
<div id="cal"><button id="undo">마지막 점 취소</button><button id="save">보정 저장</button>
<button id="cancel">취소</button><p id="message"></p><canvas id="canvas"></canvas></div>
<pre id="measurements" style="white-space:pre-wrap"></pre>
<img id="live" src="/video" alt="카메라 영상">
<script>
const $=id=>document.getElementById(id);let points=[],snapshot=null,busy=false;
const ctx=$('canvas').getContext('2d');
async function api(url,data){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data||{})});
const s=await r.json();if(!r.ok)throw Error(s.error);return s;}
function draw(){ctx.drawImage(snapshot,0,0);points.forEach((p,i)=>{ctx.fillStyle='#ff4040';ctx.beginPath();ctx.arc(p[0],p[1],6,0,Math.PI*2);ctx.fill();ctx.font='20px sans-serif';ctx.fillText('ABCD'[i],p[0]+9,p[1]+9);});
$('message').textContent=points.length<4?'다음 클릭: '+'ABCD'[points.length]:'A/B/C/D 확인 후 보정 저장';}
$('start').onclick=async()=>{try{const s=await api('/snapshot');snapshot=new Image();snapshot.onload=()=>{points=[];$('canvas').width=s.width;$('canvas').height=s.height;$('cal').style.display='block';$('live').style.display='none';draw();};snapshot.src='/snapshot.jpg?t='+Date.now();}catch(e){alert(e.message);}};
$('canvas').onclick=e=>{if(busy||points.length>=4)return;const r=$('canvas').getBoundingClientRect();points.push([(e.clientX-r.left)*$('canvas').width/r.width,(e.clientY-r.top)*$('canvas').height/r.height]);draw();};
$('undo').onclick=()=>{if(!busy){points.pop();draw();}};
function closeCal(){$('cal').style.display='none';$('live').style.display='block';}
$('cancel').onclick=closeCal;
$('save').onclick=async()=>{if(points.length!==4||busy)return;busy=true;try{await api('/calibrate',{points});closeCal();}catch(e){$('message').textContent=e.message;}finally{busy=false;}};
async function poll(){try{const r=await fetch('/status');const s=await r.json();$('status').textContent=s.status+' | '+s.calibration+' | '+s.calibration_file;
$('measurements').textContent=(s.observations||[]).map(o=>o.id+': '+(o.xy?'X='+o.xy[0].toFixed(3)+' Y='+o.xy[1].toFixed(3)+' m':'XY '+o.transform)+' | '+o.reliability+(o.outside?' | outside':'')).concat((s.pairs||[]).map(p=>p.person+' - '+p.machinery+': '+(p.distance_m===null?'N/A':p.distance_m.toFixed(3)+' m (estimate)')+' | '+p.notes)).join('\n') || 'Person/Machinery 검출 대기';}catch(e){$('status').textContent='서버 연결 끊김';}}
poll();setInterval(poll,1000);
</script></html>'''


def calibration_path(camera, size):
    """Preserve the original C922 640x480 calibration filename."""
    w, h = size
    if camera == 0 and (w, h) == (640, 480):
        return CALIBRATION
    return ROOT / f'ground_xy_calibration_cam{camera}_{w}x{h}.json'


def capture_info(cap, size):
    code = int(cap.get(cv2.CAP_PROP_FOURCC))
    fourcc = ''.join(chr((code >> (8*i)) & 255) for i in range(4)).strip('\x00')
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    return dict(width=size[0], height=size[1], fourcc=fourcc or 'unknown',
                configured_fps=fps if np.isfinite(fps) else None)


def create_app(args):
    app = Flask(__name__)
    calibration_file = calibration_path(args.cam, (args.width, args.height))
    condition = threading.Condition()
    stop = threading.Event()
    state = dict(raw=None, jpeg=None, version=0, status='Starting', calibration='미보정',
                 matrix=None, points=None, size=None, snapshot=None, observations=[], pairs=[], capture=None)

    def load_calibration(size):
        if not calibration_file.exists():
            return
        try:
            data = json.loads(calibration_file.read_text())
            if data['camera'] != args.cam or data['image_size'] != list(size) or data['world_xy_m'] != WORLD.astype(float).tolist():
                raise ValueError('Camera, resolution, or board dimensions differ')
            state['matrix'] = make_homography(data['image_points'], size)
            state['points'] = np.array(data['image_points'], np.float32)
            state['calibration'] = '저장된 보정 사용 중'
        except (ValueError, KeyError, TypeError, OSError) as exc:
            state['calibration'] = f'재보정 필요: {exc}'

    @app.get('/')
    def index():
        return PAGE

    @app.get('/status')
    def status():
        with condition:
            return jsonify(status=state['status'], calibration=state['calibration'],
                           observations=state['observations'], pairs=state['pairs'],
                           capture=state['capture'], imgsz=args.imgsz,
                           calibration_file=str(calibration_file))

    @app.post('/snapshot')
    def snapshot():
        with condition:
            if state['raw'] is None:
                return jsonify(error='Camera frame not ready'), 503
            state['snapshot'] = state['raw'].copy()
            h, w = state['snapshot'].shape[:2]
        return jsonify(width=w, height=h)

    @app.get('/snapshot.jpg')
    def snapshot_image():
        with condition:
            frame = state['snapshot']
            if frame is None:
                return jsonify(error='Freeze a calibration frame first'), 400
            ok, jpg = cv2.imencode('.jpg', frame)
        return Response(jpg.tobytes(), mimetype='image/jpeg', headers={'Cache-Control': 'no-store'}) if ok else ('Encoding failed', 500)

    @app.post('/calibrate')
    def calibrate():
        body = request.get_json(silent=True)
        try:
            with condition:
                if state['snapshot'] is None:
                    raise ValueError('Freeze a calibration frame first')
                if not isinstance(body, dict):
                    raise ValueError('JSON points are required')
                h, w = state['snapshot'].shape[:2]
                if (w, h) != state['size'] or (w, h) != (args.width, args.height):
                    raise ValueError('Resolution changed; restart and freeze a new frame')
                points = np.asarray(body.get('points'), dtype=float)
                matrix = make_homography(points, (w, h))
                data = dict(version=1, camera=args.cam, image_size=[w, h],
                            world_xy_m=WORLD.astype(float).tolist(), image_points=points.tolist(),
                            homography=matrix.tolist())
                temp = calibration_file.with_suffix('.json.tmp')
                temp.write_text(json.dumps(data, indent=2) + '\n')
                temp.replace(calibration_file)
                state.update(matrix=matrix, points=points.astype(np.float32), calibration='보정 저장 완료')
            return jsonify(ok=True)
        except (ValueError, TypeError, OSError) as exc:
            return jsonify(error=str(exc)), 400

    @app.get('/video')
    def video():
        def stream():
            previous = -1
            while not stop.is_set():
                with condition:
                    condition.wait_for(lambda: stop.is_set() or state['version'] != previous and state['jpeg'] is not None)
                    if stop.is_set():
                        return
                    jpg, previous = state['jpeg'], state['version']
                yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + jpg + b'\r\n'
        return Response(stream(), mimetype='multipart/x-mixed-replace; boundary=frame')

    def infer(cap, model, device):
        try:
            while not stop.is_set():
                started = time.perf_counter()
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError(f'Camera read failed: /dev/video{args.cam}')
                h, w = frame.shape[:2]
                if (w, h) != (args.width, args.height):
                    raise RuntimeError(f'Requested {args.width}x{args.height}, received {w}x{h}; test stopped without saving calibration')
                with condition:
                    if state['size'] is None:
                        state['size'] = (w, h)
                        state['capture'] = capture_info(cap, (w, h))
                        load_calibration((w, h))
                    elif state['size'] != (w, h):
                        state.update(size=(w, h), matrix=None, points=None, calibration='해상도 변경: 재보정 필요')
                    state['raw'] = frame.copy()
                    matrix = state['matrix']
                    corners = state['points']
                result = model.predict(frame, classes=[5, 8], conf=args.conf,
                                       imgsz=args.imgsz, device=device, verbose=False)[0]
                if corners is not None:
                    cv2.polylines(frame, [corners.astype(np.int32)], True, (255, 200, 0), 2)
                    for name, p in zip('ABCD', corners):
                        cv2.putText(frame, name, tuple(p.astype(int)), cv2.FONT_HERSHEY_SIMPLEX, .7, (255, 200, 0), 2)
                observations = []
                counts = {5: 0, 8: 0}
                if result.boxes is not None:
                    for row in result.boxes.data.cpu().numpy():
                        x1, y1, x2, y2, conf, cls = row[:6]
                        cls = int(cls)
                        if cls not in counts:
                            continue
                        counts[cls] += 1
                        obs = observe_box((x1, y1, x2, y2), cls, counts[cls], matrix, corners, (w, h))
                        observations.append(obs)
                        if obs['transform'] == 'invalid bbox':
                            continue
                        person = cls == 5
                        color = (0, 255, 0) if person else (0, 165, 255)
                        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
                        label = f"{obs['id']} {'Person' if person else 'machinery'} {conf:.2f}"
                        cv2.putText(frame, label, (int(x1), max(16, int(y1)-6)), cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1)
                        anchor_pixel = tuple(int(v) for v in obs['anchor'])
                        if person:
                            cv2.circle(frame, anchor_pixel, 5, (0, 0, 255), -1)
                        else:
                            cv2.drawMarker(frame, anchor_pixel, (255, 0, 255), cv2.MARKER_CROSS, 18, 2)
                        xy = obs['xy']
                        text = f"XY: {obs['transform']}"
                        if xy is not None:
                            text = f'X={xy[0]:.3f} Y={xy[1]:.3f} m' + (' [outside]' if obs['outside'] else '')
                        tx, ty = max(0, min(int(x1), w-300)), max(16, min(int(y2)+20, h-28))
                        cv2.putText(frame, text, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1)
                        cv2.putText(frame, obs['reliability'], (tx, ty+17), cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
                pairs = pair_distances(observations)
                for i, pair in enumerate(pairs[:3]):
                    distance = pair['distance_m']
                    text = f"{pair['person']}-{pair['machinery']}: " + ('N/A (XY unavailable)' if distance is None else f'{distance:.3f} m (unverified anchors)')
                    cv2.putText(frame, text, (8, 20+i*21), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 2)
                ok, jpg = cv2.imencode('.jpg', frame)
                if not ok:
                    raise RuntimeError('JPEG encoding failed')
                with condition:
                    state.update(jpeg=jpg.tobytes(), version=state['version']+1,
                                 observations=observations, pairs=pairs,
                                 status=f"C922 /dev/video{args.cam} | {w}x{h} {state['capture']['fourcc']} | camera FPS setting={state['capture']['configured_fps']} | imgsz={args.imgsz} | device={device} | processing={1/max(time.perf_counter()-started,1e-6):.1f} FPS")
                    condition.notify_all()
        except Exception as exc:
            with condition:
                state['status'] = f'Stopped: {exc}'
            print(state['status'], flush=True)
        finally:
            stop.set()
            cap.release()
            with condition:
                condition.notify_all()

    return app, infer, stop, condition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cam', type=int, default=0)
    parser.add_argument('--port', type=int, default=5003)
    parser.add_argument('--conf', type=float, default=.25)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--fourcc', choices=['YUYV', 'MJPG'], default=None,
                        help='Capture pixel format; omitted keeps driver negotiation')
    parser.add_argument('--fps', type=float, default=None,
                        help='Requested camera FPS, separate from processing FPS')
    args = parser.parse_args()
    if args.cam < 0 or not 1 <= args.port <= 65535 or not 0 <= args.conf <= 1 or args.imgsz <= 0:
        parser.error('Invalid camera, port, confidence, or image size')
    if args.width <= 0 or args.height <= 0 or (args.fps is not None and (not np.isfinite(args.fps) or args.fps <= 0)):
        parser.error('Capture width/height and FPS must be positive and finite')
    import torch
    from ultralytics import YOLO
    weights = ROOT / 'yolo26m.pt'
    if not weights.is_file():
        parser.error(f'Missing model: {weights}')
    model = YOLO(str(weights))
    if model.names.get(5) != 'Person' or model.names.get(8) != 'machinery':
        parser.error('Expected Person=5 and machinery=8 in model.names')
    device = 0 if torch.cuda.is_available() else 'cpu'
    cap = cv2.VideoCapture(args.cam, cv2.CAP_V4L2)
    if not cap.isOpened():
        cap.release()
        parser.error(f'Cannot open /dev/video{args.cam}; stop other tests using C922')
    if args.fourcc is not None:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*args.fourcc))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    if args.fps is not None:
        cap.set(cv2.CAP_PROP_FPS, args.fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    app, infer, stop, condition = create_app(args)
    worker = threading.Thread(target=infer, args=(cap, model, device), daemon=True)
    try:
        worker.start()
        print(f'Open http://localhost:{args.port} | requested capture: {args.width}x{args.height}, format={args.fourcc or "driver default"}, FPS={args.fps or "driver default"} | imgsz={args.imgsz} | calibration: {calibration_path(args.cam, (args.width, args.height))}', flush=True)
        app.run(host='0.0.0.0', port=args.port, threaded=True, use_reloader=False)
    finally:
        stop.set()
        with condition:
            condition.notify_all()
        worker.join(timeout=5)


if __name__ == '__main__':
    main()
