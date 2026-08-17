# CareGrid

CareGrid is a hackathon-ready prototype of an explainable ICU bed prioritization and arbitration engine.

## Features
- ICU command-center dashboard
- Priority queue with transparent scoring
- Patient Decision Trace / "Why?" panel
- Near-tie detection and deterministic tie-break hierarchy
- Multi-patient simulation
- Timestamped audit trail stored in SQLite
- Configurable prototype policy page
- Synthetic dataset with deliberate near-tie cases
- Clinician-in-the-loop disclaimer

## Stack
- Frontend: React + Vite
- Backend: FastAPI + SQLite
- No external AI API required for the MVP

## Run on Windows
### 1. Backend
Open PowerShell in `CareGrid`:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
python -m uvicorn backend.main:app --reload
```

If `py` is unavailable, install Python 3.11+ from python.org.

### 2. Frontend
Open a second terminal:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Using `npm.cmd` avoids the PowerShell execution-policy issue where `npm.ps1` is blocked.

Open the Vite URL shown in the terminal, normally `http://localhost:5173`.

## Demo flow
1. Open Command Center.
2. Click a patient / Inspect #1 decision.
3. Show the contribution breakdown.
4. Open Priority Queue and point out `near-tie` cases.
5. Open Simulation → Run simulation.
6. Open Audit Trail and show timestamped events.
7. Open Policy and explain the prototype weights.

## Important
The scoring weights and tie-break policy are prototype rules for a hackathon demonstration. They are not medically validated clinical allocation rules. The UI explicitly keeps final allocation with the treating clinician.
