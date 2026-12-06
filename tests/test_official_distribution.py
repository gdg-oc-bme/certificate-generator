from pathlib import Path
from copy import deepcopy
import pytest

from test_issuance_delivery import confirmed
from recoveryJournal import JournalError


def distribution(tmp_path):
    from distributionJournal import DistributionJournal
    from officialDistribution import OfficialEligibility
    service,j,row,server=confirmed(tmp_path)
    service.publisher.publish(row.intent.batch_id,tmp_path/'published')
    ledger=DistributionJournal(j.path)
    return OfficialEligibility(ledger,service.auth,service.client),ledger,row,server,service


def test_published_inventory_requires_fresh_confirmation_and_pins_files(tmp_path):
    gate,j,row,server,service=distribution(tmp_path)
    with gate.verified(row.intent.batch_id) as bundle:
        assert len(bundle.items)==1 and len(bundle.artifacts)==2
        assert bundle.items[0]['email']=='p0@example.test'
        assert bundle.preferred()[0].format=='pdf'
        with pytest.raises(PermissionError):Path(bundle.artifacts[0].path).write_bytes(b'changed')
        bundle.recheck()


@pytest.mark.parametrize('change',['missing','modified','unconfirmed','recovery','fingerprint','session'])
def test_distribution_fails_closed_on_unusable_evidence(tmp_path,change):
    from officialDistribution import DistributionError
    gate,j,row,server,service=distribution(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    receipt=j.deliveries(row.intent.project,row.intent.issuer,row.intent.batch_id)
    target=next(r.key[-1] for r in receipt if r.key[3]=='publication')
    if change=='missing':Path(target).unlink()
    elif change=='modified':Path(target).write_bytes(b'changed')
    elif change=='unconfirmed':server.batches[row.intent.batch_id]['state']='abandoned'
    elif change=='session':service.auth.clear_session()
    else:
        snapshot=server.snapshot
        def altered(data,extended=True):
            value=snapshot(data,extended)
            if extended:
                if change=='recovery':value.update(recovery_validation_required=True,issuance_rows=[])
                else:value['commit_hash']='0'*64
            return value
        server.snapshot=altered
    with pytest.raises(DistributionError):
        with gate.verified(row.intent.batch_id):pytest.fail('ineligible distribution accepted')


def test_outbound_attempt_persists_boundary_cas_and_sticky_success(tmp_path):
    from distributionJournal import DistributionJournal
    j=DistributionJournal(tmp_path/'journal.sqlite3')
    document={'project':'https://example.test','issuer':'11111111-1111-4111-8111-111111111111',
        'channel':'gmail','certificate_id':'22222222-2222-4222-8222-222222222222',
        'code_id':'33333333-3333-4333-8333-333333333333','recipient':'a'*64,'sender':'b'*64,
        'artifact':'c'*64,'format':'pdf','destination':'d'*64}
    operation={'batch_id':'44444444-4444-4444-8444-444444444444',
        'item_id':'55555555-5555-4555-8555-555555555555','payload_sha256':'e'*64}
    record=j.begin_outbound(document,operation)
    assert record.state=='dispatching'
    with pytest.raises(JournalError):j.begin_outbound(document,operation)
    done=j.finish_outbound(record,'succeeded','message-1')
    assert DistributionJournal(j.path).outbound(document)==done
    with pytest.raises(JournalError):j.finish_outbound(record,'uncertain')
    with pytest.raises(JournalError):j.begin_outbound(document,operation)
    again=j.begin_outbound(document,operation,reviewed=True)
    assert again.revision>done.revision
