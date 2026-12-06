// Spike: BASE_RPS for 2m, ramp to 10x BASE_RPS within 30s, hold 3m, ramp down 1m ("x10 traffic peak").
// 20 ms (p99) is an experimental objective, not a guarantee; thresholds report but never abort.
import { THRESHOLDS, TEST_ID, SUMMARY_TREND_STATS, BASE_RPS, predict, buildSummary } from './lib.js';

const PEAK_RPS = BASE_RPS * 10;

export const options = {
  scenarios: {
    spike: {
      executor: 'ramping-arrival-rate',
      startRate: BASE_RPS,
      timeUnit: '1s',
      preAllocatedVUs: parseInt(__ENV.PRE_ALLOCATED_VUS || '50', 10),
      maxVUs: parseInt(__ENV.MAX_VUS || '1000', 10),
      stages: [
        { target: BASE_RPS, duration: '2m' },
        { target: PEAK_RPS, duration: '30s' },
        { target: PEAK_RPS, duration: '3m' },
        { target: BASE_RPS, duration: '1m' },
      ],
    },
  },
  thresholds: THRESHOLDS,
  tags: { test_id: TEST_ID },
  summaryTrendStats: SUMMARY_TREND_STATS,
};

export default function () {
  predict();
}

export function handleSummary(data) {
  return buildSummary(data);
}
