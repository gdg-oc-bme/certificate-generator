from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from test_official_ui import ui_controller,prepared
from registryTransport import RegistryError


def reserved_controller(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    row=c._workspace.workflow.reservations.prepare(c.preparer,c.prepared)
    c._workspace.workflow.reservations.reserve(row.intent.batch_id)
    c.batch_id=row.intent.batch_id
    return c,jobs,server,row


def test_abandonment_ui_review_is_read_only_worker_and_confirmation_explicit(tmp_path):
    c,jobs,server,row=reserved_controller(tmp_path)
    assert not c.abandon_checked(row.intent.batch_id,confirmed=True)
    assert c.check_abandonment(row.intent.batch_id)
    assert not c.check_abandonment(row.intent.batch_id)  # no concurrent jobs
    with ThreadPoolExecutor() as pool:pool.submit(jobs.run).result()
    assert c.abandon_plan is None  # main-thread poll owns presentation
    c.poll();assert c.abandon_plan.batch_id==row.intent.batch_id
    assert not c.abandon_checked(row.intent.batch_id,confirmed=False)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)
    assert c.abandon_checked(row.intent.batch_id,confirmed=True)
    with ThreadPoolExecutor() as pool:pool.submit(jobs.run).result()
    c.poll();assert c.stage=='retired' and 'permanently' in c.status
    assert server.batches[row.intent.batch_id]['state']=='abandoned'
    assert c.abandon_plan is None


def test_abandonment_confirmation_cancel_dispatches_nothing_and_explains_retirement(monkeypatch):
    import officialUI
    window=object.__new__(officialUI.OfficialIssuanceWindow)
    window.window=MagicMock();window._batch=lambda:'synthetic-batch';window._render=MagicMock()
    controller=MagicMock();controller.abandon_plan=SimpleNamespace(batch_id='synthetic-batch');window.controller=controller
    prompts=[]
    def cancel(title,text,**kwargs):prompts.append(text);return False
    monkeypatch.setattr(officialUI.messagebox,'askyesno',cancel)
    window._abandon()
    assert 'permanently retired' in prompts[0] and 'cannot be reused' in prompts[0]
    controller.abandon_checked.assert_not_called()


@pytest.mark.parametrize('change',['signout','session','close','inputs'])
def test_old_abandonment_eligibility_never_restores_changed_ui(tmp_path,change):
    c,jobs,server,row=reserved_controller(tmp_path)
    c.check_abandonment(row.intent.batch_id);jobs.run()
    if change=='signout':c.sign_out()
    elif change=='session':c.auth.sign_in('issuer@example.test','synthetic');c.client.get_context()
    elif change=='close':c.close()
    else:c.inputs_changed()
    c.poll()
    assert c.abandon_plan is None
    assert server.batches[row.intent.batch_id]['state']=='reserved'


def test_lost_abandonment_response_is_uncertain_then_ui_reconciles_original_batch(tmp_path):
    c,jobs,server,row=reserved_controller(tmp_path)
    c.check_abandonment(row.intent.batch_id);jobs.run();c.poll()
    server.failure='abandon_timeout'
    assert c.abandon_checked(row.intent.batch_id,confirmed=True);jobs.run();c.poll()
    assert c.stage=='abandonment_uncertain' and 'uncertain' in c.status
    server.failure=None
    c.recover(row.intent.batch_id,confirmed=True);jobs.run();c.poll()
    assert c.stage=='retired' and c.last_result.batch_id==row.intent.batch_id


def test_definitive_abandonment_rejection_has_actionable_resume_status(tmp_path):
    from registryTransport import Response
    from test_registry_client import ID

    c,jobs,server,row=reserved_controller(tmp_path)
    batch=row.intent.batch_id
    c.check_abandonment(batch);jobs.run();c.poll()
    request=server.request

    def reject(method,url,**kwargs):
        if method=='POST' and url.endswith('/abandon'):
            return Response(400,{'error':{'code':'INVALID_REQUEST'},'request_id':ID})
        return request(method,url,**kwargs)

    server.request=reject
    assert c.abandon_checked(batch,confirmed=True);jobs.run();c.poll()
    assert c.stage=='abandonment_rejected' and 'rejected' in c.status
    assert c.recover(batch,confirmed=True,output_directory=tmp_path/'csv');jobs.run();c.poll()
    assert c.stage=='abandonment_unresolved' and 'Check safe abandonment eligibility' in c.status
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)


def test_failed_fresh_review_does_not_leave_old_abandonment_plan(tmp_path):
    c,jobs,server,row=reserved_controller(tmp_path)
    batch=row.intent.batch_id
    c.check_abandonment(batch);jobs.run();c.poll()
    assert c.abandon_plan is not None
    server.batches[batch]['state']='abandoned'
    server.batches[batch]['items'][0]['code_state']='retired'
    assert c.check_abandonment(batch);jobs.run();c.poll()
    assert c.abandon_plan is None
    assert not c.abandon_checked(batch,confirmed=True)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


@pytest.mark.parametrize('fault',['stale_revision','persistence_failure'])
def test_pre_dispatch_abandonment_failure_is_not_presented_as_uncertain(tmp_path,monkeypatch,fault):
    from recoveryJournal import JournalError
    c,jobs,server,row=reserved_controller(tmp_path)
    batch=row.intent.batch_id
    c.check_abandonment(batch);jobs.run();c.poll()
    journal=c._workspace.journal
    current=journal.get(batch,row.intent.project,row.intent.issuer)
    if fault=='stale_revision':journal.transition(current,'blocked','blocked')
    else:
        def fail(*args,**kwargs):raise JournalError('persistence_failure')
        monkeypatch.setattr(journal,'transition',fail)
    assert c.abandon_checked(batch,confirmed=True);jobs.run();c.poll()
    assert c.stage=='abandonment_not_dispatched' and 'not sent' in c.status
    assert c.abandon_plan is None
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_rollover_resume_through_controller_preserves_retirement_not_success(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    server.commit_failure='rollover'
    c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    assert c.stage!='completed'
    assert c.recover(batch,confirmed=True);jobs.run();c.poll()
    assert c.stage=='retired' and not c.last_result.confirmation.confirmed
    assert 'export was confirmed' in c.status and len(server.batches)==1
