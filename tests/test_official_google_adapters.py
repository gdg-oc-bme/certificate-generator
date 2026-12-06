from copy import deepcopy
from types import SimpleNamespace
from email import policy
from email.parser import BytesParser
import base64
import pytest
from officialGoogle import DriveAdapter,GmailAdapter
from officialDistribution import DistributionError


class Request:
    def __init__(self,value):self.value=value
    def execute(self,**kwargs):
        assert kwargs=={'num_retries':0}
        return deepcopy(self.value)


class DriveAPI:
    def __init__(self):
        self.values={id:{'id':id,'name':id,'trashed':False,'shared':False,'owners':[{'emailAddress':'owner@example.com','me':True}],
            'mimeType':'application/vnd.google-apps.folder','capabilities':{'canAddChildren':True},
            **({'parents':['rootID']} if id=='folder' else {})} for id in ('folder','rootID')}
        self.visibility={};self.calls=[]
    def files(self):return self
    def permissions(self):return SimpleNamespace(list=self.permissions_list)
    def about(self):return SimpleNamespace(get=lambda **kw:Request({'user':{'emailAddress':'owner@example.com','permissionId':'owner'}}))
    def get(self,**kwargs):
        self.calls.append(('get',kwargs));return Request(self.values['rootID' if kwargs['fileId']=='root' else kwargs['fileId']])
    def permissions_list(self,**kwargs):
        self.calls.append(('permissions',kwargs))
        return Request(self.visibility.get(kwargs['fileId'],{'permissions':[{'type':'user','role':'owner','emailAddress':'owner@example.com'}]}))
    def list(self,**kwargs):self.calls.append(('list',kwargs));return Request({'files':[]})
    def create(self,**kwargs):self.calls.append(('create',kwargs));return Request({'id':'file'})


def test_private_drive_destination_handles_authoritative_my_drive_root_without_parents():
    api=DriveAPI()
    assert DriveAdapter(api).private_destination('folder')['id']=='folder'
    assert not any(kind=='create' for kind,_ in api.calls)


@pytest.mark.parametrize('change',['public','domain','group','inherited','shared_drive','unknown_owner','unknown_visibility','multiple_parents','cycle'])
def test_drive_visibility_policy_rejects_public_shared_or_unknown_access(change):
    api=DriveAPI()
    if change in ('public','domain','group','inherited'):
        api.visibility['rootID']={'permissions':[{'type':'anyone' if change in ('public','inherited') else change,'role':'reader','permissionDetails':[{'inherited':True}]}]}
    elif change=='shared_drive':api.values['folder']['driveId']='shared-drive'
    elif change=='unknown_owner':api.values['folder']['owners']=[]
    elif change=='unknown_visibility':api.values['folder'].pop('shared')
    elif change=='multiple_parents':api.values['folder']['parents']=['rootID','other']
    else:api.values['rootID']['parents']=['folder']
    with pytest.raises(DistributionError):DriveAdapter(api).private_destination('folder')
    assert not any(kind=='create' for kind,_ in api.calls)


def test_gmail_adapter_uses_frozen_attachment_bytes_and_exact_authoritative_recipient():
    captured={}
    class Gmail:
        def users(self):return self
        def messages(self):return self
        def getProfile(self,**kw):return Request({'emailAddress':'sender@example.com'})
        def send(self,**kwargs):captured.update(kwargs);return Request({'id':'message1'})
    data=b'synthetic attachment'
    artifact=SimpleNamespace(format='pdf',filename='GDG-2099-1234.pdf',read=lambda:data)
    adapter=GmailAdapter(Gmail())
    assert adapter.identity()=='sender@example.com'
    assert adapter.send('Authoritative.Email@example.com','Subject','Body',artifact)=='message1'
    message=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(captured['body']['raw']))
    assert message['To']=='Authoritative.Email@example.com'
    attachment=next(message.iter_attachments())
    assert attachment.get_filename()=='GDG-2099-1234.pdf' and attachment.get_payload(decode=True)==data


def test_google_adapter_exception_does_not_expose_raw_sensitive_response():
    class Sensitive(Exception):resp=SimpleNamespace(status=403)
    class FailedRequest:
        def execute(self,**kwargs):raise Sensitive('PRIVATE TOKEN recipient@example.com')
    class Gmail:
        def users(self):return self
        def getProfile(self,**kwargs):return FailedRequest()
    with pytest.raises(DistributionError) as caught:GmailAdapter(Gmail()).identity()
    assert 'PRIVATE' not in str(caught.value) and 'recipient@example.com' not in repr(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert caught.value.resp.status==403
