from copy import deepcopy
import math
import threading


DEFAULTS = {
    'priority_weight': 1.0,
    'max_observation_gap_seconds': .5,
    'boost_hold_seconds': .5,
    'recovery_seconds': .5,
}


def validate_settings(settings, stale_seconds):
    if isinstance(stale_seconds, bool) or not isinstance(stale_seconds, (int, float)) or not math.isfinite(stale_seconds) or stale_seconds <= 0:
        raise ValueError('Invalid observation stale_seconds')
    if not isinstance(settings, dict) or set(settings) - set(DEFAULTS):
        raise ValueError('Unknown scheduler setting')
    values = {**DEFAULTS, **settings}
    if 'max_observation_gap_seconds' not in settings:
        values['max_observation_gap_seconds'] = min(DEFAULTS['max_observation_gap_seconds'], stale_seconds / 2)
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid scheduler setting: ' + key)
    if values['priority_weight'] < 1:
        raise ValueError('priority_weight must be at least 1')
    if values['max_observation_gap_seconds'] >= stale_seconds:
        raise ValueError('Scheduler observation budget must be shorter than stale_seconds')
    return values


class InferenceScheduler:
    def __init__(self, camera_ids, settings, stale_seconds):
        self.camera_ids = list(camera_ids)
        self.settings = validate_settings(settings, stale_seconds)
        self.stale_ns = int(stale_seconds * 1e9)
        self.budget_ns = int(self.settings['max_observation_gap_seconds'] * 1e9)
        self.lock = threading.Lock()
        self.last_dispatch = dict.fromkeys(self.camera_ids)
        self.last_completion = dict.fromkeys(self.camera_ids)
        self.next_deadline = dict.fromkeys(self.camera_ids)
        self.hold_until = dict.fromkeys(self.camera_ids, 0)
        self.clear_since = dict.fromkeys(self.camera_ids)
        self.priorities = dict.fromkeys(self.camera_ids, False)
        self.mode = 'NORMAL'
        self.reasons = dict.fromkeys(self.camera_ids, 'WAITING')
        self.service_ns = 0
        self.mode_counts = {}
        self.counts = {cid: {'selected': 0, 'started': 0, 'completed': 0, 'failed': 0,
                             'deadline_misses': 0, 'max_completion_gap_ms': None}
                       for cid in self.camera_ids}

    def _update_priorities(self, observations, now_ns):
        states = {cid: observation.get('state', 'DANGER') if observation.get('valid') else 'DANGER'
                  for cid in self.camera_ids for observation in [observations.get(cid, {})]}
        for cid, state in states.items():
            if state != 'SAFE':
                self.priorities[cid] = True
                self.reasons[cid] = state
                self.hold_until[cid] = now_ns + int(self.settings['boost_hold_seconds'] * 1e9)
                self.clear_since[cid] = None
            elif self.priorities[cid]:
                if self.clear_since[cid] is None:
                    self.clear_since[cid] = now_ns
                recovering = now_ns - self.clear_since[cid] < self.settings['recovery_seconds'] * 1e9
                self.priorities[cid] = now_ns < self.hold_until[cid] or recovering
                self.reasons[cid] = 'RECOVERY_HOLD' if self.priorities[cid] else 'SAFE'
            else:
                self.reasons[cid] = 'SAFE'
        priority = [cid for cid in self.camera_ids if self.priorities[cid]]
        self.mode = ('NORMAL' if self.settings['priority_weight'] == 1 else
                     'BOTH_PRIORITY' if len(priority) == len(self.camera_ids) else
                     priority[0] + '_PRIORITY' if priority else 'NORMAL')

    def choose(self, ready, observations, now_ns):
        with self.lock:
            self._update_priorities(observations, now_ns)
            candidates = [cid for cid in self.camera_ids if cid in ready
                          and 0 <= now_ns - ready[cid]['capture_ns'] <= self.stale_ns]
            if not candidates:
                return None
            deadlines = {}
            for cid in candidates:
                if self.next_deadline[cid] is None:
                    self.next_deadline[cid] = now_ns + self.budget_ns
                deadlines[cid] = min(self.next_deadline[cid], ready[cid]['capture_ns'] + self.stale_ns)
            due = [cid for cid in candidates if deadlines[cid] <= now_ns + self.service_ns]
            weight = lambda cid: self.settings['priority_weight'] if self.priorities[cid] else 1.0
            if due:
                cid = min(due, key=lambda cid: (deadlines[cid], self.last_dispatch[cid] or -1))
                reason = 'OBSERVATION_DEADLINE'
            else:
                cid = max(candidates, key=lambda cid: float('inf') if self.last_dispatch[cid] is None
                          else (now_ns - self.last_dispatch[cid]) * weight(cid))
                reason = 'WEIGHTED_WAIT'
            previous = self.last_dispatch[cid]
            self.last_dispatch[cid] = now_ns
            self.counts[cid]['selected'] += 1
            return {'camera_id': cid, 'scheduler_mode': self.mode, 'scheduler_reason': reason,
                    'scheduler_priority_reason': self.reasons[cid], 'scheduler_weight': weight(cid),
                    'scheduled_ns': now_ns, 'scheduler_deadline_ns': deadlines[cid],
                    'dispatch_gap_ms': (now_ns - previous) / 1e6 if previous is not None else None}

    def started(self, cid):
        with self.lock:
            self.counts[cid]['started'] += 1
            counts = self.mode_counts.setdefault(self.mode, dict.fromkeys(self.camera_ids, 0))
            counts[cid] += 1

    def finished(self, ticket, now_ns, success, published=True):
        cid = ticket['camera_id']
        with self.lock:
            count = self.counts[cid]
            count['completed' if success else 'failed'] += 1
            missed = now_ns > ticket['scheduler_deadline_ns']
            count['deadline_misses'] += int(missed)
            previous = self.last_completion[cid]
            gap = (now_ns - previous) / 1e6 if previous is not None and published else None
            if success and published:
                if gap is not None:
                    count['max_completion_gap_ms'] = max(count['max_completion_gap_ms'] or 0, gap)
                self.last_completion[cid] = now_ns
            # A failing camera must not retain an overdue deadline and monopolize the GPU.
            self.next_deadline[cid] = now_ns + self.budget_ns
            service = max(0, now_ns - ticket['scheduled_ns'])
            self.service_ns = service if not self.service_ns else int(.8 * self.service_ns + .2 * service)
            return {'completion_gap_ms': gap, 'scheduler_deadline_missed': int(missed)}

    def snapshot(self):
        with self.lock:
            total = sum(count['started'] for count in self.counts.values())
            cameras = {cid: {**count, 'execution_share': count['started'] / total if total else None,
                             'priority': self.priorities[cid] and self.settings['priority_weight'] > 1,
                             'reason': self.reasons[cid],
                             'last_dispatch_ns': self.last_dispatch[cid],
                             'last_completion_ns': self.last_completion[cid]}
                       for cid, count in self.counts.items()}
            return deepcopy({'mode': self.mode, 'backend_concurrency': 1,
                             'priority_weight': self.settings['priority_weight'],
                             'observation_budget_ms': self.budget_ns / 1e6,
                             'budget_is_guaranteed': False, 'estimated_service_ms': self.service_ns / 1e6,
                             'capacity_limited': self.service_ns * len(self.camera_ids) > self.budget_ns,
                             'mode_execution_counts': self.mode_counts, 'cameras': cameras})
