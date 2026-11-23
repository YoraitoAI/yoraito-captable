"""Reading a grant agreement: rules first, a model only when asked (names hidden, quotes checked), nothing issued."""

import io
import json
import zipfile
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, drafts, llm, service
from yoraito_captable.agreements import document_text, propose, rule_fields
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app

AGREEMENT = """STOCK OPTION AGREEMENT
Fernhill Labs, Inc. 2025 Equity Incentive Plan
Participant: Ana Ruiz
Date of Grant: July 1, 2025
Type of Option: Incentive Stock Option
Total Number of Shares: 48,000
Exercise Price per Share: $0.40
Expiration Date: June 30, 2035
Vesting Schedule: 1/4 of the shares vest on the first anniversary of the Vesting Commencement Date, and 1/48th of the shares vest each month thereafter.
This Option was approved by the Board of Directors on June 25, 2025."""


def docx(text: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(line)}</w:t></w:r></w:p>" for line in text.splitlines())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                        f"<w:body>{body}</w:body></w:document>")
    return buffer.getvalue()


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    service.add_share_class(store, c, "Options", "option")
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
    yield store, c, ana
    store.close()


def test_rules_read_the_agreement():
    fields = rule_fields(document_text("ana.docx", docx(AGREEMENT)))
    assert {k: v["value"] for k, v in fields.items()} == {
        "grant_type": "iso", "stakeholder": "Ana Ruiz", "quantity": 48_000, "exercise_price": 0.4, "grant_date": "2025-07-01",
        "board_approval_date": "2025-06-25", "expiration_date": "2035-06-30", "vesting": "4y1c", "cliff_months": 12, "vesting_months": 48}
    assert fields["quantity"]["source"] == "Total Number of Shares: 48,000"
    assert all(v["by"] == "document" for v in fields.values())


def test_unreadable_files_are_refused_with_the_reason():
    with pytest.raises(service.CapTableError):
        document_text("a.pdf", b"%PDF-1.4")
    with pytest.raises(service.CapTableError, match="docx, .pdf or .txt"):
        document_text("a.xlsx", b"PK")


def test_the_model_gets_labels_and_must_quote_the_document(monkeypatch, co):
    store, c, ana = co
    sent = {}

    def fake(system, prompt):
        sent["prompt"] = prompt
        return json.dumps({"stakeholder": {"value": "Stakeholder 1", "quote": "Participant: Stakeholder 1"},
                           "exercise_price": {"value": 0.4, "quote": "Exercise Price per Share: $0.40"},
                           "grant_type": {"value": "nso", "quote": "Non-Qualified Stock Option"}})

    monkeypatch.setattr(llm, "get_llm_call", lambda: fake)
    text = "Participant: Ana Ruiz\nExercise Price per Share: $0.40\nDate of Grant: 2025-07-01\n"
    proposal = propose(store, c, "ana.txt", text.encode(), use_model=True)
    assert "Ana Ruiz" not in sent["prompt"] and "Stakeholder 1" in sent["prompt"]
    # The rules already read the name and price; the model's NSO quote is not in the document, so it is not used.
    assert proposal["fields"]["stakeholder"] == {"value": "Ana Ruiz", "source": "Participant: Ana Ruiz", "by": "document"}
    assert "grant_type" not in proposal["fields"] and "grant_type" in proposal["missing"]
    assert any("grant_type: the model's quote is not in the document" in n for n in proposal["notes"])
    # Without the box ticked, nothing is sent.
    sent.clear()
    propose(store, c, "ana.txt", text.encode())
    assert sent == {}


def test_web_and_cli_add_it_to_a_draft(capsys, tmp_path, co):
    store, c, ana = co
    draft = drafts.create_draft(store, c, "July hires")
    store.close()
    proposal = TestClient(app).post(f"/api/companies/{c}/agreements/propose",
                                    files={"file": ("ana.docx", docx(AGREEMENT), "application/octet-stream")}).json()
    assert proposal["row"]["quantity"] == 48_000 and proposal["missing"] == []
    path = tmp_path / "ana.docx"
    path.write_bytes(docx(AGREEMENT))
    cli.main(["draft", "agreement", draft.id, str(path)])
    out = capsys.readouterr().out
    assert 'quantity             48000' in out and "Added to draft July hires (1 row(s))" in out
    store = CapTableStore(source="test")
    try:
        row = drafts.get_draft(store, draft.id).rows[0]
    finally:
        store.close()
    assert (row["stakeholder_id"], row["grant_type"], row["vesting"], row["cliff_months"]) == (ana, "iso", "4y1c", 12)


def test_the_class_comes_from_the_company_when_the_agreement_has_none(co):
    store, c, ana = co
    proposal = propose(store, c, "ana.docx", docx(AGREEMENT))
    # The fixture company has one options class, "Options": an ISO goes there, and the proposal says why.
    assert proposal["fields"]["share_class"] == {"value": "Options", "by": "company", "source": "the company's only options class"}
    service.add_share_class(store, c, "Options B", "option")
    assert "share_class" not in propose(store, c, "ana.docx", docx(AGREEMENT))["fields"]       # two: no guess
