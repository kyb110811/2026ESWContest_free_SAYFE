const VALID_STATES = new Set(["UNKNOWN", "SAFE", "DANGER"]);
const REASONS = {
  PERSON_NOT_DETECTED: "최신 영상에서 Person이 검출되지 않았습니다.",
  PERSON_IN_EXCAVATOR_BOX: "사람 박스가 굴착기 확장 위험영역에 들어왔습니다.",
  PERSON_OUTSIDE_EXCAVATOR_BOX: "사람 박스가 굴착기 확장 위험영역 밖에 있습니다.",
  EXCAVATOR_NOT_DETECTED: "굴착기 미검출 · 이 카메라의 사람 상태는 판정하지 않습니다.",
  INVALID_PERSON_BBOX: "사람 박스를 확인할 수 없습니다.",
  FUSED_PERSON_DANGER: "카메라별 상태를 결합한 결과 위험한 작업자가 있습니다.",
  FUSED_PERSON_SAFE: "작업자별 결합 상태가 SAFE입니다.",
  PERSON_STATE_UNKNOWN: "양쪽 관측으로 상태를 판단할 수 없는 작업자가 있습니다.",
  NO_JUDGED_PERSONS: "현재 작업자 관측이 없습니다.",
  OBSERVED_PERSONS_OUTSIDE_ZONE: "유효한 작업자 Ground 위치가 모두 Zone 밖에 있습니다.",
  INSUFFICIENT_POSITION_EVIDENCE: "Person은 검출됐지만 위치를 신뢰할 수 없어 위험으로 처리합니다.",
  INVALID_PERSON_GROUND: "Person Ground 위치 판정 불가",
  CALIBRATION_UNAVAILABLE: "유효한 Calibration이 없습니다.",
  CALIBRATION_CHANGED: "보정 변경 후 새 관측을 기다리고 있습니다.",
  RESULT_STALE: "최신 관측이 만료됐습니다.", NO_RESULT: "검출 결과 대기",
  INFERENCE_UNAVAILABLE: "추론 상태 확인 불가", INFERENCE_FAILED: "추론 오류",
  CAMERA_WAITING: "카메라 입력 대기", CAMERA_OPENING: "카메라 연결 중", CAMERA_STALE: "카메라 입력 만료",
  CAMERA_FAULT: "카메라 장애", CAMERA_STOPPED: "카메라 중단", PROCESS_STOPPED: "서버 중단",
  HAZARD_LATCHED_NO_AUTOMATIC_CLEAR: "이전 위험 이력이 남아 있습니다.",
  HAZARD_HISTORY_PENDING_RESET: "이전 위험 이력이 남아 있습니다. 현재 판정과 별도로 RESET할 수 있습니다.",
  ZONE_CLEAR_RESET_CANDIDATE: "현재 사람별 결합 SAFE · 관리자 확인 후 RESET 가능",
  OBSERVATION_FAULT: "최신 관측이 부족해 현재 판정을 표시하지 않습니다.",
  NO_ASSESSMENT: "위험판정 대기",
};
const DESCRIPTIONS = { SAFE: "사람별 결합 판정 SAFE", DANGER: "위험 확인 필요", UNKNOWN: "판정 없음" };

export function displayState(state) {
  return state === "SAFE" || state === "DANGER" ? state : "UNKNOWN";
}

export function acceptSnapshot(current, incoming) {
  if (!current?.run_id || current.run_id !== incoming?.run_id) return true;
  if (Number.isFinite(current.revision) && Number.isFinite(incoming.revision)) {
    if (incoming.revision !== current.revision) return incoming.revision > current.revision;
  }
  return !(Number.isFinite(current.decision_ns) && Number.isFinite(incoming.decision_ns) &&
           incoming.decision_ns < current.decision_ns);
}

export function stateTone(state) {
  return state === "SAFE" ? "safe" : state === "DANGER" ? "danger" : "warning";
}

const PERSON_MAP_COLORS = ["#0759c8", "#e36b00", "#5b21b6", "#007c9c", "#313e9c", "#8050d1"];
const PERSON_LABEL_COLLATOR = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

export function personMapColor(label) {
  const match = /^person(\d+)$/i.exec(String(label));
  if (match && Number(match[1]) >= 1) return PERSON_MAP_COLORS[(Number(match[1]) - 1) % PERSON_MAP_COLORS.length];
  let hash = 0;
  for (const character of String(label)) hash = (hash * 31 + character.codePointAt(0)) >>> 0;
  return PERSON_MAP_COLORS[hash % PERSON_MAP_COLORS.length];
}

export function formatNumber(value, digits = 1) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "—";
}

export function groundObservations(snapshot, connected = true) {
  return (snapshot?.cameras || []).flatMap(camera => {
    const current = Boolean(connected && snapshot.running && snapshot.inference_alive && !snapshot.pipeline_error &&
      camera.observation_valid && camera.ground?.observation_valid && camera.ground?.valid);
    return (camera.result?.risk_assessment?.persons || []).map(person => {
      const xy = current && Array.isArray(person.xy) && person.xy.length === 2 &&
        person.xy.every(value => typeof value === "number" && Number.isFinite(value)) ? person.xy : null;
      const anchor = current && Array.isArray(person.anchor) && person.anchor.length === 2 &&
        person.anchor.every(value => typeof value === "number" && Number.isFinite(value)) ? person.anchor : null;
      return { camera: camera.id, label: person.person_id || "—", anchor, xy,
        state: current ? displayState(person.state) : "UNKNOWN",
        inMap: Boolean(xy && xy[0] >= 0 && xy[0] <= 0.84 && xy[1] >= 0 && xy[1] <= 0.60) };
    });
  });
}

export function excavatorGroundObservations(snapshot, connected = true) {
  return (snapshot?.cameras || []).flatMap(camera => {
    const current = Boolean(connected && snapshot.running && snapshot.inference_alive && !snapshot.pipeline_error &&
      camera.observation_valid && camera.ground?.observation_valid && camera.ground?.valid);
    if (!current) return [];
    return (camera.ground.excavators || []).map(excavator => {
      const xy = Array.isArray(excavator.xy) && excavator.xy.length === 2 &&
        excavator.xy.every(value => typeof value === "number" && Number.isFinite(value)) ? excavator.xy : null;
      return { camera: camera.id, xy,
        withinCalibration: Boolean(excavator.within_calibration),
        inMap: Boolean(excavator.within_calibration && xy &&
          xy[0] >= 0 && xy[0] <= 0.84 && xy[1] >= 0 && xy[1] <= 0.60) };
    });
  });
}

export function combinedExcavatorGround(snapshot, connected = true) {
  const observations = excavatorGroundObservations(snapshot, connected).filter(item => item.withinCalibration && item.xy);
  const cam1 = observations.find(item => item.camera === "CAM1");
  const cam2 = observations.find(item => item.camera === "CAM2");
  if (!cam1 || !cam2) return null;
  const xy = [cam2.xy[0], cam1.xy[1]];
  return xy[0] >= 0 && xy[0] <= 0.84 && xy[1] >= 0 && xy[1] <= 0.60 ? { xy } : null;
}

export function combinedExcavatorDangerZone(snapshot, connected = true) {
  const excavator = combinedExcavatorGround(snapshot, connected);
  return excavator ? { xy: excavator.xy, radiusM: 0.25 } : null;
}

export function compareGroundObservations(a, b) {
  if (a.label === "—" && b.label !== "—") return 1;
  if (b.label === "—" && a.label !== "—") return -1;
  return PERSON_LABEL_COLLATOR.compare(String(a.label), String(b.label)) ||
    PERSON_LABEL_COLLATOR.compare(String(a.camera), String(b.camera));
}

export function reasonText(reasons) {
  return [...new Set((reasons || []).map(reason => REASONS[reason] || "관측 근거의 추가 확인이 필요합니다."))].join(" ");
}

export function latchDetails(snapshot) {
  const triggers = new Map();
  for (const evidence of Object.values(snapshot?.trigger_evidence || {})) {
    for (const person of evidence.fused_persons || []) {
      if (person.state === "DANGER") triggers.set(person.track_id || person.person_id, person);
    }
  }
  return [...triggers].map(([trackId, person]) => {
    const current = (snapshot.persons || []).find(row => (row.track_id || row.person_id) === trackId);
    const name = current ? person.person_id === current.person_id ? person.person_id :
      `당시 ${person.person_id} → 현재 ${current.person_id}` : `당시 ${person.person_id} · 현재 추적 종료`;
    const states = Object.entries(person.camera_states || {}).map(([cid, state]) => `${cid} ${displayState(state)}`).join(" / ");
    return `${name}: ${states}`;
  }).join("; ");
}

export function riskPresentation(snapshot, connected = true) {
  const reported = displayState(snapshot?.risk);
  const retainedDanger = reported === "DANGER";
  const available = connected && snapshot?.running && snapshot?.inference_alive && !snapshot?.pipeline_error;
  let state = reported;
  if (!available && !retainedDanger) state = "UNKNOWN";
  const reasons = snapshot?.reasons;
  let reason = reasonText(reasons);
  if (!connected) reason = retainedDanger ? "상태 연결이 끊겼습니다. 마지막 위험 판정을 유지하며 현재 관측은 확인할 수 없습니다." : "상태 연결이 끊겨 현재 안전을 확인할 수 없습니다.";
  return { state, tone: stateTone(state), description: !connected && retainedDanger ? "마지막 확인 위험" : available ? DESCRIPTIONS[state] : "관측 연결 불가", reason: reason || "유효한 관측 근거를 기다리고 있습니다." };
}

export function resetPresentation(snapshot, connected = true) {
  const history = snapshot?.hazard_latched && snapshot?.episode_id;
  const enabled = Boolean(connected && history && snapshot.site_state === "SAFE" && snapshot.reset_allowed &&
    snapshot.admin_reset_status !== "WRITE_PENDING");
  const reason = !connected ? "상태 연결 불가 · RESET 사용 불가" : !history ? "해제할 위험 이력 없음" :
    snapshot.admin_reset_status === "WRITE_PENDING" ? "RESET 전송 결과를 기다리는 중입니다." :
    enabled ? "작업자 이탈을 확인하고 확인란을 체크하세요." :
    !snapshot?.reset_allowed ? `RESET 안전 조건 대기: ${snapshot?.reset_block_reason || "관측 확인 중"}` :
    `현재 SITE는 ${displayState(snapshot.site_state)}입니다. SAFE가 확인돼야 RESET할 수 있습니다.`;
  return { enabled, reason };
}

export function cameraPresentation(camera, snapshot, connected = true) {
  const valid = Boolean(connected && snapshot?.running && snapshot?.inference_alive && !snapshot?.pipeline_error && camera?.observation_valid && camera?.health === "OBSERVING");
  const state = valid ? displayState(camera?.risk) : "UNKNOWN";
  return { valid, state, tone: stateTone(state), reason: connected ? reasonText(camera?.risk_reasons) || "최신 관측을 기다리고 있습니다." : "서버 연결 불가 · 마지막 영상", fps: valid ? formatNumber(camera.inference_fps) : "—" };
}

export function nodePresentation(snapshot, connected = true) {
  const vision = !connected ? { text: "확인 불가", tone: "warning" } : !snapshot?.running || !snapshot?.inference_alive ? { text: "관측 불가", tone: "danger" } : snapshot.observation === "OBSERVING" ? { text: "관측 정상", tone: "safe" } : { text: "일부 관측 불가", tone: "warning" };
  const external = key => ({ text: !connected ? "확인 불가" : snapshot?.external?.[key] === "미연결" ? "미연결" : "연결 미확인", tone: "muted" });
  const ble = snapshot?.excavator_ble;
  const control = !connected || !ble?.enabled ? external("control") :
    ble.heartbeat_status === "ONLINE" ? { text: "ESP32 ONLINE", tone: "safe" } :
    ble.heartbeat_status === "HEARTBEAT_LOST" ? { text: "Heartbeat 끊김", tone: "danger" } :
    ble.heartbeat_status === "TIMEOUT" ? { text: "Heartbeat TIMEOUT", tone: "danger" } :
    ble.heartbeat_status === "NOTIFY_ERROR" ? { text: "알림 구독 오류", tone: "danger" } :
    ble.connected ? { text: "Heartbeat 대기", tone: "warning" } :
    ble.last_error ? { text: "BLE 연결 오류", tone: "warning" } : { text: "BLE 연결 대기", tone: "warning" };
  const audio = !connected ? { text: "확인 불가", tone: "warning" } :
    snapshot?.external?.audio === "연결" ? { text: "오디오 감지 실행", tone: "safe" } :
    snapshot?.external?.audio === "준비 중" ? { text: "오디오 모델 준비 중", tone: "warning" } :
    snapshot?.external?.audio === "오류" ? { text: "오디오 감지 오류", tone: "danger" } : external("audio");
  return { vision, audio, control, sensor: external("esp32"), auracast: external("auracast") };
}

export function controlRequestText(snapshot, connected = true) {
  if (!connected) return "BLE 상태 확인 불가";
  const ble = snapshot?.excavator_ble;
  if (!ble?.enabled) return "미연결 · 전송 없음";
  if (ble.last_error) return `${ble.command || "BLE"} 전송 대기 · ${ble.last_error}`;
  if (ble.pending) return `${ble.command} 전송 대기`;
  return ble.last_sent ? `${ble.last_sent} BLE 전송 완료` : "BLE 명령 대기";
}

export function resetResultNotice(snapshot) {
  if (snapshot?.admin_reset_status === "WRITE_PENDING") return "RESET 요청 접수 · BLE 전송 대기 · 위험 제한 유지";
  if (snapshot?.admin_reset_status === "VISION_RELEASED_CONTROL_UNVERIFIED")
    return "위험 이력 해제 · BLE 쓰기 완료 · ESP32 ACK/실제 제한 해제 미검증";
  if (snapshot?.admin_reset_status === "VISION_RELEASED_NO_BLE")
    return "위험 이력 해제 · BLE reset 미전송 · ESP32 제어 상태 미확인";
  return "RESET 중단 · 위험 제한 유지";
}

export function eventSummary(event) {
  const camera = event.camera_id ? `${event.camera_id} · ` : "";
  const labels = {
    risk_candidate: "사람별 위험 확인 중",
    hazard_latched: "위험 이력 시작",
    hazard_reset: "위험 이력 해제 · ESP32 ACK/제어 상태 미검증",
    admin_reset_requested: "관리자 RESET 요청",
    admin_reset_validation: event.accepted ? "RESET 안전 조건 통과" : "RESET 안전 조건 거절",
    admin_reset_transmission: `ESP32 reset ${event.status || "전송 상태 확인 중"}`,
    admin_reset_ack: "ESP32 명령 ACK 미검증",
    admin_reset_release_result: event.status === "VISION_RELEASED_CONTROL_UNVERIFIED" ?
      "위험 이력 해제 · 실제 제한 해제 미검증" : event.status === "VISION_RELEASED_NO_BLE" ?
      "위험 이력 해제 · BLE reset 미전송" : "RESET 중단 · 위험 제한 유지",
    vision_risk_changed: `최종 ${displayState(event.risk)}${event.zone ? ` · ${event.zone}구역` : ""} · SITE ${displayState(event.site_state)}`,
    observation_changed: event.valid ? "카메라 관측 정상" : "카메라 관측 불가",
    inference_failed: "객체 검출 오류",
    pipeline_failed: "비전 처리 장애",
    run_failed: "관측 서버 실행 장애",
    run_ended: "관측 서버 종료",
    jpeg_failed: "영상 표시 처리 오류",
    resource_monitor_failed: "성능 수집 상태 확인 필요",
  };
  return labels[event.kind] ? camera + labels[event.kind] : null;
}

export function scrollPosition({ following, oldTop, anchorTop, anchorDelta = 0, scrollHeight, clientHeight }) {
  return Math.max(0, following ? scrollHeight - clientHeight : anchorTop == null ? oldTop : anchorTop + anchorDelta);
}

function clock(value = Date.now()) {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toLocaleTimeString("ko-KR", { timeZone: "Asia/Seoul", hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
}

export function mountDashboard(document, environment = window) {
  const byId = id => document.getElementById(id);
  const cards = [...document.querySelectorAll("[data-camera]")];
  const feedStates = new Map(cards.map(card => [card.dataset.camera, { failed: false, lastRetry: -Infinity }]));
  let snapshot = null;
  let connected = false;
  let lastSuccess = null;
  let lastHealthyVision = null;
  let pollTimer = null;
  let controller = null;
  let stopped = false;
  let eventSignature = "";
  let eventScrollTop = 0;
  let resetBusy = false;
  let resetNotice = "";
  let resetNoticeEpisode = null;
  let resetController = null;
  const now = () => environment.performance.now();
  const setText = (id, value) => {
    const node = byId(id);
    const text = String(value);
    if (node.textContent !== text) node.textContent = text;
  };
  const badge = (id, text, tone) => { setText(id, text); byId(id).dataset.tone = tone; };

  function renderEvents(events) {
    if (byId("events-panel").hidden) return;
    const items = (events || []).map(event => ({ event, summary: eventSummary(event) })).filter(item => item.summary);
    const signature = JSON.stringify(items);
    if (signature === eventSignature) return;
    eventSignature = signature;
    const scroll = byId("event-scroll");
    const list = byId("event-list");
    const following = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 20;
    const oldTop = scroll.scrollTop;
    const anchor = [...list.children].find(row => row.offsetTop + row.offsetHeight > oldTop);
    const anchorId = anchor?.dataset.eventId;
    const anchorDelta = anchor ? oldTop - anchor.offsetTop : 0;
    const fragment = document.createDocumentFragment();
    for (const { event, summary } of items) {
      const row = document.createElement("li");
      row.dataset.eventId = event.record_id || `${event.kind}:${event.timestamp_ns}:${event.revision || ""}`;
      const time = document.createElement("time");
      time.textContent = event.time_kst ? clock(event.time_kst) : "—";
      const text = document.createElement("span");
      text.textContent = summary;
      row.append(time, text);
      fragment.append(row);
    }
    list.replaceChildren(fragment);
    byId("empty-events").hidden = items.length > 0;
    const newAnchor = [...list.children].find(row => row.dataset.eventId === anchorId);
    scroll.scrollTop = scrollPosition({ following, oldTop, anchorTop: newAnchor?.offsetTop, anchorDelta, scrollHeight: scroll.scrollHeight, clientHeight: scroll.clientHeight });
  }

  function render() {
    const risk = riskPresentation(snapshot, connected);
    badge("risk", risk.state, risk.tone);
    const observations = groundObservations(snapshot, connected).sort(compareGroundObservations);
    const coordinateRows = document.createDocumentFragment();
    for (const observation of observations) {
      const row = document.createElement("tr");
      const values = [observation.camera, observation.label,
        observation.xy ? `(${formatNumber(observation.xy[0], 3)}, ${formatNumber(observation.xy[1], 3)})` : "—"];
      for (const [index, value] of values.entries()) {
        const cell = document.createElement(index === 0 ? "th" : "td");
        cell.textContent = value;
        if (index === 1) {
          cell.classList.add("person-coordinate-label");
          cell.style.setProperty("--person-color", personMapColor(observation.label));
        }
        row.append(cell);
      }
      coordinateRows.append(row);
    }
    if (!observations.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 3;
      cell.textContent = "현재 관측된 작업자가 없습니다.";
      row.append(cell);
      coordinateRows.append(row);
    }
    byId("ground-coordinate-rows").replaceChildren(coordinateRows);
    const mappedObservations = observations.filter(item => item.inMap);
    const mapLinks = document.createDocumentFragment();
    const mapPoints = document.createDocumentFragment();
    const pointsByPerson = new Map();
    for (const observation of mappedObservations) {
      if (observation.label === "—") continue;
      if (!pointsByPerson.has(observation.label)) pointsByPerson.set(observation.label, {});
      pointsByPerson.get(observation.label)[observation.camera] = observation;
    }
    for (const [personLabel, cameras] of pointsByPerson) {
      if (!cameras.CAM1 || !cameras.CAM2) continue;
      const x1 = cameras.CAM1.xy[0] * 1000;
      const y1 = (0.60 - cameras.CAM1.xy[1]) * 1000;
      const x2 = cameras.CAM2.xy[0] * 1000;
      const y2 = (0.60 - cameras.CAM2.xy[1]) * 1000;
      const link = document.createElementNS("http://www.w3.org/2000/svg", "line");
      link.setAttribute("class", "ground-person-link");
      link.style.setProperty("--person-color", personMapColor(personLabel));
      link.setAttribute("x1", x1);
      link.setAttribute("y1", y1);
      link.setAttribute("x2", x2);
      link.setAttribute("y2", y2);
      mapLinks.append(link);
    }
    for (const observation of mappedObservations) {
      const point = document.createElementNS("http://www.w3.org/2000/svg", "g");
      point.setAttribute("class", `ground-point ${observation.camera.toLowerCase()}`);
      point.style.setProperty("--person-color", personMapColor(observation.label));
      const x = observation.xy[0] * 1000;
      const y = (0.60 - observation.xy[1]) * 1000;
      const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      marker.setAttribute("cx", x); marker.setAttribute("cy", y); marker.setAttribute("r", 11);
      const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", Math.max(85, Math.min(755, x)));
      label.setAttribute("y", y - 23);
      label.setAttribute("text-anchor", "middle");
      label.textContent = observation.camera;
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `${observation.camera} ${observation.label}: ${observation.state}, X ${formatNumber(observation.xy[0], 3)} m, Y ${formatNumber(observation.xy[1], 3)} m`;
      point.append(marker, label, title);
      mapPoints.append(point);
    }
    byId("ground-map-links").replaceChildren(mapLinks);
    byId("ground-map-points").replaceChildren(mapPoints);
    const dangerZone = combinedExcavatorDangerZone(snapshot, connected);
    const dangerZoneShapes = document.createDocumentFragment();
    if (dangerZone) {
      const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      circle.setAttribute("class", "ground-excavator-danger-zone");
      circle.setAttribute("cx", dangerZone.xy[0] * 1000);
      circle.setAttribute("cy", (0.60 - dangerZone.xy[1]) * 1000);
      circle.setAttribute("r", dangerZone.radiusM * 1000);
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `굴착기 중심 기준 위험 범위: 반경 25 cm, X ${formatNumber(dangerZone.xy[0], 3)} m, Y ${formatNumber(dangerZone.xy[1], 3)} m`;
      circle.append(title);
      dangerZoneShapes.append(circle);
    }
    byId("ground-map-danger-zone").replaceChildren(dangerZoneShapes);
    const excavatorPoints = document.createDocumentFragment();
    const excavator = combinedExcavatorGround(snapshot, connected);
    if (excavator) {
      const x = excavator.xy[0] * 1000;
      const y = (0.60 - excavator.xy[1]) * 1000;
      const point = document.createElementNS("http://www.w3.org/2000/svg", "g");
      point.setAttribute("class", "ground-excavator-point");
      const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      marker.setAttribute("cx", x); marker.setAttribute("cy", y); marker.setAttribute("r", 13);
      const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", Math.max(105, Math.min(735, x)));
      label.setAttribute("y", Math.max(30, y - 23));
      label.setAttribute("text-anchor", "middle");
      label.textContent = "굴착기";
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `굴착기: CAM2 X ${formatNumber(excavator.xy[0], 3)} m + CAM1 Y ${formatNumber(excavator.xy[1], 3)} m`;
      point.append(marker, label, title);
      excavatorPoints.append(point);
    }
    byId("ground-map-excavators").replaceChildren(excavatorPoints);
    const personLegend = document.createDocumentFragment();
    for (const personLabel of pointsByPerson.keys()) {
      const entry = document.createElement("span");
      const swatch = document.createElement("i");
      swatch.className = "legend-dot person";
      swatch.style.backgroundColor = personMapColor(personLabel);
      entry.append(swatch, document.createTextNode(personLabel));
      personLegend.append(entry);
    }
    byId("map-person-legend").replaceChildren(personLegend);
    byId("ground-map-empty").hidden = mappedObservations.length > 0 || Boolean(excavator) || Boolean(dangerZone);
    const personRows = byId("person-states");
    if (personRows) {
      const fragment = document.createDocumentFragment();
      for (const person of connected ? snapshot?.persons || [] : []) {
        if (person.judged === false || !Object.values(person.camera_states || {}).some(state => state === 'SAFE' || state === 'DANGER')) continue;
        const row = document.createElement("tr");
        const values = [person.person_id, ...Object.values(person.camera_states).map(displayState), displayState(person.state)];
        for (const value of values) {
          const cell = document.createElement("td");
          cell.textContent = value;
          row.append(cell);
        }
        if (person.ground_clearance_override) {
          row.lastElementChild.title = `굴착기 중심에서 ${formatNumber(person.ground_distance_m, 3)} m · 반경 25 cm 밖이므로 SAFE`;
        }
        fragment.append(row);
      }
      if (!fragment.childNodes.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 4;
        cell.textContent = "현재 판정할 작업자가 없습니다.";
        row.append(cell);
        fragment.append(row);
      }
      personRows.replaceChildren(fragment);
    }
    byId("safety-content").dataset.tone = risk.tone;
    const reset = resetPresentation(snapshot, connected);
    if (snapshot?.episode_id !== resetNoticeEpisode) resetNotice = "";
    if (resetNotice.startsWith("위험 이력 해제 완료")) resetNotice = resetResultNotice(snapshot);
    byId("reset-button").disabled = resetBusy || !reset.enabled;
    byId("reset-confirm").disabled = resetBusy || !reset.enabled;
    setText("reset-reason", resetBusy ? "관리자 RESET 처리 중" : resetNotice || reset.reason);
    byId("connection-banner").hidden = connected;
    const nodes = nodePresentation(snapshot, connected);
    badge("system-chip", connected ? "SYSTEM · 연결 정상" : "SYSTEM · 연결 불가", connected ? "safe" : "warning");
    badge("vision-chip", `VISION · ${nodes.vision.text}`, nodes.vision.tone);
    for (const [key, prefix] of [["control", "CONTROL"], ["audio", "AUDIO"]]) badge(`${key}-chip`, `${prefix} · ${nodes[key].text}`, nodes[key].tone);
    for (const key of ["vision", "audio", "control"]) badge(`node-${key}`, nodes[key].text, nodes[key].tone);
    setText("seen-vision", lastHealthyVision == null ? "—" : clock(lastHealthyVision));
    setText("seen-control", connected && snapshot?.excavator_ble?.last_heartbeat_at ?
      clock(snapshot.excavator_ble.last_heartbeat_at) : "—");
    setText("total-fps", `전체 추론 ${connected ? formatNumber(snapshot.total_inference_fps) : "—"} FPS`);
    setText("observation-status", !connected ? "관측 상태 확인 불가" : snapshot.observation === "OBSERVING" ? "두 카메라 관측 정상" : "일부 카메라 관측 확인 필요");
    for (const card of cards) {
      const cid = card.dataset.camera;
      const camera = snapshot?.cameras?.find(row => row.id === cid);
      const view = cameraPresentation(camera, snapshot, connected);
      const feed = feedStates.get(cid);
      const image = byId(`image-${cid}`);
      card.dataset.tone = view.tone;
      badge(`camera-state-${cid}`, view.state, view.tone);
      setText(`camera-fps-${cid}`, view.fps);
      const assessment = camera?.result?.risk_assessment;
      setText(`person-count-${cid}`, view.valid && Array.isArray(assessment?.persons) ? assessment.persons.length : "—");
      setText(`camera-reason-${cid}`, view.reason);
      byId(`camera-reason-${cid}`).title = view.reason;
      const message = byId(`camera-message-${cid}`);
      message.hidden = view.valid && !feed.failed;
      const title = message.querySelector("strong");
      const detail = message.querySelector("span:last-child");
      title.textContent = !connected ? "상태 연결 불가" : feed.failed ? "영상 재연결 대기" : "최신 관측 확인 불가";
      detail.textContent = !connected ? "마지막 영상입니다. 현재 안전 판단에 사용하지 마세요." : feed.failed ? "비전 판정과 영상 수신 상태를 구분해 확인하세요." : view.reason;
      image.classList.toggle("stale", !view.valid || feed.failed);
      setText(`feed-label-${cid}`, !view.valid ? "마지막 영상 · 현재 관측 아님" : feed.failed ? "영상 수신 확인 필요" : "최신 관측");
      if (view.valid && (!image.getAttribute("src") || feed.failed) && now() - feed.lastRetry >= 5000) {
        feed.lastRetry = now();
        image.src = `/video_feed/${encodeURIComponent(cid)}?t=${Math.floor(now())}`;
      }
    }
    const recording = snapshot?.recording;
    setText("recording-status", !connected || !recording ? "실행 기록 상태 확인 불가" : recording.degraded ? "기록 장애 · 진단 화면 확인 필요" : "실행 기록 정상");
    byId("recording-status").classList.toggle("recording-error", Boolean(recording?.degraded));
  }

  async function submitReset(body) {
    resetController = new environment.AbortController();
    const timeout = environment.setTimeout(() => resetController.abort(), 5000);
    try {
      const response = await environment.fetch("/api/admin/reset", {
        method: "POST", cache: "no-store", signal: resetController.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      return { response, data: await response.json() };
    } finally {
      environment.clearTimeout(timeout);
    }
  }

  byId("reset-button").addEventListener("click", async () => {
    if (byId("reset-button").disabled || !snapshot?.episode_id) return;
    if (!snapshot.reset_allowed) { resetNotice = resetPresentation(snapshot, connected).reason; resetNoticeEpisode = snapshot.episode_id; render(); return; }
    if (!byId("reset-confirm").checked) {
      resetNotice = "작업자 이탈을 직접 확인한 뒤 확인란을 체크하세요.";
      resetNoticeEpisode = snapshot.episode_id; byId("reset-confirm").focus(); render(); return;
    }
    const body = { episode_id: snapshot.episode_id, confirm_all_workers_safe: true };
    resetBusy = true;
    resetNotice = "";
    render();
    try {
      const result = await submitReset(body);
      if (!result.response.ok) throw new Error(result.data.error || "RESET 요청이 거절됐습니다.");
      if (acceptSnapshot(snapshot, result.data)) snapshot = result.data;
      byId("reset-confirm").checked = false;
      resetNotice = resetResultNotice(snapshot);
    } catch (error) {
      resetNotice = error.name === "AbortError" ? "RESET 응답 시간 초과 · 현재 상태를 다시 확인하세요." : error.message;
    } finally {
      resetBusy = false;
      resetNoticeEpisode = snapshot?.episode_id;
      render();
    }
  });

  for (const card of cards) {
    const cid = card.dataset.camera;
    const image = byId(`image-${cid}`);
    image.addEventListener("error", () => { feedStates.get(cid).failed = true; render(); });
    image.addEventListener("load", () => { feedStates.get(cid).failed = false; render(); });
  }

  const tabs = ["translation", "events"];
  function selectTab(name) {
    if (!byId("events-panel").hidden) eventScrollTop = byId("event-scroll").scrollTop;
    for (const tab of tabs) {
      byId(`${tab}-tab`).setAttribute("aria-selected", String(tab === name));
      byId(`${tab}-tab`).tabIndex = tab === name ? 0 : -1;
      byId(`${tab}-panel`).hidden = tab !== name;
    }
    if (name === "events") {
      byId("event-scroll").scrollTop = eventScrollTop;
      renderEvents(snapshot?.events);
    }
  }
  for (const tab of tabs) {
    byId(`${tab}-tab`).addEventListener("click", () => selectTab(tab));
    byId(`${tab}-tab`).addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const name = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs[1] : tabs.find(name => name !== tab);
      selectTab(name);
      byId(`${name}-tab`).focus();
    });
  }

  async function poll() {
    if (stopped) return;
    controller = new environment.AbortController();
    const timeout = environment.setTimeout(() => controller.abort(), 1500);
    try {
      const response = await environment.fetch("/api/status", { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error("Status unavailable");
      const value = await response.json();
      if (!Array.isArray(value.cameras) || !(value.risk === null || VALID_STATES.has(value.risk)) || typeof value.running !== "boolean") throw new Error("Invalid status");
      const accepted = acceptSnapshot(snapshot, value);
      if (accepted) snapshot = value;
      connected = true;
      lastSuccess = now();
      if (value.running && value.inference_alive && value.observation === "OBSERVING") lastHealthyVision = Date.now();
      setText("update-time", `상태 갱신 ${clock()}`);
      if (accepted) renderEvents(value.events);
    } catch {
      connected = false;
    } finally {
      environment.clearTimeout(timeout);
      if (!stopped) {
        render();
        pollTimer = environment.setTimeout(poll, 500);
      }
    }
  }
  const watchdog = environment.setInterval(() => {
    if (connected && lastSuccess != null && now() - lastSuccess > 1500) {
      connected = false;
      render();
    }
  }, 250);
  poll();
  return () => {
    stopped = true;
    controller?.abort();
    resetController?.abort();
    environment.clearTimeout(pollTimer);
    environment.clearInterval(watchdog);
  };
}

if (typeof document !== "undefined" && document.querySelector(".workspace")) mountDashboard(document);
