/* Execute the production polling functions with deterministic DOM/network/timers.
 * This is a behavioral DOM harness, not a browser layout or hardware test.
 * Run only through the development copy's RUN_ISOLATED.sh.
 */
const GLib = imports.gi.GLib;
const ByteArray = imports.byteArray;
const System = imports.system;
const sourcePath = ARGV[0] || '/work/source/src/ui/safety_web_final.py';
const reportPath = ARGV[1] || '/work/scratch/ui_polling_result.json';
const [, sourceBytes] = GLib.file_get_contents(sourcePath);
const source = ByteArray.toString(sourceBytes);
function between(start, end) {
    const a = source.indexOf(start), b = source.indexOf(end, a);
    if (a < 0 || b < 0) throw new Error('Production section missing: ' + start);
    return source.slice(a, b);
}
const resetSource = between('let visionResetSnapshot = null;', 'async function submitVisionReset()');
const renderSource = between('const NOTES = {', 'function fitDevices()');
const pollingSource = between('const STATE_REQUEST_TIMEOUT_MS = 5000;', '// ---------------------------------------------------------------- recent history');
function assert(value, message) { if (!value) throw new Error(message); }
function equal(actual, expected, message) {
    assert(JSON.stringify(actual) === JSON.stringify(expected),
        message + ': actual=' + JSON.stringify(actual) + ', expected=' + JSON.stringify(expected));
}
function deferred() {
    let resolve, reject;
    const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
    return {promise, resolve, reject};
}
async function settle() { for (let i = 0; i < 20; i++) await Promise.resolve(); }
class Element {
    constructor() {
        this.children = []; this.dataset = {}; this.style = {}; this.textContent = '';
        this.hidden = false; this.checked = false; this.value = ''; this.disabled = false;
        this.classList = {toggle() {}, add() {}};
    }
    append(...items) { this.children.push(...items); }
    appendChild(item) { this.append(item); }
    replaceChildren(...items) { this.children = [...items]; }
    get lastElementChild() { return this.children[this.children.length - 1]; }
}
function healthy(label = '정상') {
    const channels = ['BTD700', 'BIG0', 'BIG1'].map(key => ({key, channel: key,
        device: key, role: 'CHINA', usb: 'USB·ALSA 인식', usb_ok: true, name_note: '설정값'}));
    return {
        running: true, mic: {status: 'ready'}, channels,
        broadcast: {mode: 'emergency', tone: 'emergency', badge: '긴급방송',
            title: '위험 LATCH', subtitle: 'hazard retained', status_text: '위험 감지',
            basis: '기록 확인', sentence_status: 'missing', sentence_source: '',
            location: '104동', camera: 'CAM2', since: '04:00', pulse: false,
            location_known: true, hint: null, routing: null,
            cards: ['ko', 'zh', 'vi'].map(lang => ({lang, name: lang, role: 'pending', tag: '', text: null})),
            outputs: channels.map(row => ({...row, state: '송출 대기', tone: 'warn',
                targeted: true, write: '', heard: '수신기 청취 미확인'}))},
        devices: [
            {key: 'vision', name: 'VISION', label, tone: label === '정상' ? 'ok' : 'bad'},
            {key: 'audio', name: 'AUDIO / UI', label: '방송 대기', tone: 'idle'},
            {key: 'gas', name: 'GAS BLE', label: '정상', tone: 'ok'},
            {key: 'control', name: 'CONTROL', label: '정상', tone: 'ok'},
            {key: 'auracast', name: 'AURACAST', label: '방송 대기', tone: 'idle'},
        ],
        vision_observation: {available: true, fresh: true, hazard_latched: true,
            episode_id: 'episode-1', reset_allowed: true, site_state: 'SAFE',
            observation: 'OBSERVING', observation_fault: false, inference_alive: true,
            running: true, cameras: {CAM1: {observation_valid: true}, CAM2: {observation_valid: true}}},
        vision_reset: {enabled: true}, watchdog: {status: 'NORMAL'},
        vision: {manual_reset_required: true, recovery_pending: true, control_reenable_allowed: false},
        gas: {state: 'DANGER'},
    };
}
function response(data) { return {ok: true, status: 200, json: async () => data}; }
function environment() {
    const elements = new Map(), requests = [], planned = [], timers = new Map(), logs = [];
    let nextTimer = 0, aborts = 0;
    const node = id => {
        if (!elements.has(id)) elements.set(id, new Element());
        return elements.get(id);
    };
    for (const id of ['pillVision', 'pillAudio', 'pillGas', 'pillAuracast']) node(id).append(new Element());
    node('visionManualAlert').hidden = true;
    const rendered = {main: [], outputs: [], running: [], mic: []};
    const document = {getElementById: node, createElement: () => new Element(),
        querySelectorAll: () => [], documentElement: {style: {setProperty() {}}}};
    const fetch = (url, options) => {
        requests.push({url, options});
        assert(url === '/api/state' && (!options.method || options.method === 'GET'), 'Polling sent a control request');
        assert(planned.length > 0, 'Unexpected extra request');
        return planned.shift()(options);
    };
    class AbortController {
        constructor() { this.signal = {aborted: false}; }
        abort() { this.signal.aborted = true; aborts++; }
    }
    const factory = new Function('document', 'fetch', 'AbortController', 'setTimeout', 'clearTimeout',
        'console', 'setBroadcastUi', 'setMicUi', 'recordMain', 'recordOutputs', 'fitDevices', 'window',
        'const $ = id => document.getElementById(id);\n' + resetSource + renderSource +
        '\nconst drawMain = renderMain, drawOutputs = renderOutputs;' +
        '\nrenderMain = value => { recordMain(value); drawMain(value); };' +
        '\nrenderOutputs = (value, channels) => { recordOutputs(value); drawOutputs(value, channels); };\n' + pollingSource +
        '\nreturn {refreshState, renderDevices, validStatePayload, syncVisionResetButton,' +
        ' snapshot: () => ({inFlight: stateRequestInFlight, serial: stateRequestSerial,' +
        ' resetReady: visionResetReady, resetSnapshot: visionResetSnapshot})};');
    const api = factory(document, fetch, AbortController,
        (fn, ms) => { const id = ++nextTimer; timers.set(id, {fn, ms}); return id; },
        id => timers.delete(id), {log: value => logs.push(String(value))},
        value => rendered.running.push(value), value => rendered.mic.push(value),
        value => rendered.main.push(value), value => rendered.outputs.push(value), () => {}, {addEventListener() {}});
    return {api, node, requests, rendered, logs, timers,
        queue: fn => planned.push(fn),
        success: data => planned.push(() => Promise.resolve(response(data))),
        expire() {
            const callbacks = [...timers.values()]; timers.clear();
            assert(callbacks.length === 1 && callbacks[0].ms === 5000, 'Expected one 5-second deadline');
            callbacks[0].fn();
        },
        get aborts() { return aborts; },
    };
}
function cardLabels(env) { return env.node('deviceGrid').children.map(card => card.children[1].textContent); }
function assertUnknown(env) {
    equal(cardLabels(env), Array(5).fill('상태 확인 불가'), 'All five cards must be unknown');
    for (const card of env.node('deviceGrid').children) equal(card.dataset.tone, 'unknown', 'Card tone');
    for (const id of ['pillVision', 'pillAudio', 'pillGas', 'pillAuracast']) {
        equal(env.node(id).dataset.tone, 'unknown', id + ' tone');
        assert(env.node(id).lastElementChild.textContent.endsWith(' · 상태 확인 불가'), id + ' unknown label');
    }
    equal(env.api.snapshot().inFlight, null, 'Request gate released');
    equal(env.api.snapshot().resetReady, false, 'Failed lookup cannot keep RESET eligible');
    equal(env.node('visionResetButton').disabled, true, 'RESET disabled after failure');
    if (!env.node('visionResetPanel').hidden) {
        assert(env.node('visionResetEligibility').textContent.includes('상태 응답 복구 전 RESET이 금지'),
            'Stale eligibility wording must explain why RESET is unavailable');
    }
}
async function seed(env, data = healthy()) {
    env.success(data); await env.api.refreshState();
    equal(cardLabels(env)[0], data.devices[0].label, 'Seed health rendered');
    equal(env.timers.size, 0, 'Successful request clears deadline');
}
const tests = [];
function test(name, run) { tests.push({name, run}); }
test('normal → fault → normal retains hazard and historical flags', async () => {
    const env = environment(), data = healthy(), before = JSON.stringify(data);
    await seed(env, data);
    equal(JSON.stringify(data), before, 'Render must not mutate status payload');
    equal(env.node('visionManualAlert').hidden, true, 'Sticky history banner stays hidden');
    equal(env.node('visionResetPanel').hidden, false, 'Hazard LATCH remains visible');
    equal(env.api.snapshot().resetSnapshot.hazard_latched, true, 'Hazard latch retained');
    await seed(env, healthy('장애'));
    equal(env.node('pillVision').dataset.tone, 'bad', 'Fault pill');
    await seed(env);
    equal(env.node('pillVision').dataset.tone, 'ok', 'Recovered pill');
});
test('network error makes all cards/pills unknown, preserves hazard, then recovers', async () => {
    const env = environment(); await seed(env);
    env.node('visionResetConfirm').checked = true; env.node('visionResetPin').value = '123456';
    env.api.syncVisionResetButton(); equal(env.node('visionResetButton').disabled, false, 'Setup RESET eligible');
    const hazard = JSON.stringify(env.api.snapshot().resetSnapshot), mainCount = env.rendered.main.length;
    env.queue(() => Promise.reject(new Error('offline'))); await env.api.refreshState();
    assertUnknown(env);
    equal(env.rendered.main.length, mainCount, 'Failure must not replace hazard broadcast display');
    equal(JSON.stringify(env.api.snapshot().resetSnapshot), hazard, 'Failure must retain hazard snapshot');
    equal(env.node('visionResetPanel').hidden, false, 'Failure must preserve LATCH panel');
    await seed(env); equal(env.node('pillVision').dataset.tone, 'ok', 'Response recovers health');
});
test('HTTP errors never render their body', async () => {
    const env = environment(); await seed(env); let parsed = false;
    env.queue(async () => ({ok: false, status: 503, json: async () => { parsed = true; return healthy(); }}));
    await env.api.refreshState(); assertUnknown(env); equal(parsed, false, 'HTTP error body ignored');
    await seed(env);
});
test('invalid JSON and invalid schemas cannot preserve stale health', async () => {
    const env = environment(); await seed(env);
    env.queue(async () => ({ok: true, json: async () => { throw new SyntaxError('bad JSON'); }}));
    await env.api.refreshState(); assertUnknown(env);
    const invalid = [null, {}, {...healthy(), running: 'true'}, {...healthy(), devices: []},
        {...healthy(), devices: [healthy().devices[0], ...healthy().devices.slice(0, 4)]},
        {...healthy(), watchdog: null}, {...healthy(), channels: {}}, {...healthy(), vision_observation: null}];
    for (const data of invalid) { env.success(data); await env.api.refreshState(); assertUnknown(env); }
    await seed(env);
});
test('partial nested responses cannot clear the existing hazard before rejection', async () => {
    const env = environment(); await seed(env);
    const title = env.node('mainTitle').textContent;
    equal(title, '위험 LATCH', 'Actual main renderer displays the fixture hazard');
    const invalid = [
        {...healthy(), broadcast: {}}, {...healthy(), vision_observation: {}},
        {...healthy(), vision_reset: {}}, {...healthy(), mic: {}},
        {...healthy(), broadcast: {...healthy().broadcast, cards: [null, null, null]}},
        {...healthy(), broadcast: {...healthy().broadcast, outputs: [null, null, null]}},
        {...healthy(), broadcast: {...healthy().broadcast, status_text: 123}},
        {...healthy(), channels: [null, null, null]},
        {...healthy(), channels: []},
        {...healthy(), vision_observation: {...healthy().vision_observation, hazard_latched: undefined}},
        {...healthy(), vision_observation: {...healthy().vision_observation, episode_id: null}},
        {...healthy(), vision_observation: {...healthy().vision_observation, cameras: {}}},
    ];
    const mainCount = env.rendered.main.length, outputCount = env.rendered.outputs.length;
    for (const data of invalid) {
        env.success(data); await env.api.refreshState(); assertUnknown(env);
        equal(env.rendered.main.length, mainCount, 'Malformed payload rejected before main rendering');
        equal(env.rendered.outputs.length, outputCount, 'Malformed payload rejected before output rendering');
        equal(env.node('mainTitle').textContent, title, 'Existing hazard title preserved');
        equal(env.node('mainCard').dataset.mode, 'emergency', 'Existing emergency mode preserved');
        equal(env.node('visionResetPanel').hidden, false, 'Existing LATCH preserved');
    }
    await seed(env);
});
if (ARGV[2]) test('actual Flask API and production broadcast modes validate and render', async () => {
    const [, bytes] = GLib.file_get_contents(ARGV[2]);
    const cases = JSON.parse(ByteArray.toString(bytes));
    assert(cases.length >= 4, 'Need real standby, recovered, general and emergency API fixtures');
    const env = environment();
    for (const item of cases) {
        assert(env.api.validStatePayload(item.data), 'Actual API schema rejected: ' + item.name);
        await seed(env, item.data);
        equal(env.node('mainTitle').textContent, item.data.broadcast.title, 'Actual main title: ' + item.name);
        equal(env.node('mainCard').dataset.mode, item.data.broadcast.mode, 'Actual broadcast mode: ' + item.name);
        equal(env.node('langGrid').children.length, 3, 'Actual sentence cards: ' + item.name);
        equal(env.node('outGrid').children.length, 3, 'Actual output rows: ' + item.name);
    }
});
test('single flight suppresses overlapping polls and times out ignored abort', async () => {
    const env = environment(), pending = deferred(); await seed(env);
    env.queue(() => pending.promise); const active = env.api.refreshState();
    await env.api.refreshState(); await env.api.refreshState();
    equal(env.requests.length, 2, 'Only one additional request while pending');
    env.expire(); await active; assertUnknown(env);
    equal(env.aborts, 1, 'Abort requested'); equal(env.requests[1].options.signal.aborted, true, 'Signal aborted');
    await seed(env);
});
test('late failed-generation success never overwrites newer recovered state', async () => {
    const env = environment(), old = deferred(); await seed(env);
    env.queue(() => old.promise); const first = env.api.refreshState(); env.expire(); await first;
    await seed(env); const renderCount = env.rendered.main.length;
    old.resolve(response(healthy('장애'))); await settle();
    equal(cardLabels(env)[0], '정상', 'Old success cannot repaint recovered device');
    equal(env.rendered.main.length, renderCount, 'Old success cannot repaint hazard panel');
});
test('stalled JSON body times out, releases gate, ignores late body', async () => {
    const env = environment(), body = deferred(); await seed(env);
    env.queue(async () => ({ok: true, status: 200, json: () => body.promise}));
    const first = env.api.refreshState(); await settle(); env.expire(); await first; assertUnknown(env);
    await seed(env); body.resolve(healthy('장애')); await settle();
    equal(cardLabels(env)[0], '정상', 'Late body cannot repaint recovered device');
});
test('old completion cannot release the gate for a newer pending poll', async () => {
    const env = environment(), old = deferred(), current = deferred();
    env.queue(() => old.promise); const first = env.api.refreshState(); env.expire(); await first;
    env.queue(() => current.promise); const second = env.api.refreshState();
    old.resolve(response(healthy('장애'))); await settle(); await env.api.refreshState();
    equal(env.requests.length, 2, 'Old completion must not unlock new pending request');
    current.resolve(response(healthy())); await second;
    equal(cardLabels(env)[0], '정상', 'New generation renders');
});
test('Audio unknown and fault remain explicit instead of becoming standby', async () => {
    const env = environment();
    for (const [label, tone] of [['상태 확인 불가', 'unknown'], ['장애', 'bad'], ['송출 중', 'live'], ['방송 대기', 'idle']]) {
        const data = healthy(); data.devices[1] = {...data.devices[1], label, tone}; await seed(env, data);
        equal(env.node('pillAudio').dataset.tone, tone, 'Audio tone');
        const expected = label === '송출 중' ? '방송 중' : label === '방송 대기' ? '대기' : label;
        equal(env.node('pillAudio').lastElementChild.textContent, 'AUDIO · ' + expected, 'Audio label');
    }
});
test('repeated failures and recovery leave no timers or control requests', async () => {
    const env = environment();
    for (let i = 0; i < 12; i++) {
        env.queue(() => new Promise(() => {})); const task = env.api.refreshState(); env.expire(); await task;
        assertUnknown(env); await seed(env);
    }
    equal(env.timers.size, 0, 'No timer accumulation');
    equal(env.requests.length, 24, 'One GET per attempt');
});
const loop = GLib.MainLoop.new(null, false);
(async () => {
    const cases = [];
    for (const {name, run} of tests) {
        try { await run(); cases.push({name, passed: true}); print('PASS ' + name); }
        catch (error) { cases.push({name, passed: false, error: String(error), stack: error.stack}); printerr('FAIL ' + name + ': ' + error); }
    }
    const report = {engine: 'GJS', scope: 'Extracted production JavaScript with deterministic DOM/fetch/timers; no browser layout or hardware',
        production: sourcePath, passed: cases.filter(c => c.passed).length, total: cases.length, cases};
    GLib.file_set_contents(reportPath, JSON.stringify(report, null, 2) + '\n');
    print('RESULT ' + report.passed + '/' + report.total);
    loop.quit(); System.exit(report.passed === report.total ? 0 : 1);
})().catch(error => { printerr(String(error)); loop.quit(); System.exit(1); });
loop.run();
