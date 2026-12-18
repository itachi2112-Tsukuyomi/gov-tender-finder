"""Build tests/fixtures/sample_gem_bid.pdf: a made-up bid document laid out like a
GeM bid document (field labels as GeM uses them). The ministry, organisation and
bid number are fictional. Its true field values are in eval/labels.example.jsonl.

    python tests/fixtures/make_sample_pdf.py
"""

from pathlib import Path

from fpdf import FPDF

ROWS = [
    ("Bid End Date/Time", "05-01-2027 15:00:00"),
    ("Bid Opening Date/Time", "05-01-2027 15:30:00"),
    ("Bid Offer Validity (From End Date)", "120 (Days)"),
    ("Ministry/State Name", "Ministry of Sample Affairs"),
    ("Department Name", "Department of Example Services"),
    ("Organisation Name", "Example Directorate"),
    ("Office Name", "Regional Office, Pune"),
    ("Total Quantity", "40"),
    ("Item Category", "Desktop Computers (Q2)"),
    ("Minimum Average Annual Turnover of the bidder (For 3 Years)", "30 Lakh (s)"),
    ("Years of Past Experience Required for same/similar service", "3 Year (s)"),
    ("MSE Exemption for Years Of Experience and Turnover", "Yes"),
    ("Startup Exemption for Years Of Experience and Turnover", "No"),
    ("Document required from seller", "Experience Criteria, Past Performance, Bidder Turnover, OEM Authorization Certificate"),
    ("Past Performance", "30 %"),
    ("Bid to RA enabled", "Yes"),
    ("Type of Bid", "Two Packet Bid"),
    ("Estimated Bid Value", "48,00,000"),
    ("Evaluation Method", "Total value wise evaluation"),
]
EMD = [("Advisory Bank", "State Bank of India"), ("EMD Amount", "96000")]
EPBG = [("Advisory Bank", "State Bank of India"), ("ePBG Percentage(%)", "5.00"), ("Duration of ePBG required (Months)", "14")]


def build(path: Path) -> None:
    pdf = FPDF()
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, "Bid Document", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, "Bid Number: GEM/2026/B/0000001   Dated: 15-12-2026", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(4)
    _section(pdf, "Bid Details", ROWS)
    _section(pdf, "EMD Detail", EMD)
    _section(pdf, "ePBG Detail", EPBG)
    pdf.add_page()
    _section(pdf, "Buyer Added Bid Specific Terms and Conditions", [])
    pdf.set_font("Helvetica", "", 10)
    for line in [
        "1. Delivery period: 30 days from the date of the contract.",
        "2. Warranty: 3 years comprehensive onsite warranty.",
        "3. The bidder must have an authorised service centre in Maharashtra.",
        "4. Bidders seeking exemption must upload a valid Udyam certificate.",
    ]:
        pdf.multi_cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    path.write_bytes(bytes(pdf.output()))


def _section(pdf: FPDF, title: str, rows) -> None:
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for label, value in rows:
        pdf.multi_cell(0, 6, f"{label}: {value}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)


if __name__ == "__main__":
    out = Path(__file__).with_name("sample_gem_bid.pdf")
    build(out)
    print(f"Wrote {out}")
