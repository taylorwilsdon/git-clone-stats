<div align="center">

# git-stats - GitHub Repo Clone Stats & Analytics <img src="https://github.com/user-attachments/assets/dd25bc31-87e2-43ea-88de-e3de2222d066" width="80" align="right" />

[![PyPI](https://img.shields.io/pypi/v/git-clone-stats)](https://pypi.org/project/git-clone-stats/)
[![Python versions](https://img.shields.io/pypi/pyversions/git-clone-stats)](https://pypi.org/project/git-clone-stats/)
[![License](https://img.shields.io/github/license/taylorwilsdon/git-clone-stats)](LICENSE)

</div>

git-stats is the missing piece of GitHub analytics - even if you pay, they will only give you 14 days of history. Bizarre gap for a company built on data... 

But I digress. This repo is an agressively simple Python application for tracking and storing GitHub repository clone statistics. It has an extremely minimal HTML & JS frontend that requires no building, compiling or transpiling. 

The tool fetches clone data, view/traffic statistics, stars, forks, top referrers, and popular paths from the GitHub API and maintains historical records in a SQLite or Firestore database. You can run it **headlessly on a native OS schedule** (macOS `launchd`, Linux `systemd`/`cron`, or GitHub Actions) with zero always-on server, and spin up the lightweight dashboard whenever you want charts, traffic insights, or embeddable badges.


<div align="center">
<video width=832 src="https://github.com/user-attachments/assets/7204acc1-0c8f-478a-9017-32291a7e6490"></video>
</div>

---

## Features

- **Complete GitHub Analytics**: Fetches repository clone statistics, view/traffic data (total views and unique viewers), star & fork counts, top referrers, and popular paths before GitHub drops them after 14 days
- **Zero-PAT GitHub OAuth via `gh` CLI Keyring**: Automatically delegates authentication to your existing GitHub CLI (`gh`) OS keyring session — no plaintext PATs in `.env` required (with PAT and multi-user web OAuth also supported)
- **Headless Scheduled Tracking**: Built-in `git-clone-stats schedule install` (macOS `launchd` with wake catch-up, Linux `systemd --user` / `cron`) plus an optional GitHub Actions workflow so you never need an always-on server
- **Historical Data Storage**: Maintains unlimited historical records in SQLite (WAL mode, local) or Firestore (cloud) databases with safe schema migrations
- **Smart Data Management**: Upserts retroactive 14-day updates cleanly without duplicating rows, and isolates per-repo sync errors with staleness alerts
- **Web Dashboard**: Threaded zero-build UI with dark/light theme, staleness warnings, Traffic Insights modal (referrers & popular paths), and interactive multi-metric charts
- **Shields.io-Style Badges**: Embeddable SVG clone badges for READMEs with proper personal/org URL resolution
- **Full Terminal CLI**: Manage tracked repos (`repos`), check stats & sync health (`status`), manage schedules (`schedule`), authenticate (`auth`), and back up/restore (`export`/`import`) without opening a browser
- **Cloud-Ready Deployment**: Docker support and Google App Engine deployment with Firestore and multi-user GitHub OAuth
- **PyPI-Ready Packaging**: Modern Python tooling with `uv` compatibility and optional `[oauth]` / `[firestore]` extras

### Quickstart

```bash
# 1. Authenticate via GitHub CLI OAuth (stores token in OS keyring, no PAT needed)
git-clone-stats auth login

# 2. Add repositories to track
git-clone-stats repos add my-repo

# 3. Run a one-time sync and view stats in the terminal
git-clone-stats sync && git-clone-stats status

# 4. Install twice-daily headless background syncing (no server required)
git-clone-stats schedule install

# 5. (Optional) Open the web dashboard whenever you want charts & insights
git-clone-stats server --no-sync
```

## Installation

### From PyPI (recommended)

```bash
pip install git-clone-stats

# Optional extras for multi-user web OAuth or Google Cloud Firestore:
pip install "git-clone-stats[oauth]"
pip install "git-clone-stats[firestore]"
pip install "git-clone-stats[all]"
```

### With uv (fastest)

```bash
uv tool install git-clone-stats
# or run directly without installing
uv run git-clone-stats --help
```

### From source

```bash
git clone https://github.com/taylorwilsdon/git-clone-stats.git
cd git-clone-stats
pip install -e .
```

### Docker (recommended for production)

Run git-stats in a production-ready Docker container:

```bash
# Using Docker Compose (easiest)
docker-compose up -d

# Or build and run manually
docker build -t git-stats .
docker run -d \
  -p 8080:8080 \
  -e GITHUB_TOKEN=your_token \
  -e GITHUB_USERNAME=your_username \
  -e GITHUB_ORG=your_organization \
  -v $(pwd)/data:/app/data \
  git-stats
```

The Docker image includes:
- Multi-stage build for minimal size (~150MB)
- Non-root user execution for security
- Health checks for container orchestration
- Automatic restart on failure
- Volume mounting for persistent SQLite storage

## Configuration

### Option 1: GitHub OAuth via `gh` CLI Keyring (Recommended, Zero Plaintext Tokens)

If you use the GitHub CLI (`gh`), `git-clone-stats` delegates authentication directly to `gh`'s OS keyring session — no plaintext PATs in `.env` and no custom OAuth app to maintain:

```bash
# Authenticate via browser OAuth (or reuse your existing `gh` login)
git-clone-stats auth login

# Verify active credentials, source (`gh-cli`), and token scopes
git-clone-stats auth status
```

How credential resolution works:
- If `GITHUB_TOKEN` is **unset** or set to `gh` (or `keyring` / `auto`), `git-clone-stats` fetches the active OAuth token from `gh auth token` (including inside macOS `launchd` background runs).
- If `GITHUB_USERNAME` is unset, it is automatically resolved from `gh auth status`.
- Whenever you refresh or rotate your `gh` login, scheduled background syncs pick up the new token automatically without editing `.env` or reinstalling the schedule.

### Option 2: Personal Access Token

Alternatively, create a token in your [GitHub Developer settings](https://github.com/settings/tokens) with `repo` scope and set it in your environment or `.env` (auto-discovered from `./.env` or `~/.config/git-clone-stats/.env`):

```bash
export GITHUB_TOKEN='your_github_personal_access_token'
export GITHUB_USERNAME='your_github_username'
export GITHUB_ORG='your_organization_name'  # Optional: for tracking organization repositories
```

### Option 3: Multi-User Web OAuth (Hosted Dashboard)

For multi-user deployments, install `git-clone-stats[oauth]` and configure a GitHub OAuth App:

```bash
export GITHUB_CLIENT_ID='your_oauth_app_client_id'
export GITHUB_CLIENT_SECRET='your_oauth_app_client_secret'
export SESSION_SECRET='your_secure_session_secret_key'
```

### Organization Repository Support

Git-Stats provides intelligent support for tracking repositories from both personal accounts and organizations with individual control over each repository's owner type:

#### Features:
- **Smart Repository Resolution**: Automatically determines the correct GitHub API path based on repository owner type
- **Mixed Repository Support**: Track both personal and organization repositories simultaneously  
- **Intelligent UI**: Owner type selection appears automatically when `GITHUB_ORG` is configured
- **Flexible Repository Specification**: Support for explicit `owner/repo` format

#### Configuration Options:

1. **Personal repositories only** (default)
   - Set only `GITHUB_USERNAME`
   - All repositories use personal account

2. **Organization repositories with choice**
   - Set both `GITHUB_USERNAME` and `GITHUB_ORG`
   - Web UI shows owner type selection for each repository
   - Choose "Personal" or "Organization" when adding repositories

3. **Explicit path format**
   - Add repositories as `owner/repo` (e.g., `myorg/project` or `someuser/repo`)
   - Bypasses automatic owner resolution

#### Examples:

**Personal only:**
```bash
GITHUB_USERNAME=johndoe
# Add "myproject" → uses johndoe/myproject
```

**Mixed personal and organization:**
```bash
GITHUB_USERNAME=johndoe
GITHUB_ORG=mycompany
# Add "myproject" as Personal → uses johndoe/myproject
# Add "web-app" as Organization → uses mycompany/web-app
```

**Explicit paths:**
```bash
# Add "otherorg/special-project" → uses otherorg/special-project
# Add "contributor/fork" → uses contributor/fork
```

## Usage

### Command Line Interface

The application provides a modern CLI with subcommands:

```bash
git-clone-stats --help
```

#### Headless background tracking (no always-on server required)

Install a minimal OS-level scheduled job (macOS `launchd` or Linux `systemd --user`) that runs twice daily at 09:00 and 21:00 and catches up automatically after sleep:

```bash
# Install twice-daily background sync (auto-discovers ./.env or ~/.config/git-clone-stats/.env)
git-clone-stats schedule install

# Or customize times / interval
git-clone-stats schedule install --at 08:30 --at 20:30
git-clone-stats schedule install --interval 12h

# Inspect schedule status, logs, run immediately, or remove it
git-clone-stats schedule status
git-clone-stats schedule logs
git-clone-stats schedule run-now
git-clone-stats schedule uninstall
```

#### Manage repositories and inspect stats from the terminal

```bash
git-clone-stats repos list
git-clone-stats repos add my-repo
git-clone-stats repos add my-org-repo --org
git-clone-stats repos remove my-repo

# Compact terminal summary with 14-day trends & staleness warnings
git-clone-stats status

# Export / import backups from the CLI
git-clone-stats export -o backup.json
git-clone-stats import backup.json
```

#### Sync clone data

To fetch the latest clone statistics from GitHub and update the database (supports `--db`, `--env-file`, `--json`, `--quiet`):

```bash
git-clone-stats sync
```

#### Start web server

To start the web dashboard server (pass `--no-sync` if you already use `schedule install`):

```bash
git-clone-stats server --port 8000
```

#### Optional: Off-machine GitHub Actions sync

A ready-to-use workflow is included in [.github/workflows/sync.yml](.github/workflows/sync.yml). To enable it on your fork/repo, configure:
- Repository secret `STATS_GITHUB_TOKEN` (PAT with `repo` scope)
- Repository variable `STATS_GITHUB_USERNAME` (and optional `STATS_GITHUB_ORG` / comma-separated `STATS_REPOS`)

It runs twice daily and stores `github_stats.db` and `stats_export.json` on a dedicated `stats-data` branch.

### Retrieving Stored Data

You can query the `github_stats.db` SQLite database directly to retrieve historical data.

Here are some example queries you can run from your terminal:

**1. Open the database:**
```bash
sqlite3 github_stats.db
```

**2. View all clone records for a specific repository:**
```sql
SELECT * FROM clone_history WHERE repo = 'reclaimed';
```

**3. View all view/traffic records for a specific repository:**
```sql
SELECT * FROM view_history WHERE repo = 'reclaimed';
```

**4. Get the total clone count for a repository:**
```sql
SELECT SUM(count) FROM clone_history WHERE repo = 'reclaimed';
```

**5. Get the total unique cloners for a repository:**
```sql
SELECT SUM(uniques) FROM clone_history WHERE repo = 'reclaimed';
```

**6. View top referrers and popular paths snapshots:**
```sql
SELECT * FROM referrer_snapshots WHERE repo = 'reclaimed' ORDER BY snapshot_date DESC, count DESC;
SELECT * FROM popular_path_snapshots WHERE repo = 'reclaimed' ORDER BY snapshot_date DESC, count DESC;
```

**7. View all traffic history ordered by repository and date:**
```sql
SELECT * FROM clone_history ORDER BY repo, timestamp;
SELECT * FROM view_history ORDER BY repo, timestamp;
```

## Web Server & User Interface

The application includes a web server that provides a user interface for viewing repository statistics, a JSON API, and automatic background synchronization.

### Running the Server

To start the server:
```bash
git-clone-stats server --port 8000
```

The server will be available at `http://localhost:8000`.

### Automatic Background Sync (Server Mode)

If you prefer keeping the web server running instead of using `git-clone-stats schedule install`, the server automatically syncs every 24 hours by default. Configure the interval via `SYNC_INTERVAL` or `--sync-interval` (supports `hourly`, `daily`, `weekly`, `biweekly`, `<N>m`, `<N>h`, `<N>d`, or seconds), or disable it with `--no-sync`:

```bash
export SYNC_INTERVAL='12h'
git-clone-stats server

# Or let `launchd`/`systemd` handle syncing and run the dashboard read-only on demand:
git-clone-stats server --no-sync
```

### User Interface

Navigate to `http://localhost:8000` in your web browser to access the user interface. The dashboard provides two viewing modes:

<div align="center">
<img width="70%" height="70%" alt="image" src="https://github.com/user-attachments/assets/f16b879d-f629-49a0-9fec-c17e827156b2" />
</div>

#### Card View (Default)
Displays a card for each repository with:
- Repository name, star count, and fork count
- All-time clones, unique cloners, total views, and unique visitors
- Collection date range (first collected / last sync with staleness & error indicators)
- Embeddable SVG badge preview and one-click Markdown copy (personal & org URL aware)
- **Insights** button opening a modal with captured 14-day snapshots of **Top Referrers** and **Popular Paths**

#### Chart View
Interactive time-series visualization showing:
- **Line charts** for each repository displaying traffic trends over time
- **Four metrics**: Total clones, unique clones, total views, and unique views aligned by date
- **Time period filters**: View data for the last 7 days, 30 days, 3 months, or all time (`days=0`)
- **Repository filtering**: Focus on specific repositories or view all
- **Responsive design**: Charts adapt to screen size and update live with dark/light theme toggles
- **Interactive tooltips**: Hover over data points for detailed daily statistics

<div align="center">
<img width="70%" height="70%" alt="image" src="https://github.com/user-attachments/assets/4d6248ee-292b-41a6-b79d-179c53c8baf7"  />
</div>

#### Additional Features
- **Staleness & sync error banner** warning if any repo hasn't synced in over 7 days or hit an error
- **Dark/Light theme toggle** in the top-right corner
- **Search and sorting** (by name, clones, uniques, views, stars, or forks)
- **Repository management** modal for adding/removing tracked repositories
- **Data export/import** functionality for full JSON backup and restore (preserving `owner_type`, forks, referrers, and popular paths)
- **"Sync Data"** button triggering an on-demand GitHub pull

### API Endpoints

- **`GET /api/stats`**

  Returns summary statistics (all-time & 14-day clones/views, stars, forks, sync health/staleness) for all actively tracked repositories.

- **`GET /api/chart-data?days=<number>&repo=<repo-name>`**

  Returns aligned time-series data (`labels`, `clones`, `unique_clones`, `views`, `unique_views`) for chart visualization. Pass `days=0` for all-time history.

- **`GET /api/repo/sources?repo=<repo-name>`**

  Returns the latest captured 14-day snapshot of top referrers and popular paths for a repository.

- **`GET /badge/<repo-name>/total.svg`** (and **`GET /api/badge/<repo-name>`**)

  Returns an SVG badge displaying the total clone count for the specified repository.

- **`GET /health`**

  Lightweight health-check endpoint (`{"status": "ok"}`).

## Deployment Options

### Docker Deployment

For production deployments, Docker provides the most flexible and portable solution:

```bash
# Quick start with docker-compose
docker-compose up -d

# Access the dashboard at http://localhost:8080
```

Configure environment variables in a `.env` file:
```bash
GITHUB_TOKEN=your_github_token
GITHUB_USERNAME=your_username
GITHUB_ORG=your_organization_name  # Optional: for organization repositories
USE_FIRESTORE=false
PORT=8080
```

### Google Cloud App Engine

Deploy to Google Cloud App Engine in minutes. See the complete deployment guide: [gcloud_deploy.md](gcloud_deploy.md)

## Development

### Building from source

```bash
pip install build
python -m build
```

### Running tests

```bash
python -m unittest discover -s tests -v
# or with pytest:
pytest
```

### Installing in development mode

```bash
pip install -e ".[dev]"
```

This installs the package in development mode with additional tools for linting, formatting, and testing.

## License

MIT License - see [LICENSE](LICENSE) file for details.
