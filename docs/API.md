# CareerOS REST API (v1)

Generated from the backend's OpenAPI schema. Interactive docs: `GET /docs` on the API service (disabled in production).

All endpoints except `/health`, `/api/v1/auth/login` and the Gmail OAuth callback require `Authorization: Bearer <token>`.
Endpoints marked **owner** reject `viewer` accounts with 403. Approval, submission, resume and settings changes are owner-only and audited.


## Agents

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/agents` | Agents |
| GET | `/api/v1/agents/logs` | Logs |
| POST | `/api/v1/agents/run-now` | Manual 'Run Now' scan. Runs on the worker; overlapping scans are prevented by a database lock. |
| GET | `/api/v1/agents/scans` | Scans |
| GET | `/api/v1/agents/tasks` | Tasks |
| GET | `/api/v1/agents/tasks/{task_id}` | Task Detail |
| POST | `/api/v1/agents/tasks/{task_id}/retry` | Retry |
| GET | `/api/v1/agents/{key}/schema` | Agent Schema |

## Applications

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/applications` | List Applications |
| POST | `/api/v1/applications/prepare` | Start preparation for a job. Only jobs at or above the matching threshold qualify. |
| POST | `/api/v1/applications/submit` | Submit |
| POST | `/api/v1/applications/validate` | Re-run QA for the current version. |
| GET | `/api/v1/applications/{app_id}` | Get Application |
| PUT | `/api/v1/applications/{app_id}/answers` | Update Answers |
| POST | `/api/v1/applications/{app_id}/confirm-submission` | Confirm |
| GET | `/api/v1/applications/{app_id}/documents/{doc_id}/download` | Download Doc |
| POST | `/api/v1/applications/{app_id}/interview-prep` | Interview Prep |
| PUT | `/api/v1/applications/{app_id}/tracking` | Track |
| POST | `/api/v1/applications/{app_id}/withdraw` | Withdraw |
| GET | `/api/v1/interviews` | Interviews |
| POST | `/api/v1/interviews` | Add Interview |

## Approvals

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/approvals` | Queue |
| POST | `/api/v1/approvals/approve` | APPROVE: binds this exact version. Submission still has to be triggered explicitly. |
| GET | `/api/v1/approvals/history` | History |
| POST | `/api/v1/approvals/reject` | Reject |
| POST | `/api/v1/approvals/request-changes` | Request Changes |
| POST | `/api/v1/approvals/revoke` | Revoke |

## Auth

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/auth/change-password` | Change Password |
| POST | `/api/v1/auth/login` | Login |
| GET | `/api/v1/auth/me` | Me |
| GET | `/api/v1/users` | List Users |
| POST | `/api/v1/users` | Create User |

## Gmail

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/emails` | Emails |
| POST | `/api/v1/emails/{mid}/approve-reply` | The user approves a reply. It is saved as a Gmail DRAFT (never sent by the platform). |
| GET | `/api/v1/integrations/gmail` | Gmail Status |
| GET | `/api/v1/integrations/gmail/callback` | Google redirects here. The state value ties the callback to the owner's connect request (CSRF). |
| POST | `/api/v1/integrations/gmail/connect` | Gmail Connect |
| POST | `/api/v1/integrations/gmail/disconnect` | Gmail Disconnect |
| POST | `/api/v1/integrations/gmail/sync` | Gmail Sync |
| POST | `/api/v1/integrations/gmail/test` | Gmail Test |
| GET | `/api/v1/recruiter-communications` | Recruiters |

## Jobs

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/career-gaps` | Career Gaps |
| GET | `/api/v1/companies` | List Companies |
| GET | `/api/v1/companies/{cid}` | Get Company |
| POST | `/api/v1/companies/{cid}/research` | Research Company |
| GET | `/api/v1/jobs` | List Jobs |
| POST | `/api/v1/jobs/import` | Manual import for portals without an authorised API (LinkedIn, Naukri, iimjobs, ...). |
| POST | `/api/v1/jobs/import/csv` | CSV columns: title, company, url, description, location, portal. |
| GET | `/api/v1/jobs/matching` | Recommended jobs: current scores at or above min_score (default = the 80% threshold). |
| GET | `/api/v1/jobs/search` | Search Jobs |
| GET | `/api/v1/jobs/sources` | Sources |
| GET | `/api/v1/jobs/{job_id}` | Get Job |
| POST | `/api/v1/jobs/{job_id}/rescore` | Rescore |

## Misc

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Health |

## Profile

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/profile` | Read Profile |
| PUT | `/api/v1/profile` | Update Profile |
| POST | `/api/v1/profile/certifications` | Add Cert |
| POST | `/api/v1/profile/employment` | Add Employment |
| PUT | `/api/v1/profile/employment/{eid}` | Update Employment |
| POST | `/api/v1/profile/linkedin` | LinkedIn data is user-provided (paste or 'Save to PDF' export). No password, no scraping. |
| POST | `/api/v1/profile/verify` | The user confirms the extracted profile is accurate: it becomes the verified source of truth. |
| DELETE | `/api/v1/profile/{kind}/{item_id}` | Delete Item |
| GET | `/api/v1/resume-versions` | List Versions |
| GET | `/api/v1/resume-versions/{vid}` | Get Version |
| GET | `/api/v1/resume-versions/{vid}/download` | Download Version |
| POST | `/api/v1/resume-versions/{vid}/restore` | Explicitly make an older approved-master (or original) version the current approved master. |
| GET | `/api/v1/resumes` | List Resumes |
| POST | `/api/v1/resumes/upload` | Upload Resume |
| GET | `/api/v1/skills` | List Skills |
| POST | `/api/v1/skills` | Add Skill |

## Resume-Intelligence

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/resume-intelligence` | Overview |
| POST | `/api/v1/resume-intelligence/analyze` | Analyze |
| GET | `/api/v1/resume-recommendations` | Recommendations |
| POST | `/api/v1/resume-recommendations/{rec_id}/decide` | Approve / Reject / Edit a suggested change, or answer a question. Only approve/edit change the master. |
| GET | `/api/v1/resume-versions/compare` | Compare |

## System

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/analytics` | Executive dashboard metrics. Every number is a live database count. |
| GET | `/api/v1/integrations` | Integrations |
| GET | `/api/v1/notifications` | Notifications |
| POST | `/api/v1/notifications/read` | Mark Read |
| POST | `/api/v1/privacy/delete` | Delete personal career data (profile, resumes, applications, emails). The account itself remains. |
| GET | `/api/v1/privacy/export` | Full export of the user's data (JSON). |
| GET | `/api/v1/reports` | Reports |
| POST | `/api/v1/reports/generate` | Generate |
| GET | `/api/v1/reports/{rid}` | Report |
| GET | `/api/v1/settings` | Get Settings  |
| PUT | `/api/v1/settings` | Put Settings |
