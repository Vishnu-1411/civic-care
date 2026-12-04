# CivicCare AI – Location Intelligence Upgrade

A Flask + SQLite hackathon prototype with Google Maps issue pins, unique complaint tracking IDs, progress history, and AI-assisted duplicate detection across existing complaints.

## Features

- Citizen registration and login, plus Admin and Worker roles.
- Interactive Google Map: citizens click to pin the exact issue location or use browser geolocation.
- Stores latitude and longitude with every new complaint.
- Unique tracking ID for each complaint: `CIV-YYYY-000001`.
- Public progress lookup at `/track` using only the complaint ID. It shows complaint details and status history, not the citizen's email or account details.
- Admin map displays every complaint that has coordinates; click a marker to view its ID, category, priority and status.
- AI compares a new complaint with all stored complaints using category, text similarity and geographic distance. It flags a possible duplicate for administrator review; it never automatically merges complaints.
- Admin assignment and worker status changes are recorded in a timeline.
- Existing SQLite databases are migrated automatically with the new columns and complaint-history table.

## 1. Requirements

- Python 3.10+
- VS Code
- Internet connection
- A Google Maps JavaScript API key (required for the interactive Google Maps features)

## 2. Google Maps API key setup

1. Open the [Google Cloud Console](https://console.cloud.google.com/).
2. Create or select a Google Cloud project.
3. Enable **Maps JavaScript API** for that project.
4. Create an API key under APIs & Services → Credentials.
5. Configure billing if Google Cloud requires it for your account/project. Review current Google Maps Platform pricing and usage limits before a public deployment.
6. Restrict the key to your website origins using HTTP referrer restrictions (for local development, add `http://127.0.0.1:5000/*` and `http://localhost:5000/*`). Restrict API access to Maps JavaScript API.
7. Do not paste your key into source code or share it publicly.

Official Google guide: https://developers.google.com/maps/documentation/javascript/add-google-map

## 3. Run on Windows (VS Code PowerShell)

Open the CivicCare project folder in VS Code → Terminal → New Terminal. Run:

```powershell
python -m pip install -r requirements.txt
$env:GOOGLE_MAPS_API_KEY="PASTE_YOUR_GOOGLE_MAPS_API_KEY_HERE"
python app.py
```

Keep that terminal open. Visit `http://127.0.0.1:5000` in Chrome. The environment variable must be set again in a new terminal unless you configure it permanently in Windows.

If you have not created a Maps key yet, the rest of the site can run, but the map widget will show a configuration message and a new complaint cannot be submitted until a pin is selected.

## 4. Demo accounts

| Role | Email | Password |
|---|---|---|
| Citizen | citizen@demo.com | citizen123 |
| Admin | admin@demo.com | admin123 |
| Worker | worker@demo.com | worker123 |
| Worker 2 | worker2@demo.com | worker123 |

## 5. Hackathon demo flow

1. Log in as citizen and submit a pothole report.
2. Enter a nearby landmark and click the map to place a pin.
3. Note the generated ID, for example `CIV-2026-000001`.
4. Submit a second report with similar text and a pin nearby; the AI should flag a possible duplicate if its similarity thresholds are met.
5. Open the Admin dashboard. Inspect the map markers and duplicate warning; assign the report to a worker and set it to In Progress.
6. Log in as the worker and update the status to Resolved with a work note.
7. Open Track complaint and enter the ID to demonstrate the timeline.

## 6. How duplicate intelligence works

The prototype compares the new report against every stored report with coordinates. It combines text similarity, category agreement and geographic distance. It uses a 200 m nearby/similar rule and a broader 1 km/high-text-similarity rule to flag candidates. These thresholds are demonstration defaults and should be tuned with real labelled examples. Similarity is a heuristic, not proof that two reports describe the same physical defect. Admin review is required.

## 7. Important production limitations

- This is a hackathon prototype, not an official municipal deployment.
- Google Maps usage may incur charges. Restrict keys and monitor quotas.
- The demo secret key and seeded demo accounts must be replaced before deployment.
- Add CSRF protection, HTTPS, stronger account verification, rate limits, backups, audit controls and secure hosting before real-world use.
- Public tracking intentionally omits citizen contact details. Consider adding a second verification factor before exposing more information.
- AI duplicate flags can be false positives or miss true duplicates; retain human review.
