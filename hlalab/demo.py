"""Made-up data for the demo. Vendors, people, lots and catalog numbers are all fictional."""
import random
from datetime import date, datetime, timedelta

from .i18n import T, lang, set_lang
from .qcform import starters

VENDORS = [("Demo Genomics", "NGS / SBT"), ("Sample Bio Supply", "Serology"), ("Example Bead Co.", "Luminex"),
           ("Placeholder Scientific", "General lab")]
USERS = [("Alex Kim", "AK", "Lab manager", None), ("Jamie Park", "JP", "Technologist", 1),
         ("Morgan Lee", "ML", "Technologist", 2), ("Riley Choi", "RC", "Technologist", 3)]
# name, vendor, catalog, part, storage, unit, QC, minimum, monthly use
ITEMS = [
    ("HLA NGS Library Kit (24)", 1, "DG-1024", 1, 3, "kit", 1, 2, 2), ("HLA SBT Kit A Locus", 1, "DG-2001", 1, 3, "kit", 1, 1, 1),
    ("HLA SBT Kit DRB1", 1, "DG-2004", 1, 3, "kit", 1, 1, 1), ("Sequencing Flow Cell", 1, "DG-3100", 1, 2, "ea", 0, 2, 3),
    ("Taq Polymerase 500U", 1, "DG-4005", 1, 3, "tube", 0, 3, 3), ("Magnetic Cleanup Beads", 1, "DG-4100", 1, 2, "bottle", 0, 1, 1),
    ("Rabbit Complement ABC", 2, "SB-0110", 2, 4, "vial", 1, 10, 12), ("Anti-Human Globulin", 2, "SB-0125", 2, 2, "vial", 1, 4, 4),
    ("T/B Cell Isolation Kit", 2, "SB-0300", 2, 2, "kit", 0, 2, 3), ("Flow Crossmatch Antibody CD3", 2, "SB-0410", 2, 2, "vial", 1, 2, 2),
    ("Flow Crossmatch Antibody CD19", 2, "SB-0411", 2, 2, "vial", 1, 2, 2),
    ("Class I Single Antigen Beads", 3, "EB-SA1", 3, 4, "kit", 1, 2, 3), ("Class II Single Antigen Beads", 3, "EB-SA2", 3, 4, "kit", 1, 2, 3),
    ("Screening Beads Mixed", 3, "EB-MX1", 3, 4, "kit", 1, 2, 2), ("PE Conjugated Anti-IgG", 3, "EB-PE1", 3, 2, "vial", 0, 3, 3),
    ("Negative Control Serum", 3, "EB-NC1", 3, 3, "vial", 0, 4, 3),
    ("PBS 1X 500 mL", 4, "PS-1500", 4, 1, "bottle", 0, 6, 8), ("Pipette Tips 200 µL", 4, "PS-T200", 4, 1, "box", 0, 10, 12),
    ("Nitrile Gloves M", 4, "PS-GLM", 4, 1, "box", 0, 8, 10), ("96-Well PCR Plates", 4, "PS-P096", 4, 1, "pack", 0, 3, 4),
]

# Not every item has been registered by the billing department yet
NOT_REGISTERED = {"DG-2004", "SB-0411", "PS-P096"}
RUNS = ["NGS", "XM", "LMX", "GEN"]  # run names are made up, never patient identifiers


def pdf(*lines):
    """A one-page PDF, enough to stand in for a vendor's certificate."""
    text = "BT /F1 13 Tf 60 720 Td 20 TL " + " ".join(f"({s}) Tj T*" for s in lines) + " ET"
    parts = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = "%PDF-1.4\n", []
    for n, p in enumerate(parts, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{p}\nendobj\n"
    table = "".join(f"{x:010d} 00000 n \n" for x in at)
    return (out + f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(at) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF\n").encode()


def seed_qc(store, now):
    """QC forms with invented limits, a filled-in record of each result, and certificates for some lots."""
    limits = {"Luminex antibody reagent": [(10000, None), (1000, None), (50, None), ("DEMO-A, DEMO-B", None)],
              "Molecular typing kit": [("DEMO*01:01, DEMO*02:01", None), (None, None), (100, None)],
              "Crossmatch reagent": [(200, None), (50, None), (80, None)], "Receiving check": [(None, None)] * 4}
    items = {"Luminex antibody reagent": {12, 13, 14}, "Molecular typing kit": {1, 2, 3}, "Crossmatch reagent": {7, 8, 10, 11}, "Receiving check": None}
    good = {"Luminex antibody reagent": ["14250", "310", "87", "DEMO-A, DEMO-B"], "Molecular typing kit": ["DEMO*01:01, DEMO*02:01", "yes", "412"],
            "Crossmatch reagent": ["318", "21", "94"]}
    was, shown = lang(), starters()
    set_lang("en")
    order = [name for name, _ in starters()]
    set_lang(was)
    for key, pairs in limits.items():
        name, spec = shown[order.index(key)]
        for t, (a, b) in zip(spec["tests"], pairs):
            t["a"], t["b"] = a, b
        form = store.save_qc_form(name + " (demo)", {**spec, "steps": T("데모 기준값입니다. 실제 기준이 아닙니다.", "Demo limits. Not real criteria.")}, None, items[key])
        if key not in good:
            continue
        lots = store.rows("SELECT * FROM v_lots WHERE qc_form_id=? AND qc_status='pass' ORDER BY id DESC LIMIT 2", (form,))
        for n, lot in enumerate(lots):
            day = min(date.fromisoformat(lot["qc_date"]), now)
            values = {"tests": {t["name"]: v for t, v in zip(spec["tests"], good[key])},
                      "fields": {f["name"]: v for f, v in zip(spec["fields"], ("Demo instrument 1", f"QC-{day:%m%d}", "Demo control 1"))}}
            rid = store.save_qc_record(lot["id"], form, values, lot["qc_by"], day.isoformat())
            if n:
                store.review_qc_record(rid, 1, min(day + timedelta(days=1), now).isoformat())
            store.add_doc(lot["id"], f"{lot['catalog_no']} {lot['lot_no']} CoA.pdf",
                          pdf("DEMO CERTIFICATE - NOT A REAL DOCUMENT", f"Product: {lot['catalog_no']}", f"Lot: {lot['lot_no']}", f"Expires: {lot['expiry']}"), "coa", None, 1)


def seed(store):
    rng = random.Random(7)
    now = date.today()
    for name, note in VENDORS:
        slug = name.lower().replace(" ", "").rstrip(".")
        store.save("vendors", {"name": name, "contact": "Sales desk", "phone": "555-0100", "email": f"orders@{slug}.example",
                               "website": f"https://{slug}.example", "notes": note})
    for name, ini, title, part in USERS:
        store.save("users", {"name": name, "initials": ini, "title": title, "part_id": part,
                             "email": f"{name.split()[0].lower()}@lab.example"})
    for n, v, c, p, st, u, qc, mn, _ in ITEMS:
        store.save("items", {"name": n, "vendor_id": v, "catalog_no": c, "part_id": p, "storage_id": st, "unit": u,
                             "qc_required": qc, "min_stock": mn,
                             "item_no": None if c in NOT_REGISTERED else str(104000 + 37 * len(n) + 211 * p + sum(map(ord, c)))})
    with store.write():
        for ago in range(5, -1, -1):
            for iid, it in enumerate(ITEMS, 1):
                use = it[8]
                if use < 3 and (ago + iid) % 2:
                    continue
                qty = use * (1 if use >= 3 else 2)
                od = now - timedelta(days=ago * 30 + rng.randint(3, 24))
                person = it[3] + 1 if it[3] < 4 else 1
                oid = store.save_order({"order_no": f"PO-{od:%y%m}-{iid:03d}", "item_id": iid, "qty": qty,
                                        "order_date": od.isoformat(), "ordered_by": person})
                lead = rng.randint(2, 5) + it[1] * 2
                rd = od + timedelta(days=lead)
                if rd > now or (ago == 0 and rng.random() < .35):
                    continue
                got = qty if ago > 1 or rng.random() < .8 or qty < 2 else qty - 1
                exp = None if it[4] == 1 and iid != 17 else rd + timedelta(days=rng.randint(150, 420))
                lot = store.receive({"qty": got, "lot_no": f"{it[2].split('-')[0]}{rng.randint(10000, 99999)}",
                                     "expiry": exp and exp.isoformat(), "received_date": rd.isoformat(),
                                     "received_by": person}, oid)[0]
                store.conn.execute("UPDATE moves SET ts=? WHERE lot_id=?", (f"{rd} 10:00:00", lot))
                if it[6] and (now - rd).days > 6:
                    bad = ago == 2 and iid == 8
                    store.set_qc(lot, "fail" if bad else "pass", person, (rd + timedelta(days=2)).isoformat())
                    if bad:
                        continue
                elif it[6]:
                    continue
                left, day = got, rd + timedelta(days=3)
                share = .93 if ago > 1 else .7
                while day < now and left > 0 and rng.random() < share:
                    n = min(left, 1 if use < 8 else rng.randint(1, 4))
                    store.change_stock(lot, "use", n, person, run_ref=f"{RUNS[it[3] - 1]}-{day:%m%d}")
                    store.conn.execute("UPDATE moves SET ts=? WHERE id=(SELECT MAX(id) FROM moves)",
                                       (datetime(day.year, day.month, day.day, 14).strftime("%Y-%m-%d %H:%M:%S"),))
                    left -= n
                    day += timedelta(days=rng.randint(3, 9))
        store.save("items", {"open_days": 28}, 8)
        store.save("items", {"open_days": 90}, 15)
        opened = store.value("SELECT id FROM lots WHERE item_id=15 AND qty_current>1 ORDER BY id DESC")
        if opened:
            store.open_unit(opened, now.isoformat(), 4)
        # One lot about to expire and one already expired, so the alerts have something to show
        lots = store.rows("SELECT id FROM lots WHERE qty_current>0 AND expiry IS NOT NULL AND qc_status<>'pending' ORDER BY id LIMIT 3")
        for r, days in zip(lots, (-4, 12, 27)):
            store.conn.execute("UPDATE lots SET expiry=? WHERE id=?", ((now + timedelta(days=days)).isoformat(), r["id"]))
        seed_qc(store, now)
