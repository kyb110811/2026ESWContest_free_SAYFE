import { formatNumber, reasonText, riskPresentation, resetPresentation, displayState, acceptSnapshot, nodePresentation, eventSummary, scrollPosition, resetResultNotice, controlRequestText } from "./dashboard.js";

const LABELS = {
  READY: "보정 유효 · 현장 정렬 미검증", INVALID: "보정 오류", RESET: "보정 재설정됨", DISABLED: "사용 안 함",
  UNAVAILABLE: "사용 불가", WAITING: "관측 대기", PROVISIONAL: "발 접지 미검증",
  UNRELIABLE: "위치 신뢰 부족", CALIBRATION_RESET: "보정 재설정됨",
  CALIBRATION_UNAVAILABLE: "유효한 보정 없음", HOMOGRAPHY_DISABLED: "좌표 변환 비활성",
  CLIPPED_BBOX: "영상 경계 잘림", LOW_POSITION_CONFIDENCE: "위치 신뢰도 부족",
  PERSON_TOO_SMALL: "작업자 검출 크기 부족", NON_UPRIGHT_OR_PARTIAL_PERSON: "누운 자세 또는 부분 검출",
  POSSIBLE_OCCLUSION: "작업자 간 가림 가능성", FOOT_LOCATION_UNCERTAIN: "발 위치 불확실",
  OUTSIDE_CALIBRATED_GROUND: "보정된 바닥 영역 밖", UNDEFINED_TRANSFORM: "좌표 변환 불가",
  RESOLUTION_MISMATCH: "영상 해상도 불일치", INVALID_DETECTION: "유효하지 않은 검출",
  BBOX_FOOT_CONTACT_UNVERIFIED: "실제 발 접지 미검증",

};
export function diagnosticText(code) {
  const match = /^(CAM[12]):(.+)$/.exec(code || "");
  return match ? `${match[1]} · ${diagnosticText(match[2])}` : LABELS[code] || reasonText([code]);
}
export function calibrationQualityView(status, connected = true) {
  if (!connected || !status) return "Calibration 품질 확인 불가";
  const transform = status.transform_valid ? "변환 유효" : "변환 불가";
  const evaluation = status.quality_evaluated ? "검증점 오차 측정됨" : "독립 검증점 미평가";
  const approval = status.quality_approved ? "품질 승인됨" : "품질 미승인";
  const metrics = status.quality_evaluated ? ` · 평균 ${formatNumber(status.mean_error_m, 4)} / RMSE ${formatNumber(status.rmse_m, 4)} / 최대 ${formatNumber(status.max_error_m, 4)} m` : "";
  return `${status.profile_id || "legacy"} · v${status.version ?? "—"} · ${transform} · ${evaluation} · ${approval} · 추정 ${status.calibration_point_count ?? 0}점 / 검증 ${status.validation_point_count ?? 0}점${metrics}`;
}
const ERRORS = {
  'A fresh camera observation is required': '최신 카메라 관측이 필요합니다.',
  'Freeze a new calibration frame': '보정 프레임을 다시 고정하세요.',
  'Calibration changed; freeze a new frame': '보정이 변경됐습니다. 프레임을 다시 고정하세요.',
  'Calibration changed; reload status': '보정이 변경됐습니다. 상태 갱신 후 다시 시도하세요.',
  'Calibration corners must form a convex quadrilateral': '네 점이 교차하지 않는 사각형을 이루도록 다시 선택하세요.',
  'Calibration corners must be inside the image': '꼭짓점은 영상 안에서 선택하세요.',
  'Homography is disabled': '좌표 변환 기능이 비활성 상태입니다.',
  'Camera resolution mismatch': '카메라 해상도가 보정 설정과 다릅니다.',
};
const reasons = values => [...new Set((values || []).map(diagnosticText))].join(" · ");
const buildingName = zone => ({ A: "208동", B: "104동" })[zone] || zone;
const buildingSummary = summary => summary?.replace(/A구역/g, "208동").replace(/B구역/g, "104동");
export function clock(value) {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toLocaleTimeString("ko-KR", { timeZone: "Asia/Seoul", hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
}
export function mockSummary(event, types = {}) {
  const outcome = { SENT: "테스트 이벤트 전달 완료(Mock)", FAILED: "테스트 전송 실패(Mock)", TIMEOUT: "테스트 전송 시간 초과(Mock)" };
  return `${clock(event.occurred_at)} | ${types[event.type] || "테스트 이벤트"} | ${outcome[event.send_status] || "전송 상태 미확인"}`;
}
export function groundRows(snapshot, connected = true) {
  return (snapshot?.cameras || []).flatMap(camera => {
    const ground = camera.ground || {};
    const current = connected && snapshot.running && snapshot.inference_alive && !snapshot.pipeline_error && camera.observation_valid && ground.observation_valid;
    return (camera.result?.risk_assessment?.persons || []).map(object => [camera.id, object.person_id || object.observation_id,
      current ? formatNumber(object.xy?.[0], 3) : "—", current ? formatNumber(object.xy?.[1], 3) : "—",
      !current ? "UNKNOWN · 최신 관측 없음" : object.state === "UNKNOWN" || object.state == null ? "UNKNOWN · 위험영역 확인 불가" : object.zone_inside ? "확장 박스 내부 · DANGER" : "확장 박스 외부 · SAFE",
      !current ? "현재 판정 확인 불가" : reasons([...(object.reasons || []), ...(object.warnings || [])]),
      current && object.anchor ? `(${formatNumber(object.anchor[0], 1)}, ${formatNumber(object.anchor[1], 1)})` : "—"]);
  });
}
export function calibrationPayload(frozen, points) {
  return { token: frozen.token, corner_order: "DCBA", points: points.map(point => [...point]) };
}
export function resourceView(value, connected = true) {
  const sample = value?.sample;
  if (!connected) return { cpu: "확인 불가", gpu: "확인 불가", ram: "확인 불가", note: "자원 기록 조회 실패" };
  if (!sample) return { cpu: "미측정", gpu: "미측정", ram: "미측정", note: value?.error ? "자원 기록 읽기 오류" : "현재 실행에 자원 표본 없음 · 추가 수집 비활성" };
  return { cpu: sample.cpu_system_percent == null ? "미측정" : `${formatNumber(sample.cpu_system_percent)}%`,
    gpu: sample.gpu_percent == null ? "미측정" : `${formatNumber(sample.gpu_percent)}%`,
    ram: sample.ram_used_bytes == null ? "미측정" : `${formatNumber(sample.ram_used_bytes / 2 ** 30, 2)} / ${formatNumber(sample.ram_total_bytes == null ? null : sample.ram_total_bytes / 2 ** 30, 2)} GiB`,
    note: `${sample.stale ? "오래된 표본" : "기록 표본"} · ${formatNumber(sample.age_ms / 1000)}초 전 · monotonic ${sample.timestamp_ns} ns` };
}

export function schedulerView(value, connected = true) {
  if (!connected) return '추론 배분 상태 확인 불가';
  if (!value) return '추론 배분 정보 없음';
  const mode = { NORMAL: '기본 배분', CAM1_PRIORITY: 'CAM1 우선', CAM2_PRIORITY: 'CAM2 우선', BOTH_PRIORITY: '양쪽 우선' }[value.mode] || '상태 미확인';
  const counts = Object.entries(value.cameras || {}).map(([cid, c]) =>
    `${cid} 실행 ${c.started}회 · 완료 ${c.completed}회 (${c.execution_share == null ? '—' : formatNumber(c.execution_share * 100)}%)`);
  return `${mode} | ${counts.join(' / ')} | 갱신 목표 ${formatNumber(value.observation_budget_ms, 0)}ms · 미보장${value.capacity_limited ? ' · 처리 용량 부족 추정' : ''}`;
}

export function mountAdmin(document, environment = window) {
  const $ = id => document.getElementById(id);
  const text = (id, value) => { const node = $(id); if (node.textContent !== String(value)) node.textContent = value; };
  let snapshot = null, connected = false, catalogReady = false, catalogLoading = false, busy = false, sending = false;
  let frozen = null, image = null, points = [], preview = false, lastSuccess = 0, feedFailed = false, feedRetry = -Infinity;
  let otherFeedFailed = false, otherFeedRetry = -Infinity;
  let types = {}, manualHistory = [], timer, stopped = false;
  let resetting = false, resetNotice = "", resetEpisode = null;
  const controllers = new Set();
  const healthySeen = new Map();
  const logCaches = new Map();
  const now = () => environment.performance.now();
  const message = (id, value, failure = false) => { text(id, value); $(id).dataset.tone = failure ? "danger" : "muted"; };

  async function request(url, body) {
    const controller = new environment.AbortController();
    controllers.add(controller);
    const timeout = environment.setTimeout(() => controller.abort(), 3500);
    try {
      const headers = {};
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await environment.fetch(url, { cache: "no-store", signal: controller.signal, headers,
        ...(body !== undefined ? { method: "POST", body: JSON.stringify(body) } : {}) });
      const value = await response.json();
      if (!response.ok) throw Error(ERRORS[value.error] || value.error || `요청 실패 (${response.status})`);
      return value;
    } finally { environment.clearTimeout(timeout); controllers.delete(controller); }
  }
  const calpost = (camera, action, body) => request(`/api/calibration/${encodeURIComponent(camera)}/${action}`, body);

  function table(id, rows, empty = "현재 표시할 관측 없음") {
    const signature = JSON.stringify(rows);
    const body = $(id);
    if (body.dataset.signature === signature) return;
    body.dataset.signature = signature;
    const fragment = document.createDocumentFragment();
    for (const row of rows) {
      const tr = document.createElement("tr");
      for (const value of row) { const td = document.createElement("td"); td.textContent = value ?? "—"; tr.append(td); }
      fragment.append(tr);
    }
    if (!rows.length) { const tr = document.createElement("tr"); const td = document.createElement("td"); td.colSpan = 6; td.textContent = empty; tr.append(td); fragment.append(tr); }
    body.replaceChildren(fragment);
  }
  function logs(id, scrollId, entries) {
    const body = $(id), scroll = $(scrollId);
    const following = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 20;
    const oldTop = scroll.scrollTop;
    const anchor = [...body.children].find(row => row.offsetTop + row.offsetHeight > oldTop);
    const anchorId = anchor?.dataset.key;
    const anchorDelta = anchor ? oldTop - anchor.offsetTop : 0;
    let cache = logCaches.get(id);
    if (!cache) { cache = new Map(); logCaches.set(id, cache); body.replaceChildren(); }
    const keep = new Set();
    for (const entry of entries) {
      keep.add(entry.id);
      let row = cache.get(entry.id);
      if (!row) {
        row = document.createElement("details"); row.dataset.key = entry.id;
        const summary = document.createElement("summary"); summary.textContent = entry.summary;
        const detail = document.createElement("pre"); detail.textContent = JSON.stringify(entry.detail, null, 2);
        row.append(summary, detail); cache.set(entry.id, row); body.append(row);
      }
    }
    for (const [key, row] of cache) if (!keep.has(key)) { row.remove(); cache.delete(key); }
    if (!entries.length && !body.children.length) { const empty = document.createElement("p"); empty.className = "hint empty-log"; empty.textContent = "기록 없음"; body.append(empty); }
    if (entries.length) body.querySelector(".empty-log")?.remove();
    const newAnchor = [...body.children].find(row => row.dataset.key === anchorId);
    scroll.scrollTop = scrollPosition({ following, oldTop, anchorTop: newAnchor?.offsetTop, anchorDelta, scrollHeight: scroll.scrollHeight, clientHeight: scroll.clientHeight });
  }
  function renderManual() {
    logs("mock-results", "mock-scroll", manualHistory.map(event => ({ id: event.event_id, summary: mockSummary(event, types),
      detail: { ...event, device_ack_label: "실제 장치 ACK 미확인", control_applied_label: "실제 제어 적용 미확인" } })));
  }
  function closeEditor() {
    frozen = null; image = null; points = []; preview = false;
    $("calcanvas").hidden = true; $("cal-live").hidden = false; buttons();
  }
  function buttons() {
    const locked = busy || !connected;
    for (const id of ["cal-freeze", "cal-reload", "cal-reset"]) $(id).disabled = locked;
    $("calcam").disabled = busy;
    $("cal-undo").disabled = locked || !points.length;
    $("cal-preview").disabled = locked || points.length !== 4;
    $("cal-save").disabled = locked || !preview;
    $("cal-close").disabled = busy || !frozen;
    for (const id of ["mock-send", "mock-type", "mock-target"]) $(id).disabled = !connected || !catalogReady || sending;
  }
  function draw() {
    if (!image) return;
    const ctx = $("calcanvas").getContext("2d");
    ctx.drawImage(image, 0, 0);
    ctx.strokeStyle = preview ? "#18ad70" : "#d26920"; ctx.lineWidth = 3;
    if (points.length) { ctx.beginPath(); ctx.moveTo(...points[0]); for (const point of points.slice(1)) ctx.lineTo(...point); if (points.length === 4) ctx.closePath(); ctx.stroke(); }
    points.forEach((point, i) => {
      ctx.fillStyle = "#be3443"; ctx.beginPath(); ctx.arc(...point, 5, 0, Math.PI * 2); ctx.fill();
      ctx.font = "bold 16px sans-serif"; ctx.fillStyle = "#fff"; ctx.strokeStyle = "#17243a"; ctx.lineWidth = 3;
      const label = "DCBA"[i] + (preview ? [" (0,0)", " (.84,0)", " (.84,.60)", " (0,.60)"][i] : "");
      const x = Math.min(point[0] + 8, $("calcanvas").width - ctx.measureText(label).width - 5);
      const y = Math.max(20, point[1] - 8);
      ctx.strokeText(label, x, y); ctx.fillText(label, x, y);
    });
    message("calmessage", preview ? "좌표 변환 유효" : points.length < 4 ? `다음 꼭짓점: ${"DCBA"[points.length]}` : "네 점 선택 완료 · 설정 미리보기로 유효성을 확인하세요.");
    if (preview) message("calmessage", "좌표 변환 유효 · 꼭짓점과 실제 바닥 정렬 확인 후 저장하세요.");
    buttons();
  }
  function render() {
    const risk = riskPresentation(snapshot, connected);
    text("admin-risk", `${risk.state}${snapshot?.risk_zone && risk.state === "DANGER" ? ` · ${buildingName(snapshot.risk_zone)}` : ""} · ${risk.description}`); $("admin-risk").dataset.tone = risk.tone;
    if (!connected) { text("admin-notice", "상태 연결 불가 · 마지막 위험 이력 확인 필요 · BLE 상태 확인 불가"); $("admin-notice").dataset.tone = "warning"; }
    else { text("admin-notice", `${controlRequestText(snapshot)} · ${snapshot?.hazard_latched ? "이전 위험 이력이 있습니다. 현재 SITE SAFE 확인 후 RESET할 수 있습니다." : risk.reason}`); $("admin-notice").dataset.tone = snapshot?.hazard_latched ? "warning" : "muted"; }
    const reset = resetPresentation(snapshot, connected);
    if (snapshot?.episode_id !== resetEpisode) resetNotice = "";
    if (resetNotice.startsWith("위험 이력 해제 완료")) resetNotice = resetResultNotice(snapshot);
    $("admin-hazard-reset").disabled = resetting || !reset.enabled;
    $("admin-reset-confirm").disabled = resetting || !reset.enabled;
    text("admin-reset-reason", resetting ? "RESET 처리 중" : resetNotice || reset.reason);
    const selectedCamera = $("calcam").value;
    const camera = snapshot?.cameras?.find(row => row.id === selectedCamera);
    const otherCamera = snapshot?.cameras?.find(row => row.id !== selectedCamera);
    const valid = connected && snapshot?.running && snapshot?.inference_alive && !snapshot?.pipeline_error && camera?.observation_valid;
    const otherValid = connected && snapshot?.running && snapshot?.inference_alive && !snapshot?.pipeline_error && otherCamera?.observation_valid;
    text("cal-selected-title", `${selectedCamera} · 보정 대상`);
    $("cal-other-tile").hidden = !otherCamera;
    if (otherCamera) text("cal-other-title", `${otherCamera.id} · 실시간 영상`);
    $("cal-live").classList.toggle("stale", !valid || feedFailed);
    text("cal-feed-label", frozen ? `고정 프레임 ${frozen.frame_seq} · 저장 전 현장 확인` : valid && !feedFailed ? "최신 관측" : "마지막 영상 · 현재 관측 확인 불가");
    $("cal-other-live").classList.toggle("stale", !otherValid || otherFeedFailed);
    text("cal-other-feed-label", otherValid && !otherFeedFailed ? "최신 관측" : "마지막 영상 · 현재 관측 확인 불가");
    const status = camera?.calibration;
    text("cal-status", connected ? diagnosticText(status?.status || "WAITING") : "보정 상태 확인 불가");
    text("cal-quality", calibrationQualityView(status, connected));
    $("cal-status").dataset.tone = connected && status?.status === "READY" ? "safe" : "warning";
    if (!frozen && valid && (!$("cal-live").getAttribute("src") || feedFailed) && now() - feedRetry > 5000) {
      feedRetry = now(); $("cal-live").src = `/video_feed/${encodeURIComponent(camera.id)}?t=${Math.floor(now())}`;
    }
    if (otherValid && (!$("cal-other-live").getAttribute("src") || otherFeedFailed) && now() - otherFeedRetry > 5000) {
      otherFeedRetry = now(); $("cal-other-live").src = `/video_feed/${encodeURIComponent(otherCamera.id)}?t=${Math.floor(now())}`;
    }
    table("ground-rows", groundRows(snapshot, connected));
    text("site-state", connected ? `SITE ${displayState(snapshot.site_state)} · 위험 이력 ${snapshot.hazard_latched ? "RESET 대기" : "없음"}` : "SITE UNKNOWN");
    text("ground-json", JSON.stringify({ excavator_box_offset_px: snapshot?.excavator_box_offset_px, persons: snapshot?.persons,
      site_state: snapshot?.site_state, hazard_latched: snapshot?.hazard_latched,
      cameras: snapshot?.cameras?.map(c => ({ id: c.id, ground: c.ground })) }, null, 2));
    const nodes = nodePresentation(snapshot, connected);
    if (connected && snapshot?.running && snapshot?.inference_alive && snapshot.observation === "OBSERVING") healthySeen.set("vision", Date.now());
    table("admin-nodes", [["vision", "비전 Jetson"], ["audio", "음성 Jetson"], ["control", "굴착기 ESP32"], ["sensor", "센서 ESP32"], ["auracast", "Auracast"]].map(([id, name]) => [name, nodes[id].text, id === "control" && connected && snapshot?.excavator_ble?.last_heartbeat_at ? clock(snapshot.excavator_ble.last_heartbeat_at) : healthySeen.has(id) ? clock(healthySeen.get(id)) : "—"]));
    table("performance-rows", (snapshot?.cameras || []).map(c => [c.id, connected ? formatNumber(c.capture_fps) : "—", connected ? formatNumber(c.inference_fps) : "—", connected && c.observation_valid ? formatNumber(c.result?.inference_ms) : "—", connected && c.observation_valid ? formatNumber(c.result?.capture_to_decision_ms) : "—"]));
    text("admin-total", `전체 추론 ${connected ? formatNumber(snapshot?.total_inference_fps) : "—"} FPS`);
    if ($("scheduler-status")) text("scheduler-status", schedulerView(snapshot?.scheduler, connected));
    if ($("scheduler-details")) text("scheduler-details", JSON.stringify(snapshot?.scheduler || {}, null, 2));
    const recording = snapshot?.recording;
    text("admin-recording", !connected ? "기록 상태 확인 불가" : recording?.degraded ? "실행 기록 장애 · 일부 기록 누락 가능" : "실행별 자동 기록 유지");
    const errors = [snapshot?.pipeline_error, recording?.last_error, ...(snapshot?.events || []).filter(e => e.error).slice(-5).map(e => `${clock(e.time_kst)} | ${e.camera_id || "시스템"} | ${e.error}`)].filter(Boolean);
    text("system-errors", !connected ? "서버 연결 불가 · 현재 오류 확인 불가" : errors.join("\n") || "최근 기록된 시스템 오류 없음");
    const events = (snapshot?.events || []).filter(event => event.source !== "MANUAL_TEST" && eventSummary(event));
    logs("observation-results", "observation-scroll", events.map(event => ({ id: event.record_id || `${event.kind}:${event.timestamp_ns}`, summary: `${clock(event.time_kst)} | ${buildingSummary(eventSummary(event))}`, detail: event })));
    text("admin-run", `실행 ${snapshot?.run_id || "—"} · ${snapshot?.mode || "—"}`);
    buttons();
  }
  async function loadCatalog() {
    if (catalogLoading) return;
    catalogLoading = true;
    try {
      const catalog = await request("/api/admin/events");
      catalogReady = true; types = catalog.types; manualHistory = catalog.events;
      for (const [id, entries] of [["mock-type", catalog.types], ["mock-target", catalog.targets]]) {
        const selected = $(id).value;
        $(id).replaceChildren(...Object.entries(entries).map(([value, title]) => { const option = document.createElement("option"); option.value = value; option.textContent = title; return option; }));
        if (Object.hasOwn(entries, selected)) $(id).value = selected;
      }
      renderManual(); message("mock-message", "Mock 전송 준비 완료");
    } catch (error) { catalogReady = false; message("mock-message", error.name === "AbortError" ? "목록 불러오기 시간 초과" : error.message, true); }
    finally { catalogLoading = false; buttons(); }
  }
  async function loadResources() {
    let view;
    try { view = resourceView(await request("/api/admin/resources")); }
    catch { view = resourceView(null, false); }
    for (const key of ["cpu", "gpu", "ram"]) text(`resource-${key}`, view[key]);
    text("resource-time", view.note);
  }
  const zoneForm = $("zone-settings-form");
  async function loadZones() {
    try {
      const zones = await request("/api/admin/zones");
      for (const key of ["excavator", "CAM1", "CAM2", "CAM3"]) zoneForm.elements.namedItem(key).value = zones[key];
      message("zone-settings-message", "저장된 구역 설정을 불러왔습니다.");
    } catch (error) { message("zone-settings-message", error.message, true); }
  }
  zoneForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = zoneForm.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const zones = Object.fromEntries(["excavator", "CAM1", "CAM2", "CAM3"].map(key => [key, zoneForm.elements.namedItem(key).value]));
      await request("/api/admin/zones", zones);
      message("zone-settings-message", "구역 설정 저장 완료 · 새 이벤트부터 적용됩니다.");
    } catch (error) { message("zone-settings-message", error.message, true); }
    finally { button.disabled = false; }
  });
  $("admin-refresh").addEventListener("click", async () => { await loadCatalog(); await loadResources(); });
  $("mock-form").addEventListener("submit", async event => {
    event.preventDefault(); if (sending || !connected || !catalogReady) return;
    sending = true; buttons();
    const bytes = new Uint8Array(16); environment.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, "0")).join("");
    const requestId = `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
    const body = { mode: "MOCK", type: $("mock-type").value, target: $("mock-target").value, request_id: requestId };
    try {
      const result = await request("/api/admin/events", body);
      manualHistory = [...manualHistory.filter(e => e.event_id !== result.event_id), result].slice(-100);
      renderManual();
      message("mock-message", `${mockSummary(result, types)}${result.recording_status !== "QUEUED" ? " · 실행 기록 장애" : ""}`, result.send_status !== "SENT");
      if (result.recording_status !== "QUEUED") $("mock-message").dataset.tone = "danger";
    } catch (error) { message("mock-message", error.name === "AbortError" ? "응답 시간 초과 · 전송 여부 미확인 · 목록 새로고침으로 수신 기록을 다시 조회하세요." : error.message, true); }
    finally { sending = false; buttons(); }
  });
  $("cal-live").addEventListener("error", () => { feedFailed = true; render(); });
  $("cal-live").addEventListener("load", () => { feedFailed = false; render(); });
  $("cal-other-live").addEventListener("error", () => { otherFeedFailed = true; render(); });
  $("cal-other-live").addEventListener("load", () => { otherFeedFailed = false; render(); });
  $("calcam").addEventListener("change", () => {
    closeEditor();
    $("cal-live").removeAttribute("src"); $("cal-other-live").removeAttribute("src");
    feedFailed = otherFeedFailed = false; feedRetry = otherFeedRetry = -Infinity;
    render();
  });
  $("cal-close").addEventListener("click", closeEditor);
  $("cal-undo").addEventListener("click", () => { points.pop(); preview = false; draw(); });
  $("calcanvas").addEventListener("click", event => {
    if (!frozen || busy || points.length >= 4) return;
    const canvas = $("calcanvas"), rect = canvas.getBoundingClientRect();
    const scale = Math.min(rect.width / canvas.width, rect.height / canvas.height);
    const x = (event.clientX - rect.left - (rect.width - canvas.width * scale) / 2) / scale;
    const y = (event.clientY - rect.top - (rect.height - canvas.height * scale) / 2) / scale;
    if (x < 0 || y < 0 || x >= canvas.width || y >= canvas.height) return;
    points.push([x, y]); preview = false; draw();
  });
  async function action(operation) {
    if (busy || !connected) return;
    busy = true; buttons();
    try { await operation(); }
    catch (error) { message("calmessage", error.name === "AbortError" ? "요청 시간 초과 · 현재 상태를 확인하세요." : error.message, true); }
    finally { busy = false; buttons(); }
  }
  $("admin-hazard-reset").addEventListener("click", async () => {
    if (resetting || !resetPresentation(snapshot, connected).enabled) return;
    resetEpisode = snapshot.episode_id;
    if (!snapshot.reset_allowed) { resetNotice = resetPresentation(snapshot, connected).reason; render(); return; }
    if (!$("admin-reset-confirm").checked) {
      resetNotice = "작업자 이탈을 직접 확인한 뒤 확인란을 체크하세요.";
      $("admin-reset-confirm").focus(); render(); return;
    }
    resetting = true; resetNotice = ""; render();
    try {
      const updated = await request("/api/admin/reset", {episode_id: snapshot.episode_id, confirm_all_workers_safe: true});
      if (acceptSnapshot(snapshot, updated)) snapshot = updated;
      $("admin-reset-confirm").checked = false;
      resetNotice = resetResultNotice(snapshot);
    } catch (error) {
      resetNotice = error.name === "AbortError" ? "RESET 응답 시간 초과 · 현재 상태를 다시 확인하세요." : error.message;
    } finally { resetting = false; resetEpisode = snapshot?.episode_id; render(); }
  });
  $("cal-freeze").addEventListener("click", () => action(async () => {
    closeEditor(); const camera = $("calcam").value;
    const value = await calpost(camera, "freeze", {});
    const nextImage = new environment.Image();
    await new Promise((resolve, reject) => {
      const timeout = environment.setTimeout(() => reject(Error("고정 영상 로드 시간 초과")), 5000);
      nextImage.onload = () => { environment.clearTimeout(timeout); resolve(); };
      nextImage.onerror = () => { environment.clearTimeout(timeout); reject(Error("고정 영상 로드 실패")); };
      nextImage.src = value.image_url;
    });
    frozen = { ...value, camera }; image = nextImage;
    $("calcanvas").width = value.width; $("calcanvas").height = value.height;
    $("calcanvas").hidden = false; $("cal-live").hidden = true; draw(); render();
  }));
  $("cal-preview").addEventListener("click", () => action(async () => { preview = false; await calpost(frozen.camera, "preview", calibrationPayload(frozen, points)); preview = true; draw(); }));
  $("cal-save").addEventListener("click", () => action(async () => { if (!preview) return; await calpost(frozen.camera, "save", calibrationPayload(frozen, points)); closeEditor(); message("calmessage", "보정 저장 완료 · 현장 정렬은 별도 확인이 필요합니다."); }));
  for (const name of ["reload", "reset"]) $("cal-" + name).addEventListener("click", () => action(async () => {
    const camera = $("calcam").value, status = snapshot?.calibration?.[camera];
    if (!status) throw Error("보정 상태 갱신을 기다리세요.");
    if (name === "reset" && !environment.confirm(`${camera} 보정을 재설정합니까?`)) return;
    await calpost(camera, name, { revision: status.revision }); closeEditor(); message("calmessage", name === "reset" ? "보정 재설정 완료" : "저장값 불러오기 완료");
  }));
  let resourceTick = 0;
  async function poll() {
    if (stopped) return;
    try {
      const value = await request("/api/status");
      if (!Array.isArray(value.cameras) || typeof value.running !== "boolean") throw Error("Invalid status");
      if (acceptSnapshot(snapshot, value)) snapshot = value;
      connected = true; lastSuccess = now(); text("admin-update", `상태 갱신 ${clock(Date.now())}`);
    } catch { connected = false; }
    if (!stopped) {
      render();
      if (resourceTick++ % 5 === 0) { await loadResources(); if (!catalogReady) await loadCatalog(); }
      timer = environment.setTimeout(poll, 1000);
    }
  }
  const watchdog = environment.setInterval(() => { if (connected && now() - lastSuccess > 2500) { connected = false; render(); } }, 250);
  buttons(); loadZones(); loadCatalog().then(loadResources); poll();
  return () => { stopped = true; environment.clearTimeout(timer); environment.clearInterval(watchdog); for (const controller of controllers) controller.abort(); };
}
if (typeof document !== "undefined" && document.querySelector(".admin-grid")) mountAdmin(document);
