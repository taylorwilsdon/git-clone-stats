import assert from 'node:assert/strict';
import test from 'node:test';
import {buildTraffic, dateRange, sparkline, sum} from '../git_clone_stats/static/traffic.mjs';

const now = Date.parse('2026-01-04T01:30:00Z');
const repos = [{name: 'one'}, {name: 'two'}];

test('periods are adjacent UTC windows ending yesterday without a sample for today', () => {
    const result = buildTraffic(repos, {
        one: {
            labels: ['2025-12-28', '2025-12-29', '2025-12-31', '2026-01-01', '2026-01-03'],
            clones: [999, 17, 11, 4, 0], uniques: [40, 5, 3, 2, 0],
        },
        two: {labels: ['2026-01-01'], clones: [6], unique_clones: [4]},
    }, 3, now);

    assert.deepEqual(result.priorLabels, ['2025-12-29', '2025-12-30', '2025-12-31']);
    assert.deepEqual(result.labels, ['2026-01-01', '2026-01-02', '2026-01-03']);
    assert.deepEqual(result.current.clones, [10, null, 0]);
    assert.deepEqual(result.coverage, [2, 0, 1]);
    assert.deepEqual(result.priorCoverage, [1, 0, 1]);
    assert.equal(sum(result.previous.clones), 28);
    assert.equal(result.rows[0].clones, 4);
    assert.equal(sum(result.current.unique_clones), 6);
});

test('a current sample rolls the range forward for all repositories', () => {
    const data = buildTraffic(repos, {
        two: {labels: ['2026-01-04'], views: [23], unique_views: [12]},
    }, 7, now);
    assert.equal(dateRange(data.start, data.end), 'Dec 29, 2025 – Jan 4, 2026');
    assert.equal(data.labels.length, 7);
    assert.equal(data.rows[1].unique_views, 12);
    assert.equal(data.current.views.at(-1), 23);
    assert.equal(sparkline(data.rows[0].series.clones), '—');
});

test('long histories group by calendar month and count each reporting repository once', () => {
    const data = buildTraffic([{name: 'one', total_clones: 34}], {
        one: {labels: ['2025-05-01', '2025-05-31', '2026-01-03'], clones: [11, 7, 16]},
    }, 0, now);
    assert.equal(data.labels[0], '2025-05');
    assert.equal(data.labels.at(-1), '2026-01');
    assert.equal(data.coverage[0], 1);
    assert.equal(data.current.clones[0], 18);
    assert.equal(data.current.clones[1], null);
    assert.equal(data.rows[0].clones, 34);
    assert.deepEqual(data.priorLabels, []);
});

test('all-time totals remain available if the history endpoint is offline', () => {
    const data = buildTraffic([{name: 'one', total_views: 100}], {}, 0, now);
    assert.deepEqual(data.labels, []);
    assert.equal(data.rows[0].views, 100);
    assert.equal(dateRange(data.start, data.end), '');
});
