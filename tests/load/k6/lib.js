// Shared helpers for the ChronosML k6 load tests (ADR-0005, project.txt sections 8 and 11).
// Imports use only local files: no remote jslib, so the scripts also run offline.
import http from 'k6/http';
import { check } from 'k6';

export const TARGET_URL = __ENV.TARGET_URL || 'http://inference-api:8000';
export const TEST_ID = __ENV.TEST_ID || 'LOAD-UNSET';
export const BASE_RPS = parseInt(__ENV.BASE_RPS || '50', 10);

// 20 ms is an EXPERIMENTAL objective (project.txt sections 5 and 11), not a guarantee.
// LATENCY_P99_MS exists only so that smoke runs on a shared laptop can relax it.
export const LATENCY_P99_MS = parseFloat(__ENV.LATENCY_P99_MS || '20');

// Shared threshold set. abortOnFail is false: a run always completes and reports.
export const THRESHOLDS = {
  http_req_failed: [{ threshold: 'rate<0.01', abortOnFail: false }],
  http_req_duration: [{ threshold: `p(99)<${LATENCY_P99_MS}`, abortOnFail: false }],
};

export const SUMMARY_TREND_STATS = ['avg', 'min', 'med', 'max', 'p(50)', 'p(90)', 'p(95)', 'p(99)'];

// Request body: CONTRACT fixture, one fresh transaction_id per request.
const PAYLOAD = JSON.parse(open('../../fixtures/api/predict_request.json'));
const PARAMS = { headers: { 'Content-Type': 'application/json' } };

function uuid4() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = Math.floor(Math.random() * 16);
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

export function predict() {
  const body = JSON.stringify(Object.assign({}, PAYLOAD, { transaction_id: uuid4() }));
  const res = http.post(`${TARGET_URL}/predict`, body, PARAMS);
  check(res, {
    'status is 200': (r) => r.status === 200,
    'body has fraud_score, decision, model_version': (r) => {
      try {
        const j = r.json();
        return j.fraud_score !== undefined && j.decision !== undefined && j.model_version !== undefined;
      } catch (e) {
        return false;
      }
    },
    'header X-Model-Version present': (r) => !!r.headers['X-Model-Version'],
  });
}

function pct(data, key) {
  const m = data.metrics.http_req_duration;
  return m && m.values && m.values[key] !== undefined ? m.values[key].toFixed(2) : 'n/a';
}

export function buildSummary(data) {
  const reqs = data.metrics.http_reqs ? data.metrics.http_reqs.values : { count: 0, rate: 0 };
  const failed = data.metrics.http_req_failed ? data.metrics.http_req_failed.values.rate : 'n/a';
  const checks = data.metrics.checks ? data.metrics.checks.values.rate : 'n/a';
  const text = [
    `test_id: ${TEST_ID}`,
    `target: ${TARGET_URL}`,
    `http_reqs: ${reqs.count} (${reqs.rate.toFixed(2)}/s)`,
    `http_req_failed rate: ${failed}`,
    `checks rate: ${checks}`,
    `http_req_duration ms: p50=${pct(data, 'p(50)')} p95=${pct(data, 'p(95)')} p99=${pct(data, 'p(99)')}`,
    '',
  ].join('\n');
  const out = { stdout: text };
  if (__ENV.K6_SUMMARY_PATH) {
    out[__ENV.K6_SUMMARY_PATH] = JSON.stringify(data, null, 2);
  }
  return out;
}
