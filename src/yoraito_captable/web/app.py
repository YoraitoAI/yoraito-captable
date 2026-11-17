"""FastAPI web application for yoraito-captable."""

from __future__ import annotations

import os
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.vesting import calculate_vested

DEFAULT_PORT = 17844

app = FastAPI(title="yoraito-captable", description="Cap table management", version="0.1.0")

static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir), html=True), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    index_path = static_dir / "index.html"
    if index_path.exists():
        return HTMLResponse(content=index_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>yoraito-captable</h1><p>Frontend not found.</p>")


@app.get("/api/companies")
def list_companies():
    store = CapTableStore()
    companies = store.get_companies()
    store.close()
    return JSONResponse(content=json.loads(json.dumps(companies, default=str)))


@app.post("/api/companies")
def create_company(name: str = Form(...), incorporation_date: str = Form(""), jurisdiction: str = Form("US")):
    import uuid
    from datetime import datetime
    store = CapTableStore()
    company = Company(id=str(uuid.uuid4())[:8], name=name, incorporation_date=incorporation_date,
                      jurisdiction=jurisdiction, created_at=datetime.now().isoformat())
    store.save_company(company)
    store.close()
    return JSONResponse(content={"id": company.id, "name": company.name})


@app.get("/api/ownership/{company_id}")
def get_ownership(company_id: str, as_of_date: str = "", fully_diluted: bool = True):
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    share_classes = store.get_share_classes(company_id)
    grants = store.get_grants(company_id)
    safes = store.get_safes(company_id)
    valuations = store.get_valuations(company_id)
    vesting_rows = store.conn.execute("SELECT * FROM vesting_schedules").fetchall()
    vs_cols = [d[0] for d in store.conn.description]
    vesting_schedules = {}
    for r in vesting_rows:
        vd = dict(zip(vs_cols, r))
        from yoraito_captable.models import VestingSchedule, VestingType
        vesting_schedules[vd["id"]] = VestingSchedule(id=vd["id"], type=VestingType(vd["type"]),
                                                      cliff_months=vd["cliff_months"], vesting_months=vd["vesting_months"])
    store.close()

    from yoraito_captable.models import Stakeholder, ShareClass, EquityGrant, SAFE, Valuation
    sh_list = [Stakeholder(**{k: v for k, v in s.items() if k in Stakeholder.__dataclass_fields__}) for s in stakeholders]
    sc_list = [ShareClass(**{k: v for k, v in s.items() if k in ShareClass.__dataclass_fields__}) for s in share_classes]
    g_list = [EquityGrant(**{k: v for k, v in g.items() if k in EquityGrant.__dataclass_fields__}) for g in grants]
    safe_list = [SAFE(**{k: v for k, v in s.items() if k in SAFE.__dataclass_fields__}) for s in safes]
    val_list = [Valuation(**{k: v for k, v in v.items() if k in Valuation.__dataclass_fields__}) for v in valuations]

    result = calculate_ownership(company_id, sh_list, sc_list, g_list, vesting_schedules, safe_list, [], val_list, as_of_date, fully_diluted)
    return JSONResponse(content=json.loads(json.dumps(result, default=str)))


@app.post("/api/suggest-grant")
def api_suggest_grant(role: str = Form(...), level: str = Form(...), stage: str = Form(...)):
    from yoraito_captable.ai import suggest_grant_size
    result = suggest_grant_size(role, level, stage)
    return JSONResponse(content={"suggestion": result})


@app.post("/api/check-compliance")
def api_check_compliance(company_id: str = Form(...)):
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    valuations = store.get_valuations(company_id)
    store.close()
    data = {"stakeholders": stakeholders, "grants": grants, "valuations": valuations}
    from yoraito_captable.ai import check_compliance
    issues = check_compliance(data)
    return JSONResponse(content={"issues": issues})


@app.post("/api/detect-anomalies")
def api_detect_anomalies(company_id: str = Form(...)):
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    safes = store.get_safes(company_id)
    store.close()
    data = {"stakeholders": stakeholders, "grants": grants, "safes": safes}
    from yoraito_captable.ai import detect_anomalies
    anomalies = detect_anomalies(data)
    return JSONResponse(content={"anomalies": anomalies})


@app.get("/api/health")
def health():
    return {"status": "ok", "port": int(os.environ.get("YORAITO_PORT", DEFAULT_PORT))}


def main():
    import uvicorn
    port = int(os.environ.get("YORAITO_PORT", DEFAULT_PORT))
    print(f"Starting yoraito-captable web app on http://localhost:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
