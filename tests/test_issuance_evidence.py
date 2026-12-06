import csv
from io import StringIO
from hashlib import sha256
from pathlib import Path

import pytest

from issuanceEvidence import commit_fingerprint, eligible_status, ConfirmationError
from issuanceCsv import serialize_rows
from test_registry_client import batch, ID, TIME, HASH


def manifest():
    return {'version':1,'intent_hash':HASH,'artifacts':[dict(item_id=ID,certificate_id=ID,code_id=ID,
        format='pdf',sha256=HASH,byte_count=123,filename='GDG-2026-0000.pdf')]}


def test_sql_v1_jsonb_fingerprint_golden_text():
    # Fixed ASCII fixture, independently laid out in PostgreSQL jsonb key order.
    text='{"version": 1, "artifacts": [{"format": "pdf", "sha256": "'+HASH+'", "code_id": "'+ID+'", "item_id": "'+ID+'", "ordinal": 1, "filename": "GDG-2026-0000.pdf", "byte_count": 123, "certificate_id": "'+ID+'"}], "intent_hash": "'+HASH+'"}'
    assert commit_fingerprint(manifest(),batch('completed',True))==sha256(text.encode()).hexdigest()


def test_eligible_history_and_exact_csv_values():
    status=batch('completed',True)
    status['items'][0]['email']='recipient,"quoted"@example.com'
    status['issuance_rows'][0]['email']=status['items'][0]['email']
    rows=eligible_status(status,ID)
    encoded=serialize_rows(rows)
    assert not encoded.startswith(b'\xef\xbb\xbf')
    assert list(csv.reader(StringIO(encoded.decode('utf-8'))))==[
        ['code','email','issued_at'],['GDG-2026-0000','recipient,"quoted"@example.com',TIME]]


@pytest.mark.parametrize('change',[lambda d:d.update(state='reserved'),
    lambda d:d.update(recovery_validation_required=True),lambda d:d.update(issuance_rows=[]),
    lambda d:d['issuance_rows'].append(d['issuance_rows'][0]),
    lambda d:d['issuance_rows'][0].update(issued_at='2026-11-28T12:00:00Z'),
    lambda d:d['issuance_rows'][0].update(email='other@example.com')])
def test_ineligible_rows_never_export(change):
    status=batch('completed',True);change(status)
    with pytest.raises(ConfirmationError):eligible_status(status,ID)


def test_required_sample_schema_uniqueness_and_precision():
    sample=Path(__file__).resolve().parents[1]/'samples'/'certificate_issuance_sample.csv'
    content=sample.read_bytes()
    assert not content.startswith(b'\xef\xbb\xbf')
    rows=list(csv.DictReader(StringIO(content.decode('utf-8'))))
    assert list(rows[0])==['code','email','issued_at']
    assert len({r['code'] for r in rows})==len(rows)
    assert all(r['email'].endswith('@example.com') for r in rows)
    assert serialize_rows(rows)==content


def test_duplicate_certificate_uuid_with_different_case_is_rejected():
    from copy import deepcopy
    from uuid import uuid4
    status=batch('completed',True)
    first=status['items'][0]
    first['certificate_id']='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
    second=deepcopy(first)
    second.update(item_id=str(uuid4()),client_item_id=str(uuid4()),code_id=str(uuid4()),ordinal=2,
        certificate_id=first['certificate_id'].upper(),code='GDG-2026-0001')
    status['items'].append(second)
    status['issuance_rows'].append(dict(code=second['code'],email=second['email'],issued_at=second['issued_at']))
    with pytest.raises(ConfirmationError):eligible_status(status,ID)
