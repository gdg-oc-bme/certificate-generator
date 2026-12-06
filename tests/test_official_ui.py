from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
from pathlib import Path
from unittest.mock import MagicMock
import pytest
from test_registry_ui import Jobs
from test_reservation_recovery import setup
from test_issuance_confirmation import commit_server


def ui_controller(tmp_path):
    from officialController import OfficialController,OfficialWorkspace
    from distributionJournal import DistributionJournal
    from officialStaging import ArtifactStaging
    _,j,_,server,auth,client=setup(tmp_path);commit_server(server);jobs=Jobs()
    workspace=lambda a,c:OfficialWorkspace(a,c,journal=DistributionJournal(j.path),staging=ArtifactStaging(tmp_path/'stage'))
    controller=OfficialController(factory=lambda:(auth,client),launch=jobs,workspace_factory=workspace)
    controller.auth,controller.client=auth,client
    from issuancePreparation import IssuancePreparer
    controller.preparer=IssuancePreparer(auth,client)
    controller.select_event(server.context['events'][0]['id'])
    return controller,jobs,server


def prepared(c,jobs,tmp_path):
    assert c.prepare_inputs('Single participant',name='Synthetic',email='a@example.com',
        output_format='Both',output_directory=str(tmp_path/'output'))
    with ThreadPoolExecutor() as pool:pool.submit(jobs.run).result()
    assert c.prepared is None
    c.poll();assert c.can_issue


def test_official_ui_worker_issues_only_after_confirmation_and_preparation(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    assert not c.generate(confirmed=False)
    assert c.generate(confirmed=True) and not c.generate(confirmed=True)
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
    with ThreadPoolExecutor() as pool:pool.submit(jobs.run).result()
    assert c.last_result is None
    c.poll()
    assert c.last_result.confirmation.confirmed and c.stage=='completed'
    assert c.last_result.confirmation.export.state=='complete'


@pytest.mark.parametrize('failure,change_generation,stage,replay',[
    ('reject',False,'reservation_replay_available',True),
    ('timeout_before',True,'reservation_stale_generation',False),
])
def test_missing_reservation_review_distinguishes_rejection_and_stale_generation(
        tmp_path,failure,change_generation,stage,replay):
    from officialUI import OfficialIssuanceWindow
    from test_registry_client import OTHER

    controller,jobs,server=ui_controller(tmp_path)
    prepared(controller,jobs,tmp_path)
    server.failure=failure
    assert controller.generate(confirmed=True)
    jobs.run();controller.poll()
    original=controller.batch_id
    if change_generation:
        server.context['registry_generation']=OTHER
        controller.client.get_context()
        controller.poll()
    server.failure=None

    assert not controller.recover(original,confirmed=False)
    assert controller.recover(original,confirmed=True)
    jobs.run();controller.poll()
    assert controller.stage==stage and controller.batch_id==original
    window=object.__new__(OfficialIssuanceWindow)
    window.controller=controller
    assert window._can_replay_reservation(original) is replay
    assert ('administrator' in controller.status) is change_generation
    assert ('definitively rejected' in controller.status) is replay
    assert not server.batches
    assert sum(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)==1


@pytest.mark.parametrize('change',['signout','close','stale_inputs'])
def test_old_preparation_results_cannot_restore_new_ui_state(tmp_path,change):
    c,jobs,server=ui_controller(tmp_path)
    c.prepare_inputs('Single participant',name='Synthetic',email='a@example.com',output_directory=str(tmp_path/'out'))
    if change=='signout':c.sign_out()
    elif change=='close':c.close()
    else:c.inputs_changed()
    with ThreadPoolExecutor() as pool:pool.submit(jobs.run).result()
    c.poll()
    assert not c.can_issue and c.prepared is None and not server.batches


def test_recovery_discovery_and_export_retry_do_not_repeat_commit(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    assert c.discover();jobs.run();c.poll()
    assert batch in [r['batch_id'] for r in c.operations]
    assert c.retry_export(batch,str(tmp_path/'another'));jobs.run();c.poll()
    assert c.stage=='csv_export_complete'
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_main_thread_boundary_and_uncertain_confirmation_message(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    with ThreadPoolExecutor() as pool:
        with pytest.raises(RuntimeError):pool.submit(c.generate,confirmed=True).result()
    server.commit_failure='timeout_after'
    c.generate(confirmed=True);jobs.run();c.poll()
    assert c.stage=='confirmation_uncertain' and c.batch_id
    assert 'uncertain' in c.status.lower() and 'PRIVATE' not in c.status
    c.recover(c.batch_id,action='resume',confirmed=True);jobs.run();c.poll()
    assert c.last_result.confirmation.confirmed


def test_connected_window_enables_only_validated_official_action_and_masks_password(tmp_path,monkeypatch):
    import registryUI,officialUI
    c,jobs,server=ui_controller(tmp_path);widgets=MagicMock();owner=get_ident()
    class Var:
        def __init__(self,value=''):self.value=value
        def get(self):return self.value
        def set(self,value):assert get_ident()==owner;self.value=value
        def trace_add(self,*args):pass
    widgets.StringVar.side_effect=lambda **kw:Var(kw.get('value',''))
    widgets.BooleanVar.side_effect=lambda **kw:Var(kw.get('value',False))
    widgets.Button.side_effect=lambda *args,**kwargs:MagicMock()
    monkeypatch.setattr(registryUI,'tk',widgets);monkeypatch.setattr(registryUI,'ttk',widgets)
    monkeypatch.setattr(officialUI,'tk',widgets);monkeypatch.setattr(officialUI,'ttk',widgets)
    window=officialUI.OfficialIssuanceWindow(widgets.Tk(),controller=c)
    assert any(call.kwargs.get('show')=='*' for call in widgets.Entry.call_args_list)
    prepared(c,jobs,tmp_path);window._render_current()
    assert window.issue_button.configure.call_args.kwargs['state']=='normal'
    assert window.replay_reservation_button.configure.call_args.kwargs['state']=='disabled'
    monkeypatch.setattr(officialUI.messagebox,'askyesno',lambda *a,**k:False)
    window._issue();assert not server.batches
    window.close();assert c.closed


def test_issuance_review_includes_prepared_options_and_requires_confirmation(tmp_path, monkeypatch):
    import tkinter as tk
    import officialUI

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = officialUI.OfficialIssuanceWindow(root, controller=c)
    window.window.withdraw()
    prepared(c, jobs, tmp_path)
    prompts = []
    monkeypatch.setattr(officialUI.messagebox, 'askyesno',
                        lambda title, message, **kwargs: prompts.append(message) or False)
    window._issue()
    assert len(prompts) == 1
    assert f'Certificate type: {c.prepared.certificate_type}' in prompts[0]
    assert f'Display title: {c.prepared.display_title}' in prompts[0]
    assert f'Display date: {c.prepared.display_date or "Not set"}' in prompts[0]
    assert 'Participant source: Single participant' in prompts[0]
    assert not server.batches and not c.busy
    window.close(); root.destroy()


def test_generate_and_regeneration_keep_separate_event_ownership(tmp_path, monkeypatch):
    import tkinter as tk
    from copy import deepcopy
    import officialUI
    from test_regeneration_preparation import lookup
    from test_registry_client import ID, OTHER, ok

    controller, jobs, server = ui_controller(tmp_path)
    original = lookup()
    workshop = server.context['events'][0]
    workshop.update(internal_label='Workshop', state='closed')
    server.context['events'].append(dict(workshop, id=OTHER, event_key='event-b',
                                         internal_label='Registered Event B', display_title='Event B', state='active'))
    request = server.request

    def existing(method, url, **kwargs):
        if url.endswith('/certificates/lookup'):
            return ok(deepcopy(original) if 'code' in kwargs['body'] else {'found': False})
        response = request(method, url, **kwargs)
        if method == 'POST' and url.endswith('/batches'):
            if kwargs['body']['request']['event_id'] == ID:
                data = server.batches[kwargs['body']['batch_id']]
                data['items'][0].update(kind='existing', code=original['code'],
                                        code_id=original['code_id'], certificate_id=original['certificate_id'],
                                        issued_at=original['issued_at'], code_state='issued', **original['snapshot'])
                result = server.snapshot(data, False)
                result.pop('_event')
                return ok(result)
        return response

    server.request = existing
    controller.client.get_context()
    controller.poll()
    root = tk.Tk()
    root.withdraw()
    window = officialUI.OfficialIssuanceWindow(root, controller=controller)
    prompts = []
    monkeypatch.setattr(officialUI.messagebox, 'askyesno',
                        lambda title, message, **kwargs: prompts.append(message) or False)

    def finish():
        jobs.run()
        controller.poll()
        window._render()

    try:
        window.navigation_buttons['Generate'].invoke()
        window.event_menu.current(1)
        window.event_menu.event_generate('<<ComboboxSelected>>')
        selection = window.event.get()
        assert controller.selected_event_id == OTHER
        window.name.set('Synthetic Participant')
        window.participant_email.set('participant@example.test')
        window.display_title.set('Custom certificate title')
        window.output_directory.set(str(tmp_path / 'output'))
        window.issue_button.invoke()
        finish()
        assert controller.prepared is not None, controller.status
        assert controller.prepared.event_id == OTHER

        window.navigation_buttons['Regenerate'].invoke()
        assert controller.prepared is None
        window.codes.set(original['code'])
        window.regenerate_prepare_button.invoke()
        assert controller.busy
        window.navigation_buttons['Overview'].invoke()
        finish()
        assert controller.prepared is None and not controller.can_issue
        window.navigation_buttons['Regenerate'].invoke()
        window.regenerate_prepare_button.invoke()
        finish()
        assert (controller.selected_event_id, window.event.get()) == (OTHER, selection)
        assert controller.prepared.event_id == ID
        assert controller.prepared.lookups == [original]
        window.regenerate_issue_button.invoke()
        assert 'Registered event: Workshop' in prompts[-1] and ID in prompts[-1]
        assert 'Display title: Original event' in prompts[-1]
        assert not jobs.jobs and not server.batches

        window.navigation_buttons['Generate'].invoke()
        assert controller.prepared is None
        window.issue_button.invoke()
        finish()
        assert controller.prepared.event_id == OTHER
        window.issue_button.invoke()
        assert 'Registered event: Registered Event B' in prompts[-1] and OTHER in prompts[-1]
        assert 'Display title: Custom certificate title' in prompts[-1]
        assert not jobs.jobs and not server.batches

        server.context['events'].pop()
        controller.client.get_context()
        controller.poll()
        window._render()
        assert controller.selected_event_id is None and not window.event.get()
        assert controller.prepared is None and not controller.can_issue
        window.issue_button.invoke()
        assert not jobs.jobs and not server.batches

        window.navigation_buttons['Regenerate'].invoke()
        window.regenerate_prepare_button.invoke()
        finish()
        monkeypatch.setattr(officialUI.messagebox, 'askyesno', lambda *args, **kwargs: True)
        window.regenerate_issue_button.invoke()
        finish()
        assert controller.last_result.confirmation.confirmed
        item, = server.batches[controller.batch_id]['items']
        for key in ('code', 'code_id', 'certificate_id', 'issued_at'):
            assert item[key] == original[key]
    finally:
        root.destroy()


@pytest.mark.parametrize('entered', ['10', None])
def test_official_wrong_typed_delivery_count_stops_and_explains(monkeypatch, entered):
    from types import SimpleNamespace
    from officialDelivery import DeliveryPlan
    import officialUI

    window = object.__new__(officialUI.OfficialIssuanceWindow)
    window.window = object()
    window._batch = lambda: 'batch'
    window.subject = SimpleNamespace(get=lambda: 'Subject')
    window.mail_editor = SimpleNamespace(get=lambda *_: 'Body')
    window.attachment = SimpleNamespace(get=lambda: 'preferred')
    window.reviewed = SimpleNamespace(get=lambda: False)
    plan = DeliveryPlan('batch', 'sender@example.test', 'gmail', 'gmail', 'preferred',
                        ('participant@example.test',) * 11, ('certificate.pdf',) * 11,
                        'fingerprint', 'Subject', 'Body')
    deliver = MagicMock()
    window.controller = SimpleNamespace(delivery_plan=plan, deliver=deliver)
    notice = MagicMock()
    monkeypatch.setattr(officialUI.messagebox, 'askyesno', lambda *args, **kwargs: True)
    monkeypatch.setattr(officialUI.simpledialog, 'askstring', lambda *args, **kwargs: entered)
    monkeypatch.setattr(officialUI.messagebox, 'showwarning', notice)
    window._deliver()
    deliver.assert_not_called()
    assert window.controller.delivery_plan is plan
    if entered is None:
        notice.assert_not_called()
    else:
        assert '11' in notice.call_args.args[1] and 'match' in notice.call_args.args[1]


def test_external_session_replacement_clears_inventory_and_delivery_review(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    c.operations=({'batch_id':'old','stage':'confirmed'},);c.batch_id='old'
    c.page={'batches':[{'id':'old'}],'next_offset':None};c.delivery_plan=object()
    c.auth.sign_in('issuer@example.test','synthetic');c.client.get_context();c.poll()
    assert c.operations==() and c.page['batches']==[] and c.delivery_plan is None and c.batch_id is None


@pytest.mark.parametrize('code,status,valid,stage,word',[
    ('ISSUER_BUSY',409,True,'reservation_rejected','discover local operations'),
    ('EVENT_UNAVAILABLE',409,True,'reservation_rejected','event is unavailable'),
    ('FORBIDDEN',403,True,'forbidden','authorized'),
    ('UNAUTHENTICATED',401,True,'authentication','sign in'),
    ('REGISTRY_MAINTENANCE',503,True,'maintenance','maintenance'),
    ('REGISTRY_RECOVERY_MODE',503,True,'recovery_required','administrator'),
    ('BATCH_EXPIRED_OR_YEAR_CHANGED',409,True,'reservation_uncertain','retired'),
    ('ISSUER_BUSY',409,False,'reservation_uncertain','reconcile'),
    ('FORBIDDEN',500,True,'reservation_uncertain','reconcile'),
    ('SERVICE_UNAVAILABLE',503,True,'reservation_uncertain','reconcile'),
])
def test_reservation_outcome_shown_in_official_window(tmp_path,monkeypatch,code,status,valid,stage,word):
    from officialUI import OfficialIssuanceWindow
    from registryUI import OfficialPreparationWindow
    from registryTransport import Response
    from test_registry_client import ID

    c,jobs,server=ui_controller(tmp_path)
    prepared(c,jobs,tmp_path)
    request=server.request
    attempts=[]
    def reject(method,url,**kwargs):
        if method=='POST' and url.endswith('/batches'):
            attempts.append(kwargs['body']['batch_id'])
            return Response(status,{'error':{'code':code},'request_id':ID if valid else 'sensitive-response'})
        return request(method,url,**kwargs)
    monkeypatch.setattr(server,'request',reject)

    assert c.generate(confirmed=True)
    with ThreadPoolExecutor() as pool:
        pool.submit(jobs.run).result()
    assert c.stage=='issuing'
    c.poll()
    assert c.stage==stage
    assert len(attempts)==1 and not server.batches

    monkeypatch.setattr(OfficialPreparationWindow,'_render_current',lambda self:None)
    window=object.__new__(OfficialIssuanceWindow)
    window.controller=c
    window._closed=False
    window._extra_ready=True
    window._delivery_batch=c.batch_id
    window._inputs=window._action_buttons=window._choices=[]
    window.settings_session_buttons=[]
    window._shown_plan=None
    for name in ('status','preparation_status','event','event_menu','issue_button','abandon_button',
                 'batch_menu','batch','replay_reservation_button','delivery_confirm_button'):
        setattr(window,name,MagicMock())
    window.batch.get.return_value=''
    window._render_current()
    displayed=window.status.set.call_args.args[0].lower()
    assert word in displayed and 'sensitive-response' not in displayed


def reject_reservation(c,jobs,server,tmp_path):
    prepared(c,jobs,tmp_path)
    server.failure='reject'
    assert c.generate(confirmed=True)
    jobs.run();c.poll()
    batch=c.batch_id
    journal=c._workspace.journal
    identity=(c.auth.config.project_url,c.auth.lease().user_id)
    row=journal.get(batch,*identity)
    assert row.state=='reserve_rejected'
    assert journal.history(batch,*identity)[-1]['reason']=='issuer_busy'
    return row


def test_rejected_identical_preparation_after_restart_guides_explicit_replay(tmp_path,monkeypatch):
    from officialController import OfficialController
    from officialUI import OfficialIssuanceWindow,messagebox
    from issuancePreparation import IssuancePreparer

    c,jobs,server=ui_controller(tmp_path)
    original=reject_reservation(c,jobs,server,tmp_path)
    server.failure=None
    restarted=OfficialController(launch=jobs,workspace_factory=c._workspace_factory)
    restarted.auth,restarted.client=c.auth,c.client
    restarted.preparer=IssuancePreparer(restarted.auth,restarted.client)
    restarted.select_event(original.intent.request['event_id'])
    assert restarted.discover()
    jobs.run();restarted.poll()
    assert any(r['batch_id']==original.intent.batch_id for r in restarted.operations)
    prepared(restarted,jobs,tmp_path)
    assert restarted.generate(confirmed=True)
    jobs.run();restarted.poll()
    assert restarted.batch_id==original.intent.batch_id
    assert restarted.stage=='reservation_replay_available'
    assert 'replay missing reservation' in restarted.status.lower()
    assert not server.batches

    window=object.__new__(OfficialIssuanceWindow)
    window.controller=restarted
    window.window=MagicMock()
    window.batch=MagicMock()
    window.batch.get.return_value=''
    window.output_directory=MagicMock()
    window.output_directory.get.return_value=str(tmp_path/'output')
    window._render=MagicMock()
    confirmation=MagicMock(side_effect=(False,True))
    monkeypatch.setattr(messagebox,'askyesno',confirmation)
    window.batch.get.return_value='other-batch'
    window._recover('replay_reservation')
    confirmation.assert_not_called()
    window.batch.get.return_value=''
    window._recover('replay_reservation')
    assert not restarted.busy and not server.batches
    window._recover('replay_reservation')
    assert restarted.busy and 'exact' in confirmation.call_args.args[1].lower()
    jobs.run();restarted.poll()

    batch=original.intent.batch_id
    journal=restarted._workspace.journal
    assert restarted.stage=='completed' and set(server.batches)=={batch}
    assert journal.get(batch,original.intent.project,original.intent.issuer).intent==original.intent
    assert 'issuer_busy' in [e['reason'] for e in journal.history(batch,original.intent.project,original.intent.issuer)]
    dispatched=[kw['body'] for method,url,kw in server.calls if method=='POST' and url.endswith('/batches')]
    assert dispatched==[{'batch_id':batch,'request':original.intent.request}]*2


@pytest.mark.parametrize('remote_state',['reserved','completed'])
def test_replay_review_reconciles_existing_remote_instead_of_reserving(tmp_path,remote_state):
    from test_registry_client import TIME

    c,jobs,server=ui_controller(tmp_path)
    row=reject_reservation(c,jobs,server,tmp_path)
    batch=row.intent.batch_id
    server.failure=None
    c.recover(batch,confirmed=True)
    jobs.run();c.poll()
    assert c.stage=='reservation_replay_available'
    c.client.reserve_batch(batch,row.intent.request)  # Simulate a concurrent computer.
    remote=server.batches[batch]
    if remote_state=='completed':
        remote['state']='completed'
        for item in remote['items']:
            item.update(code_state='issued',issued_at=TIME)
    c.recover(batch,action='replay_reservation',confirmed=True,output_directory=str(tmp_path/'output'))
    jobs.run();c.poll()
    assert c.stage==('completed' if remote_state=='reserved' else 'completed_observed')
    assert sum(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)==2
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==(remote_state=='reserved')


@pytest.mark.parametrize('restriction',['malformed_missing','timeout','forbidden','recovery','generation','session'])
def test_rejected_operation_replay_fails_closed_without_authoritative_missing_status(tmp_path,monkeypatch,restriction):
    from registryTransport import RegistryError,Response
    from test_registry_client import ID,OTHER

    c,jobs,server=ui_controller(tmp_path)
    row=reject_reservation(c,jobs,server,tmp_path)
    batch=row.intent.batch_id
    server.failure=None
    c.recover(batch,confirmed=True);jobs.run();c.poll()
    request=server.request
    if restriction=='generation':
        server.context['registry_generation']=OTHER
        c.client.get_context();c.poll()

    def restricted_status(method,url,**kwargs):
        if method=='GET' and url.endswith('/'+batch):
            if restriction=='malformed_missing':
                return Response(404,{'error':{'code':'BATCH_NOT_FOUND'},'request_id':'invalid'})
            if restriction=='timeout':
                raise RegistryError('timeout')
            if restriction=='forbidden':
                return Response(403,{'error':{'code':'FORBIDDEN'},'request_id':ID})
            if restriction=='recovery':
                return Response(503,{'error':{'code':'RECOVERY_REQUIRED'},'request_id':ID})
            if restriction=='session':
                c.auth.sign_in('issuer@example.test','synthetic')
        return request(method,url,**kwargs)
    monkeypatch.setattr(server,'request',restricted_status)
    assert c.recover(batch,action='replay_reservation',confirmed=True,output_directory=str(tmp_path/'output'))
    jobs.run();c.poll()
    assert not server.batches and c.stage!='reservation_replay_available'
    assert sum(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)==1


@pytest.mark.parametrize('code,word',[('REGISTRY_MAINTENANCE','maintenance'),('RECOVERY_REQUIRED','recovery'),('FORBIDDEN','authorized')])
def test_explicit_context_refresh_keeps_specific_unavailability_feedback(tmp_path,code,word):
    from registryTransport import Response
    from test_registry_client import ID
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path);request=server.request
    def unavailable(method,url,**kwargs):
        if url.endswith('/context'):return Response(403 if code=='FORBIDDEN' else 503,{'error':{'code':code},'request_id':ID})
        return request(method,url,**kwargs)
    server.request=unavailable
    assert c.revalidate();c.poll()  # Poll while auth/context worker remains pending.
    assert c.busy
    jobs.run();c.poll()
    assert not c.authorized and not c.can_issue and word in c.status.lower()


def test_connected_window_offline_startup_does_not_construct_services():
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow
    from officialController import OfficialController
    def forbidden(*args):pytest.fail('offline startup attempted service construction')
    root=tk.Tk();root.withdraw()
    c=OfficialController(factory=forbidden,workspace_factory=forbidden)
    window=OfficialIssuanceWindow(root,controller=c);window.window.withdraw()
    root.update_idletasks()
    assert str(window.issue_button.cget('state'))=='disabled'
    assert str(window._controls['Eligibility for CSV'].cget('state'))=='readonly'
    assert window.password.get()==''
    window.close();root.destroy()


def test_official_tabs_share_state_and_navigation_never_dispatches(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    window.window.withdraw()
    tabs = window.notebook.tabs()
    assert [window.notebook.tab(tab, 'text') for tab in tabs] == [
        'Issue certificates', 'Regenerate', 'Issuance history', 'Distribution', 'Advanced recovery']
    assert window.controller is c
    assert {menu.master for menu in window.batch_menus} == {
        window._regions[key] for key in ('history', 'distribution', 'recovery')}
    assert all(str(menu.cget('textvariable')) == str(window.batch) for menu in window.batch_menus)
    assert window.format_menu.master is window._regions['issue']
    assert window.regen_format.master is window._regions['regenerate']
    assert str(window.regen_format.cget('textvariable')) == str(window.format_menu.cget('textvariable'))
    assert window._controls['Existing public codes (comma separated; explicit regeneration)'].master is window._regions['regenerate']
    assert window.issue_button.cget('style') != window.abandon_button.cget('style')
    for region in ('issue', 'regenerate', 'history', 'distribution', 'recovery'):
        canvas = window.pages[region].master
        assert str(canvas.cget('takefocus')) == '1'
        assert window.window.bind('<Prior>') and window.window.bind('<Next>')
    def descendants(parent):
        for child in parent.winfo_children():
            yield child
            yield from descendants(child)
    def button_labels(region):
        return {child.cget('text') for child in descendants(window.pages[region])
                if child.winfo_class() == 'TButton'}
    assert {'Choose output directory', 'Review certificates'} <= button_labels('issue')
    assert any(child.cget('text') == 'Choose official CSV' for child in window._csv_fields.winfo_children()
               if child.winfo_class() == 'TButton')
    assert {'Validate regeneration', 'Review and regenerate certificates'} <= button_labels('regenerate')
    assert {'Retry confirmed publication only', 'Export CSV',
            'List authorized completed batches (first page)', 'Next completed-batch page'} <= button_labels('history')
    assert {'Connect Gmail account', 'Connect Drive account', 'Preview official Gmail delivery',
            'Preview private official Drive upload', 'Confirm reviewed delivery plan'} <= button_labels('distribution')
    assert {'Discover local operations and remote reservations', 'Resume / reconcile original batch',
            'Continue prepared reservation (explicit dispatch)', 'Replay missing reservation',
            'Replay commit — original immutable manifest', 'Check safe abandonment eligibility',
            'Abandon reviewed eligible reservation'} <= button_labels('recovery')
    window.batch.set('synthetic-batch')
    original_auth = c.auth
    original_prepared = c.prepared
    for tab in tabs:
        window.notebook.select(tab)
        root.update_idletasks()
        assert window._batch() == 'synthetic-batch'
        assert c.auth is original_auth and c.prepared is original_prepared
    assert not server.batches and not c.busy
    assert str(window.regenerate_prepare_button.cget('state')) == 'normal'
    c.busy = True
    window._render()
    for tab in tabs:
        window.notebook.select(tab)
        assert str(window.regenerate_prepare_button.cget('state')) == 'disabled'
        assert str(window.issue_button.cget('state')) == 'disabled'
        assert all(str(button.cget('state')) == 'disabled' for button in window._action_buttons)
    c.busy = False
    c.sign_out(); window._render()
    assert str(window.regenerate_prepare_button.cget('state')) == 'disabled'
    assert str(window.issue_button.cget('state')) == 'disabled'
    window.close(); root.destroy()


def test_sidebar_navigation_shares_the_authorized_controller_without_dispatch(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    try:
        assert set(window.navigation_buttons) == {
            'Overview', 'Generate', 'Regenerate', 'Issuance history',
            'Distribution', 'Advanced recovery', 'Settings'}
        window.batch.set('synthetic-batch')
        for button in window.navigation_buttons.values():
            button.invoke()
            assert window.controller is c
            assert window.batch.get() == 'synthetic-batch'
            assert not c.busy and not server.batches
    finally:
        window.close(); root.destroy()


def test_settings_places_session_controls_in_settings_panel(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow
    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    try:
        window.navigation_buttons['Settings'].invoke()
        labels = {w.cget('text') for w in window.settings_card.winfo_children() if w.winfo_class() == 'TButton'}
        assert {'Refresh session', 'Revalidate context', 'Connection details', 'Sign out locally'} <= labels
        assert not window._account_actions.winfo_manager()
        assert window.account_details.get().startswith('User ID: ')
        c.busy = True
        window._render()
        assert all(str(w.cget('state')) == 'disabled' for w in window.settings_session_buttons)
    finally:
        c.busy = False
        window.close(); root.destroy()


def test_authorized_workspace_does_not_display_stale_signed_out_stage(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow

    c, jobs, server = ui_controller(tmp_path)
    c.stage = 'signed_out'
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    try:
        assert c.authorized
        assert 'signed_out' not in window.preparation_status.get()
    finally:
        window.close(); root.destroy()


def test_return_to_chooser_waits_for_busy_close_confirmation(tmp_path, monkeypatch):
    import tkinter as tk
    import officialUI

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = officialUI.OfficialIssuanceWindow(root, controller=c)
    called = []
    window.on_closing = lambda: called.append('return')
    c.busy = True
    monkeypatch.setattr(officialUI.messagebox, 'askyesno', lambda *args, **kwargs: False)
    window.close()
    assert not called and not c.closed
    monkeypatch.setattr(officialUI.messagebox, 'askyesno', lambda *args, **kwargs: True)
    window.close()
    assert called == ['return'] and c.closed
    root.destroy()


def test_generation_form_validates_visible_inputs_before_review(tmp_path, monkeypatch):
    import tkinter as tk
    import officialUI

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk()
    root.withdraw()
    try:
        window = officialUI.OfficialIssuanceWindow(root, controller=c)
        window.window.withdraw()
        window._open_workspace(0)
        toggle = next(widget for widget in window._regions['issue'].winfo_children()
                      if widget.winfo_class() == 'TButton' and widget.cget('text').endswith('Additional options'))
        assert window._single_fields.winfo_manager() == 'grid'
        assert not window._csv_fields.winfo_manager()
        assert not window._additional_fields.winfo_manager()
        toggle.invoke()
        assert window._additional_fields.winfo_manager() == 'grid'
        assert not window._eligibility_fields.winfo_manager()
        window.display_title.set('Synthetic workshop')
        window.display_date.set('02/03/2026')
        toggle.invoke()
        assert not window._additional_fields.winfo_manager()
        assert window.display_title.get() == 'Synthetic workshop'
        assert window.display_date.get() == '02/03/2026'

        prompts = []
        monkeypatch.setattr(officialUI.messagebox, 'askyesno',
                            lambda title, message, **kwargs: prompts.append(message) or False)
        window.name.set('Synthetic Participant')
        window.participant_email.set('single@example.test')
        window.csv_path.set(str(tmp_path / 'nonexistent.csv'))
        window.output_directory.set(str(tmp_path / 'out'))
        window.issue_button.invoke()
        assert c.busy and not prompts
        assert str(window.issue_button.cget('state')) == 'disabled'
        window.issue_button.invoke()
        assert len(jobs.jobs) == 1
        jobs.run(); c.poll(); window._render()
        assert c.can_issue and not prompts and not server.batches

        window.source.set('CSV batch')
        assert c.prepared is None
        assert not window._single_fields.winfo_manager()
        assert window._csv_fields.winfo_manager() == 'grid'
        toggle.invoke()
        assert window._eligibility_fields.winfo_manager() == 'grid'
        window.eligibility.set('All registrants')
        toggle.invoke()
        assert window.eligibility.get() == 'All registrants'
        window.participant_email.set('invalid hidden email')
        csv = tmp_path / 'recipients.csv'
        csv.write_text('First Name,Last Name,Email\nSynthetic,CSV,csv@example.test\n', encoding='utf-8')
        window.csv_path.set(str(csv))
        window.issue_button.invoke()
        jobs.run(); c.poll(); window._render()
        assert c.can_issue and not prompts and not server.batches
        window.issue_button.invoke()
        assert len(prompts) == 1
        assert 'CSV eligibility: All registrants' in prompts[0]
        assert 'Display title: Synthetic workshop' in prompts[0]
        assert f'Display date: {c.prepared.display_date}' in prompts[0]
        assert 'Certificate type: participation' in prompts[0]
        assert not server.batches and not jobs.jobs
        window.display_title.set('Changed title')
        assert c.prepared is None
        window._sign_out()
        window.issue_button.invoke()
        assert not jobs.jobs and len(prompts) == 1
    finally:
        root.destroy()


def test_official_home_navigation_and_authorization_views(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    root.update()
    assert window.home.winfo_manager() == 'pack'
    assert not window.notebook.winfo_manager()
    assert not any(menu.winfo_viewable() for menu in window.batch_menus)
    assert window.password.get() == ''
    assert window._controls['Issuer password'].cget('show') == '*'
    initial_ticket = c._ticket
    for index in range(5):
        window._open_workspace(index)
        assert window.notebook.winfo_manager() == 'pack'
        assert window.notebook.index('current') == index
        selected = str(window.notebook.select()) + '.'
        assert sum(str(menu).startswith(selected) for menu in window.batch_menus) == int(index in (2, 3, 4))
        window._back_home()
        assert window.home.winfo_manager() == 'pack'
        assert not window.notebook.winfo_manager()
    assert c._ticket == initial_ticket and not server.batches
    window._open_workspace(3)  # Distribution remains directly accessible.
    c.busy = True; window._render()
    assert window.notebook.winfo_manager() == 'pack'
    assert all(str(button.cget('state')) == 'disabled' for button in window._action_buttons)
    window._back_home()
    window._open_workspace(0)
    assert window.home.winfo_manager() == 'pack'
    c.busy = False
    c.client.invalidate_context(); window._render()
    assert c.authenticated and not c.authorized
    assert not window.home.winfo_manager() and not window.notebook.winfo_manager()
    assert 'not authorized' in window.status.get()
    assert window.context_button.winfo_manager() == 'pack'
    window._sign_out()
    assert not c.authenticated
    assert window.login_button.winfo_manager() == 'pack'
    assert window._controls['Issuer email'].winfo_manager() == 'grid'
    assert not window.notebook.winfo_manager()
    window.close(); root.destroy()


def test_expired_official_session_returns_to_sign_in(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow

    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    window.window.withdraw()
    window._open_workspace(0)
    c.auth.clear_session()
    c.poll(); window._render()
    assert not c.authenticated
    assert not window.home.winfo_manager() and not window.notebook.winfo_manager()
    assert window.login_button.winfo_manager() == 'pack'
    assert not server.batches
    window.close(); root.destroy()


def test_official_sign_in_shows_home_only_after_authorization():
    import tkinter as tk
    from officialController import OfficialController
    from officialUI import OfficialIssuanceWindow
    from registryTransport import Response
    from test_registry_auth import tokens
    from test_registry_client import context, ok
    from test_registry_ui import factory

    jobs = Jobs()
    c = OfficialController(factory=factory(Response(200, tokens()), ok(context())), launch=jobs)
    root = tk.Tk(); root.withdraw()
    window = OfficialIssuanceWindow(root, controller=c)
    window.window.withdraw()
    assert window.login_button.winfo_manager() == 'pack'
    assert not window.home.winfo_manager() and not window.notebook.winfo_manager()
    assert window.sign_in_view.winfo_manager() == 'pack'
    assert not window._shared_form.winfo_manager()
    assert window.sign_in_logo.width() > 0
    assert window.login_button.pack_info()['fill'] == 'x'
    assert window.sign_in_status.get() == 'You’re signed out.'
    compact_size = window.window.minsize()
    c.status = 'Registry maintenance: contact the administrator.'
    window._render()
    assert window.sign_in_status.get() == c.status
    window.email.set('issuer@example.test')
    window.password.set('synthetic')
    window._sign_in()
    assert window.password.get() == '' and c.busy
    assert not window.home.winfo_manager()
    jobs.run()
    assert not window.home.winfo_manager()  # Worker completion alone cannot update Tk.
    c.poll(); window._render()
    assert c.authenticated and c.authorized
    assert window.home.winfo_manager() == 'pack'
    assert not window.notebook.winfo_manager()
    assert not window.sign_in_view.winfo_manager()
    assert window.window.minsize()[0] > compact_size[0] or window.window.minsize()[1] > compact_size[1]
    window._sign_out()
    assert window.sign_in_view.winfo_manager() == 'pack'
    assert window.window.minsize() == compact_size
    window.close(); root.destroy()


def test_close_during_dispatched_commit_preserves_recoverable_state(tmp_path):
    from threading import Event
    from distributionJournal import DistributionJournal
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    workspace=c._workspace;identity=(c.auth.config.project_url,c.auth.lease().user_id)
    entered,release=Event(),Event();request=server.request
    def pause(method,url,**kwargs):
        if url.endswith('/commit'):entered.set();assert release.wait(10)
        return request(method,url,**kwargs)
    server.request=pause;c.generate(confirmed=True)
    with ThreadPoolExecutor() as pool:
        running=pool.submit(jobs.run);assert entered.wait(10)
        batch=next(iter(server.batches));c.close();release.set();running.result()
    c.poll()
    issue=workspace.journal.get_issue(batch,*identity)
    assert issue.state in ('commit_uncertain','confirmation_blocked','commit_dispatching')
    assert server.batches[batch]['state']=='completed' and c.closed and c.last_result is None


def test_manual_reexport_ui_uses_fresh_status_without_local_batch(tmp_path):
    from distributionJournal import DistributionJournal
    from officialController import OfficialWorkspace
    from officialStaging import ArtifactStaging
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    # New local journal represents a separate installation; only server history exists.
    fresh=DistributionJournal(tmp_path/'fresh.sqlite3')
    c._workspace=OfficialWorkspace(c.auth,c.client,journal=fresh,staging=ArtifactStaging(tmp_path/'freshstage'))
    c.list_completed();jobs.run();c.poll()
    assert c.page['batches'][0]['id']==batch
    c.retry_export(batch,str(tmp_path/'manual'));jobs.run();c.poll()
    assert c.stage=='csv_export_complete' and sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_maintenance_during_operation_reports_maintenance_without_stale_data(tmp_path):
    from registryTransport import Response
    from test_registry_client import ID
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path);request=server.request
    def maintenance(method,url,**kwargs):
        if method=='POST' and url.endswith('/batches'):return Response(503,{'error':{'code':'REGISTRY_MAINTENANCE'},'request_id':ID})
        return request(method,url,**kwargs)
    server.request=maintenance;c.generate(confirmed=True);jobs.run();c.poll()
    assert not c.authorized and not c.can_issue
    assert 'maintenance' in c.status.lower()


@pytest.mark.parametrize('channel',['gmail','drive'])
def test_ui_end_to_end_distribution_uses_published_inventory_only(tmp_path,channel):
    from test_official_google_delivery import Gmail,Drive
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    adapter=Gmail() if channel=='gmail' else Drive();c._google_factory=lambda kind:adapter
    assert c.connect_google(channel);jobs.run();c.poll()
    assert c.google[channel][1]==adapter.identity()
    c.preview_delivery(channel,batch,subject='Synthetic subject',body='Synthetic body',folder='private-folder')
    jobs.run();c.poll()
    assert c.delivery_plan.batch_id==batch and not c.deliver(confirmed=False)
    c.deliver(confirmed=True);jobs.run();c.poll()
    assert c.stage=='delivery_results' and c.last_result.succeeded==(1 if channel=='gmail' else 2)
    if channel=='gmail':assert adapter.calls[0][0]=='a@example.com' and adapter.calls[0][2].endswith('.pdf')
    else:assert set(adapter.creates)=={'GDG-2026-0000.jpg','GDG-2026-0000.pdf'}
    c.retry_export(batch,str(tmp_path/'export-again'));jobs.run();c.poll()
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1 and len(server.batches)==1


def test_drive_ui_reports_created_with_privacy_unverified_and_stops_remaining_uploads(tmp_path):
    from officialDistribution import DistributionError
    from test_official_google_delivery import Drive

    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    class ChangedVisibility(Drive):
        def private_destination(self,folder):
            if self.creates:raise DistributionError('private_destination_required')
            return super().private_destination(folder)
    adapter=ChangedVisibility()
    c._google_factory=lambda channel:adapter
    c.connect_google('drive');jobs.run();c.poll()
    c.preview_delivery('drive',batch,folder='private-folder');jobs.run();c.poll()
    c.deliver(confirmed=True);jobs.run();c.poll()
    assert c.stage=='delivery_results'
    assert (c.last_result.created_unverified,c.last_result.blocked,c.last_result.rejected)==(1,1,0)
    assert '1 created with verification pending' in c.status and '0 succeeded' in c.status
    assert len(adapter.creates)==1 and server.batches[batch]['state']=='completed'


def test_completed_batch_pagination_uses_server_offsets(tmp_path):
    from copy import deepcopy
    from test_registry_client import ID,TIME,GEN,ok
    from uuid import uuid4
    c,jobs,server=ui_controller(tmp_path);request=server.request
    rows=[{'id':str(uuid4()),'event_id':ID,'issuer_id':c.auth.lease().user_id,'state':'completed','created_at':TIME,
        'review_after':TIME,'confirmed_at':TIME,'registry_generation':GEN,'stale':False} for _ in range(26)]
    def pages(method,url,**kwargs):
        if '/batches?' in url:
            return ok({'batches':deepcopy(rows[25:] if 'offset=25' in url else rows[:25]),'next_offset':None if 'offset=25' in url else 25})
        return request(method,url,**kwargs)
    server.request=pages
    c.list_completed();jobs.run();c.poll()
    assert len(c.page['batches'])==25 and c.page['next_offset']==25
    c.list_completed(offset=c.page['next_offset']);jobs.run();c.poll()
    assert c.page['batches'][0]['id']==rows[-1]['id'] and c.page['next_offset'] is None


def test_unknown_remote_reservation_is_reported_without_inventing_local_intent(tmp_path):
    from test_registry_client import ID,GEN,OTHER
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    before=c._workspace.journal.unfinished(c.auth.config.project_url,c.auth.lease().user_id)
    server.batches[OTHER]={'_event':ID,'state':'reserved','registry_generation':GEN}
    c.discover();jobs.run();c.poll()
    remote=next(op for op in c.operations if op['batch_id']==OTHER)
    assert remote['local'] is False and 'unavailable' in remote['stage']
    c.recover(OTHER,confirmed=True,output_directory=str(tmp_path/'out'));jobs.run();c.poll()
    assert c._workspace.journal.unfinished(c.auth.config.project_url,c.auth.lease().user_id)==before
    assert not any(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)


def test_unauthorized_or_missing_config_cannot_issue_or_create_journal(tmp_path):
    from officialController import OfficialController
    from registryTransport import RegistryError
    def missing():raise RegistryError('configuration')
    def forbidden(*args):pytest.fail('unauthorized workspace constructed')
    jobs=Jobs();c=OfficialController(factory=missing,launch=jobs,workspace_factory=forbidden)
    assert not c.sign_in('synthetic@example.com','synthetic')
    assert not c.generate(confirmed=True) and 'configuration' in c.status.lower()


def test_ui_does_not_dispatch_prepared_intent_with_unsupported_historical_assets(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    identity=(c.auth.config.project_url,c.auth.lease().user_id)
    old=c._workspace.journal.unfinished(*identity)[0]  # schema-1 intent, baseline-only profile
    assert old.intent.assets['version']==1
    c.recover(old.intent.batch_id,action='continue',confirmed=True,output_directory=str(tmp_path/'out'))
    jobs.run();c.poll()
    assert not server.batches
    assert c._workspace.journal.get(old.intent.batch_id,*identity).state=='prepared'


def test_explicit_commit_replay_timeout_keeps_confirmation_uncertain_in_ui(tmp_path):
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path)
    server.commit_failure='timeout_before';c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    assert c.stage=='confirmation_uncertain'
    c.recover(batch,action='replay_commit',confirmed=True);jobs.run();c.poll()
    assert c.stage=='confirmation_uncertain' and c.batch_id==batch
    assert len(server.batches)==1 and sum(url.endswith('/commit') for _,url,_ in server.calls)==2

def test_gmail_editor_and_prepared_preview_preserve_text_and_associations(tmp_path, monkeypatch):
    import tkinter as tk
    from officialDelivery import DeliveryPlan
    from officialUI import OfficialIssuanceWindow
    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk()
    root.withdraw()
    try:
        window = OfficialIssuanceWindow(root, controller=c)
        window._open_workspace(3)
        body = '  Hello,\n\nThank you.  \n' * 12
        window.mail_editor.delete('1.0', 'end')
        window.mail_editor.insert('1.0', body)
        assert window.mail_editor.cget('wrap') == 'word' and window.mail_editor.cget('height') == 10
        root.update_idletasks()
        canvas = window.pages['distribution'].master
        page_before = canvas.yview()
        editor_before = window.mail_editor.yview()
        window.mail_editor.event_generate('<MouseWheel>', delta=-120)
        assert window.mail_editor.yview()[0] > editor_before[0]
        assert canvas.yview() == page_before
        window.batch.set('batch')
        received = {}
        monkeypatch.setattr(c, 'preview_delivery', lambda channel, batch, **kwargs: received.update(kwargs))
        window._preview('gmail')
        assert received['body'] == body
        plan = DeliveryPlan('batch','sender@example.test','gmail','gmail','preferred',
                            ('participant@example.test',),('certificate.pdf',),'fingerprint',
                            received['subject'],received['body'])
        c.delivery_plan = plan
        window._render()
        assert window.preview_message.get('1.0','end-1c') == body
        assert 'participant@example.test <- certificate.pdf' in window.review_text.get('1.0','end-1c')
        window._open_settings()
        window._open_workspace(3)
        assert window.mail_editor.get('1.0','end-1c') == body
        window._sign_out()
        assert not window._email_preview.winfo_exists()
        assert not jobs.jobs and not server.batches
    finally:
        root.destroy()

def test_gmail_edits_invalidate_displayed_and_pending_reviews(tmp_path, monkeypatch):
    import tkinter as tk
    import officialController
    import officialUI
    from officialDelivery import DeliveryPlan

    c, jobs, _ = ui_controller(tmp_path)
    adapter = MagicMock()
    adapter.identity.return_value = 'sender@example.test'
    c.google['gmail'] = (adapter, adapter.identity())
    c._google_factory = lambda channel: adapter
    send = MagicMock()

    class Gmail:
        def __init__(self, gate, connected):
            pass

        def preview(self, batch, subject, body, *, selection):
            return DeliveryPlan(batch, adapter.identity(), 'gmail', 'gmail', selection,
                                ('participant@example.test',), ('certificate.pdf',),
                                'fingerprint', subject, body)

    Gmail.send = send
    monkeypatch.setattr(officialController, 'OfficialGmail', Gmail)
    monkeypatch.setattr(officialUI.messagebox, 'askyesno', lambda *args, **kwargs: False)
    root = tk.Tk()
    root.withdraw()
    try:
        window = officialUI.OfficialIssuanceWindow(root, controller=c)
        window._open_workspace(3)
        confirm = window.delivery_confirm_button
        window.batch.set('batch')
        editor = window.mail_editor
        editor.replace('1.0', 'end-1c', 'Hello,\n\nOriginal text.\n')
        root.update()

        def finish():
            jobs.run()
            c.poll()
            window._render()
            root.update()

        def preview():
            window._preview('gmail')
            finish()
            assert window._email_preview.winfo_exists()
            assert confirm.instate(['!disabled'])

        preview()
        old_preview = window._email_preview
        editor.insert('end-1c', 'Edited live.\n')
        root.update()
        assert c.delivery_plan is None
        assert not old_preview.winfo_exists()
        assert confirm.instate(['disabled'])
        assert 'fresh' in window.status.get().lower()
        window._deliver()
        assert not jobs.jobs

        preview()
        assert window.preview_message.get('1.0', 'end-1c') == 'Hello,\n\nOriginal text.\nEdited live.\n'
        window._deliver()
        assert not jobs.jobs

        window.subject.set('Updated subject')
        assert c.delivery_plan is None
        assert not window._email_preview.winfo_exists()
        window._preview('gmail')
        window.batch.set('another-batch')
        window.batch.set('batch')
        finish()
        assert c.delivery_plan is None
        assert confirm.instate(['disabled'])
        window.batch.set('another-batch')
        preview()
        assert c.delivery_plan.batch_id == 'another-batch'

        adapter.identity.return_value = 'other@example.test'
        assert c.connect_google('gmail')
        finish()
        assert c.delivery_plan is None
        assert not window._email_preview.winfo_exists()

        preview()
        # Exercise Tk's paste binding with a synthetic selection scoped to this interpreter.
        root.tk.call('rename', '::tk::GetSelection', '::tk::OriginalGetSelection')
        root.tk.call('proc', '::tk::GetSelection', 'args', 'return {Pasted\nline}')
        editor.mark_set('insert', 'end-1c')
        editor.event_generate('<<Paste>>')
        root.update()
        assert editor.get('1.0', 'end-1c').endswith('Pasted\nline')
        assert c.delivery_plan is None and confirm.instate(['disabled'])
        preview()
        editor.delete('1.0', '2.0')
        root.update()
        assert c.delivery_plan is None and not window._email_preview.winfo_exists()

        window.folder.set('private-folder')
        drive = DeliveryPlan('another-batch', 'drive@example.test', 'drive', 'private-folder',
                             'all', (), ('certificate.pdf',), 'drive-fingerprint')
        c.delivery_plan = drive
        window._render()
        window.subject.set('Gmail edit')
        assert c.delivery_plan is drive
        window.folder.set('different-folder')
        assert c.delivery_plan is None and confirm.instate(['disabled'])
        send.assert_not_called()
        window.close()
    finally:
        root.destroy()


def test_official_workflow_keyboard_navigation_keeps_review_in_sync(isolated_operational_storage, monkeypatch):
    from test_mode_chooser import run_tk_script

    monkeypatch.chdir(isolated_operational_storage.parent)
    run_tk_script("""
        import tkinter as tk

        from officialUI import OfficialIssuanceWindow
        from test_official_ui import ui_controller

        assert legacyFilesystem.native_data_root() == synthetic
        assert legacyFilesystem.native_home() == synthetic.parent / 'synthetic-home'
        controller, jobs, server = ui_controller(synthetic.parent)
        root = tk.Tk()
        root.withdraw()
        window = OfficialIssuanceWindow(root, controller=controller)
        generate = window.navigation_buttons['Generate']
        regenerate = window.navigation_buttons['Regenerate']
        overview = window.navigation_buttons['Overview']

        def press(widget, event):
            widget.focus_force()
            root.update_idletasks()
            assert window.window.focus_get() is widget
            widget.event_generate(event)
            root.update_idletasks()

        def check_workflow(index, name, page):
            assert window.notebook.index('current') == index
            assert window.pages[page].winfo_viewable()
            assert sum(bool(panel.winfo_viewable()) for panel in window.pages.values()) == 1
            assert window.header_title.cget('text') == name
            assert window.navigation_buttons[name].cget('style') == 'NavActive.TButton'

        try:
            root.update()
            press(generate, '<KeyPress-space>')
            check_workflow(0, 'Generate', 'issue')
            window.name.set('Synthetic participant')
            window.participant_email.set('participant@example.test')
            window.output_directory.set(str(synthetic.parent / 'output'))
            window.issue_button.invoke()
            jobs.run()
            controller.poll()
            window._render()
            assert controller.can_issue
            prepared = controller.prepared

            for key in ('<Control-Tab>', '<Control-Shift-Tab>', '<Left>', '<Right>'):
                press(window.notebook, key)
                assert window.notebook.index('current') == 0, f'{key} bypassed sidebar navigation'
                check_workflow(0, 'Generate', 'issue')
                assert controller.prepared is prepared

            press(generate, '<Tab>')
            assert window.window.focus_get() is regenerate
            press(window.event_menu, '<Tab>')
            assert window.window.focus_get() is window.source_menu
            focusable = []
            current = generate
            while current not in focusable:
                focusable.append(current)
                current = current.tk_focusNext()
            assert window.notebook not in focusable
            assert generate in focusable and window.source_menu in focusable

            press(regenerate, '<KeyPress-space>')
            check_workflow(1, 'Regenerate', 'regenerate')
            assert controller.prepared is None and not controller.can_issue
            press(generate, '<KeyPress-space>')
            window.issue_button.invoke()
            assert controller.busy and len(jobs.jobs) == 1
            press(regenerate, '<KeyPress-space>')
            check_workflow(0, 'Generate', 'issue')
            press(overview, '<KeyPress-space>')
            assert window.home.winfo_viewable() and not window.notebook.winfo_viewable()
            assert window.header_title.cget('text') == 'Overview'
            assert overview.cget('style') == 'NavActive.TButton'
            jobs.run()
            controller.poll()
            window._render()
            assert controller.prepared is None and not controller.can_issue
            press(generate, '<KeyPress-space>')
            check_workflow(0, 'Generate', 'issue')
            assert controller.prepared is None
            assert not any(method == 'POST' and url.endswith(('/batches', '/commit'))
                           for method, url, _ in server.calls)
            assert not server.batches and not jobs.jobs
        finally:
            root.destroy()
    """, isolated_operational_storage)


def test_official_narrow_window_scrolls_page_with_stationary_navigation(tmp_path):
    import tkinter as tk
    from officialUI import OfficialIssuanceWindow
    c, jobs, server = ui_controller(tmp_path)
    root = tk.Tk()
    root.withdraw()
    try:
        window = OfficialIssuanceWindow(root, controller=c)
        window._open_workspace(4)
        window.window.minsize(1, 1)
        window.window.geometry('560x420')
        root.update()
        canvas = window.pages['recovery'].master
        assert canvas.xview()[1] < 1 and canvas.yview()[1] < 1
        rail_x = window.sidebar.winfo_rootx()
        header_y = window.account_header.winfo_rooty()
        canvas.xview_moveto(1)
        canvas.yview_moveto(1)
        root.update()
        assert canvas.xview()[0] > 0 and canvas.yview()[0] > 0
        assert window.sidebar.winfo_rootx() == rail_x
        assert window.account_header.winfo_rooty() == header_y
        assert not jobs.jobs and not server.batches
    finally:
        root.destroy()
