"""SAY:FE 독립 2카메라 Ground XY 검증. 제어·위험 이벤트 출력 없음."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import threading
import time
import uuid

import cv2
import numpy as np
from flask import Flask, Response, jsonify, request

from ground_xy_test import WORLD, make_homography, ground_xy, observe_box, pair_distances
from ground_xy_dual_capture import LatestCapture
from ground_xy_dual_observation import valid_anchor, observation_state, system_state, compare_selected

ROOT = Path(__file__).resolve().parent
SOURCES = [
    '/dev/v4l/by-id/usb-046d_C922_Pro_Stream_Webcam_XXXXXXX1-video-index0',
    '/dev/v4l/by-id/usb-046d_0825_XXXXXXX2-video-index0',
]
FILES = [ROOT/'ground_xy_calibration.json', ROOT/'ground_xy_dual_cam2_640x480.json']


def center_summary(samples):
    """카메라별 고정 XY 보정 후보를 계산한다. 검출·보정 파일에는 적용하지 않는다."""
    training=[s for s in samples if s['role']=='fit']
    if not training:
        return dict(offset_m=None,training_count=0,validation_count=sum(s['role']=='check' for s in samples),
                    note='보정용 표본을 먼저 수집하세요',samples=samples)
    offsets=np.array([np.array(s['center_xy'])-np.array(s['anchor_xy']) for s in training])
    offset=offsets.mean(axis=0)
    output=[]
    for sample in samples:
        corrected=np.array(sample['anchor_xy'])+offset
        residual=corrected-np.array(sample['center_xy'])
        output.append(dict(sample,corrected_xy=corrected.tolist(),residual_xy_m=residual.tolist(),
                           residual_cm=float(np.linalg.norm(residual)*100)))
    train_errors=[s['residual_cm'] for s in output if s['role']=='fit']
    check_errors=[s['residual_cm'] for s in output if s['role']=='check']
    locations=len({tuple(s['center_xy']) for s in training})
    return dict(offset_m=offset.tolist(),training_count=len(training),training_locations=locations,
                training_rms_cm=float(np.sqrt(np.mean(np.square(train_errors)))),
                training_max_cm=max(train_errors),validation_count=len(check_errors),
                validation_max_cm=max(check_errors) if check_errors else None,samples=output,
                note='고정 자세·촬영 구도에 한정된 보정 후보입니다. 여러 위치의 별도 검증점으로 확인해야 하며 자동 적용하지 않습니다')


def load_calibration(path, camera, source):
    if camera == 0 and Path(source).resolve() != Path(SOURCES[0]).resolve():
        raise ValueError('Camera 1 기존 보정은 확인된 C922 장치에서만 사용 가능합니다')
    data = json.loads(path.read_text())
    if data['camera'] != camera or data['image_size'] != [640, 480] or data['world_xy_m'] != WORLD.tolist():
        raise ValueError('카메라·해상도·작업판 크기가 보정과 다릅니다')
    if camera == 2 and data.get('device_id') != Path(source).name:
        raise ValueError('보정 파일과 카메라 장치 식별자가 다릅니다')
    return make_homography(data['image_points'], (640, 480)), np.array(data['image_points'], np.float32)


def draw_frame(frame, rows, matrix, corners):
    observations = []
    counts = {5: 0, 8: 0}
    if corners is not None:
        cv2.polylines(frame, [corners.astype(np.int32)], True, (255, 200, 0), 2)
        for name, point in zip('ABCD', corners):
            cv2.putText(frame, name, tuple(point.astype(int)), cv2.FONT_HERSHEY_SIMPLEX, .6, (255, 200, 0), 2)
    for row in rows:
        x1, y1, x2, y2, confidence, cls = row[:6]
        cls = int(cls)
        if cls not in counts:
            continue
        counts[cls] += 1
        obs = observe_box((x1,y1,x2,y2), cls, counts[cls], matrix, corners, (640,480))
        obs['confidence'] = float(confidence)
        observations.append(obs)
        if obs['transform'] == 'invalid bbox':
            continue
        color = (0,255,0) if cls == 5 else (0,165,255)
        cv2.rectangle(frame, (int(x1),int(y1)), (int(x2),int(y2)), color, 2)
        pixel = tuple(int(v) for v in obs['anchor'])
        cv2.drawMarker(frame, pixel, (0,0,255) if cls == 5 else (255,0,255), cv2.MARKER_CROSS, 14, 2)
        xy = obs['xy']
        text = f"{obs['id']} {confidence:.2f} " + (f'({xy[0]:.3f},{xy[1]:.3f})m' if xy else 'XY unavailable')
        cv2.putText(frame, text, (max(0,min(int(x1),320)), max(18,int(y1)-5)), cv2.FONT_HERSHEY_SIMPLEX,.45,color,1)
    pairs = pair_distances(observations)
    by_id = {o['id']: o for o in observations}
    for pair in pairs:
        pair['usable'] = all(valid_anchor(by_id[key]) for key in (pair['person'],pair['machinery']))
    for i, pair in enumerate(pairs[:3]):
        d = pair['distance_m']
        label = f"{pair['person']}-{pair['machinery']}: " + ('N/A' if d is None else f'{d:.3f}m')
        label += ' (anchor unverified)' if pair['usable'] else ' (invalid observation)'
        cv2.putText(frame,label,(5,20+20*i),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
    return observations, pairs


def build_app(args, captures, model, device):
    app = Flask(__name__)
    lock = threading.RLock()
    stop = threading.Event()
    states = [dict(matrix=None,corners=None,calibration='미보정',generation=0,result=None,jpeg=None,error='') for _ in range(2)]
    snapshots = {}
    center_datasets = {}  # 수집 기록은 영상 만료·보정 변경으로 삭제하지 않는다.
    for i, camera in enumerate((0,2)):
        try:
            matrix,corners = load_calibration(FILES[i],camera,args.sources[i])
            states[i].update(matrix=matrix,corners=corners,calibration='저장된 보정 사용 중')
        except (OSError,ValueError,KeyError,TypeError) as exc:
            states[i]['calibration'] = '보정 필요: '+str(exc)

    def health_locked(now):
        health=[]
        for i,cap in enumerate(captures):
            _,_,_,error,_ = cap.latest()
            health.append(observation_state(states[i]['result'],states[i]['error'] or error,now,args.stale))
        return health

    def center_freeze_reason(i, now):
        result=states[i]['result']
        _,_,_,error,_=captures[i].latest()
        if error or states[i]['error']:
            return states[i]['error'] or error
        if not result or now-result['timestamp']>args.stale:
            return '관측 없음 또는 stale frame: 신선한 영상이 필요합니다'
        if not result['calibrated']:
            return '보정 없음 또는 불일치'
        machines=[o for o in result['observations'] if o['class_id']==8]
        if not machines:
            return 'Machinery 미검출'
        if any(valid_anchor(o) for o in machines):
            return ''
        reasons=[]
        for o in machines:
            if o.get('outside'): reasons.append('검출 객체가 작업판 밖에 있음')
            if o.get('reliability','').startswith('clipped'): reasons.append('bbox가 영상 경계에 잘림')
            if o.get('transform')!='ok' or o.get('xy') is None: reasons.append('Ground XY 변환 불가')
            if o.get('reliability')=='invalid bbox': reasons.append('유효하지 않은 bbox')
        return ' / '.join(dict.fromkeys(reasons)) or '유효하지 않은 Ground Anchor'

    def center_progress(dataset):
        return dict(summaries=[center_summary(samples) for samples in dataset['samples']],
                    counts=[dict(fit=sum(s['role']=='fit' for s in samples),
                                 check=sum(s['role']=='check' for s in samples),total=len(samples))
                            for samples in dataset['samples']])

    def remember(item):
        # 브라우저별 토큰으로 보정/비교 프레임이 서로 덮어쓰이지 않게 한다.
        now=time.monotonic()
        for key in list(snapshots):
            if now-snapshots[key]['created']>300:
                del snapshots[key]
        if len(snapshots)>=16:
            del snapshots[next((key for key,value in snapshots.items() if value['kind']!='center_dataset'),next(iter(snapshots)))]
        token=uuid.uuid4().hex
        snapshots[token]=dict(created=now,**item)
        return token

    @app.get('/')
    def index():
        return PAGE

    @app.get('/status')
    def status():
        with lock:
            now=time.monotonic()
            health=health_locked(now)
            cameras=[]
            for i,cap in enumerate(captures):
                _,_,_,error,actual=cap.latest()
                result=states[i]['result']
                cameras.append(dict(camera=i,device=args.sources[i],actual=actual,
                    calibration=states[i]['calibration'],calibration_file=str(FILES[i]),
                    health=health[i],capture_error=error,inference_error=states[i]['error'],
                    center_freeze_reason=center_freeze_reason(i,now),
                    age_seconds=None if result is None else now-result['timestamp'],result=result))
            # 유효한 카메라의 거리를 다른 카메라 미검출로 지우지 않는다.
            distances=[dict(camera=i,**p) for i in range(2) if health[i]['usable'] and states[i]['result']
                       for p in states[i]['result']['pairs'] if p['usable']]
            return jsonify(state=system_state(health),cameras=cameras,valid_distances=distances,
                           note='관측 상태이며 안전판정 아님. 검출 없음은 CLEAR가 아님')

    @app.get('/video/<int:index>')
    def video(index):
        if index not in (0,1):
            return '',404
        def stream():
            previous=None
            while not stop.is_set():
                with lock:
                    jpeg=states[index]['jpeg']
                if jpeg is not None and jpeg is not previous:
                    previous=jpeg
                    yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'+jpeg+b'\r\n'
                stop.wait(.03)
        return Response(stream(),mimetype='multipart/x-mixed-replace; boundary=frame')

    @app.post('/freeze')
    def freeze():
        body=request.get_json(silent=True) or {}
        index=body.get('camera')
        with lock:
            if index not in (0,1):
                return jsonify(error='카메라를 선택하세요'),400
            frame,seq,timestamp,error,_=captures[index].latest()
            if frame is None or error or time.monotonic()-timestamp>args.stale:
                return jsonify(error='신선한 카메라 프레임이 없습니다'),409
            ok,jpg=cv2.imencode('.jpg',frame)
            if not ok:
                return jsonify(error='영상 인코딩 실패'),500
            token=remember(dict(kind='calibration',camera=index,points_frame=jpg.tobytes()))
            return jsonify(token=token)

    @app.get('/frozen/<token>/<int:index>')
    def frozen(token,index):
        with lock:
            snap=snapshots.get(token)
            if not snap or time.monotonic()-snap['created']>300:
                return '',404
            if snap['kind']=='calibration':
                if index!=snap['camera']: return '',404
                jpg=snap['points_frame']
            else:
                if index not in (0,1): return '',404
                jpg=snap['images'][index]
        return Response(jpg,mimetype='image/jpeg',headers={'Cache-Control':'no-store'})

    @app.post('/calibrate')
    def calibrate():
        body=request.get_json(silent=True) or {}
        try:
            with lock:
                snap=snapshots.get(body.get('token'))
                if not snap or snap['kind']!='calibration' or time.monotonic()-snap['created']>300:
                    raise ValueError('보정 프레임이 만료되었습니다')
                i=snap['camera']
                if i==0:
                    return jsonify(error='Camera 1 기존 보정은 읽기 전용입니다'),403
                points=np.asarray(body.get('points'),dtype=float)
                matrix=make_homography(points,(640,480))
                data=dict(version=1,camera=2,device_id=Path(args.sources[i]).name,image_size=[640,480],
                          world_xy_m=WORLD.tolist(),image_points=points.tolist(),homography=matrix.tolist())
                tmp=FILES[i].with_suffix('.json.tmp')
                tmp.write_text(json.dumps(data,indent=2)+'\n')
                tmp.replace(FILES[i])
                states[i].update(matrix=matrix,corners=points.astype(np.float32),calibration='보정 저장 완료',
                                 generation=states[i]['generation']+1,result=None,jpeg=None)
                snapshots.clear()
            return jsonify(ok=True)
        except (ValueError,TypeError,OSError) as exc:
            return jsonify(error=str(exc)),400

    @app.post('/compare/freeze')
    def compare_freeze():
        with lock:
            health=health_locked(time.monotonic())
            if not all(h['usable'] for h in health):
                return jsonify(error='두 카메라의 신선한 유효 관측이 필요합니다'),409
            results=[deepcopy(s['result']) for s in states]
            if abs(results[0]['timestamp']-results[1]['timestamp'])>args.max_skew:
                return jsonify(error='두 관측의 시각 차이가 너무 큽니다'),409
            token=remember(dict(kind='comparison',results=results,images=[s['jpeg'] for s in states]))
            return jsonify(token=token,results=results)

    @app.post('/compare')
    def compare():
        body=request.get_json(silent=True) or {}
        try:
            with lock:
                snap=snapshots.get(body.get('token'))
                if not snap or snap['kind']!='comparison' or time.monotonic()-snap['created']>300:
                    raise ValueError('비교 프레임이 만료되었습니다')
                result=compare_selected(snap['results'][0],body.get('left'),snap['results'][1],body.get('right'),args.max_skew)
            return jsonify(result)
        except ValueError as exc:
            return jsonify(error=str(exc)),400

    @app.post('/center/start')
    def center_start():
        body=request.get_json(silent=True) or {}
        if not isinstance(body,dict): return jsonify(error='수집 요청이 올바르지 않습니다'),400
        with lock:
            previous=body.get('previous')
            if previous is not None and not isinstance(previous,str):
                return jsonify(error='수집 식별자가 올바르지 않습니다'),400
            if previous not in center_datasets and len(center_datasets)>=8:
                return jsonify(error='서버의 수집 세션 한도입니다. 기존 수집을 이어서 사용하세요'),409
            token=uuid.uuid4().hex
            center_datasets[token]=dict(samples=[[],[]],used=[])
            if previous in center_datasets:
                del center_datasets[previous]
            return jsonify(token=token,**center_progress(center_datasets[token]))

    def center_snapshot(token,kind):
        if kind=='center_dataset':
            dataset=center_datasets.get(token)
            if dataset is None:
                raise ValueError('수집 기록을 찾을 수 없습니다. 서버 재시작 여부를 확인하세요')
            return dataset
        snap=snapshots.get(token)
        if not snap or snap['kind']!=kind or time.monotonic()-snap['created']>300:
            raise ValueError('고정 영상이 만료되었습니다. 수집 기록은 유지됩니다. ③에서 다시 고정하세요')
        return snap

    @app.get('/center/progress')
    def get_center_progress():
        try:
            with lock:
                dataset=center_snapshot(request.args.get('dataset'),'center_dataset')
                return jsonify(**center_progress(dataset))
        except (ValueError,TypeError) as exc:
            return jsonify(error=str(exc)),400

    @app.post('/center/freeze')
    def center_freeze():
        body=request.get_json(silent=True)
        try:
            if not isinstance(body,dict): raise ValueError('카메라 정보가 필요합니다')
            i=body.get('camera')
            if type(i) is not int or i not in (0,1): raise ValueError('카메라 번호가 올바르지 않습니다')
            with lock:
                dataset=center_snapshot(body.get('dataset'),'center_dataset')
                reason=center_freeze_reason(i,time.monotonic())
                result=states[i]['result']
                if reason:
                    raise ValueError(reason)
                machines=[deepcopy(o) for o in result['observations'] if o['class_id']==8 and valid_anchor(o)]
                if not machines: raise ValueError('유효한 Machinery 검출이 없습니다')
                token=remember(dict(kind='center_frame',camera=i,dataset=body['dataset'],seq=result['seq'],
                                    machines=machines,images=[states[i]['jpeg'] if j==i else b'' for j in range(2)]))
                return jsonify(token=token,camera=i,machines=machines,expires_seconds=300)
        except (ValueError,TypeError) as exc:
            return jsonify(error=str(exc)),400

    @app.post('/center/sample')
    def center_sample():
        body=request.get_json(silent=True)
        try:
            if not isinstance(body,dict): raise ValueError('중심 표본 정보가 필요합니다')
            with lock:
                frame=center_snapshot(body.get('token'),'center_frame')
                dataset=center_snapshot(frame['dataset'],'center_dataset')
                i=frame['camera']
                machine=next((o for o in frame['machines'] if o['id']==body.get('machinery')),None)
                if machine is None: raise ValueError('고정 영상에서 Machinery를 선택하세요')
                key=[i,frame['seq'],machine['id']]
                if key in dataset['used']: raise ValueError('이미 기록한 검출입니다. 새 위치에서 다시 고정하세요')
                center=np.asarray(body.get('center_xy'),dtype=float)
                if center.shape!=(2,) or not np.isfinite(center).all() or not (0<=center[0]<=.84 and 0<=center[1]<=.60):
                    raise ValueError('작업판 안의 실측 차체 중심 XY(m)를 입력하세요')
                role=body.get('role')
                if role not in ('fit','check'): raise ValueError('보정용 또는 검증용 표본을 선택하세요')
                if len(dataset['samples'][i])>=30: raise ValueError('카메라별 표본은 최대 30개입니다')
                sample=dict(role=role,anchor_xy=machine['xy'],center_xy=center.tolist(),
                            pixel=machine['anchor'],confidence=machine['confidence'])
                dataset['samples'][i].append(sample)
                dataset['used'].append(key)
                return jsonify(camera=i,summary=center_summary(dataset['samples'][i]),
                               progress=center_progress(dataset),
                               note='진단 메모리에만 기록했습니다. 기존 검출 좌표에 적용하지 않았습니다')
        except (ValueError,TypeError) as exc:
            return jsonify(error=str(exc)),400

    @app.post('/diagnostic/freeze')
    def diagnostic_freeze():
        # YOLO 검출 여부와 무관하게 원본 바닥 영상과 현재 보정을 함께 고정한다.
        with lock:
            images, matrices, corners_list, timestamps = [], [], [], []
            for i, cap in enumerate(captures):
                frame, _, timestamp, error, _ = cap.latest()
                if frame is None or error or time.monotonic()-timestamp > args.stale:
                    return jsonify(error=f'Camera {i+1}: 신선한 영상이 없습니다'),409
                matrix, corners = states[i]['matrix'], states[i]['corners']
                if matrix is None or corners is None:
                    return jsonify(error=f'Camera {i+1}: 보정이 필요합니다'),409
                corners = corners.copy()
                cv2.polylines(frame,[corners.astype(np.int32)],True,(255,200,0),2)
                for name, pixel, xy in zip('ABCD',corners,WORLD):
                    pt=tuple(pixel.astype(int))
                    cv2.circle(frame,pt,5,(255,200,0),-1)
                    text=f'{name}=({xy[0]:.2f},{xy[1]:.2f})m'
                    origin=(max(0,min(pt[0]+8,frame.shape[1]-200)),max(18,min(pt[1]-8,frame.shape[0]-8)))
                    cv2.putText(frame,text,origin,cv2.FONT_HERSHEY_SIMPLEX,.45,(255,200,0),1)
                ok,jpg=cv2.imencode('.jpg',frame)
                if not ok:
                    return jsonify(error='진단 영상 인코딩 실패'),500
                images.append(jpg.tobytes())
                matrices.append(matrix.copy())
                corners_list.append(corners)
                timestamps.append(timestamp)
            token=remember(dict(kind='diagnostic',images=images,matrices=matrices,corners=corners_list))
            return jsonify(token=token,width=640,height=480,world_xy_m=WORLD.tolist(),
                           image_points=[c.tolist() for c in corners_list],
                           skew_seconds=abs(timestamps[0]-timestamps[1]),
                           note='정지한 바닥 지점 비교용입니다. 같은 물리적 점을 직접 선택하세요')

    @app.post('/diagnostic/clicks')
    def diagnostic_clicks():
        body=request.get_json(silent=True)
        try:
            if not isinstance(body,dict):
                raise ValueError('진단 클릭 정보가 필요합니다')
            with lock:
                snap=snapshots.get(body.get('token'))
                if not snap or snap['kind']!='diagnostic' or time.monotonic()-snap['created']>300:
                    raise ValueError('진단 프레임이 만료되었습니다. 다시 고정하세요')
                points=body.get('points')
                if not isinstance(points,list) or len(points)!=2:
                    raise ValueError('카메라별 클릭 좌표 두 항목이 필요합니다')
                converted=[]
                for i,point in enumerate(points):
                    if point is None:
                        converted.append(None)
                        continue
                    pixel=np.asarray(point,dtype=float)
                    if pixel.shape!=(2,) or not np.isfinite(pixel).all() or not (0<=pixel[0]<640 and 0<=pixel[1]<480):
                        raise ValueError('영상 안의 유한한 클릭 좌표가 필요합니다')
                    xy=ground_xy(pixel,snap['matrices'][i])
                    outside=bool(cv2.pointPolygonTest(snap['corners'][i],tuple(pixel),False)<0)
                    converted.append(dict(pixel=pixel.tolist(),xy_m=xy,transform='ok' if xy is not None else 'undefined',
                                          outside=outside,note='판 밖 외삽' if outside else '작업판 내부 또는 경계'))
                difference=None
                if all(c is not None and c['xy_m'] is not None for c in converted):
                    dx=converted[1]['xy_m'][0]-converted[0]['xy_m'][0]
                    dy=converted[1]['xy_m'][1]-converted[0]['xy_m'][1]
                    difference=dict(dx_m=dx,dy_m=dy,distance_m=float(np.hypot(dx,dy)),
                                    distance_cm=float(np.hypot(dx,dy)*100))
            return jsonify(points=converted,difference=difference,
                           note='동일 물리적 바닥점인지 사용자 확인 필요. 보정 파일 저장 없음')
        except (ValueError,TypeError) as exc:
            return jsonify(error=str(exc)),400

    def infer():
        seen=[-1,-1]
        while not stop.is_set():
            worked=False
            for i,cap in enumerate(captures):
                raw,seq,timestamp,error,_=cap.latest()
                if raw is None or seq==seen[i] or error or time.monotonic()-timestamp>args.stale:
                    continue
                seen[i]=seq
                worked=True
                with lock:
                    matrix,corners,generation=states[i]['matrix'],states[i]['corners'],states[i]['generation']
                try:
                    started=time.monotonic()
                    prediction=model.predict(raw,classes=[5,8],conf=args.conf,imgsz=640,device=device,verbose=False)[0]
                    rows=[] if prediction.boxes is None else prediction.boxes.data.cpu().numpy()
                    frame=raw.copy()
                    observations,pairs=draw_frame(frame,rows,matrix,corners)
                    ok,jpg=cv2.imencode('.jpg',frame)
                    if not ok: raise RuntimeError('JPEG 인코딩 실패')
                    result=dict(seq=seq,timestamp=timestamp,calibrated=matrix is not None,
                                observations=observations,pairs=pairs,
                                processing_ms=(time.monotonic()-started)*1000,
                                speed_ms=getattr(prediction,'speed',{}))
                    with lock:
                        if generation==states[i]['generation']:
                            states[i].update(result=result,jpeg=jpg.tobytes(),error='')
                except Exception as exc:
                    with lock:
                        states[i]['error']='추론 실패: '+str(exc)
            if not worked:
                stop.wait(.01)
    return app,infer,stop


PAGE = r'''<!doctype html><html lang="ko"><meta charset="utf-8"><title>SAY:FE 2카메라 XY</title>
<style>body{font:16px sans-serif;background:#171b22;color:#eee;margin:16px}main{display:flex;gap:15px;flex-wrap:wrap}section{width:min(640px,96vw)}img,canvas{width:100%;height:auto}pre{white-space:pre-wrap}button,select{padding:8px;margin:4px}canvas{cursor:crosshair}
/* 실시간 출력의 길이에 관계없이 아래 입력 영역의 위치를 유지한다. */
pre{box-sizing:border-box;line-height:1.5;height:calc(10.5em + 18px);overflow:auto;scrollbar-gutter:stable;padding:8px;background:#10141a;border:1px solid #39414d;overflow-anchor:none}
#summary{line-height:1.5;height:4.5em;overflow:auto;scrollbar-gutter:stable;overflow-anchor:none}
img,canvas{aspect-ratio:4/3;object-fit:contain;display:block;background:#10141a}
#centerControls{position:sticky;top:0;z-index:5;background:#171b22;border:1px solid #465162;padding:12px;box-sizing:border-box}
#centerControls .control-row{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin:6px 0}
#centerControls label{white-space:nowrap}#centerControls input{width:100px;padding:8px}
#centerMachine{min-width:180px;max-width:100%}
#centerReason{color:#ffcf80;min-height:1.5em}#centerProgress{white-space:pre-line;line-height:1.5;height:4.5em;overflow:auto}#centerCounts{white-space:pre-line;line-height:1.5;height:3em;overflow:auto}#centerControls small{color:#b8c5d6}button:disabled{opacity:.55}
@media(max-height:700px){#centerControls{position:relative}}
</style>
<h2>2카메라 공통 Ground XY 검증</h2>
<p>작업판 0.84×0.60m: A=(0,0), B=(0.84,0), C=(0.84,0.60), D=(0,0.60). 두 영상에서 같은 물리적 꼭짓점을 사용하세요.</p>
<p>Person 빨간 십자 / Machinery 자홍색 십자: bbox bottom-center. 실제 접지점은 미검증이며 가림에 따라 부정확할 수 있습니다.
판 밖·경계 잘림은 유효 거리에서 제외합니다. NORMAL은 안전 의미가 아닙니다. 위험 이벤트·제어 출력 없음.</p>
<p id="summary"></p><main><section><h3>Camera 1 · C922</h3><img src="/video/0"><pre id="s0"></pre></section>
<section><h3>Camera 2 · Logitech</h3><img src="/video/1"><pre id="s1"></pre><button onclick="calibrateStart()">Camera 2 보정 프레임 고정</button></section></main>
<div id="cal" hidden><p>A→B→C→D 클릭 (Camera 1 보정은 변경 불가)</p><canvas id="canvas" width="640" height="480"></canvas><br>
<button onclick="points.pop();draw()">마지막 점 취소</button><button onclick="save()">Camera 2 보정 저장</button><button onclick="document.getElementById('cal').hidden=true">닫기</button><p id="calmsg"></p></div>
<h3>차체 중심 보정 진단 (자동 적용 안 함)</h3>
<p>먼저 차체 접지 사각형의 중심을 실측하여 작업판의 알려진 XY에 정렬하세요.
굴착기 자세·방향과 카메라를 고정하고, 각 카메라의 Machinery를 고정해 실측 중심 XY를 기록합니다.
붐 끝이나 차체 윗면을 중심으로 클릭하지 마세요. 표본을 최소 3개 다른 위치에서 수집한 뒤 별도 위치를 검증용으로 기록하세요.
고정 XY 보정이 이동 범위 전체에서 유효한지는 결과로 판단해야 합니다.</p>
<div id="centerControls">
<div class="control-row"><button id="centerStart" onclick="startCenter()">① 새 중심 진단 수집 시작</button><small>처음 시작할 때만 누릅니다. 기존 기록 초기화 전 확인합니다.</small></div>
<div class="control-row"><label>② 카메라 선택 <select id="centerCamera"><option value="0">Camera 1</option><option value="1">Camera 2</option></select></label><small>같은 위치에서는 X/Y와 표본 종류를 유지합니다.</small>
<button id="centerFreeze" onclick="freezeCenter()">③ 선택 카메라 Machinery 고정</button><small>실측 위치에 정렬한 뒤 누릅니다.</small></div>
<div class="control-row"><label>④ 고정 영상의 Machinery 선택 <select id="centerMachine"><option value="">먼저 ③에서 고정하세요</option></select></label><small>아래 고정 영상의 굴착기를 선택합니다.</small></div>
<div class="control-row"><span>⑤ 실측 중심 입력</span><label>X(m) <input id="centerX" type="number" min="0" max="0.84" step="0.001"></label>
<label>Y(m) <input id="centerY" type="number" min="0" max="0.60" step="0.001"></label><small>공통 원점 A 기준, X: 0~0.84 / Y: 0~0.60</small></div>
<div class="control-row"><label>⑥ 표본 종류 <select id="centerRole"><option value="fit">보정용</option><option value="check">별도 검증용</option></select></label><small>검증용은 보정값 계산에서 제외됩니다.</small>
<button id="centerRecord" onclick="recordCenter()" disabled>⑦ 표본 기록</button></div>
<div id="centerReason" role="status" aria-live="polite"></div>
<div id="centerProgress" aria-live="polite"></div><div id="centerCounts"></div>
</div>
<section><img id="centerImage" width="640" height="480" alt="Machinery를 고정하면 여기에 영상이 표시됩니다"></section>
<p>보정값 = 실측 중심 − 기존 bbox anchor의 평균. 검증용 표본은 보정값 계산에서 제외합니다.
수집 기록은 명시적인 새 수집 시작 또는 서버 재시작 시 초기화됩니다. 고정 영상만 5분 후 만료됩니다. 새로고침 시 같은 탭의 수집 기록을 다시 조회합니다.</p>
<pre id="centerMessage"></pre><main><section><h4>Camera 1 중심 진단</h4><pre id="centerReport0"></pre></section>
<section><h4>Camera 2 중심 진단</h4><pre id="centerReport1"></pre></section></main>
<h3>바닥점 클릭 진단 (YOLO와 독립)</h3>
<p>정지한 바닥 지점 비교용입니다. 프레임 고정 후 두 영상에서 같은 물리적 바닥점을 클릭하세요.
표시된 A/B/C/D가 동일한 물리적 꼭짓점인지 확인하세요. 여러 지점에서 반복 비교하세요.
진단 클릭은 보정 파일에 저장하지 않습니다. 고정 프레임은 5분 후 만료됩니다.</p>
<button onclick="freezeDiagnostic()">바닥점 진단 프레임 고정</button>
<main><section><h4>Camera 1</h4><canvas id="d0" width="640" height="480"></canvas></section>
<section><h4>Camera 2</h4><canvas id="d1" width="640" height="480"></canvas></section></main><pre id="diagnostic"></pre>
<h3>같은 객체의 카메라 간 좌표 비교</h3><p>두 프레임을 고정한 뒤 실제로 같은 객체를 각각 선택하세요. P/M 번호는 프레임 안에서만 유효합니다. 자동 매칭·Re-ID 없음.</p>
<button onclick="freezeCompare()">비교 프레임 고정</button><main><section><img id="f0"><select id="o0"></select></section><section><img id="f1"><select id="o1"></select></section></main>
<button onclick="compare()">선택 좌표 차이 계산</button><pre id="comparison"></pre>
<script>
const $=id=>document.getElementById(id);let token=null,points=[],background=null,comparisonToken=null;
async function post(url,data={}){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const s=await r.json();if(!r.ok)throw Error(s.error);return s;}
const ctx=$('canvas').getContext('2d');function draw(){if(!background)return;ctx.drawImage(background,0,0);points.forEach((p,i)=>{ctx.fillStyle='red';ctx.beginPath();ctx.arc(...p,5,0,Math.PI*2);ctx.fill();ctx.font='20px sans-serif';ctx.fillText('ABCD'[i],p[0]+8,p[1]);});$('calmsg').textContent=points.length<4?'다음 점: '+'ABCD'[points.length]:'네 점 확인 후 저장';}
async function calibrateStart(){try{const s=await post('/freeze',{camera:1});token=s.token;points=[];background=new Image();background.onload=()=>{$('cal').hidden=false;draw();};background.src='/frozen/'+token+'/1';}catch(e){alert(e.message);}}
$('canvas').onclick=e=>{if(points.length>=4)return;const r=$('canvas').getBoundingClientRect();points.push([(e.clientX-r.left)*640/r.width,(e.clientY-r.top)*480/r.height]);draw();};
async function save(){if(points.length!==4)return;try{await post('/calibrate',{token,points});$('cal').hidden=true;}catch(e){$('calmsg').textContent=e.message;}}
async function freezeCompare(){try{const s=await post('/compare/freeze');comparisonToken=s.token;s.results.forEach((r,i)=>{$('f'+i).src='/frozen/'+s.token+'/'+i;$('o'+i).replaceChildren();r.observations.forEach(o=>{const option=document.createElement('option');option.value=o.id;option.textContent=o.id+' XY='+JSON.stringify(o.xy)+' '+o.reliability;$('o'+i).appendChild(option);});});$('comparison').textContent='표시된 고정 프레임에서 동일 객체를 선택하세요.';}catch(e){$('comparison').textContent=e.message;}}
async function compare(){try{$('comparison').textContent=JSON.stringify(await post('/compare',{token:comparisonToken,left:$('o0').value,right:$('o1').value}),null,2);}catch(e){$('comparison').textContent=e.message;}}
let centerDataset=null,centerFrame=null,centerBusy=false,centerProgress=null,centerLive=null,centerError='',centerRecorded=false,centerFrameExpired=false;
try{centerDataset=sessionStorage.getItem('sayfeCenterDataset');}catch(e){}
function roleName(role){return role==='fit'?'보정용':'검증용';}
function centerXY(){const x=$('centerX'),y=$('centerY');if(x.value.trim()===''||y.value.trim()==='')return null;const xy=[Number(x.value),Number(y.value)];return x.validity.badInput||y.validity.badInput||!xy.every(Number.isFinite)||xy[0]<0||xy[0]>.84||xy[1]<0||xy[1]>.60?null:xy;}
function clearCenterFrame(){centerFrame=null;centerRecorded=false;centerFrameExpired=false;$('centerImage').removeAttribute('src');$('centerMachine').replaceChildren(new Option('먼저 ③에서 고정하세요',''));}
function centerRecordReason(){
 if(centerBusy)return '요청 처리 중입니다. 잠시 기다리세요.';
 if(!centerDataset)return '① 새 중심 진단 수집을 먼저 시작하세요.';
 if(centerRecorded)return '이 고정 영상의 표본을 기록했습니다. 다른 카메라를 선택하거나 ③에서 다시 고정하세요.';
 if(!centerFrame){const i=Number($('centerCamera').value);const reason=centerLive?.cameras?.[i]?.center_freeze_reason;return '③에서 선택 카메라 Machinery를 고정하세요.'+(centerError?' 마지막 고정 실패: '+centerError:(reason?' 현재 고정 불가: '+reason:''));}
 if(centerFrame.camera!==Number($('centerCamera').value))return '카메라가 변경되었습니다. ③에서 다시 고정하세요.';
 if(Date.now()>=centerFrame.expiresAt||centerFrameExpired)return '고정 영상이 만료되었습니다. 기록은 유지됩니다. ③에서 다시 고정하세요.';
 if(!$('centerMachine').value)return '④ 고정 영상의 Machinery를 선택하세요.';
 if(!centerFrame.machines.some(o=>o.id===$('centerMachine').value))return '선택한 Machinery가 고정 영상에 없습니다.';
 if($('centerX').value.trim()===''||$('centerY').value.trim()==='')return '⑤ 실측 중심 X와 Y를 모두 입력하세요.';
 if(!centerXY())return '⑤ 실측 좌표 범위 오류: X는 0~0.84m, Y는 0~0.60m의 유한한 값이어야 합니다.';
 if(!['fit','check'].includes($('centerRole').value))return '⑥ 보정용 또는 검증용을 선택하세요.';
 const count=centerProgress?.counts?.[centerFrame.camera]?.total;
 if(count>=30)return '카메라별 표본 최대 30개에 도달했습니다.';
 return '';
}
function renderCenterReport(i,r){let lines=['보정용 표본: '+r.training_count,'보정 후보 ΔX/ΔY(m): '+JSON.stringify(r.offset_m)];if(r.offset_m)lines.push('보정 위치 수: '+r.training_locations,'보정용 잔여 RMS / 최대(cm): '+r.training_rms_cm.toFixed(2)+' / '+r.training_max_cm.toFixed(2));lines.push('별도 검증 표본: '+r.validation_count,'별도 검증 최대 오차(cm): '+(r.validation_max_cm==null?'미검증':r.validation_max_cm.toFixed(2)),r.note,'표본 상세: '+JSON.stringify(r.samples,null,2));$('centerReport'+i).textContent=lines.join('\n');}
function updateCenterUI(){
 const reason=centerRecordReason();$('centerRecord').disabled=Boolean(reason);$('centerReason').textContent=reason?'기록 불가: '+reason:'기록 가능: ⑦ 표본 기록을 누르세요.';
 $('centerFreeze').disabled=centerBusy||!centerDataset;$('centerStart').disabled=centerBusy;$('centerCamera').disabled=centerBusy;$('centerMachine').disabled=centerBusy||!centerFrame;['centerX','centerY','centerRole'].forEach(id=>{$(id).disabled=centerBusy;});
 const progress=centerProgress;if(!progress){$('centerCounts').textContent='수집 기록 조회 전';$('centerProgress').textContent=centerDataset?'기존 수집 기록을 확인 중입니다.':'다음 작업: ① 새 중심 진단 수집 시작';return;}
 $('centerCounts').textContent=progress.counts.map((c,i)=>'Camera '+(i+1)+': 보정용 '+c.fit+'개 / 검증용 '+c.check+'개 (총 '+c.total+'개)').join('\n');
 const xy=centerXY(),role=$('centerRole').value;
 if(!xy){$('centerProgress').textContent='현재 위치: 실측 X/Y 미입력 또는 범위 오류. 카메라별 표본 수는 위 기록 기준입니다.';return;}
 const locations=[];progress.summaries.forEach(r=>r.samples.filter(s=>s.role===role).forEach(s=>{const key=JSON.stringify(s.center_xy);if(!locations.includes(key))locations.push(key);}));
 const key=JSON.stringify(xy),index=locations.indexOf(key),done=progress.summaries.map(r=>r.samples.some(s=>s.role===role&&s.center_xy[0]===xy[0]&&s.center_xy[1]===xy[1]));
 let next;if(done.every(Boolean))next='양쪽 기록 완료. 다음 실측 위치로 이동하고 X/Y를 변경한 뒤 다시 고정하세요.';else{const i=done[0]?1:0;next='굴착기를 움직이지 말고 Camera '+(i+1)+'를 선택해 ③ Machinery 고정 후 기록하세요.';}
 $('centerProgress').textContent='현재 위치: '+(index<0?locations.length+1:index+1)+'번째 '+roleName(role)+' 위치 ('+xy.join(', ')+')m\n'+done.map((v,i)=>'Camera '+(i+1)+': '+(v?'기록 완료':'기록 대기')).join(' / ')+'\n다음 작업: '+next;
}
async function refreshCenterProgress(){if(!centerDataset)return;const r=await fetch('/center/progress?dataset='+encodeURIComponent(centerDataset));const s=await r.json();if(!r.ok)throw Error(s.error);centerProgress=s;s.summaries.forEach((r,i)=>renderCenterReport(i,r));updateCenterUI();}
async function startCenter(){if(centerBusy)return;if(centerDataset&&!confirm('기존 수집 기록을 초기화하고 새 수집을 시작할까요?'))return;centerBusy=true;updateCenterUI();try{const s=await post('/center/start',{previous:centerDataset});centerDataset=s.token;try{sessionStorage.setItem('sayfeCenterDataset',s.token);}catch(e){}clearCenterFrame();centerProgress=s;centerError='';s.summaries.forEach((r,i)=>renderCenterReport(i,r));$('centerMessage').textContent='새 수집 시작. ② 카메라 선택 → ③ Machinery 고정 → ④ 대상 선택 → ⑤ 실측 좌표 → ⑥ 종류 → ⑦ 기록 순서로 진행하세요.';}catch(e){$('centerMessage').textContent=e.message;}finally{centerBusy=false;updateCenterUI();}}
async function freezeCenter(){if(centerBusy)return;centerBusy=true;clearCenterFrame();centerError='';updateCenterUI();try{if(!centerDataset)throw Error('① 새 중심 진단 수집을 먼저 시작하세요');const s=await post('/center/freeze',{dataset:centerDataset,camera:Number($('centerCamera').value)});centerFrame={token:s.token,camera:s.camera,machines:s.machines,expiresAt:Date.now()+s.expires_seconds*1000};$('centerImage').src='/frozen/'+s.token+'/'+s.camera;$('centerMachine').replaceChildren(new Option('굴착기를 선택하세요',''));s.machines.forEach(o=>{const option=new Option(o.id+' 기존 XY='+JSON.stringify(o.xy),o.id);$('centerMachine').appendChild(option);});$('centerMessage').textContent='Camera '+(s.camera+1)+' 고정 완료. ④에서 고정 영상의 Machinery를 선택하세요. X/Y·표본 종류는 유지됩니다.';}catch(e){centerError=e.message;$('centerMessage').textContent='고정 실패: '+e.message;}finally{centerBusy=false;updateCenterUI();}}
async function recordCenter(){if(centerRecordReason())return;centerBusy=true;updateCenterUI();try{const camera=centerFrame.camera,role=$('centerRole').value;const s=await post('/center/sample',{token:centerFrame.token,machinery:$('centerMachine').value,center_xy:centerXY(),role});centerProgress=s.progress;s.progress.summaries.forEach((r,i)=>renderCenterReport(i,r));centerRecorded=true;const count=s.progress.counts[camera][role];const xy=centerXY();const other=s.progress.summaries[1-camera].samples.some(p=>p.role===role&&p.center_xy[0]===xy[0]&&p.center_xy[1]===xy[1]);$('centerMessage').textContent='Camera '+(camera+1)+' '+roleName(role)+' 표본 '+count+'개 기록 완료. '+(other?'양쪽 카메라가 이 위치를 기록했습니다. 다음 위치로 이동하세요.':'굴착기를 움직이지 말고 Camera '+(2-camera)+'를 기록하세요.');}catch(e){$('centerMessage').textContent='기록 실패: '+e.message;if(e.message.includes('고정 영상이 만료'))centerFrameExpired=true;if(e.message.includes('이미 기록한 검출'))centerRecorded=true;try{await refreshCenterProgress();}catch(ignored){} }finally{centerBusy=false;updateCenterUI();}}
$('centerCamera').onchange=()=>{clearCenterFrame();centerError='';$('centerMessage').textContent='카메라 변경: X/Y와 표본 종류, 기존 기록은 유지합니다. ③에서 새 카메라 영상을 고정하세요.';updateCenterUI();};
['centerX','centerY','centerRole','centerMachine'].forEach(id=>{$(id).addEventListener('input',updateCenterUI);$(id).addEventListener('change',updateCenterUI);});
updateCenterUI();if(centerDataset)refreshCenterProgress().catch(e=>{$('centerMessage').textContent=e.message;});setInterval(updateCenterUI,1000);
let diagnosticToken=null,diagnosticImages=[null,null],diagnosticPoints=[null,null],diagnosticVersion=0,diagnosticRequest=0;
function drawDiagnostic(i){const ctx=$('d'+i).getContext('2d');ctx.clearRect(0,0,640,480);if(!diagnosticImages[i])return;ctx.drawImage(diagnosticImages[i],0,0);const p=diagnosticPoints[i];if(p){ctx.strokeStyle='#ff3030';ctx.lineWidth=2;ctx.beginPath();ctx.arc(p[0],p[1],7,0,Math.PI*2);ctx.stroke();}}
async function freezeDiagnostic(){const version=++diagnosticVersion;diagnosticToken=null;diagnosticImages=[null,null];diagnosticPoints=[null,null];[0,1].forEach(drawDiagnostic);try{const s=await post('/diagnostic/freeze');if(version!==diagnosticVersion)return;diagnosticToken=s.token;$('diagnostic').textContent=s.note+' | 프레임 시각 차이 '+s.skew_seconds.toFixed(3)+'초';[0,1].forEach(i=>{const img=new Image();img.onload=()=>{if(version!==diagnosticVersion)return;diagnosticImages[i]=img;drawDiagnostic(i);};img.src='/frozen/'+s.token+'/'+i;});}catch(e){if(version===diagnosticVersion)$('diagnostic').textContent=e.message;}}
[0,1].forEach(i=>{$('d'+i).onclick=async e=>{if(!diagnosticToken||!diagnosticImages[i])return;const r=$('d'+i).getBoundingClientRect();diagnosticPoints[i]=[(e.clientX-r.left)*640/r.width,(e.clientY-r.top)*480/r.height];drawDiagnostic(i);const version=diagnosticVersion,request=++diagnosticRequest;try{const s=await post('/diagnostic/clicks',{token:diagnosticToken,points:diagnosticPoints});if(version!==diagnosticVersion||request!==diagnosticRequest)return;let lines=s.points.map((p,j)=>'Camera '+(j+1)+': '+(p?('영상 '+p.pixel.map(v=>v.toFixed(1)).join(', ')+' → '+(p.xy_m?'X='+p.xy_m[0].toFixed(4)+' Y='+p.xy_m[1].toFixed(4)+' m':'변환 불가')+' | '+p.note):'클릭 대기'));if(s.difference){const d=s.difference;lines.push('Camera 2 - Camera 1: ΔX='+d.dx_m.toFixed(4)+'m, ΔY='+d.dy_m.toFixed(4)+'m, 차이='+d.distance_cm.toFixed(2)+'cm');}lines.push(s.note);$('diagnostic').textContent=lines.join('\n');}catch(e){if(version===diagnosticVersion)$('diagnostic').textContent=e.message;}};});
async function poll(){try{const s=await (await fetch('/status')).json();centerLive=s;updateCenterUI();$('summary').textContent=s.state+' | '+s.note+' | 유효 거리 '+JSON.stringify(s.valid_distances);s.cameras.forEach((c,i)=>{$('s'+i).textContent=JSON.stringify(c,null,2);});}catch(e){$('summary').textContent='서버 연결 실패';}}
poll();setInterval(poll,1000);
</script></html>'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sources',nargs=2,default=SOURCES,help='Camera 1/2의 안정된 by-id 장치 경로')
    parser.add_argument('--port',type=int,default=5004)
    parser.add_argument('--conf',type=float,default=.25)
    parser.add_argument('--stale',type=float,default=1.,help='관측 유효기간(초)')
    parser.add_argument('--max-skew',type=float,default=.25,help='좌표 비교 시 최대 시각 차이(초)')
    args=parser.parse_args()
    if not 1<=args.port<=65535 or not 0<=args.conf<=1 or not np.isfinite([args.stale,args.max_skew]).all() or min(args.stale,args.max_skew)<=0:
        parser.error('포트·confidence·관측 시간 설정을 확인하세요')
    if Path(args.sources[0]).resolve()==Path(args.sources[1]).resolve():
        parser.error('서로 다른 카메라를 지정하세요')
    # 다른 카메라 프로세스를 종료하거나 경쟁해서 열지 않는다.
    for source in args.sources:
        if Path(source).exists():
            try:
                check=subprocess.run(['fuser',str(Path(source).resolve())],capture_output=True,text=True)
            except OSError as exc:
                parser.error('카메라 점유 확인 실패: '+str(exc))
            if check.returncode==0:
                parser.error(f'카메라 사용 중: {source}, PID {check.stdout.strip()}. 기존 프로세스는 종료하지 않았습니다')
            if check.returncode!=1 or check.stderr.strip():
                parser.error('카메라 점유를 확인할 수 없습니다: '+check.stderr.strip())
    import torch
    from ultralytics import YOLO
    weights=ROOT/'yolo26m.pt'
    if not weights.is_file(): parser.error('기존 모델 파일이 없습니다')
    model=YOLO(str(weights))
    if model.names.get(5)!='Person' or model.names.get(8)!='machinery':
        parser.error('기존 Person=5, machinery=8 모델이 필요합니다')
    device=0 if torch.cuda.is_available() else 'cpu'
    captures=[LatestCapture(source) for source in args.sources]
    app,infer,stop=build_app(args,captures,model,device)
    worker=threading.Thread(target=infer,daemon=True)
    try:
        for cap in captures: cap.start()
        worker.start()
        print(f'웹: http://localhost:{args.port} | 모델 1회 로드 | 장치: {args.sources}',flush=True)
        app.run(host='0.0.0.0',port=args.port,threaded=True,use_reloader=False)
    finally:
        stop.set()
        worker.join(timeout=5)
        for cap in captures: cap.stop()


if __name__=='__main__':
    main()
