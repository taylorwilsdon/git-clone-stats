// The API returns parallel arrays, with a different set of UTC dates per repository.
export const metrics = [
    {key: 'clones', label: 'Total clones', short: 'Clones', icon: 'copy'},
    {key: 'unique_clones', label: 'Unique cloners', short: 'Cloners', icon: 'users'},
    {key: 'views', label: 'Total views', short: 'Views', icon: 'eye'},
    {key: 'unique_views', label: 'Unique visitors', short: 'Visitors', icon: 'visitor'},
];
const dayMs = 86400000;
const isoDay = time => new Date(time).toISOString().slice(0, 10);
export const sum = values => values.reduce((total, n) => total + (n ?? 0), 0);

export function dateLabel(day, year = false) {
    return new Date(day).toLocaleDateString('en-US', {
        timeZone: 'UTC', month: 'short', day: day.length === 7 ? undefined : 'numeric',
        year: year || day.length === 7 ? 'numeric' : undefined,
    });
}

export function dateRange(start, end) {
    if (!start) return '';
    if (start === end) return dateLabel(end, true);
    return `${dateLabel(start, start.slice(0, 4) !== end.slice(0, 4))} – ${dateLabel(end, true)}`;
}

export function buildTraffic(repos, history, days, now = Date.now()) {
    const records = repos.map(repo => history[repo.name]?.labels ? history[repo.name] : {labels: []});
    const dates = records.flatMap(r => r.labels).sort();
    // Prefer completed days when the latest GitHub sample is yesterday.
    const end = days ? (dates.at(-1) === isoDay(now) ? isoDay(now) : isoDay(now - dayMs)) : dates.at(-1);
    const start = days ? isoDay(Date.parse(end) - (days - 1) * dayMs) : dates[0];
    const monthly = !days && Date.parse(end) - Date.parse(start) > 180 * dayMs;
    const labels = [];
    if (monthly) {
        const cursor = new Date(`${start.slice(0, 7)}-01`);
        while (cursor <= Date.parse(end)) {
            labels.push(isoDay(cursor).slice(0, 7));
            cursor.setUTCMonth(cursor.getUTCMonth() + 1);
        }
    } else {
        for (let t = Date.parse(start) - days * dayMs; t <= Date.parse(end); t += dayMs) {
            labels.push(isoDay(t));
        }
    }

    const index = new Map(labels.map((label, i) => [label, i]));
    const empty = () => Object.fromEntries(metrics.map(({key}) => [key, Array(labels.length).fill(null)]));
    const overall = empty();
    const coverage = Array(labels.length).fill(0);
    const rows = repos.map((repo, j) => {
        const record = records[j];
        const series = empty();
        record.labels.forEach((date, i) => {
            const pos = index.get(monthly ? date.slice(0, 7) : date);
            if (pos === undefined) return;
            if (series.clones[pos] === null) coverage[pos]++;
            for (const {key} of metrics) {
                const values = key === 'unique_clones' ? record.unique_clones ?? record.uniques : record[key];
                const value = Number(values?.[i]) || 0;
                series[key][pos] = (series[key][pos] ?? 0) + value;
                overall[key][pos] = (overall[key][pos] ?? 0) + value;
            }
        });
        const row = {...repo, series};
        for (const {key} of metrics) {
            series[key] = series[key].slice(days);
            row[key] = days ? sum(series[key]) : (repo[`total_${key}`] ?? 0);
        }
        return row;
    });
    const current = {}, previous = {};
    for (const {key} of metrics) {
        current[key] = overall[key].slice(days);
        previous[key] = overall[key].slice(0, days);
    }
    return {
        rows, start, end, current, previous,
        labels: labels.slice(days), priorLabels: labels.slice(0, days),
        coverage: coverage.slice(days), priorCoverage: coverage.slice(0, days),
    };
}

// Paths share a logical width. Labels and strokes retain their size at any viewport.
function linePaths(values, max, height, width = 1000) {
    const step = width / Math.max(1, values.length - 1);
    let line = '', area = '', dots = '';
    // A shared tangent smooths slopes without overshooting a peak or bridging a gap.
    function slope(i) {
        if (values[i - 1] == null || values[i + 1] == null) return 0;
        const before = values[i] - values[i - 1];
        const after = values[i + 1] - values[i];
        return before * after > 0 ? -(2 * before * after / (before + after)) * height / max : 0;
    }
    let first, last;
    values.forEach((value, i) => {
        if (value == null) return;
        const x = values.length === 1 ? width / 2 : i * step;
        const y = height - value / max * height;
        if (values[i - 1] == null) {
            first = x;
            line += `M${x} ${y}`;
            area += `M${x} ${height}V${y}`;
        } else {
            const curve = `C${x - step * .67} ${last + slope(i - 1) / 3} ${x - step * .33} ${y - slope(i) / 3} ${x} ${y}`;
            line += curve;
            area += curve;
        }
        if (values[i + 1] == null) {
            area += `V${height}Z`;
            if (first === x) dots += `M${x} ${y}h.01`;
        }
        last = y;
    });
    return {line, area, dots};
}

export function sparkline(values) {
    if (!values.some(n => n != null)) return '—';
    const {line, area, dots} = linePaths(values, Math.max(1, ...values), 26, 110);
    return `<svg class="spark" viewBox="-2 -2 114 31" aria-hidden="true">
        <path d="M0 26H110" stroke="var(--edge)" stroke-dasharray="3 3"/>
        <path d="${area}" fill="currentColor" opacity=".09"/>
        <path d="${line}${dots}" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round"/>
    </svg>`;
}

function axisStep(peak) {
    const magnitude = 10 ** Math.floor(Math.log10(peak / 4));
    const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(n => n * magnitude * 4 >= peak);
    return Math.ceil(step * magnitude);
}

const compact = new Intl.NumberFormat('en-US', {notation: 'compact', maximumFractionDigits: 1});
let plotId = 0;

export function drawPlot(el, labels, datasets, bars = false) {
    el.replaceChildren();
    el.classList.toggle('bars', bars);
    el.removeAttribute('tabindex');
    el.removeAttribute('aria-label');
    el.onpointerdown = el.onpointermove = el.onpointerleave = el.onkeydown = el.onblur = el.onfocus = null;
    if (!datasets[0].values.some(n => n != null)) {
        el.textContent = 'No traffic recorded for this period';
        return;
    }
    const step = axisStep(Math.max(1, ...datasets.flatMap(s => s.values)));
    const max = step * 4;
    const gradient = `fade-${++plotId}`;
    const count = labels.length;
    const offset = bars ? 500 / count : 0;
    const width = 1000 - offset * 2;
    const x = i => count === 1 ? 50 : (offset + i * width / (count - 1)) / 10;
    const layers = datasets.map(({values}, k) => {
        if (bars && k === 0) {
            return values.map((v, i) => v ? `<rect x="${x(i) * 10 - offset * .68}" y="${200 - v / max * 200}"
                width="${offset * 1.36}" height="${v / max * 200}" rx="2" fill="var(--accent)"/>` : '').join('');
        }
        const {line, area, dots} = linePaths(values, max, 200, width);
        return `<g transform="translate(${offset} 0)" class="series s${k}">
            ${!k ? `<path d="${area}" fill="url(#${gradient})"/>` : ''}
            <path d="${line}" class="trace" vector-effect="non-scaling-stroke"/>
            <path d="${dots}" class="trace dot" vector-effect="non-scaling-stroke"/>
        </g>`;
    });
    const ticks = Array.from({length: 5}, (_, i) =>
        `<div class="tick" style="bottom:${i * 25}%"><span>${compact.format(step * i)}</span></div>`);
    const intervals = Math.min(count - 1, count > 8 ? 8 : 6);
    const dates = Array.from({length: intervals + 1}, (_, i) => {
        const idx = Math.round(i * (count - 1) / (intervals || 1));
        return `<span class="axis-date" style="left:${x(idx)}%">${dateLabel(labels[idx])}</span>`;
    });

    const last = datasets[0].values.at(-1);
    el.innerHTML = `<div class="plane">
        ${ticks.join('')}
        <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
            <defs><linearGradient id="${gradient}" x2="0" y2="1">
                <stop stop-color="var(--accent)" stop-opacity=".28"/>
                <stop offset="1" stop-color="var(--accent)" stop-opacity=".015"/>
            </linearGradient></defs>
            ${(bars ? layers : layers.reverse()).join('')}
        </svg>
        ${bars || last == null || datasets.length > 2 ? '' :
            `<span class="endpoint" style="left:${x(count - 1)}%;bottom:${100 * last / max}%"></span>`}
        <div class="dates">${dates.join('')}</div>
        <div class="cursor" hidden></div>
        <div class="tooltip" role="status" hidden></div>
    </div>`;
    const plane = el.querySelector('.plane');
    const cursor = plane.querySelector('.cursor');
    const tooltip = plane.querySelector('.tooltip');
    let position = count - 1;
    function inspect(i) {
        position = Math.min(count - 1, Math.max(0, i));
        const left = x(position);
        cursor.hidden = tooltip.hidden = false;
        cursor.style.left = `${left}%`;
        cursor.innerHTML = datasets.map(({values}, k) => values[position] == null ? '' :
            `<b class="s${k}" style="bottom:${100 * values[position] / max}%"></b>`).join('');
        tooltip.innerHTML = `<strong>${dateLabel(labels[position], true)}</strong>` +
            datasets.map(({values, title, dates, coverage}, k) =>
                `<div><i class="s${k}"></i>${dates ? dateLabel(dates[position], true) : title}
                <b>${values[position]?.toLocaleString() ?? '—'}</b></div>
                ${coverage ? `<small>${coverage[position]} of ${datasets[0].total} repositories reporting</small>` : ''}`).join('');
        const start = plane.clientWidth * left / 100;
        tooltip.style.left = `${Math.max(-25, Math.min(plane.clientWidth - tooltip.offsetWidth,
            left > 50 ? start - tooltip.offsetWidth - 14 : start + 14))}px`;
    }
    el.tabIndex = 0;
    el.setAttribute('aria-label', `${datasets[0].title} chart. Use arrow keys to explore recorded traffic.`);
    el.onpointerdown = el.onpointermove = event => {
        const rect = plane.getBoundingClientRect();
        const point = (event.clientX - rect.left) / rect.width * 1000;
        inspect(Math.round((point - offset) / (width || 1) * (count - 1)));
    };
    el.onfocus = () => inspect(position);
    el.onblur = el.onpointerleave = () => { cursor.hidden = tooltip.hidden = true; };
    el.onkeydown = e => {
        if (e.key === 'ArrowLeft') inspect(position - 1);
        if (e.key === 'ArrowRight') inspect(position + 1);
        if (e.key === 'Escape') el.onblur();
    };
}
