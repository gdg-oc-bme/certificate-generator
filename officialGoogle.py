"""Thin injected Google API adapters; no authentication or credential persistence."""
import base64
from email.message import EmailMessage
import re
from types import SimpleNamespace
from officialDistribution import DistributionError


class GoogleFailure(DistributionError):
    def __init__(self,status=None):
        self.resp=SimpleNamespace(status=status)
        super().__init__('google_request_rejected' if status in (400,401,403,404) else 'google_outcome_unknown')


def _execute(request):
    try:return request.execute(num_retries=0)
    except Exception as error:
        status=getattr(getattr(error,'resp',None),'status',None)
        failure=GoogleFailure(status if type(status) is int and 100<=status<=599 else None)
    # Raise outside the handler: neither cause nor context retains sensitive
    # Google responses/request URLs. No request/body/header logging is performed.
    raise failure


class GmailAdapter:
    def __init__(self,service):self.service=service
    def identity(self):
        result=_execute(self.service.users().getProfile(userId='me'))
        email=result.get('emailAddress')
        if not isinstance(email,str) or not email.strip():raise DistributionError('google_identity_required')
        return email
    def send(self,email,subject,body,artifact):
        message=EmailMessage();message['To']=email;message['Subject']=subject
        message.set_content(body)
        message.add_attachment(artifact.read(),maintype='application' if artifact.format=='pdf' else 'image',
            subtype='pdf' if artifact.format=='pdf' else 'jpeg',filename=artifact.filename)
        response=_execute(self.service.users().messages().send(userId='me',body={
            'raw':base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')}))
        return response.get('id')


def _id(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]{1,256}',value):raise DistributionError('invalid_drive_identity')
    return value


class DriveAdapter:
    def __init__(self,service):self.service=service
    def identity(self):
        value=_execute(self.service.about().get(fields='user(emailAddress,permissionId)')).get('user',{})
        email=value.get('emailAddress')
        if not isinstance(email,str) or not email.strip():raise DistributionError('google_identity_required')
        return email
    def _get(self,id):
        return _execute(self.service.files().get(fileId=_id(id),fields=
            'id,name,mimeType,parents,driveId,trashed,shared,owners(emailAddress,me),capabilities(canAddChildren),size,md5Checksum,sha256Checksum,appProperties'))
    def _private(self,value,email):
        if value.get('trashed') is not False or value.get('shared') is not False or value.get('driveId'):
            raise DistributionError('private_destination_required')
        owners=value.get('owners')
        if not isinstance(owners,list) or len(owners)!=1 or owners[0].get('emailAddress','').lower()!=email.lower() or owners[0].get('me') is not True:
            raise DistributionError('private_destination_required')
        token=None;found=False
        for _ in range(32):
            result=_execute(self.service.permissions().list(fileId=_id(value['id']),pageSize=100,
                fields='nextPageToken,permissions(id,type,role,emailAddress,deleted,permissionDetails(inherited))',
                **({'pageToken':token} if token else {})))
            permissions=result.get('permissions')
            if not isinstance(permissions,list):raise DistributionError('private_destination_required')
            for permission in permissions:
                if (permission.get('type')!='user' or permission.get('role')!='owner' or
                    permission.get('emailAddress','').lower()!=email.lower() or permission.get('deleted') is True):
                    raise DistributionError('private_destination_required')
                found=True
            token=result.get('nextPageToken')
            if not token:break
        else:raise DistributionError('visibility_unavailable')
        if not found:raise DistributionError('visibility_unavailable')
    def private_destination(self,folder):
        email=self.identity();current=_id(folder);seen=set();destination=None
        root_id=_id(_execute(self.service.files().get(fileId='root',fields='id')).get('id'))
        for _ in range(32):
            if current in seen:raise DistributionError('visibility_unavailable')
            seen.add(current);value=self._get(current);self._private(value,email)
            if value.get('mimeType')!='application/vnd.google-apps.folder':raise DistributionError('drive_folder_required')
            if destination is None:
                destination=value
                if value.get('capabilities',{}).get('canAddChildren') is not True:raise DistributionError('drive_write_unavailable')
            parents=value.get('parents',[] if value.get('id')==root_id else None)
            if not isinstance(parents,list) or len(parents)>1:raise DistributionError('visibility_unavailable')
            if not parents:
                if value.get('id')!=root_id:raise DistributionError('visibility_unavailable')
                return destination
            current=_id(parents[0])
        raise DistributionError('visibility_unavailable')
    def find(self,folder,name):
        _id(folder)
        if not re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}\.(jpg|pdf)',name):raise DistributionError('invalid_artifact')
        result=_execute(self.service.files().list(q=f"'{folder}' in parents and name='{name}' and trashed=false",
            pageSize=1000,fields='nextPageToken,files(id,name,size,md5Checksum,sha256Checksum)'))
        if result.get('nextPageToken') or not isinstance(result.get('files'),list):raise DistributionError('drive_conflict')
        return result['files']
    def verify_private_file(self,file,folder):
        result=self._get(file['id']);self._private(result,self.identity())
        if result.get('parents')!=[folder]:raise DistributionError('drive_association')
        return result
    def upload(self,folder,artifact,properties):
        from googleapiclient.http import MediaIoBaseUpload
        artifact.stream.seek(0)
        media=MediaIoBaseUpload(artifact.stream,mimetype='application/pdf' if artifact.format=='pdf' else 'image/jpeg',resumable=True)
        return _execute(self.service.files().create(body={'name':artifact.filename,'parents':[_id(folder)],'appProperties':properties},
            media_body=media,fields='id,name,size,md5Checksum,sha256Checksum'))
