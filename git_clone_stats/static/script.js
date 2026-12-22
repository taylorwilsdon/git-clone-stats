// Utility: Safe HTML escaping
function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Theme Management
const themeToggle = document.getElementById('theme-toggle');
const html = document.documentElement;

function initTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    html.setAttribute('data-theme', savedTheme);
    updateThemeIcon(savedTheme);
}

function updateThemeIcon(theme) {
    const icon = themeToggle.querySelector('i');
    icon.className = theme === 'dark' ? 'fas fa-sun' : 'fas fa-moon';
}

themeToggle.addEventListener('click', () => {
    const currentTheme = html.getAttribute('data-theme');
    const newTheme = currentTheme === 'dark' ? 'light' : 'dark';

    html.setAttribute('data-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    updateThemeIcon(newTheme);

    if (currentView === 'charts' && lastChartData) {
        renderCharts(lastChartData);
    }

    showToast('Theme updated!', 'success');
});

// Authentication Management
let authStatus = {
    authenticated: false,
    oauth_configured: false,
    user: null
};

async function checkAuthStatus() {
    try {
        const response = await fetch('/auth/status');
        if (response.ok) {
            authStatus = await response.json();
            updateAuthUI();
            return authStatus;
        }
    } catch (error) {
        console.error('Auth status check failed:', error);
    }
    return null;
}

function updateAuthUI() {
    const loginSection = document.getElementById('login-section');
    const userSection = document.getElementById('user-section');
    const legacySection = document.getElementById('legacy-section');

    loginSection.style.display = 'none';
    userSection.style.display = 'none';
    legacySection.style.display = 'none';

    if (authStatus.oauth_configured) {
        if (authStatus.authenticated && authStatus.user) {
            userSection.style.display = 'block';
            const userName = document.getElementById('user-name');
            const userAvatar = document.getElementById('user-avatar');

            userName.textContent = authStatus.user.name || authStatus.user.username;

            if (authStatus.user.avatar_url) {
                userAvatar.src = authStatus.user.avatar_url;
                userAvatar.style.display = 'block';
            } else {
                userAvatar.style.display = 'none';
            }
        } else {
            loginSection.style.display = 'block';
        }
    } else {
        if (authStatus.authenticated) {
            legacySection.style.display = 'block';
        } else {
            showAuthRequiredOverlay();
        }
    }
}

function showAuthRequiredOverlay() {
    if (document.querySelector('.auth-required-overlay')) {
        return;
    }
    const overlay = document.createElement('div');
    overlay.className = 'auth-required-overlay';
    overlay.innerHTML = `
        <div class="auth-required-content">
            <h2>Authentication Required</h2>
            <p>Please configure GitHub OAuth credentials or set GITHUB_TOKEN and GITHUB_USERNAME environment variables to use this application.</p>
            <button onclick="window.location.reload()" class="btn btn-primary">
                <i class="fas fa-refresh"></i>
                Refresh
            </button>
        </div>
    `;
    document.body.appendChild(overlay);
}

function initAuth() {
    const loginBtn = document.getElementById('login-btn');
    const logoutBtn = document.getElementById('logout-btn');

    if (loginBtn) {
        loginBtn.addEventListener('click', () => {
            window.location.href = '/auth/login';
        });
    }

    if (logoutBtn) {
        logoutBtn.addEventListener('click', () => {
            window.location.href = '/auth/logout';
        });
    }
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

// Toast Notifications
function showToast(message, type = 'success') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;

    const icon = type === 'success' ? 'fas fa-check-circle' : 'fas fa-exclamation-circle';
    toast.innerHTML = `<i class="${icon}"></i><span>${escapeHtml(message)}</span>`;

    container.appendChild(toast);

    setTimeout(() => toast.classList.add('show'), 100);
    setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(() => {
            if (toast.parentNode) {
                container.removeChild(toast);
            }
        }, 300);
    }, 3000);
}

// State Management
let allRepos = [];
let filteredRepos = [];
let githubUsername = '';
let githubOrg = '';
let repoCardTemplate = '';
let currentView = 'cards';
let chartInstances = new Map();
let lastChartData = null;

function formatDate(dateString) {
    const date = new Date(dateString);
    if (Number.isNaN(date.getTime())) {
        return 'N/A';
    }
    const now = new Date();
    const diffTime = now - date;
    const diffDays = Math.floor(diffTime / (1000 * 60 * 60 * 24));

    if (diffDays <= 0) {
        return 'Today';
    } else if (diffDays === 1) {
        return 'Yesterday';
    } else if (diffDays < 7) {
        return `${diffDays} days ago`;
    } else if (diffDays < 30) {
        const weeks = Math.floor(diffDays / 7);
        return `${weeks} week${weeks > 1 ? 's' : ''} ago`;
    } else if (diffDays < 365) {
        const months = Math.floor(diffDays / 30);
        return `${months} month${months > 1 ? 's' : ''} ago`;
    } else {
        const years = Math.floor(diffDays / 365);
        return `${years} year${years > 1 ? 's' : ''} ago`;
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

async function loadTemplate() {
    try {
        const response = await fetch('/static/repo-card-template.html');
        if (!response.ok) throw new Error('Failed to load template');
        repoCardTemplate = await response.text();
    } catch (error) {
        console.error('Error loading template:', error);
        repoCardTemplate = `
            <div class="repo-header">
                <div class="repo-icon"><i class="fab fa-github"></i></div>
                <h3 class="repo-name">{{repo.name}}</h3>
                <div class="repo-meta-badges">
                    <div class="repo-stars"><i class="fas fa-star"></i><span class="star-count">{{repo.star_count}}</span></div>
                    <div class="repo-forks"><i class="fas fa-code-branch"></i><span class="fork-count">{{repo.forks_count}}</span></div>
                </div>
            </div>
            <div class="repo-stats">
                <div class="stat-item"><div class="stat-number">{{repo.total_clones}}</div><div class="stat-label-small">Total Clones</div></div>
                <div class="stat-item"><div class="stat-number">{{repo.total_unique_clones}}</div><div class="stat-label-small">Unique Cloners</div></div>
                <div class="stat-item"><div class="stat-number">{{repo.total_views}}</div><div class="stat-label-small">Total Views</div></div>
                <div class="stat-item"><div class="stat-number">{{repo.total_unique_views}}</div><div class="stat-label-small">Unique Visitors</div></div>
            </div>
            <div class="repo-dates">
                <div class="date-item"><div class="date-label">First Collected</div><div class="date-value">{{repo.first_collected_formatted}}</div></div>
                <div class="date-item"><div class="date-label">Last Sync</div><div class="date-value {{repo.sync_status_class}}" title="{{repo.sync_status_title}}">{{repo.last_sync_formatted}}</div></div>
            </div>
            <div class="badge-container">
                <div class="badge-title">Add Stat Badge to GitHub</div>
                <div class="badge-preview"><img src="{{badgeUrl}}" alt="Clone badge for {{repo.name}}" /></div>
                <div class="card-actions">
                    <button class="btn btn-primary btn-sm copy-btn" data-copy-markdown="{{markdownCode}}"><i class="fas fa-copy"></i><span>Copy Markdown</span></button>
                    <button class="btn btn-secondary btn-sm sources-btn" data-sources-repo="{{repo.raw_name}}"><i class="fas fa-compass"></i><span>Insights</span></button>
                </div>
            </div>
        `;
    }
}

function renderTemplate(template, data) {
    return template.replace(/\{\{([^}]+)\}\}/g, (_, key) => {
        const keys = key.trim().split('.');
        let value = data;
        for (const k of keys) {
            value = value?.[k];
        }
        return value !== undefined ? escapeHtml(value) : '';
    });
}

// View Management
function switchView(view) {
    currentView = view;

    cardViewBtn.classList.toggle('active', view === 'cards');
    chartViewBtn.classList.toggle('active', view === 'charts');

    chartControls.style.display = view === 'charts' ? 'block' : 'none';
    chartContainer.style.display = view === 'charts' ? 'block' : 'none';
    reposContainer.style.display = view === 'cards' ? 'grid' : 'none';

    searchInput.parentElement.style.display = view === 'cards' ? 'flex' : 'none';
    sortSelect.parentElement.style.display = view === 'cards' ? 'block' : 'none';

    if (view === 'charts') {
        updateRepoFilterOptions();
        fetchAndRenderCharts();
    }
}

// Chart Data Management
async function fetchChartData(days = 30, repo = null) {
    let url = `/api/chart-data?days=${encodeURIComponent(days)}`;
    if (repo) {
        url += `&repo=${encodeURIComponent(repo)}`;
    }
    return await api.get(url);
}

function updateRepoFilterOptions() {
    const previous = repoFilter.value;
    repoFilter.innerHTML = '<option value="">All repositories</option>';

    allRepos.forEach(repo => {
        const option = document.createElement('option');
        option.value = repo.name;
        option.textContent = repo.name;
        repoFilter.appendChild(option);
    });

    if (previous && allRepos.some(r => r.name === previous)) {
        repoFilter.value = previous;
    }
}

function createChart(container, data) {
    const canvas = document.createElement('canvas');
    container.appendChild(canvas);

    const ctx = canvas.getContext('2d');
    const computedStyle = getComputedStyle(document.documentElement);
    const accentColor = computedStyle.getPropertyValue('--accent').trim() || '#3b82f6';
    const uniquesColor = '#10b981';
    const viewsColor = '#8b5cf6';
    const uniqueViewsColor = '#f59e0b';
    const textColor = computedStyle.getPropertyValue('--text-primary').trim();
    const gridColor = computedStyle.getPropertyValue('--border').trim();

    const uniqueClones = data.unique_clones || data.uniques || [];
    const views = data.views || [];
    const uniqueViews = data.unique_views || [];

    return new Chart(ctx, {
        type: 'line',
        data: {
            labels: data.labels,
            datasets: [
                {
                    label: 'Total Clones',
                    data: data.clones || [],
                    borderColor: accentColor,
                    backgroundColor: accentColor + '20',
                    fill: false,
                    tension: 0.3,
                    pointRadius: 3,
                    pointHoverRadius: 6,
                },
                {
                    label: 'Unique Clones',
                    data: uniqueClones,
                    borderColor: uniquesColor,
                    backgroundColor: uniquesColor + '20',
                    fill: false,
                    tension: 0.3,
                    pointRadius: 3,
                    pointHoverRadius: 6,
                },
                {
                    label: 'Total Views',
                    data: views,
                    borderColor: viewsColor,
                    backgroundColor: viewsColor + '20',
                    fill: false,
                    tension: 0.3,
                    pointRadius: 3,
                    pointHoverRadius: 6,
                },
                {
                    label: 'Unique Views',
                    data: uniqueViews,
                    borderColor: uniqueViewsColor,
                    backgroundColor: uniqueViewsColor + '20',
                    fill: false,
                    tension: 0.3,
                    pointRadius: 3,
                    pointHoverRadius: 6,
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
                intersect: false,
                mode: 'index'
            },
            plugins: {
                legend: {
                    display: false
                },
                tooltip: {
                    backgroundColor: computedStyle.getPropertyValue('--bg-primary').trim(),
                    titleColor: textColor,
                    bodyColor: textColor,
                    borderColor: gridColor,
                    borderWidth: 1,
                    cornerRadius: 8,
                    displayColors: true,
                    titleAlign: 'left',
                    bodyAlign: 'left'
                }
            },
            scales: {
                x: {
                    grid: { color: gridColor },
                    ticks: { color: textColor, maxTicksLimit: 8 }
                },
                y: {
                    beginAtZero: true,
                    grid: { color: gridColor },
                    ticks: {
                        color: textColor,
                        callback: value => (Number.isInteger(value) ? value : '')
                    }
                }
            }
        }
    });
}

async function fetchAndRenderCharts() {
    try {
        showChartLoading(true);
        const days = parseInt(timeFilter.value, 10);
        const selectedRepo = repoFilter.value;
        const chartData = await fetchChartData(days, selectedRepo);
        if (!chartData) return;
        lastChartData = chartData;
        renderCharts(chartData);
    } catch (error) {
        console.error('Error rendering charts:', error);
        showToast('Failed to load chart data', 'error');
    } finally {
        showChartLoading(false);
    }
}

function renderCharts(chartData) {
    chartInstances.forEach(chart => chart.destroy());
    chartInstances.clear();
    chartsWrapper.innerHTML = '';

    const repos = chartData.chart_data || {};
    const repoNames = Object.keys(repos).filter(name => (repos[name]?.labels?.length || 0) > 0);

    if (repoNames.length === 0) {
        chartsWrapper.innerHTML = `
            <div class="empty-chart">
                <i class="fas fa-chart-line"></i>
                <h3>No chart data available</h3>
                <p>Try adjusting your time period or repository filter, or sync your data first.</p>
            </div>
        `;
        return;
    }

    repoNames.forEach(repoName => {
        const repoData = repos[repoName];
        const clones = repoData.clones || [];
        const uniqueClones = repoData.unique_clones || repoData.uniques || [];
        const views = repoData.views || [];
        const uniqueViews = repoData.unique_views || [];

        const totalClones = clones.reduce((sum, count) => sum + count, 0);
        const totalUniques = uniqueClones.reduce((sum, count) => sum + count, 0);
        const totalViews = views.reduce((sum, count) => sum + count, 0);
        const totalUniqueViews = uniqueViews.reduce((sum, count) => sum + count, 0);

        const chartItem = document.createElement('div');
        chartItem.className = 'chart-item';

        chartItem.innerHTML = `
            <div class="chart-header">
                <h3 class="chart-title">
                    <i class="fab fa-github"></i>
                    ${escapeHtml(repoName)}
                </h3>
                <div class="chart-stats">
                    <div class="chart-stat">
                        <div class="chart-stat-dot clones"></div>
                        Clones: ${totalClones.toLocaleString()}
                    </div>
                    <div class="chart-stat">
                        <div class="chart-stat-dot uniques"></div>
                        Unique Clones: ${totalUniques.toLocaleString()}
                    </div>
                    <div class="chart-stat">
                        <div class="chart-stat-dot views"></div>
                        Views: ${totalViews.toLocaleString()}
                    </div>
                    <div class="chart-stat">
                        <div class="chart-stat-dot unique-views"></div>
                        Unique Views: ${totalUniqueViews.toLocaleString()}
                    </div>
                </div>
            </div>
            <div class="chart-canvas-container"></div>
        `;

        chartsWrapper.appendChild(chartItem);
        const canvasContainer = chartItem.querySelector('.chart-canvas-container');
        const chart = createChart(canvasContainer, repoData);
        chartInstances.set(repoName, chart);
    });
}

function showChartLoading(show) {
    chartLoading.style.display = show ? 'flex' : 'none';
    chartsWrapper.style.display = show ? 'none' : 'grid';
}

// DOM Elements
const reposContainer = document.getElementById('repos-container');
const loadingContainer = document.getElementById('loading');
const searchInput = document.getElementById('search-input');
const sortSelect = document.getElementById('sort-select');
const syncButton = document.getElementById('sync-button');
const bannerSyncBtn = document.getElementById('banner-sync-btn');
const stalenessBanner = document.getElementById('staleness-banner');
const stalenessMessage = document.getElementById('staleness-message');
const manageReposButton = document.getElementById('manage-repos-button');
const repoModal = document.getElementById('repo-modal');
const modalClose = document.getElementById('modal-close');
const sourcesModal = document.getElementById('sources-modal');
const sourcesModalClose = document.getElementById('sources-modal-close');
const sourcesModalTitle = document.getElementById('sources-modal-title');
const sourcesModalBody = document.getElementById('sources-modal-body');
const newRepoInput = document.getElementById('new-repo-input');
const addRepoBtn = document.getElementById('add-repo-btn');
const trackedReposList = document.getElementById('tracked-repos-list');
const exportBtn = document.getElementById('export-btn');
const importBtn = document.getElementById('import-btn');
const importFile = document.getElementById('import-file');
const replaceExisting = document.getElementById('replace-existing');

const cardViewBtn = document.getElementById('card-view-btn');
const chartViewBtn = document.getElementById('chart-view-btn');
const chartControls = document.getElementById('chart-controls');
const chartContainer = document.getElementById('chart-container');
const chartLoading = document.getElementById('chart-loading');
const chartsWrapper = document.getElementById('charts-wrapper');
const timeFilter = document.getElementById('time-filter');
const repoFilter = document.getElementById('repo-filter');
const refreshChartBtn = document.getElementById('refresh-chart-btn');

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

function updateOwnerTypeVisibility() {
    const ownerTypeGroup = document.getElementById('owner-type-group');
    if (ownerTypeGroup) {
        ownerTypeGroup.style.display = githubOrg ? 'block' : 'none';
    }
}

function updateStalenessBanner() {
    const staleRepos = allRepos.filter(r => r.stale);
    const erroredRepos = allRepos.filter(r => r.last_sync_error);

    if (erroredRepos.length > 0) {
        stalenessMessage.textContent = `${erroredRepos.length} repository sync error(s) detected (${erroredRepos.map(r => r.name).join(', ')}). Check your token or run sync.`;
        stalenessBanner.style.display = 'flex';
    } else if (staleRepos.length > 0) {
        stalenessMessage.textContent = `${staleRepos.length} repository(ies) haven't synced in over 7 days. GitHub only retains 14 days of traffic history.`;
        stalenessBanner.style.display = 'flex';
    } else {
        stalenessBanner.style.display = 'none';
    }
}

// Fetch Statistics
async function fetchStats() {
    try {
        showLoading(true);
        const data = await api.get('/api/stats');
        if (!data) return;

        githubUsername = data.github_username || '';
        githubOrg = data.github_org || '';

        updateOwnerTypeVisibility();
        processStats(data.stats || []);
        updateHeroStats();
        updateStalenessBanner();
        filterRepos();
        if (currentView === 'charts') {
            updateRepoFilterOptions();
            fetchAndRenderCharts();
        }
    } catch (error) {
        console.error('Error fetching stats:', error);
        showToast('Failed to load repository data', 'error');
    } finally {
        showLoading(false);
    }
}

function processStats(stats) {
    const repos = {};

    if (Array.isArray(stats)) {
        stats.forEach(repo => {
            repos[repo.repo] = {
                name: repo.repo,
                owner_type: repo.owner_type || 'user',
                total_clones: repo.total_clones || 0,
                total_unique_clones: repo.total_unique_clones || 0,
                total_views: repo.total_views || 0,
                total_unique_views: repo.total_unique_views || 0,
                last_14_days_clones: repo.last_14_days_clones || 0,
                last_14_days_unique_clones: repo.last_14_days_unique_clones || 0,
                last_14_days_views: repo.last_14_days_views || 0,
                last_14_days_unique_views: repo.last_14_days_unique_views || 0,
                star_count: repo.star_count || 0,
                forks_count: repo.forks_count || 0,
                open_issues_count: repo.open_issues_count || 0,
                last_updated: repo.last_updated,
                last_sync: repo.last_updated,
                last_sync_error: repo.last_sync_error || null,
                stale: Boolean(repo.stale),
                first_collected: repo.first_collected,
            };
        });
    }

    allRepos = Object.values(repos);
    filteredRepos = [...allRepos];
}

function updateHeroStats() {
    const totalRepos = allRepos.length;
    const totalClones = allRepos.reduce((sum, repo) => sum + repo.total_clones, 0);
    const totalUniqueClones = allRepos.reduce((sum, repo) => sum + repo.total_unique_clones, 0);
    const totalViews = allRepos.reduce((sum, repo) => sum + repo.total_views, 0);
    const totalUniqueViews = allRepos.reduce((sum, repo) => sum + repo.total_unique_views, 0);

    animateNumber(document.getElementById('total-repos'), totalRepos);
    animateNumber(document.getElementById('total-clones'), totalClones);
    animateNumber(document.getElementById('total-uniques'), totalUniqueClones);
    animateNumber(document.getElementById('total-views'), totalViews);
    animateNumber(document.getElementById('total-unique-views'), totalUniqueViews);
}

function animateNumber(element, target) {
    const start = 0;
    const duration = 600;
    const startTime = performance.now();

    function update(currentTime) {
        const elapsed = currentTime - startTime;
        const progress = Math.min(elapsed / duration, 1);
        const current = Math.floor(start + (target - start) * easeOutQuart(progress));
        element.textContent = current.toLocaleString();
        if (progress < 1) {
            requestAnimationFrame(update);
        }
    }

    requestAnimationFrame(update);
}

function easeOutQuart(t) {
    return 1 - (--t) * t * t * t;
}

function renderRepos() {
    reposContainer.innerHTML = '';

    if (filteredRepos.length === 0) {
        reposContainer.innerHTML = `
            <div class="empty-state">
                <i class="fas fa-search" style="font-size: 3rem; color: var(--text-muted); margin-bottom: 1rem;"></i>
                <h3>No repositories found</h3>
                <p>Try adjusting your search or add a repository to start tracking</p>
            </div>
        `;
        return;
    }

    filteredRepos.forEach((repo, index) => {
        reposContainer.appendChild(createRepoCard(repo, index));
    });
}

function createRepoCard(repo, index) {
    const card = document.createElement('div');
    card.className = 'repo-card';
    card.style.animationDelay = `${Math.min(index * 0.05, 0.4)}s`;

    const badgeUrl = `/badge/${encodeURIComponent(repo.name)}/total.svg`;
    const repoPath = resolveGitHubRepoPath(repo);
    const markdownCode = `[![Clones](${window.location.origin}${badgeUrl})](https://github.com/${repoPath}/graphs/traffic)`;

    let syncStatusClass = '';
    let syncStatusTitle = repo.last_sync || 'Never synced';
    if (repo.last_sync_error) {
        syncStatusClass = 'sync-error';
        syncStatusTitle = `Sync error: ${repo.last_sync_error}`;
    } else if (repo.stale) {
        syncStatusClass = 'sync-stale';
        syncStatusTitle = 'Over 7 days since last sync';
    }

    const templateData = {
        repo: {
            name: repo.name,
            raw_name: repo.name,
            total_clones: repo.total_clones.toLocaleString(),
            total_unique_clones: repo.total_unique_clones.toLocaleString(),
            total_views: repo.total_views.toLocaleString(),
            total_unique_views: repo.total_unique_views.toLocaleString(),
            star_count: repo.star_count.toLocaleString(),
            forks_count: repo.forks_count.toLocaleString(),
            first_collected_formatted: repo.first_collected ? formatDate(repo.first_collected) : 'N/A',
            last_sync_formatted: repo.last_sync ? formatDate(repo.last_sync) : 'Never',
            sync_status_class: syncStatusClass,
            sync_status_title: syncStatusTitle,
        },
        badgeUrl,
        markdownCode,
    };

    card.innerHTML = renderTemplate(repoCardTemplate, templateData);
    return card;
}

// Search and Sort
function filterRepos() {
    const searchTerm = searchInput.value.toLowerCase();
    filteredRepos = allRepos.filter(repo =>
        repo.name.toLowerCase().includes(searchTerm)
    );
    sortRepos();
}

function sortRepos() {
    const sortValue = sortSelect.value;

    filteredRepos.sort((a, b) => {
        switch (sortValue) {
            case 'name':
                return a.name.localeCompare(b.name);
            case 'clones-desc':
                return b.total_clones - a.total_clones;
            case 'clones-asc':
                return a.total_clones - b.total_clones;
            case 'uniques-desc':
                return b.total_unique_clones - a.total_unique_clones;
            case 'uniques-asc':
                return a.total_unique_clones - b.total_unique_clones;
            case 'views-desc':
                return b.total_views - a.total_views;
            case 'views-asc':
                return a.total_views - b.total_views;
            case 'unique-views-desc':
                return b.total_unique_views - a.total_unique_views;
            case 'unique-views-asc':
                return a.total_unique_views - b.total_unique_views;
            case 'stars-desc':
                return b.star_count - a.star_count;
            case 'forks-desc':
                return b.forks_count - a.forks_count;
            default:
                return 0;
        }
    });

    renderRepos();
}

async function copyToClipboard(text, button) {
    try {
        await navigator.clipboard.writeText(text);

        const originalText = button.innerHTML;
        button.innerHTML = '<i class="fas fa-check"></i><span>Copied!</span>';
        button.style.background = 'var(--success)';
        button.style.color = 'white';

        setTimeout(() => {
            button.innerHTML = originalText;
            button.style.background = '';
            button.style.color = '';
        }, 2000);

        showToast('Markdown copied to clipboard!', 'success');
    } catch (err) {
        console.error('Failed to copy:', err);
        showToast('Failed to copy to clipboard', 'error');
    }
}

async function withButtonLoading(button, loadingText, action) {
    const originalContent = button.innerHTML;
    button.disabled = true;
    button.innerHTML = `<i class="fas fa-spinner fa-spin"></i>${loadingText ? `<span>${loadingText}</span>` : ''}`;

    try {
        return await action();
    } finally {
        button.disabled = false;
        button.innerHTML = originalContent;
    }
}

async function runSync() {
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

function showLoading(show) {
    loadingContainer.style.display = show ? 'flex' : 'none';
    if (currentView === 'cards') {
        reposContainer.style.display = show ? 'none' : 'grid';
    }
}

// Traffic Sources (Referrers & Popular Paths) Modal
async function openSourcesModal(repoName) {
    sourcesModalTitle.textContent = `Traffic Insights: ${repoName}`;
    sourcesModalBody.innerHTML = `
        <div class="loading-repos">
            <i class="fas fa-spinner fa-spin"></i>
            Loading traffic insights...
        </div>
    `;
    sourcesModal.classList.add('show');
    document.body.style.overflow = 'hidden';

    try {
        const data = await api.get(`/api/repo/sources?repo=${encodeURIComponent(repoName)}`);
        if (!data) return;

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

function hideSourcesModal() {
    sourcesModal.classList.remove('show');
    document.body.style.overflow = '';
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

function renderTrackedRepos(repos) {
    if (!repos || repos.length === 0) {
        trackedReposList.innerHTML = `
            <div class="empty-repos">
                <i class="fas fa-inbox" style="font-size: 2rem; margin-bottom: 1rem; color: var(--text-muted);"></i>
                <p>No repositories are currently being tracked.</p>
                <p style="font-size: 0.9rem; color: var(--text-muted);">Add a repository above to start tracking its clone statistics.</p>
            </div>
        `;
        return;
    }

    trackedReposList.innerHTML = repos.map(repo => {
        const repoName = typeof repo === 'string' ? repo : repo.repo_name || repo;
        const ownerType = (typeof repo === 'object' && repo.owner_type) ? repo.owner_type : 'user';
        const ownerIcon = ownerType === 'org' ? 'fas fa-building' : 'fas fa-user';
        const ownerLabel = ownerType === 'org' ? 'Organization' : 'Personal';

        return `
        <div class="tracked-repo-item">
            <div class="repo-info">
                <span class="repo-name">${escapeHtml(repoName)}</span>
                ${githubOrg ? `
                <span class="owner-type-badge">
                    <i class="${ownerIcon}"></i>
                    ${ownerLabel}
                </span>
                ` : ''}
            </div>
            <button class="btn btn-danger btn-sm remove-btn" data-remove-repo="${escapeHtml(repoName)}">
                <i class="fas fa-trash"></i>
                Remove
            </button>
        </div>`;
    }).join('');
}

async function loadTrackedRepos() {
    trackedReposList.innerHTML = `
        <div class="loading-repos">
            <i class="fas fa-spinner fa-spin"></i>
            Loading tracked repositories...
        </div>
    `;
    const repos = await fetchTrackedRepos();
    renderTrackedRepos(repos);
}

async function handleAddRepo() {
    const repoName = newRepoInput.value.trim();
    if (!repoName) {
        showToast('Please enter a repository name', 'error');
        return;
    }

    if (!/^[a-zA-Z0-9\-_.\/]+$/.test(repoName)) {
        showToast('Repository name can only contain letters, numbers, hyphens, underscores, dots, and slashes', 'error');
        return;
    }

    const ownerTypeSelect = document.getElementById('owner-type-select');
    const ownerType = ownerTypeSelect ? ownerTypeSelect.value : 'user';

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

function showModal() {
    repoModal.classList.add('show');
    loadTrackedRepos();
    document.body.style.overflow = 'hidden';
}

function hideModal() {
    repoModal.classList.remove('show');
    document.body.style.overflow = '';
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

// Delegated click handlers for dynamic cards and tracked repo items
reposContainer.addEventListener('click', (e) => {
    const copyBtn = e.target.closest('[data-copy-markdown]');
    if (copyBtn) {
        copyToClipboard(copyBtn.getAttribute('data-copy-markdown'), copyBtn);
        return;
    }
    const sourcesBtn = e.target.closest('[data-sources-repo]');
    if (sourcesBtn) {
        openSourcesModal(sourcesBtn.getAttribute('data-sources-repo'));
    }
});

trackedReposList.addEventListener('click', (e) => {
    const removeBtn = e.target.closest('[data-remove-repo]');
    if (removeBtn) {
        handleRemoveRepo(removeBtn.getAttribute('data-remove-repo'));
    }
});

// Event Listeners
searchInput.addEventListener('input', filterRepos);
sortSelect.addEventListener('change', sortRepos);
syncButton.addEventListener('click', runSync);
bannerSyncBtn.addEventListener('click', runSync);
manageReposButton.addEventListener('click', showModal);
modalClose.addEventListener('click', hideModal);
sourcesModalClose.addEventListener('click', hideSourcesModal);
addRepoBtn.addEventListener('click', handleAddRepo);
exportBtn.addEventListener('click', exportDatabase);
importBtn.addEventListener('click', handleImportClick);
importFile.addEventListener('change', handleFileSelect);

cardViewBtn.addEventListener('click', () => switchView('cards'));
chartViewBtn.addEventListener('click', () => switchView('charts'));
timeFilter.addEventListener('change', fetchAndRenderCharts);
repoFilter.addEventListener('change', fetchAndRenderCharts);
refreshChartBtn.addEventListener('click', fetchAndRenderCharts);

repoModal.addEventListener('click', (e) => {
    if (e.target === repoModal) hideModal();
});

sourcesModal.addEventListener('click', (e) => {
    if (e.target === sourcesModal) hideSourcesModal();
});

newRepoInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') handleAddRepo();
});

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        if (repoModal.classList.contains('show')) hideModal();
        if (sourcesModal.classList.contains('show')) hideSourcesModal();
    }
});

// Initialize
document.addEventListener('DOMContentLoaded', async () => {
    initTheme();
    initAuth();
    await checkAuthStatus();
    await loadTemplate();
    if (authStatus.authenticated) {
        fetchStats();
    }
});

setInterval(() => {
    if (authStatus.authenticated) {
        fetchStats();
    }
}, 5 * 60 * 1000);

document.addEventListener('visibilitychange', () => {
    if (!document.hidden && authStatus.authenticated) {
        fetchStats();
    }
});
