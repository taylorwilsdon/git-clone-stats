<div align="center">

# git-stats - GitHub Repo Clone Stats & Analytics <img src="https://github.com/user-attachments/assets/dd25bc31-87e2-43ea-88de-e3de2222d066" width="80" align="right" />

[![PyPI](https://img.shields.io/pypi/v/git-clone-stats)](https://pypi.org/project/git-clone-stats/)
[![Python versions](https://img.shields.io/pypi/pyversions/git-clone-stats)](https://pypi.org/project/git-clone-stats/)
[![License](https://img.shields.io/github/license/taylorwilsdon/git-clone-stats)](LICENSE)

</div>

git-stats is the missing piece of GitHub analytics - even if you pay, they will only give you 14 days of history. Bizarre gap for a company built on data... 

But I digress. This repo is an agressively simple Python application for tracking and storing GitHub repository clone statistics. It has an extremely minimal HTML & JS frontend that requires no building, compiling or transpiling. 

The tool fetches clone data and view/traffic statistics from the GitHub API and maintains historical records in a SQLite or Firestore database. It runs as an always on service and periodically fetches clone stats (total and unique) plus view data and displays them in an easy to use dashboard with shields.io badges available for use.


<div align="center">
<video width=832 src="https://github.com/user-attachments/assets/c8704ac1-fd99-4bb7-8763-421eebc7c487"></video>
</div>

---

## Features

- **Complete GitHub Analytics**: Fetches repository clone statistics, view/traffic data (total views and unique viewers), star & fork counts, top referrers, and popular paths from the GitHub API
- **Headless Scheduled Tracking**: Built-in `git-clone-stats schedule install` (macOS `launchd` / Linux `systemd` & `cron`) plus an optional GitHub Actions workflow so you never need an always-on server to avoid losing GitHub's 14-day window
- **Historical Data Storage**: Maintains unlimited historical records in SQLite (WAL mode, local) or Firestore (cloud) databases with robust querying capabilities
- **Smart Data Management**: Avoids duplicate entries by only recording new data points
- **Web Dashboard**: Modern, responsive UI with automatic background synchronization and dark/light theme support
- **Interactive Visualizations**: Time-series charts with customizable date ranges and repository filtering
- **Shields.io Badge Integration**: Generates embeddable badges for README files and documentation
- **Cloud-Ready Deployment**: One-command deployment to Google App Engine with auto-scaling and Firestore database support
- **Repository Management**: Add/remove tracked repositories through the web interface
- **Data Export/Import**: Backup and migration functionality for database portability
- **Flexible Sync Intervals**: Configurable automatic synchronization (daily, weekly, biweekly)
- **Modern CLI Interface**: Subcommands for sync and server operations with comprehensive help
- **PyPI-Ready Packaging**: Modern Python tooling support with uv compatibility for fast installation

### Quickstart with uv

Run directly without installation:

```bash
uv run git-clone-stats sync
uv run git-clone-stats server
```

## Installation

### From PyPI (recommended)

```bash
pip install git-clone-stats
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

If you use the GitHub CLI (`gh`), `git-clone-stats` automatically uses your OAuth token stored in the OS keyring — no PAT in `.env` required:

```bash
# Authenticate via browser OAuth (or reuse your existing `gh` login)
git-clone-stats auth login

# Verify active credentials & scopes
git-clone-stats auth status
```

*(If `.env` has a stale `GITHUB_TOKEN`, delete that line or set `GITHUB_TOKEN=gh` to delegate to the `gh` OAuth keyring.)*

### Option 2: Personal Access Token

Alternatively, create a token in your [GitHub Developer settings](https://github.com/settings/tokens) with `repo` scope and set:

```bash
export GITHUB_TOKEN='your_github_personal_access_token'
export GITHUB_USERNAME='your_github_username'
export GITHUB_ORG='your_organization_name'  # Optional: for tracking organization repositories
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

# Inspect schedule status, logs, or remove it
git-clone-stats schedule status
git-clone-stats schedule logs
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

**6. View all data, ordered by repository and date:**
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

### Automatic Background Sync

By default, the server will automatically sync with GitHub every 24 hours. You can configure the sync interval by setting the `SYNC_INTERVAL` environment variable before running the server.

Supported values are:
- `daily` (default)
- `weekly`
- `biweekly`

**Example:**
```bash
export SYNC_INTERVAL='weekly'
git-clone-stats server
```

### User Interface

Navigate to `http://localhost:8000` in your web browser to access the user interface. The dashboard provides two viewing modes:

<div align="center">
<img width="70%" height="70%" alt="image" src="https://github.com/user-attachments/assets/f16b879d-f629-49a0-9fec-c17e827156b2" />
</div>

#### Card View (Default)
Displays a card for each repository with:
- The repository name and star count
- Total clone and unique cloner counts
- Collection date range (first/last sync)
- A shields.io badge preview
- A button to copy the badge's Markdown code

#### Chart View
Interactive time-series visualization showing:
- **Line charts** for each repository displaying clone trends over time
- **Dual metrics**: Both total clones (blue) and unique clones (green) on the same chart
- **Time period filters**: View data for the last 7 days, 30 days, 3 months, or all time
- **Repository filtering**: Focus on specific repositories or view all
- **Responsive design**: Charts adapt to screen size and respect dark/light themes
- **Interactive tooltips**: Hover over data points for detailed daily statistics

<div align="center">
<img width="70%" height="70%" alt="image" src="https://github.com/user-attachments/assets/4d6248ee-292b-41a6-b79d-179c53c8baf7"  />
</div>

#### Additional Features
- **Dark/Light theme toggle** in the top-right corner
- **Search and sorting** functionality for repositories (card view)
- **Repository management** modal for adding/removing tracked repositories
- **Data export/import** functionality for backup and migration
- **"Sync with GitHub"** button that triggers a fresh data pull from the GitHub API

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

### Installing in development mode

```bash
pip install -e ".[dev]"
```

This installs the package in development mode with additional tools for linting, formatting, and testing.

## License

MIT License - see [LICENSE](LICENSE) file for details.
