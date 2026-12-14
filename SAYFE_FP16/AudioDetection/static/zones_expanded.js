const byId = id => document.getElementById(id);
const fpsText = value => Number.isFinite(value) ? value.toFixed(1) : '—';
let latestVision = null;
let statusConnected = false;
let resetBusy = false;
let resetNotice = '';
let resetEpisode = null;

function renderReset(vision) {
  if (vision?.episode_id !== resetEpisode) {
    byId('reset-confirm').checked = false;
    resetNotice = '';
    resetEpisode = vision?.episode_id || null;
  }
  const allowed = Boolean(statusConnected && vision?.hazard_latched && vision?.episode_id &&
    vision?.site_state === 'SAFE' && vision?.reset_allowed &&
    vision?.admin_reset_status !== 'WRITE_PENDING');
  byId('reset-confirm').disabled = resetBusy || !allowed;
  byId('reset-button').disabled = resetBusy || !allowed || !byId('reset-confirm').checked;
  byId('reset-reason').textContent = !statusConnected ? '상태 연결 불가' : resetBusy ? 'RESET 처리 중' :
    resetNotice || (!vision?.hazard_latched ? '해제할 위험 이력 없음' :
    vision.admin_reset_status === 'WRITE_PENDING' ? 'BLE 전송 결과 대기 중' :
    allowed ? '체크 후 RESET 가능' : `안전 조건 대기: ${vision.reset_block_reason || '현재 SITE SAFE 확인 필요'}`);
}
const zones = byId('zones');
const buildings = {A: '208동', B: '104동'};
function setCollapsedZone(zoneId) {
  zones.dataset.collapsedZone = zoneId;
  for (const [id, name] of Object.entries(buildings)) {
    const button = byId(`toggle-zone-${id.toLowerCase()}`);
    const collapsed = id === zoneId;
    button.textContent = collapsed ? (id === 'B' ? '◂' : '▸') : '▾';
    button.dataset.collapsed = String(collapsed);
    button.setAttribute('aria-label', `${name} ${collapsed ? '펼치기' : '접기'}`);
    button.title = `${name} ${collapsed ? '펼치기' : '접기'}`;
    button.setAttribute('aria-expanded', String(!collapsed));
  }
}
for (const id of Object.keys(buildings)) {
  byId(`toggle-zone-${id.toLowerCase()}`).addEventListener('click', () => {
    setCollapsedZone(zones.dataset.collapsedZone === id ? '' : id);
  });
}

function render(data) {
  const vision = data.vision || {};
  statusConnected = true;
  latestVision = vision;
  renderReset(vision);
  for (const id of ['CAM1', 'CAM2']) {
    const camera = (vision.cameras || []).find(row => row.id === id);
    byId(`people-${id}`).textContent = Number.isInteger(camera?.person_count) ? camera.person_count : '—';
    byId(`fps-${id}`).textContent = fpsText(camera?.inference_fps);
  }
  byId('fps-CAM3').textContent = data.camera3?.state === 'LIVE' ? fpsText(data.camera3.fps) : '—';

  for (const zone of data.zones) {
    const card = document.querySelector(`.zone[data-zone="${zone.id}"]`);
    const members = data.cameras.filter(camera => camera.zone === zone.id);
    const videos = card.querySelector('.video-grid');
    for (const camera of members) {
      const video = document.querySelector(`.video-card img[src="/video/${camera.id}"]`)?.closest('.video-card');
      if (video) videos.append(video);
    }
    videos.classList.toggle('is-single', members.length === 1);
  }

  const camera3Zone = data.cameras.find(camera => camera.id === 'CAM3')?.zone;
  const camera3Card = document.querySelector(`.zone[data-zone="${camera3Zone}"]`);
  if (camera3Card) camera3Card.querySelector('.video-grid').after(byId('camera3-message'));

  for (const zone of data.zones) {
    const card = document.querySelector(`.zone[data-zone="${zone.id}"]`);
    const members = data.cameras.filter(camera => camera.zone === zone.id);
    const explosion = zone.hazards.some(hazard => hazard.kind === 'explosion');
    const excavator = vision.excavator_danger && vision.excavator_zone === zone.id;
    const danger = explosion || excavator;
    const clear = members.length > 0 && members.every(camera => camera.state !== 'UNKNOWN');
    card.dataset.state = danger ? 'DANGER' : clear ? 'CLEAR' : 'UNKNOWN';
    card.querySelector('.zone-state').textContent = danger
      ? [excavator && '굴착기 위험 발생', explosion && '폭발음 감지'].filter(Boolean).join(' · ')
      : clear ? '관측 정상' : '입력 확인 중';
  }
  byId('camera3-message').textContent = data.camera3?.state === 'LIVE' ? '' :
    data.camera3?.error || 'CAM3 영상 입력을 기다리고 있습니다.';
}

async function poll() {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 4000);
  try {
    const response = await fetch('/api/status', {cache: 'no-store', signal: controller.signal});
    if (!response.ok) throw Error(`HTTP ${response.status}`);
    render(await response.json());
  } catch (error) {
    statusConnected = false;
    renderReset(latestVision);
    for (const id of ['CAM1', 'CAM2']) {
      byId(`people-${id}`).textContent = '—';
      byId(`fps-${id}`).textContent = '—';
    }
    byId('fps-CAM3').textContent = '—';
    for (const card of document.querySelectorAll('.zone')) {
      card.dataset.state = 'UNKNOWN';
      card.querySelector('.zone-state').textContent = '연결 확인 필요';
    }
    byId('camera3-message').textContent = error.message;
  } finally {
    clearTimeout(timeout);
    setTimeout(poll, 1000);
  }
}
byId('reset-confirm').addEventListener('change', () => renderReset(latestVision));
byId('reset-button').addEventListener('click', async () => {
  if (byId('reset-button').disabled || !latestVision?.episode_id) return;
  const episodeId = latestVision.episode_id;
  resetBusy = true;
  resetNotice = '';
  renderReset(latestVision);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch('/api/admin/reset', {
      method: 'POST', cache: 'no-store', signal: controller.signal,
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({episode_id: episodeId, confirm_all_workers_safe: true}),
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'RESET 요청이 거절됐습니다.');
    byId('reset-confirm').checked = false;
    resetNotice = result.admin_reset_status === 'WRITE_PENDING' ? 'RESET 요청 접수 · BLE 전송 대기' :
      result.admin_reset_status === 'VISION_RELEASED_NO_BLE' ? '위험 이력 해제 · BLE 미전송' :
      '위험 이력 해제 · 장치 적용 여부 확인 필요';
  } catch (error) {
    resetNotice = error.name === 'AbortError' ? 'RESET 응답 시간 초과 · 상태를 다시 확인하세요.' : error.message;
  } finally {
    clearTimeout(timeout);
    resetBusy = false;
    renderReset(latestVision);
  }
});
poll();
