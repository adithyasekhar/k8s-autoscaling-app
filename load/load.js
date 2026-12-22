// k6 load test.  k6 run -e BASE_URL=http://localhost:8000 -e RATE=10 -e DURATION=30s load/load.js
//   RATE        images per second           START_RATE + RAMP   climb from START_RATE to RATE over RAMP first
//   MAX_FAILED  allowed share of failures (default 0: not one request may fail)
//   P95_MS      allowed 95th percentile latency
//   VERSIONS    comma-separated app versions that must each have answered at least once
//   OUT         where to write a JSON summary
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const env = (name, fallback) => __ENV[name] || fallback;
const image = open('./sample.jpg', 'b');
const rate = Number(env('RATE', '10'));
const served = new Counter('served');
const statuses = new Counter('statuses');
const STATUSES = ['0', '200', '500', '502', '503', '504'];

const maxFailed = Number(env('MAX_FAILED', '0'));
const thresholds = {
  http_req_failed: [maxFailed === 0 ? 'rate==0' : `rate<=${maxFailed}`],
  http_req_duration: [`p(95)<${env('P95_MS', '2000')}`],
  dropped_iterations: ['count<=0'],
};
for (const v of env('VERSIONS', '').split(',').filter(Boolean)) thresholds[`served{version:${v}}`] = ['count>0'];
for (const s of STATUSES) thresholds[`statuses{code:${s}}`] = ['count>=0']; // makes k6 report each one

const stages = [];
if (__ENV.RAMP) stages.push({ target: rate, duration: __ENV.RAMP });
stages.push({ target: rate, duration: env('DURATION', '30s') });

export const options = {
  // A new connection per request, like many separate users. Reused connections stay on the pod they first reached,
  // so new pods would get no traffic and the test would say nothing about scaling.
  noConnectionReuse: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  thresholds,
  scenarios: {
    images: {
      executor: 'ramping-arrival-rate', // keeps sending at the set rate even when answers are slow, as users do
      startRate: Number(env('START_RATE', String(rate))),
      timeUnit: '1s',
      // All created before the test starts. Answers are slow while the app scales, so many requests are open at once,
      // and k6 skips sends while it creates more users in the middle of a test.
      preAllocatedVUs: 400,
      stages,
    },
  },
};

export default function () {
  const r = http.post(`${env('BASE_URL', 'http://localhost:8000')}/v1/images?width=400`, image, {
    headers: { 'Content-Type': 'image/jpeg' }, timeout: '15s', responseType: 'binary',
  });
  statuses.add(1, { code: String(r.status) });
  if (r.status === 200) served.add(1, { version: r.headers['X-App-Version'] });
  check(r, { 'is a WebP image': (x) => x.status === 200 && x.headers['Content-Type'] === 'image/webp' });
}

export function handleSummary(data) {
  const m = data.metrics;
  const values = (name) => (m[name] ? m[name].values : {});
  const out = {
    requests: values('http_reqs').count, failed_share: values('http_req_failed').rate,
    not_sent: values('dropped_iterations').count || 0, latency_ms: values('http_req_duration'), statuses: {}, versions: {},
    passed: Object.values(m).every((x) => Object.values(x.thresholds || {}).every((t) => t.ok)),
  };
  for (const [name, x] of Object.entries(m)) {
    const hit = name.match(/^(statuses|served)\{(?:code|version):(.+)\}$/);
    if (hit && x.values.count) out[hit[1] === 'served' ? 'versions' : 'statuses'][hit[2]] = x.values.count;
  }
  const text = JSON.stringify(out, null, 2) + '\n';
  return __ENV.OUT ? { stdout: text, [__ENV.OUT]: text } : { stdout: text };
}
