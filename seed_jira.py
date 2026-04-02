#!/usr/bin/env python3
"""
seed_jira.py — Populate a JIRA project with realistic dummy data.

Usage:
    export JIRA_URL="https://yourcompany.atlassian.net"
    export JIRA_EMAIL="you@yourcompany.com"
    export JIRA_API_TOKEN="your_api_token"
    export JIRA_PROJECT_KEY="DEMO"

    python seed_jira.py

Optional env vars:
    JIRA_ASSIGNEES   Comma-separated Atlassian account IDs or email addresses
                     to round-robin assign issues. Emails are resolved via the
                     Jira user API. If omitted, issues are left unassigned.
    DRY_RUN=1        Print what would be created without hitting the API.

Get an API token at: https://id.atlassian.com/manage-profile/security/api-tokens
"""

import os
import sys
import json
import time
import random
import itertools
import urllib.request
import urllib.error
import urllib.parse
import base64
from typing import Optional

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

JIRA_URL       = os.environ.get("JIRA_URL", "").rstrip("/")
JIRA_EMAIL     = os.environ.get("JIRA_EMAIL", "")
JIRA_API_TOKEN = os.environ.get("JIRA_API_TOKEN", "")
PROJECT_KEY    = os.environ.get("JIRA_PROJECT_KEY", "DEMO")
DRY_RUN        = os.environ.get("DRY_RUN", "0") == "1"

raw_assignees  = os.environ.get("JIRA_ASSIGNEES", "")
ASSIGNEES      = [a.strip() for a in raw_assignees.split(",") if a.strip()]
assignee_cycle = itertools.cycle(ASSIGNEES) if ASSIGNEES else None

# ---------------------------------------------------------------------------
# Dummy data definitions
# ---------------------------------------------------------------------------

EPICS = [
    {"name": "User Authentication", "summary": "All login, SSO, and session management work"},
    {"name": "Search & Discovery",  "summary": "Universal search, filters, and relevance tuning"},
    {"name": "Notifications",       "summary": "In-app, email, and push notification system"},
    {"name": "Admin & Settings",    "summary": "Workspace configuration and user management"},
    {"name": "Performance",         "summary": "Latency, throughput, and scalability improvements"},
]

STORIES_BY_EPIC = {
    "User Authentication": [
        ("Implement OAuth 2.0 / OIDC login flow",                 "High",   "Story",  8),
        ("Add MFA support (TOTP + SMS)",                          "High",   "Story",  5),
        ("Session expiry and silent refresh",                     "Medium", "Story",  3),
        ("Password reset via magic link",                         "Medium", "Story",  2),
        ("Audit log for auth events",                             "Low",    "Story",  2),
    ],
    "Search & Discovery": [
        ("Index Slack messages in universal search",              "High",   "Story",  8),
        ("Add date-range filter to search UI",                    "Medium", "Story",  3),
        ("Implement fuzzy matching for typos",                    "Medium", "Story",  5),
        ("Search result ranking A/B test framework",              "High",   "Story", 13),
        ("Save and pin searches",                                 "Low",    "Story",  2),
    ],
    "Notifications": [
        ("Daily digest email for unread mentions",                "Medium", "Story",  3),
        ("Real-time in-app toast notifications",                  "High",   "Story",  5),
        ("Notification preferences per channel",                  "Medium", "Story",  3),
        ("Push notification support (iOS & Android)",             "High",   "Story",  8),
        ("Mute / do-not-disturb scheduling",                      "Low",    "Story",  2),
    ],
    "Admin & Settings": [
        ("Bulk user import via CSV",                              "High",   "Story",  5),
        ("Role-based access control (RBAC) overhaul",            "High",   "Story", 13),
        ("Workspace usage analytics dashboard",                   "Medium", "Story",  8),
        ("Custom domain support",                                 "Low",    "Story",  5),
        ("Data retention policy configuration",                   "Medium", "Story",  3),
    ],
    "Performance": [
        ("Reduce p99 search latency to < 200 ms",                "High",   "Story",  8),
        ("Lazy-load non-critical UI bundles",                     "Medium", "Story",  3),
        ("Database query plan optimisation audit",               "High",   "Story",  5),
        ("Cache warm-up strategy for cold starts",               "Medium", "Story",  3),
        ("CDN rollout for static assets",                        "Low",    "Story",  2),
    ],
}

BUGS = [
    ("Login page flickers on Safari 17",                         "High",   2),
    ("Search returns stale results after doc rename",            "High",   3),
    ("Notification badge count off-by-one",                     "Medium", 1),
    ("CSV import fails for files > 5 MB",                       "Medium", 2),
    ("MFA setup broken on Firefox private mode",                "High",   2),
    ("Search filter resets on browser back navigation",         "Medium", 1),
    ("Admin role cannot delete guests",                         "High",   2),
    ("Push notification not delivered on low-power mode",       "Low",    1),
    ("Duplicate digest emails sent on DST changeover",         "Medium", 2),
    ("p99 spike during index rebuild",                          "High",   3),
]

TASKS = [
    ("Upgrade Node.js to v22 LTS",                             "Medium", 1),
    ("Rotate all service-account secrets",                     "High",   1),
    ("Write ADR for search architecture",                      "Medium", 2),
    ("Set up load testing pipeline in CI",                     "Medium", 3),
    ("Migrate feature flags to LaunchDarkly",                  "Low",    2),
    ("Add Datadog dashboards for auth service",               "Medium", 2),
    ("Document RBAC model for support team",                  "Low",    1),
]

STATUSES = ["To Do", "In Progress", "In Review", "Done"]
STATUS_WEIGHTS = [0.30, 0.30, 0.15, 0.25]

# ---------------------------------------------------------------------------
# JIRA REST helpers
# ---------------------------------------------------------------------------

def _auth_header() -> str:
    token = base64.b64encode(f"{JIRA_EMAIL}:{JIRA_API_TOKEN}".encode()).decode()
    return f"Basic {token}"


def jira_get(path: str):
    """GET from JIRA REST API v3; returns parsed JSON (dict or list)."""
    url = f"{JIRA_URL}/rest/api/3/{path.lstrip('/')}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": _auth_header(), "Accept": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def resolve_user_to_account_id(raw: str) -> Optional[str]:
    """
    Return an accountId suitable for assignee fields.

    If raw looks like an email, resolve via /user/search; otherwise treat raw
    as an account ID (backward compatible).
    """
    raw = raw.strip()
    if not raw:
        return None
    if "@" not in raw:
        return raw
    q = urllib.parse.quote(raw)
    try:
        users = jira_get(f"user/search?query={q}")
    except urllib.error.HTTPError as e:
        print(f"  ⚠  user/search failed for assignee '{raw}': HTTP {e.code}")
        return None
    if not users:
        print(f"  ⚠  No Jira user found for '{raw}'.")
        return None
    aid = users[0].get("accountId")
    if not aid:
        return None
    return aid


def jira_post(path: str, payload: dict) -> dict:
    """POST to JIRA REST API v3 and return parsed JSON (empty body → {})."""
    url  = f"{JIRA_URL}/rest/api/3/{path.lstrip('/')}"
    body = json.dumps(payload).encode()
    req  = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": _auth_header(),
            "Content-Type":  "application/json",
            "Accept":        "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        print(f"  ✗  HTTP {e.code} {e.reason} → {body[:300]}")
        raise


def get_transitions(issue_key: str) -> dict:
    """Return {status_name: transition_id} for an issue."""
    url = f"{JIRA_URL}/rest/api/3/issue/{issue_key}/transitions"
    req = urllib.request.Request(
        url,
        headers={"Authorization": _auth_header(), "Accept": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read())
    return {t["to"]["name"]: t["id"] for t in data.get("transitions", [])}


def transition_issue(issue_key: str, target_status: str) -> None:
    transitions = get_transitions(issue_key)
    tid = transitions.get(target_status)
    if not tid:
        # Try a fuzzy match (e.g. "In Review" vs "In review")
        for name, _id in transitions.items():
            if name.lower() == target_status.lower():
                tid = _id
                break
    if tid:
        # Jira Cloud expects POST, not PUT, for /issue/{key}/transitions
        jira_post(f"issue/{issue_key}/transitions", {"transition": {"id": tid}})
    else:
        print(f"    ⚠  No transition to '{target_status}' found; skipping.")

# ---------------------------------------------------------------------------
# Issue builders
# ---------------------------------------------------------------------------

def pick_status() -> str:
    return random.choices(STATUSES, weights=STATUS_WEIGHTS, k=1)[0]


def next_assignee() -> Optional[str]:
    return next(assignee_cycle) if assignee_cycle else None


# Cache: issue type name → createmeta "fields" object (field id → metadata)
_create_meta_fields_cache: dict[str, dict] = {}


def load_create_fields_for_issuetype(issue_type: str) -> dict:
    """
    Return the createmeta `fields` map for this issue type in PROJECT_KEY.
    Keys are API field ids (e.g. parent, customfield_10016). Empty if unavailable.
    """
    if issue_type in _create_meta_fields_cache:
        return _create_meta_fields_cache[issue_type]
    q_proj = urllib.parse.quote(PROJECT_KEY)
    q_type = urllib.parse.quote(issue_type)
    path = f"issue/createmeta?projectKeys={q_proj}&issuetypeNames={q_type}&expand=projects.issuetypes.fields"
    try:
        data = jira_get(path)
    except urllib.error.HTTPError:
        _create_meta_fields_cache[issue_type] = {}
        return {}
    fields_out: dict = {}
    for proj in data.get("projects", []):
        for it in proj.get("issuetypes", []):
            if it.get("name") == issue_type:
                fields_out = it.get("fields") or {}
                break
        if fields_out:
            break
    _create_meta_fields_cache[issue_type] = fields_out
    return fields_out


def _story_points_field_id(create_fields: dict) -> Optional[str]:
    for fid, meta in create_fields.items():
        name = (meta.get("name") or "").lower()
        if "story point" in name:
            return fid
    return None


def _epic_link_field_id(create_fields: dict) -> Optional[str]:
    for fid, meta in create_fields.items():
        if (meta.get("name") or "") == "Epic Link":
            return fid
    return None


def adf_text(text: str) -> dict:
    """Minimal Atlassian Document Format paragraph."""
    return {
        "version": 1,
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def build_issue(
    summary:      str,
    issue_type:   str,
    priority:     str,
    description:  str = "",
    story_points: int = 0,
    epic_key:     str = "",
    create_fields: Optional[dict] = None,
) -> dict:
    """
    create_fields: createmeta fields map for this issuetype. When set, only
    fields present here are used for epic link and story points (avoids 400s
    from wrong field ids or fields not on the create screen).
    """
    fields: dict = {
        "project":   {"key": PROJECT_KEY},
        "summary":   summary,
        "issuetype": {"name": issue_type},
        "priority":  {"name": priority},
    }
    if description:
        fields["description"] = adf_text(description)
    cf = create_fields if create_fields is not None else {}
    if story_points and cf:
        sp_id = _story_points_field_id(cf)
        if sp_id:
            fields[sp_id] = story_points
    elif story_points and not cf:
        # DRY_RUN or unknown schema: omit points rather than guess field ids
        pass
    if epic_key:
        if "parent" in cf:
            fields["parent"] = {"key": epic_key}
        el_id = _epic_link_field_id(cf)
        if el_id:
            fields[el_id] = epic_key
        if not cf:
            # DRY_RUN: keep a plausible shape for display
            fields["parent"] = {"key": epic_key}
    assignee = next_assignee()
    if assignee:
        fields["assignee"] = {"accountId": assignee}
    return {"fields": fields}

# ---------------------------------------------------------------------------
# Main seeding logic
# ---------------------------------------------------------------------------

def seed():
    global ASSIGNEES, assignee_cycle

    if not all([JIRA_URL, JIRA_EMAIL, JIRA_API_TOKEN]):
        sys.exit(
            "ERROR: Set JIRA_URL, JIRA_EMAIL, and JIRA_API_TOKEN environment variables."
        )

    if ASSIGNEES and not DRY_RUN:
        resolved: list[str] = []
        for raw in ASSIGNEES:
            aid = resolve_user_to_account_id(raw)
            if aid:
                resolved.append(aid)
            else:
                print(
                    f"  ⚠  Skipping invalid JIRA_ASSIGNEES entry (not an account ID and not found in Jira): {raw!r}"
                )
        ASSIGNEES = resolved
        assignee_cycle = itertools.cycle(ASSIGNEES) if ASSIGNEES else None

    print(f"\n{'DRY RUN — ' if DRY_RUN else ''}Seeding project {PROJECT_KEY} at {JIRA_URL}\n")
    created_epics: dict[str, str] = {}   # epic name → issue key
    total = 0

    def meta(issue_type: str) -> Optional[dict]:
        if DRY_RUN:
            return None
        return load_create_fields_for_issuetype(issue_type)

    fields_epic = meta("Epic")
    fields_story = meta("Story")
    fields_bug = meta("Bug")
    fields_task = meta("Task")

    # ── Epics ──────────────────────────────────────────────────────────────
    print("── Epics ──────────────────────────────────────")
    for ep in EPICS:
        payload = build_issue(
            summary       = f"[Epic] {ep['name']}",
            issue_type    = "Epic",
            priority      = "High",
            description   = ep["summary"],
            create_fields = fields_epic,
        )
        if DRY_RUN:
            print(f"  [DRY] Epic: {ep['name']}")
            created_epics[ep["name"]] = f"DEMO-DRY{total}"
        else:
            result = jira_post("issue", payload)
            key    = result["key"]
            created_epics[ep["name"]] = key
            status = pick_status()
            try:
                transition_issue(key, status)
            except Exception:
                pass
            print(f"  ✓  {key}  {ep['name']}  → {status}")
        total += 1
        time.sleep(0.2)

    # ── Stories ────────────────────────────────────────────────────────────
    print("\n── Stories ─────────────────────────────────────")
    for epic_name, stories in STORIES_BY_EPIC.items():
        epic_key = created_epics.get(epic_name, "")
        for summary, priority, itype, pts in stories:
            payload = build_issue(
                summary       = summary,
                issue_type    = itype,
                priority      = priority,
                description   = f"Part of the '{epic_name}' epic.",
                story_points  = pts,
                epic_key      = epic_key,
                create_fields = fields_story,
            )
            if DRY_RUN:
                print(f"  [DRY] Story ({priority}, {pts}pts): {summary[:60]}")
            else:
                result = jira_post("issue", payload)
                key    = result["key"]
                status = pick_status()
                try:
                    transition_issue(key, status)
                except Exception:
                    pass
                print(f"  ✓  {key}  [{priority}/{pts}pts]  {summary[:55]}  → {status}")
            total += 1
            time.sleep(0.2)

    # ── Bugs ───────────────────────────────────────────────────────────────
    print("\n── Bugs ────────────────────────────────────────")
    for summary, priority, pts in BUGS:
        payload = build_issue(
            summary       = f"[BUG] {summary}",
            issue_type    = "Bug",
            priority      = priority,
            description   = "Reported by QA / customer. Needs triage.",
            story_points  = pts,
            create_fields = fields_bug,
        )
        if DRY_RUN:
            print(f"  [DRY] Bug ({priority}): {summary[:60]}")
        else:
            result = jira_post("issue", payload)
            key    = result["key"]
            status = pick_status()
            try:
                transition_issue(key, status)
            except Exception:
                pass
            print(f"  ✓  {key}  [{priority}]  {summary[:55]}  → {status}")
        total += 1
        time.sleep(0.2)

    # ── Tasks ──────────────────────────────────────────────────────────────
    print("\n── Tasks ───────────────────────────────────────")
    for summary, priority, pts in TASKS:
        payload = build_issue(
            summary       = summary,
            issue_type    = "Task",
            priority      = priority,
            description   = "Engineering / ops task.",
            story_points  = pts,
            create_fields = fields_task,
        )
        if DRY_RUN:
            print(f"  [DRY] Task ({priority}): {summary[:60]}")
        else:
            result = jira_post("issue", payload)
            key    = result["key"]
            status = pick_status()
            try:
                transition_issue(key, status)
            except Exception:
                pass
            print(f"  ✓  {key}  [{priority}]  {summary[:55]}  → {status}")
        total += 1
        time.sleep(0.2)

    print(f"\n{'Would create' if DRY_RUN else 'Created'} {total} issues total.\n")


if __name__ == "__main__":
    seed()
