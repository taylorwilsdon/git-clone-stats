import {buildTraffic, dateLabel, dateRange, drawPlot, metrics, sparkline, sum} from './traffic.mjs';

const $ = selector => document.querySelector(selector);
const icon = name => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><use href="icons.svg#${name}"/></svg>`;
const themeToggle = $('#theme-toggle');
const syncButton = $('#sync-button');
const bannerSyncBtn = $('#banner-sync-btn');
const repoModal = $('#repo-modal');
const sourcesModal = $('#sources-modal');
const sourcesModalTitle = $('#sources-modal-title');
const sourcesModalBody = $('#sources-modal-body');
const newRepoInput = $('#new-repo-input');
const addRepoBtn = $('#add-repo-btn');
const trackedReposList = $('#tracked-repos-list');
const exportBtn = $('#export-btn');
const importBtn = $('#import-btn');
const importFile = $('#import-file');
const replaceExisting = $('#replace-existing');
const searchInput = $('#search-input');
const sortSelect = $('#sort-select');
const reposContainer = $('#repos-container');

let githubUsername = '', githubOrg = '';
let traffic;
let days = 30;
let metric = metrics[0];
let chartStyle = 'line';
let view = 'list';
let sortBy = 'clones', ascending = false;
let requestId = 0;
let authStatus;
const expanded = new Set();

function showNotice(message, button, action) {
    const notice = $('#loading');
    notice.hidden = false;
    notice.textContent = message;
    const cta = document.createElement('button');
    cta.className = 'btn primary';
    cta.textContent = button;
    cta.onclick = action;
    notice.append(cta);
}

async function init() {
    try {
        const response = await fetch('/auth/status');
        if (!response.ok) throw new Error('Authentication check failed');
        authStatus = await response.json();
        if (!authStatus.authenticated) {
            if (authStatus.oauth_configured) {
                showNotice('Sign in to see your repository traffic.', 'Sign in with GitHub', () => location.assign('/auth/login'));
            } else {
                showNotice('Configure GitHub OAuth or set GITHUB_TOKEN and GITHUB_USERNAME to start tracking.', 'Reload', () => location.reload());
            }
            return;
        }
        const avatar = $('#user-avatar');
        if (authStatus.user?.avatar_url) {
            avatar.src = authStatus.user.avatar_url;
            avatar.hidden = false;
            $('.account .icon').setAttribute('hidden', '');
        }
        $('#logout-btn').hidden = !authStatus.oauth_configured;
        $('#logout-btn').onclick = () => location.assign('/auth/logout');
        $('#manage-repos-button').hidden = syncButton.hidden = false;
        fetchStats();
    } catch (error) {
        showNotice('Could not check your sign-in status.', 'Retry', init);
    }
}

function showToast(message, type = 'success') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    const container = $('#toast-container');
    ($('dialog[open]') || document.body).append(container);
    container.append(toast);
    setTimeout(() => toast.remove(), 3500);
}

function updateSync(repos) {
    const status = $('#sync-status');
    const latest = repos.map(r => r.last_updated).filter(Boolean).sort().at(-1);
    const minutes = Math.floor((Date.now() - Date.parse(latest)) / 60000);
    status.hidden = !latest;
    if (latest) {
        status.title = new Date(latest).toLocaleString();
        const age = minutes < 1 ? 'just now' : minutes < 60 ? `${minutes}m ago`
            : minutes < 1440 ? `${Math.floor(minutes / 60)}h ago` : `${Math.floor(minutes / 1440)}d ago`;
        status.textContent = `Synced ${age}`;
    }
    const errors = repos.filter(r => r.last_sync_error);
    const stale = repos.filter(r => r.stale);
    const warning = Boolean(errors.length || stale.length);
    $('#staleness-banner').hidden = !warning;
    status.classList.toggle('warning', warning);
    $('#staleness-message').textContent = errors.length
        ? `Sync failed for ${errors.map(r => r.name).join(', ')}. Check your token and try again.`
        : `${stale.length} ${stale.length === 1 ? 'repository needs' : 'repositories need'} a sync. GitHub keeps 14 days of traffic history.`;
}

async function fetchStats(period = days) {
    const id = ++requestId;
    $('#dashboard').setAttribute('aria-busy', 'true');
    try {
        const [data, history] = await Promise.all([
            api.get('/api/stats'),
            api.get(`/api/chart-data?days=${period ? period * 2 + 1 : 0}`).catch(() => null),
        ]);
        if (id !== requestId) return;
        if (!data) throw new Error('Unable to load repository data');
        githubUsername = data.github_username || authStatus.user?.username || '';
        githubOrg = data.github_org || '';
        $('#user-name').textContent = githubUsername || authStatus.user?.name || 'GitHub';
        $('.account').hidden = false;
        $('#owner-type-select').hidden = !githubOrg;
        const repos = data.stats.map(r => ({
            ...r, name: r.repo, star_count: r.star_count ?? 0, forks_count: r.forks_count ?? 0,
        }));
        days = history ? period : 0;
        traffic = buildTraffic(repos, history?.chart_data || {}, days);
        $('#loading').hidden = true;
        $('#dashboard').hidden = false;
        updateSync(repos);
        renderOverview();
        renderRepos();
        if (!history) showToast('Traffic history unavailable. Showing all-time totals.', 'error');
    } catch (error) {
        if (id !== requestId) return;
        console.error(error);
        if (traffic) showToast('Could not update repository data.', 'error');
        else showNotice('Could not load your repositories.', 'Retry', () => fetchStats(period));
    } finally {
        if (id === requestId) $('#dashboard').removeAttribute('aria-busy');
    }
}

function selectButton(group, button) {
    for (const item of $(group).querySelectorAll('button')) {
        item.setAttribute('aria-pressed', item === button);
    }
}

function changeLabel(total, prior) {
    if (!prior) return '';
    const delta = (total - prior) / prior * 100;
    const title = `Compared with ${prior.toLocaleString()} recorded in the previous ${days} days`;
    const direction = delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat';
    return `<span class="change ${direction}" title="${title}" aria-label="${delta.toFixed(1)}% ${title}">
        ${delta ? icon('external') : ''}${Math.abs(delta).toFixed(1)}%</span>`;
}

function renderOverview() {
    const {start, end, rows, current, previous} = traffic;
    const missing = days && !traffic.coverage.some(Boolean);
    selectButton('#time-filter', $(`[data-days="${days}"]`));
    $('#date-range').textContent = dateRange(start, end) || 'All time';
    $('.metrics').innerHTML = metrics.map(({key, icon: symbol, label}) => {
        const total = days ? sum(current[key]) : sum(rows.map(r => r[key]));
        const hint = key.startsWith('unique') ? 'Sum of daily unique counts across repositories' : 'Recorded across all repositories';
        return `<button data-key="${key}" title="${hint}">
            <span class="metric-label">${icon(symbol)}${label}</span>
            <span class="metric-value">${missing ? '—' : total.toLocaleString()} ${missing ? '' : changeLabel(total, sum(previous[key]))}</span>
        </button>`;
    }).join('');
    renderPlot();
}

function renderPlot() {
    const {labels, priorLabels, current, previous, coverage, priorCoverage, rows} = traffic;
    selectButton('.metrics', $(`[data-key="${metric.key}"]`));
    $('#metric-name').textContent = metric.label + (labels[0]?.length === 7 ? ' by month' : '');
    const datasets = [{values: current[metric.key], title: metric.label, coverage, total: rows.length}];
    const compare = $('#compare');
    compare.hidden = !coverage.some(Boolean) || !previous[metric.key].some(n => n != null);
    if (!compare.hidden) {
        compare.title = `Compare recorded traffic with ${dateRange(priorLabels[0], priorLabels.at(-1))}`;
        $('#compare span').textContent = `Previous ${days} days`;
        if (compare.getAttribute('aria-pressed') === 'true') {
            datasets.push({values: previous[metric.key], dates: priorLabels, coverage: priorCoverage});
        }
    }
    const plot = $('#overview-plot');
    drawPlot(plot, labels, datasets, chartStyle === 'bars');
    if (days && !coverage.some(Boolean) && rows.some(r => r.total_clones || r.total_views)) {
        const allTime = document.createElement('button');
        allTime.className = 'btn';
        allTime.textContent = 'View all time';
        allTime.onclick = () => fetchStats(0);
        plot.append(allTime);
    }
}

// Stable, locally generated pixel marks make long lists easier to scan.
function identicon(name) {
    let seed = 17;
    for (const letter of name) seed = Math.imul(seed, 31) + letter.charCodeAt(0) >>> 0;
    const hue = [256, 172, 210, 17, 329, 141, 43, 225][seed % 8];
    let pixels = '';
    for (let y = 0; y < 5; y++) {
        for (let x = 0; x <= 2; x++) {
            seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
            if (seed > 2 ** 31) continue;
            pixels += `M${x} ${y}h1v1h-1zM${4 - x} ${y}h1v1h-1z`;
        }
    }
    return `<svg class="identicon" viewBox="-1 -1 7 7" aria-hidden="true" style="--h:${hue}"><path d="${pixels}"/></svg>`;
}

const columns = [
    {key: 'name', short: 'Repository'}, ...metrics,
    {key: 'star_count', short: 'Stars', icon: 'star'}, {key: 'forks_count', short: 'Forks', icon: 'fork'}
];

function repoName(repo) {
    const error = repo.last_sync_error || (repo.stale && 'Sync needed');
    return `${identicon(repo.name)}<span class="name" title="${escapeHtml(repo.name)}">${escapeHtml(repo.name)}</span>
        ${error ? `<span class="warn" title="${escapeHtml(error)}">!</span>` : ''}`;
}

function repoValue(repo, key) {
    if (days && repo.series[key] && repo.series[key].every(v => v == null)) return '—';
    return repo[key].toLocaleString();
}

function repoDetails(repo) {
    const badgeUrl = `/badge/${encodeURIComponent(repo.name)}/total.svg`;
    const path = resolveGitHubRepoPath(repo);
    const markdown = `[![Clones](${location.origin}${badgeUrl})](https://github.com/${path}/graphs/traffic)`;
    const date = value => value ? dateLabel(value.slice(0, 10), true) : 'Never';
    return `<div class="details">
        <div class="breakdown">${columns.slice(1).map(({short, key}) =>
            `<span>${short} <b>${repoValue(repo, key)}</b></span>`).join('')}</div>
        <div class="metadata">
            ${days ? `<span>Days recorded <b>${repo.series.clones.filter(v => v != null).length} of ${days}</b></span>` : ''}
            <span>First collected <b>${date(repo.first_collected)}</b></span>
            <span>Last sync <b>${date(repo.last_updated)}</b></span>
            ${repo.last_sync_error ? `<span class="error">${escapeHtml(repo.last_sync_error)}</span>` : ''}
        </div>
        <div class="detail-actions">
            <img src="${badgeUrl}" title="All-time clones" alt="All-time clones badge" loading="lazy">
            <button class="btn" data-copy-markdown="${escapeHtml(markdown)}" title="Copy badge Markdown">${icon('copy')} Copy Markdown</button>
            <button class="btn" data-sources-repo="${escapeHtml(repo.name)}">${icon('line')} Traffic insights</button>
            <a class="btn" href="https://github.com/${escapeHtml(path)}" target="_blank" rel="noopener">GitHub ${icon('external')}</a>
        </div>
    </div>`;
}

function renderTable(rows) {
    const headers = columns.map(({key, short, icon: symbol, label}) => {
        const active = sortBy === key;
        const arrow = active ? icon('down') : '';
        const title = label || short;
        return `<th class="${key}" ${active ? `aria-sort="${ascending ? 'ascending' : 'descending'}"` : ''}>
            <button data-sort="${key}" title="Sort by ${title.toLowerCase()}">
                ${key.endsWith('_count') ? icon(symbol) : ''}${short}${arrow}
            </button></th>`;
    });
    reposContainer.innerHTML = `<div class="panel table-wrap"><table class="repo-table">
        <thead><tr>${headers.join('')}<th class="trend">Clone trend</th><th></th></tr></thead>
        <tbody>${rows.map(repo => {
            const open = expanded.has(repo.name);
            return `<tr class="summary">
                <th scope="row"><button aria-expanded="${open}" data-expand="${escapeHtml(repo.name)}">${repoName(repo)}</button></th>
                ${columns.slice(1).map(({key}) => `<td class="${key}">${repoValue(repo, key)}</td>`).join('')}
                <td class="trend">${sparkline(repo.series.clones)}</td>
                <td class="chevron">${icon('right')}</td>
            </tr>
            <tr class="detail-row" ${open ? '' : 'hidden'}><td colspan="9">${open ? repoDetails(repo) : ''}</td></tr>`;
        }).join('')}</tbody></table></div>`;
}

function renderCharts(rows) {
    reposContainer.innerHTML = '<div class="charts"></div>';
    for (const repo of rows) {
        const item = document.createElement('article');
        item.className = 'panel chart';
        item.innerHTML = `<h3>${repoName(repo)}</h3>
            <div class="legend">${metrics.map(({key, short}, i) =>
                `<span><i class="s${i}"></i>${short} <b>${repoValue(repo, key)}</b></span>`).join('')}</div>
            <div class="plot"></div>${repoDetails(repo)}`;
        $('.charts').append(item);
        drawPlot(item.querySelector('.plot'), traffic.labels,
            metrics.map(({key, label}) => ({title: label, values: repo.series[key]})));
    }
}

function renderRepos() {
    if (!traffic) return;
    const query = searchInput.value.trim().toLowerCase();
    const rows = traffic.rows.filter(r => r.name.toLowerCase().includes(query));
    rows.sort((a, b) => (ascending ? 1 : -1) * (sortBy === 'name'
        ? a.name.localeCompare(b.name) : a[sortBy] - b[sortBy]));
    $('#total-repos').textContent = query ? `${rows.length} / ${traffic.rows.length}` : rows.length;
    sortSelect.value = `${sortBy}:${ascending}`;
    sortSelect.classList.toggle('visible', view === 'charts');
    if (!rows.length) {
        reposContainer.innerHTML = `<div class="panel notice">${query
            ? 'No matching repositories. <button class="btn" id="clear-search">Clear search</button>'
            : 'Track your first repository to see traffic here. <button class="btn primary" id="start">Add repository</button>'}</div>`;
    } else if (view === 'list') renderTable(rows);
    else renderCharts(rows);
}

// Utility: Safe HTML escaping
function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

async function makeAuthenticatedRequest(url, options = {}) {
    try {
        const response = await fetch(url, options);

        if (response.status === 401) {
            if (authStatus.oauth_configured) {
                showToast('Please login to continue', 'error');
                setTimeout(() => {
                    window.location.href = '/auth/login';
                }, 1500);
            } else {
                showToast('Authentication required - please configure credentials', 'error');
            }
            return null;
        }

        return response;
    } catch (error) {
        console.error('API request failed:', error);
        showToast('Network error occurred', 'error');
        return null;
    }
}

function resolveGitHubRepoPath(repo) {
    if (repo.name.includes('/')) {
        return repo.name;
    }
    if (repo.owner_type === 'org' && githubOrg) {
        return `${githubOrg}/${repo.name}`;
    }
    return githubUsername ? `${githubUsername}/${repo.name}` : repo.name;
}

// API Helper Functions
const api = {
    async get(url) {
        const response = await makeAuthenticatedRequest(url);
        if (!response) return null;

        if (!response.ok) {
            const error = await response.text();
            throw new Error(error || `Request failed: ${response.status}`);
        }
        return response.json();
    },

    async post(url, data = {}) {
        const response = await makeAuthenticatedRequest(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data)
        });
        if (!response) return null;

        if (!response.ok) {
            const error = await response.text();
            throw new Error(error || `Request failed: ${response.status}`);
        }
        return response.json();
    }
};

async function withButtonLoading(button, loadingText, action) {
    const originalContent = button.innerHTML;
    button.disabled = true;
    button.innerHTML = `<span class="spinner"></span>${loadingText ? `<span>${loadingText}</span>` : ''}`;

    try {
        return await action();
    } finally {
        button.disabled = false;
        button.innerHTML = originalContent;
    }
}

async function runSync() {
    if (syncButton.disabled) return;
    await withButtonLoading(syncButton, 'Syncing...', async () => {
        try {
            const result = await api.post('/api/sync');
            if (!result) return;
            showToast(result.message || 'Sync completed successfully!', 'success');
            await fetchStats();
        } catch (error) {
            console.error('Sync error:', error);
            showToast(error.message || 'Sync failed', 'error');
        }
    });
}

// Traffic Sources (Referrers & Popular Paths) Modal
async function openSourcesModal(repoName) {
    sourcesModalTitle.textContent = `${repoName} · Traffic insights`;
    sourcesModalBody.innerHTML = `
        <div class="loading-repos">
            <span class="spinner"></span>
            Loading traffic insights...
        </div>
    `;
    sourcesModal.dataset.repo = repoName;
    sourcesModal.showModal();

    try {
        const data = await api.get(`/api/repo/sources?repo=${encodeURIComponent(repoName)}`);
        if (sourcesModal.dataset.repo !== repoName) return;
        if (!data) throw new Error('No traffic data');

        const refRows = (data.referrers || []).map(r => `
            <tr>
                <td>${escapeHtml(r.referrer)}</td>
                <td class="num">${Number(r.count).toLocaleString()}</td>
                <td class="num">${Number(r.uniques).toLocaleString()}</td>
            </tr>
        `).join('');

        const pathRows = (data.popular_paths || []).map(p => `
            <tr>
                <td title="${escapeHtml(p.title || p.path)}"><code>${escapeHtml(p.path)}</code></td>
                <td class="num">${Number(p.count).toLocaleString()}</td>
                <td class="num">${Number(p.uniques).toLocaleString()}</td>
            </tr>
        `).join('');

        sourcesModalBody.innerHTML = `
            <div class="sources-section">
                <h3>Top Referrers ${data.referrers_snapshot_date ? `<span class="snapshot-date">(14d snapshot ${escapeHtml(data.referrers_snapshot_date)})</span>` : ''}</h3>
                ${refRows ? `
                    <table class="sources-table">
                        <thead><tr><th>Source</th><th class="num">Views</th><th class="num">Uniques</th></tr></thead>
                        <tbody>${refRows}</tbody>
                    </table>
                ` : '<p class="empty-repos">No referrer snapshots captured yet. Run a sync to collect them.</p>'}
            </div>
            <div class="sources-section">
                <h3>Popular Paths ${data.paths_snapshot_date ? `<span class="snapshot-date">(14d snapshot ${escapeHtml(data.paths_snapshot_date)})</span>` : ''}</h3>
                ${pathRows ? `
                    <table class="sources-table">
                        <thead><tr><th>Path</th><th class="num">Views</th><th class="num">Uniques</th></tr></thead>
                        <tbody>${pathRows}</tbody>
                    </table>
                ` : '<p class="empty-repos">No popular path snapshots captured yet. Run a sync to collect them.</p>'}
            </div>
        `;
    } catch (error) {
        console.error('Error loading traffic sources:', error);
        sourcesModalBody.innerHTML = '<p class="empty-repos">Failed to load traffic insights.</p>';
    }
}

// Repository Management Functions
async function fetchTrackedRepos() {
    try {
        const data = await api.get('/api/tracked-repos');
        return data ? data.repositories : [];
    } catch (error) {
        console.error('Error fetching tracked repos:', error);
        showToast('Failed to load tracked repositories', 'error');
        return [];
    }
}

async function addTrackedRepo(repoName, ownerType = 'user') {
    try {
        const result = await api.post('/api/tracked-repos/add', {
            repo_name: repoName,
            owner_type: ownerType
        });
        if (!result) return false;
        showToast(result.message, 'success');
        return true;
    } catch (error) {
        console.error('Error adding repo:', error);
        showToast(`Failed to add repository: ${error.message}`, 'error');
        return false;
    }
}

async function removeTrackedRepo(repoName) {
    try {
        const result = await api.post('/api/tracked-repos/remove', { repo_name: repoName });
        if (!result) return false;
        showToast(result.message, 'success');
        return true;
    } catch (error) {
        console.error('Error removing repo:', error);
        showToast(`Failed to remove repository: ${error.message}`, 'error');
        return false;
    }
}

async function loadTrackedRepos() {
    trackedReposList.innerHTML = `
        <div class="loading-repos">
            <span class="spinner"></span>
            Loading tracked repositories...
        </div>
    `;
    const repos = await fetchTrackedRepos();
    renderTrackedRepos(repos);
}

async function handleAddRepo() {
    if (addRepoBtn.disabled) return;
    const repoName = newRepoInput.value.trim();
    if (!repoName) {
        showToast('Please enter a repository name', 'error');
        return;
    }

    if (!/^[a-zA-Z0-9\-_.\/]+$/.test(repoName)) {
        showToast('Repository name can only contain letters, numbers, hyphens, underscores, dots, and slashes', 'error');
        return;
    }

    const ownerType = $('#owner-type-select').value;

    await withButtonLoading(addRepoBtn, 'Adding...', async () => {
        const success = await addTrackedRepo(repoName, ownerType);
        if (success) {
            newRepoInput.value = '';
            await loadTrackedRepos();
            await fetchStats();
        }
    });
}

async function handleRemoveRepo(repoName) {
    if (!confirm(`Are you sure you want to stop tracking "${repoName}"? This will not delete existing data.`)) {
        return;
    }

    const success = await removeTrackedRepo(repoName);
    if (success) {
        await loadTrackedRepos();
        await fetchStats();
    }
}

// Export/Import Functions
async function exportDatabase() {
    await withButtonLoading(exportBtn, 'Exporting...', async () => {
        try {
            const response = await makeAuthenticatedRequest('/api/export?download=1');
            if (!response || !response.ok) throw new Error('Export failed');

            const blob = await response.blob();
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;

            const contentDisposition = response.headers.get('Content-Disposition');
            const match = contentDisposition && contentDisposition.match(/filename="?([^"]+)"?/);
            const filename = match
                ? match[1]
                : `github_stats_backup_${new Date().toISOString().split('T')[0]}.json`;

            a.download = filename;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            window.URL.revokeObjectURL(url);

            showToast('Database exported successfully!', 'success');
        } catch (error) {
            console.error('Export error:', error);
            showToast('Failed to export database', 'error');
        }
    });
}

async function importDatabase(file, shouldReplace) {
    try {
        const text = await file.text();
        const parsed = JSON.parse(text);
        const payload = parsed.export ? parsed.export : parsed;

        const result = await api.post('/api/import', {
            import: payload,
            replace_existing: shouldReplace
        });
        if (!result) return;

        showToast('Database imported successfully!', 'success');
        await fetchStats();
        await loadTrackedRepos();
    } catch (error) {
        console.error('Import error:', error);
        showToast(`Failed to import database: ${error.message}`, 'error');
    }
}

function handleImportClick() {
    importFile.click();
}

async function handleFileSelect(event) {
    const file = event.target.files[0];
    if (!file) return;

    if (!file.name.endsWith('.json')) {
        showToast('Please select a JSON file', 'error');
        importFile.value = '';
        return;
    }

    const shouldReplace = replaceExisting.checked;

    if (shouldReplace) {
        const confirmed = confirm(
            'Warning: This will replace ALL existing data in the database. ' +
            'This action cannot be undone. Are you sure you want to continue?'
        );
        if (!confirmed) {
            importFile.value = '';
            return;
        }
    }

    await withButtonLoading(importBtn, 'Importing...', async () => {
        try {
            await importDatabase(file, shouldReplace);
        } finally {
            importFile.value = '';
        }
    });
}

function renderTrackedRepos(repos) {
    trackedReposList.innerHTML = repos.map(repo => {
        const name = escapeHtml(typeof repo === 'string' ? repo : repo.repo_name);
        const owner = repo.owner_type === 'org' ? 'Organization' : 'Personal';
        return `<div class="tracked">
            <span>${name}</span>${githubOrg ? `<small>${owner}</small>` : ''}
            <button data-remove-repo="${name}" aria-label="Remove ${name}">Remove</button>
        </div>`;
    }).join('') || 'No repositories tracked yet.';
}

function showModal() {
    repoModal.showModal();
    loadTrackedRepos();
}

for (const dialog of document.querySelectorAll('dialog')) {
    dialog.querySelector('.close').onclick = () => dialog.close();
    dialog.onclick = e => {
        if (e.target === dialog) dialog.close();
    };
}

themeToggle.onclick = () => {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    localStorage.setItem('theme', root.dataset.theme);
};
$('#time-filter').onclick = e => {
    const button = e.target.closest('button');
    if (button) fetchStats(Number(button.dataset.days));
};
$('.metrics').onclick = e => {
    const button = e.target.closest('button');
    if (!button) return;
    metric = metrics.find(m => m.key === button.dataset.key);
    renderPlot();
};
$('#compare').onclick = e => {
    const button = e.currentTarget;
    button.setAttribute('aria-pressed', button.getAttribute('aria-pressed') !== 'true');
    renderPlot();
};
$('#chart-style').onclick = e => {
    const button = e.target.closest('button');
    if (!button) return;
    chartStyle = button.dataset.style;
    selectButton('#chart-style', button);
    renderPlot();
};
$('#views').onclick = e => {
    const button = e.target.closest('button');
    if (!button) return;
    view = button.dataset.view;
    selectButton('#views', button);
    renderRepos();
};
reposContainer.onclick = async e => {
    const header = e.target.closest('[data-sort]');
    const summary = e.target.closest('.summary');
    const button = e.target.closest('button');
    if (header) {
        const key = header.dataset.sort;
        ascending = sortBy === key ? !ascending : key === 'name';
        sortBy = key;
        renderRepos();
        $(`[data-sort="${key}"]`).focus({preventScroll: true});
    } else if (summary) {
        const toggle = summary.querySelector('button');
        const name = toggle.dataset.expand;
        const details = summary.nextElementSibling;
        if (details.hidden) {
            expanded.add(name);
            details.cells[0].innerHTML = repoDetails(traffic.rows.find(r => r.name === name));
        } else {
            expanded.delete(name);
        }
        details.hidden = !details.hidden;
        toggle.setAttribute('aria-expanded', !details.hidden);
    } else if (button?.dataset.copyMarkdown) {
        try {
            await navigator.clipboard.writeText(button.dataset.copyMarkdown);
            showToast('Badge Markdown copied');
        } catch {
            showToast('Could not copy to clipboard', 'error');
        }
    } else if (button?.dataset.sourcesRepo) {
        openSourcesModal(button.dataset.sourcesRepo);
    } else if (button?.id === 'clear-search') {
        searchInput.value = '';
        searchInput.focus();
        renderRepos();
    } else if (button?.id === 'start') showModal();
};

for (const {key, short} of columns) {
    for (const asc of [false, true]) {
        sortSelect.add(new Option(`${key === 'name' ? 'Name' : short} ${asc ? '↑' : '↓'}`, `${key}:${asc}`));
    }
}
sortSelect.onchange = () => {
    const [key, asc] = sortSelect.value.split(':');
    sortBy = key;
    ascending = asc === 'true';
    renderRepos();
};
searchInput.oninput = renderRepos;
document.addEventListener('keydown', e => {
    if (e.key === '/' && traffic && !$('dialog[open]') && !e.target.matches('input, select') &&
        !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        searchInput.focus();
    }
});
trackedReposList.onclick = e => {
    const name = e.target.closest('button')?.dataset.removeRepo;
    if (name) handleRemoveRepo(name);
};
syncButton.onclick = bannerSyncBtn.onclick = runSync;
$('#manage-repos-button').onclick = showModal;
addRepoBtn.onclick = handleAddRepo;
newRepoInput.onkeydown = e => {
    if (e.key === 'Enter') handleAddRepo();
};
exportBtn.onclick = exportDatabase;
importBtn.onclick = handleImportClick;
importFile.onchange = handleFileSelect;

init();
function refresh() {
    if (authStatus?.authenticated && !document.hidden && !$('#dashboard').hasAttribute('aria-busy')) fetchStats();
}
setInterval(refresh, 5 * 60 * 1000);
document.addEventListener('visibilitychange', refresh);
