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
    from yoraito_captable.records import load_company
    store = CapTableStore()
    try:
        records = load_company(store, company_id)
    finally:
        store.close()
    result = calculate_ownership(company_id, records.stakeholders, records.share_classes, records.grants,
                                 records.vesting_schedules, records.safes, records.notes, records.valuations,
                                 as_of_date, fully_diluted)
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
