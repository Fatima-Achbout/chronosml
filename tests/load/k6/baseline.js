// Baseline: constant arrival rate against POST /predict.
// 20 ms (p99) is an experimental objective, not a guarantee; thresholds report but never abort.
import { THRESHOLDS, TEST_ID, SUMMARY_TREND_STATS, BASE_RPS, predict, buildSummary } from './lib.js';

export const options = {
  scenarios: {
    baseline: {
      executor: 'constant-arrival-rate',
      rate: BASE_RPS,
      timeUnit: '1s',
      duration: __ENV.DURATION || '5m',
      preAllocatedVUs: parseInt(__ENV.PRE_ALLOCATED_VUS || '20', 10),
      maxVUs: parseInt(__ENV.MAX_VUS || '200', 10),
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
