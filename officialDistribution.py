"""Fresh registry eligibility plus pinned, receipt-associated published artifacts."""
from contextlib import contextmanager,ExitStack
from dataclasses import dataclass,field
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from issuanceEvidence import fresh_eligible,access_fence,validate_confirmation,ConfirmationError
from officialStaging import guarded_directory,pinned_file,batch_lock
from officialRenderer import verify_output
from officialProfile import OfficialRenderError
from registryTransport import RegistryError


class DistributionError(RuntimeError):
    def __init__(self,code='distribution_blocked'):
        self.code=code
        super().__init__('Official distribution: '+code)


@dataclass(frozen=True)
class PublishedArtifact:
    item_id:str
    certificate_id:str
    code_id:str
    format:str
    sha256:str
    byte_count:int
    filename:str
    path:str=field(repr=False)
    stream:object=field(repr=False,compare=False)
    def read(self):
        self.stream.seek(0)
        return self.stream.read(64*1024*1024+1)


class DistributionBundle:
    def __init__(self,gate,status,identity,artifacts):
        self._gate,self._status,self._identity=gate,status,identity
        self.batch_id=status['batch_id'];self.artifacts=tuple(artifacts)
        self.items=tuple({**item,'email':row['email'],'issued_at':row['issued_at']}
            for item,row in zip(status['items'],status['issuance_rows']))
    def __repr__(self):return '<Verified official distribution bundle>'
    def preferred(self,format='preferred'):
        if format not in ('preferred','jpg','pdf','all'):raise DistributionError('unsupported_attachment')
        if format=='all':return self.artifacts
        chosen=[]
        for item in self.items:
            options=[a for a in self.artifacts if a.item_id==item['item_id']]
            wanted=('pdf' if any(a.format=='pdf' for a in options) else 'jpg') if format=='preferred' else format
            match=[a for a in options if a.format==wanted]
            if len(match)!=1:raise DistributionError('missing_attachment')
            chosen+=match
        return tuple(chosen)
    def recheck(self):
        status,identity=fresh_eligible(self._gate.auth,self._gate.client,self.batch_id)
        stable=('batch_id','state','registry_generation','intent_hash','formats','items',
                'confirmed_at','commit_hash','commit_fingerprint_version','recovery_validation_required','issuance_rows')
        if identity!=self._identity or any(status[k]!=self._status[k] for k in stable):raise DistributionError('eligibility_changed')
        access_fence(self._gate.auth,self._gate.client,self._identity)


class OfficialEligibility:
    def __init__(self,journal,auth,client):self.journal,self.auth,self.client=journal,auth,client

    @contextmanager
    def verified(self,batch_id):
        try:
            status,identity=fresh_eligible(self.auth,self.client,batch_id)
            issue=self.journal.get_issue(batch_id,identity[0],identity[1])
            if issue is None or issue.state!='confirmed':raise DistributionError('local_confirmation_required')
            op=self.journal.get(batch_id,identity[0],identity[1])
            validate_confirmation(SimpleNamespace(intent=op.intent,mapping=issue.snapshot),issue.manifest,status,issue.evidence)
            receipts=self.journal.deliveries(identity[0],identity[1],batch_id)
            with batch_lock(self.journal,batch_id),ExitStack() as pins:
                artifacts=[]
                for a in issue.manifest['artifacts']:
                    expected={**a,'commit_hash':status['commit_hash']}
                    candidates=[r for r in receipts if r.key[3]=='publication' and r.state=='complete' and r.absent and r.document==expected]
                    if not candidates:raise DistributionError('publication_required')
                    # Deterministic durable association, never a filename/name search.
                    path=Path(sorted(candidates,key=lambda r:r.key[-1])[0].key[-1])
                    if path.name!=a['filename']:raise DistributionError('artifact_association')
                    pins.enter_context(guarded_directory(path.parent))
                    stream=pins.enter_context(pinned_file(path));data=stream.read(64*1024*1024+1)
                    if len(data)!=a['byte_count'] or sha256(data).hexdigest()!=a['sha256']:raise DistributionError('artifact_integrity')
                    verify_output(data,a['format'],tuple(issue.document['dimensions']))
                    artifacts.append(PublishedArtifact(**a,path=str(path),stream=stream))
                access_fence(self.auth,self.client,identity)
                yield DistributionBundle(self,status,identity,artifacts)
        except (OfficialRenderError,ConfirmationError,RegistryError):
            raise DistributionError() from None
