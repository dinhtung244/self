"""Independent checks of delivered files, optionally including the saved XLSX."""
import argparse
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline.core import ROOT,Mapping,digest,Store


def csv_rows(name):
    with (ROOT/'output'/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--xlsx',action='store_true');args=parser.parse_args()
    out=ROOT/'output';summary=json.loads((out/'summary.json').read_text())
    mappings=[Mapping.model_validate({k:v for k,v in json.loads(line).items() if k in Mapping.model_fields}) for line in (out/'mapping.jsonl').read_text().splitlines()]
    coverage=csv_rows('coverage.csv');unresolved=csv_rows('unresolved.csv');documents=csv_rows('documents.csv')
    assert len(coverage)==3321 and len({r['ward_code'] for r in coverage})==3321
    assert len({r['province_code'] for r in coverage})==34
    assert sum(int(r['old_villages']) for r in coverage)==summary['old_villages']
    assert sum(int(r['new_villages']) for r in coverage)==summary['new_villages']
    assert len(mappings)==len(csv_rows('mapping.csv'))==summary['mapping_records']
    assert not any(m.verification_status=='rejected_validation' for m in mappings)
    evidence={m.old_village_id for m in mappings}
    ready={m.old_village_id for m in mappings if not m.requires_review and m.verification_status=='verified_official_document'}
    assert len(evidence)==summary['old_villages_with_evidence']==sum(int(r['old_with_evidence']) for r in coverage)
    assert len(ready)==summary['old_villages_verified_ready']==sum(int(r['old_verified_ready']) for r in coverage)
    assert len(unresolved)==summary['old_villages']-len(ready)
    assert len({r['old_village_id'] for r in unresolved})==len(unresolved)
    assert all(m.scope_detail=='whole' and m.mapping_type not in ('partial','split','unknown') and m.document_status in ('final_resolution','final_decision') and m.document_number and m.effective_date for m in mappings if not m.requires_review)
    assert not any(d['state'] in ('queued','downloaded','parse_error') for d in documents),'Collection/parsing still pending or failed'
    store=Store()
    for row in store.rows('SELECT * FROM inputs'):assert digest(Path(row['path']).read_bytes())==row['sha256']
    if args.xlsx:
        from openpyxl import load_workbook
        wb=load_workbook(out/'report.xlsx',read_only=False,data_only=True)
        assert wb.sheetnames[0]=='Tong_hop'
        assert wb['Tong_hop']['C8'].value==summary['old_villages']
        assert wb['Tong_hop']['C9'].value==summary['new_villages']
        assert wb['Tong_hop']['C10'].value==len(evidence)
        assert wb['Tong_hop']['C11'].value==len(ready)
        assert wb['Tai_lieu']['I7'].hyperlink
        for ws in wb:
            assert ws['B2'].font.name=='Helvetica Neue' and ws['B2'].font.sz==14
            assert not any(c.data_type=='e' for row in ws for c in row),'Saved Excel error'
        wb.close()
    print(json.dumps({'passed':True,'mapping_records':len(mappings),'old_villages_with_evidence':len(evidence),'old_villages_verified_ready':len(ready),'unresolved_or_review':len(unresolved),'documents':len(documents),'input_hashes_unchanged':True},ensure_ascii=False))


if __name__=='__main__':main()
