"""Reviewed, durable official Google delivery. Adapters perform no implicit retries."""
from dataclasses import dataclass,field
from hashlib import sha256,md5
import re
from uuid import UUID
from distributionJournal import valid_external_id
from officialStaging import batch_lock
from officialDistribution import DistributionError
from reservationIntent import canonical,digest


def hashed(value):return sha256(value.encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class DeliveryPlan:
    batch_id:str
    sender:str=field(repr=False)
    channel:str
    destination:str=field(repr=False)
    selection:str
    recipients:tuple=field(repr=False)
    filenames:tuple
    _fingerprint:str=field(repr=False)
    _subject:str=field(default='',repr=False)
    _body:str=field(default='',repr=False)


@dataclass(frozen=True)
class DeliverySummary:
    succeeded:int=0
    rejected:int=0
    uncertain:int=0
    excluded:int=0
    blocked:int=0
    created_unverified:int=0


def _fingerprint(bundle,artifacts,sender,destination,subject='',body=''):
    return digest(canonical({'identity':list(bundle._identity),'batch':bundle.batch_id,
        'rows':[dict(certificate_id=i['certificate_id'],email=i['email']) for i in bundle.items],
        'artifacts':[{k:getattr(a,k) for k in ('item_id','certificate_id','code_id','format','sha256','byte_count','filename')} for a in artifacts],
        'sender':sender,'destination':destination,'subject':subject,'body':body}))


def _identity(bundle,artifact,sender,channel,destination):
    item=next(i for i in bundle.items if i['item_id']==artifact.item_id)
    document={'project':bundle._identity[0],'issuer':bundle._identity[1],'channel':channel,
        'certificate_id':artifact.certificate_id,'code_id':artifact.code_id,'format':artifact.format,
        'recipient':hashed(item['email'].strip().lower()),'sender':hashed(sender.strip().lower()),
        'artifact':artifact.sha256,'destination':hashed(destination)}
    return item,document


def _operation(bundle,artifact,payload):
    return {'batch_id':bundle.batch_id,'item_id':artifact.item_id,'payload_sha256':payload}


def _definitive(error):
    # Gmail/Drive documented rejected HTTP requests; timeouts, 408/429/5xx and
    # unknown exceptions are ambiguous. Never persist raw Google error bodies.
    return getattr(getattr(error,'resp',None),'status',None) in (400,401,403,404)


class OfficialGmail:
    def __init__(self,eligibility,adapter):self.gate,self.adapter=eligibility,adapter
    def preview(self,batch_id,subject,body,*,selection='preferred'):
        if not isinstance(subject,str) or not subject.strip() or '\r' in subject or '\n' in subject or not isinstance(body,str) or not body.strip():
            raise DistributionError('invalid_message')
        with self.gate.verified(batch_id) as bundle:
            sender=self.adapter.identity()
            if not isinstance(sender,str) or not sender.strip():raise DistributionError('google_identity_required')
            artifacts=bundle.preferred(selection)
            if selection=='all':raise DistributionError('choose_one_attachment_format')
            return DeliveryPlan(batch_id,sender,'gmail','gmail',selection,tuple(i['email'] for i in bundle.items),
                tuple(a.filename for a in artifacts),_fingerprint(bundle,artifacts,sender,'gmail',subject,body),subject,body)

    def send(self,plan,*,confirmed=False,typed=None,reviewed=False):
        if plan.channel!='gmail' or not confirmed or (len(plan.recipients)>10 and typed!=str(len(plan.recipients))):
            raise DistributionError('confirmation_required')
        counts=dict(succeeded=0,rejected=0,uncertain=0,excluded=0,blocked=0)
        with self.gate.verified(plan.batch_id) as bundle:
            artifacts=bundle.preferred(plan.selection)
            if self.adapter.identity()!=plan.sender or _fingerprint(bundle,artifacts,plan.sender,'gmail',plan._subject,plan._body)!=plan._fingerprint:
                raise DistributionError('preview_changed')
            for artifact in artifacts:
                item,document=_identity(bundle,artifact,plan.sender,'gmail','gmail')
                key=digest(canonical(document))
                with batch_lock(self.gate.journal,str(UUID(hex=key[:32]))):
                    prior=self.gate.journal.outbound(document)
                    if prior and not reviewed:
                        counts['excluded' if prior.state=='succeeded' else 'blocked']+=1;continue
                    bundle.recheck()
                    if self.adapter.identity()!=plan.sender:raise DistributionError('google_identity_changed')
                    operation=_operation(bundle,artifact,hashed(plan._subject+'\0'+plan._body))
                    attempt=self.gate.journal.begin_outbound(document,operation,reviewed=reviewed)
                    try:
                        bundle.recheck()
                        result=self.adapter.send(item['email'],plan._subject,plan._body,artifact)
                        if not isinstance(result,str) or not result:raise DistributionError('unexpected_google_response')
                    except Exception as error:
                        state='rejected' if _definitive(error) else 'uncertain'
                        self.gate.journal.finish_outbound(attempt,state);counts[state]+=1
                        # Do not continue after issuer or Google authority changes.
                        bundle.recheck()
                        if self.adapter.identity()!=plan.sender:raise DistributionError('google_identity_changed')
                        continue
                    self.gate.journal.finish_outbound(attempt,'succeeded',result);counts['succeeded']+=1
        return DeliverySummary(**counts)


def _equivalent(remote,artifact):
    if remote.get('name')!=artifact.filename or str(remote.get('size'))!=str(artifact.byte_count):return False
    if isinstance(remote.get('sha256Checksum'),str):return remote['sha256Checksum'].lower()==artifact.sha256
    if isinstance(remote.get('md5Checksum'),str):return remote['md5Checksum'].lower()==md5(artifact.read()).hexdigest()
    return False


def _creation_evidence(remote):
    value=remote if isinstance(remote,dict) else {}
    file_id=value.get('id')
    size=value.get('size')
    if isinstance(size,str) and re.fullmatch('[0-9]{1,19}',size):size=int(size)
    report={'file_id':file_id if valid_external_id(file_id) else None,
            'byte_count':size if type(size) is int and 0<=size<10**19 else None}
    for key,length in (('sha256',64),('md5',32)):
        checksum=value.get(key+'Checksum')
        report[key]=checksum.lower() if isinstance(checksum,str) and re.fullmatch(f'[0-9a-fA-F]{{{length}}}',checksum) else None
    return canonical(report)


class OfficialDrive:
    def __init__(self,eligibility,adapter):self.gate,self.adapter=eligibility,adapter
    def preview(self,batch_id,folder,*,selection='all'):
        with self.gate.verified(batch_id) as bundle:
            sender=self.adapter.identity();self.adapter.private_destination(folder)
            artifacts=bundle.preferred(selection)
            return DeliveryPlan(batch_id,sender,'drive',folder,selection,(),tuple(a.filename for a in artifacts),
                _fingerprint(bundle,artifacts,sender,folder))

    def _verify(self,remote,artifact,folder):
        identity=remote.get('id') if isinstance(remote,dict) else None
        if not valid_external_id(identity):raise DistributionError('invalid_drive_identity')
        verified=self.adapter.verify_private_file(remote,folder)
        if verified.get('id')!=identity or not _equivalent(verified,artifact):
            raise DistributionError('remote_content_unverified')
        self.adapter.private_destination(folder)
        return identity

    def upload(self,plan,*,confirmed=False,reviewed=False):
        if plan.channel!='drive' or not confirmed:raise DistributionError('confirmation_required')
        counts=dict(succeeded=0,rejected=0,uncertain=0,excluded=0,blocked=0,created_unverified=0)
        with self.gate.verified(plan.batch_id) as bundle:
            artifacts=bundle.preferred(plan.selection)
            if self.adapter.identity()!=plan.sender or _fingerprint(bundle,artifacts,plan.sender,plan.destination)!=plan._fingerprint:
                raise DistributionError('preview_changed')
            for index,artifact in enumerate(artifacts):
                _,document=_identity(bundle,artifact,plan.sender,'drive',plan.destination)
                key=digest(canonical(document))
                with batch_lock(self.gate.journal,str(UUID(hex=key[:32]))):
                    bundle.recheck()
                    if self.adapter.identity()!=plan.sender:raise DistributionError('google_identity_changed')
                    self.adapter.private_destination(plan.destination)
                    prior=self.gate.journal.outbound(document)
                    remote=self.adapter.find(plan.destination,artifact.filename)
                    if len(remote)>1 or (remote and not _equivalent(remote[0],artifact)):
                        counts['blocked']+=1;continue
                    if prior and prior.state=='succeeded' and remote:
                        self._verify(remote[0],artifact,plan.destination);counts['excluded']+=1;continue
                    creation=prior.drive_creation if prior else None
                    if creation and (not remote or creation['file_id'] not in (None,remote[0].get('id'))):
                        counts['blocked']+=1;continue
                    if not remote and prior and not reviewed:
                        counts['blocked']+=1;continue
                    attempt=prior if creation else self.gate.journal.begin_outbound(
                        document,_operation(bundle,artifact,artifact.sha256),reviewed=bool(prior))
                    if remote:
                        result=remote[0]
                    else:
                        try:
                            bundle.recheck()
                            result=self.adapter.upload(plan.destination,artifact,{
                                'gdg_registry':hashed(bundle._identity[0]),'gdg_certificate':artifact.certificate_id,'gdg_sha256':artifact.sha256})
                        except Exception as error:
                            state='rejected' if _definitive(error) else 'uncertain'
                            self.gate.journal.finish_outbound(attempt,state);counts[state]+=1
                            bundle.recheck()
                            continue
                        # Persist the create response before any subsequent policy read.
                        attempt=self.gate.journal.finish_outbound(attempt,'created_unverified',_creation_evidence(result))
                    try:
                        bundle.recheck()
                        file_id=self._verify(result,artifact,plan.destination)
                    except Exception:
                        if attempt.state=='created_unverified':
                            counts['created_unverified']+=1
                        else:
                            self.gate.journal.finish_outbound(attempt,'uncertain');counts['uncertain']+=1
                        bundle.recheck()
                        counts['blocked']+=len(artifacts)-index-1
                        break
                    self.gate.journal.finish_outbound(attempt,'succeeded',file_id);counts['succeeded']+=1
        return DeliverySummary(**counts)
