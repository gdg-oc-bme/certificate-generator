"""Non-overwriting publication/export writes with durable, scoped receipts."""
from dataclasses import dataclass,field
from contextlib import ExitStack
from hashlib import sha256
import os
import re
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from officialStaging import guarded_directory,pinned_file,batch_lock,_native,_safe_absolute
from officialProfile import OfficialRenderError
from officialRenderer import verify_output
from issuanceEvidence import ConfirmationError,fresh_eligible,access_fence,validate_confirmation
from recoveryJournal import JournalError


class DeliveryError(RuntimeError):
    def __init__(self,code='delivery_failed'):
        self.code=code
        super().__init__('Issuance delivery: '+code)


@dataclass(frozen=True)
class DeliveryResult:
    state:str
    count:int
    _paths:tuple=field(repr=False)
    @property
    def paths(self):return self._paths


def destination(path):
    try:
        result=_safe_absolute(Path(path))
        for part in result.parts[1:]:
            if (re.search(r'[<>:"|?*\x00-\x1f]',part) or part.endswith((' ','.')) or
                    re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',part)):
                raise ValueError()
        return result
    except (ValueError,TypeError,OfficialRenderError):raise DeliveryError('unsafe_destination') from None


def atomic_write(target,data):
    temporary=target.parent/('.pending-'+str(uuid4()))
    try:
        with open(_native(temporary),'xb') as output:
            output.write(data);output.flush();os.fsync(output.fileno())
        os.rename(_native(temporary),_native(target))
    except OSError:raise DeliveryError('file_finalization_failed') from None


def deliver_bytes(ledger,identity,batch_id,kind,target,data,metadata,fence):
    """Caller holds batch lock. Receipt precedes directory creation/finalization.

    Reuse requires durable absent-target intent plus exact expected finalized bytes.
    A preexisting file with no such evidence is a collision, even if bytes match.
    """
    target=destination(target)
    ancestor=target.parent
    while not Path(_native(ancestor)).exists():ancestor=ancestor.parent
    receipt=None
    try:
        with guarded_directory(ancestor):
            key=(identity[0],identity[1],batch_id,kind,str(target))
            receipt=ledger.receipt(*key)
            absent=not Path(_native(target)).exists()
            if receipt is None:
                receipt=ledger.begin_receipt(*key,metadata,absent)
            elif receipt.document!=metadata:raise DeliveryError('destination_collision')
            if not receipt.absent:raise DeliveryError('destination_collision')
            with guarded_directory(target.parent,create=True):
                fence()
                if not Path(_native(target)).exists():
                    if receipt.state!='pending':receipt=ledger.update_receipt(receipt,'pending')
                    atomic_write(target,data)
                with pinned_file(target) as source:
                    actual=source.read(len(data)+1)
                    if actual!=data or sha256(actual).hexdigest()!=metadata['sha256']:
                        raise DeliveryError('destination_collision')
                    fence()
                    if receipt.state!='complete':receipt=ledger.update_receipt(receipt,'complete')
                    fence()
                return str(target)
    except JournalError:raise
    except (OfficialRenderError,DeliveryError,ConfirmationError,OSError):
        if receipt is not None and receipt.state!='failed':ledger.update_receipt(receipt,'failed')
        raise DeliveryError('publication_or_export_incomplete') from None


class ArtifactPublisher:
    def __init__(self,journal,auth,client):
        self.journal,self.auth,self.client=journal,auth,client

    def publish(self,batch_id,output_directory):
        status,identity=fresh_eligible(self.auth,self.client,batch_id)
        issue=self.journal.get_issue(batch_id,identity[0],identity[1])
        if issue is None or issue.state!='confirmed':raise ConfirmationError('local_confirmation_required')
        op=self.journal.get(batch_id,identity[0],identity[1])
        validate_confirmation(SimpleNamespace(intent=op.intent,mapping=issue.snapshot),issue.manifest,status,issue.evidence)
        root=destination(output_directory)/('gdg-issuance-'+sha256(identity[0].encode()).hexdigest()[:12]+'-'+batch_id)
        fence=lambda:access_fence(self.auth,self.client,identity)
        paths=[]
        with batch_lock(self.journal,batch_id),ExitStack() as pins:
            # All source assets are pinned before copying any output.
            directories={Path(a['path']).parent for a in issue.files}
            for directory in directories:pins.enter_context(guarded_directory(directory))
            contents=[]
            for artifact in issue.files:
                source=pins.enter_context(pinned_file(Path(artifact['path'])))
                data=source.read(64*1024*1024+1)
                if len(data)!=artifact['byte_count'] or sha256(data).hexdigest()!=artifact['sha256']:
                    raise DeliveryError('staged_integrity_failed')
                verify_output(data,artifact['format'],tuple(issue.document['dimensions']))
                contents.append((artifact,source))
            for artifact,source in contents:
                source.seek(0);data=source.read(64*1024*1024+1)
                metadata={k:v for k,v in artifact.items() if k!='path'}
                metadata['commit_hash']=status['commit_hash']
                paths.append(deliver_bytes(self.journal,identity,batch_id,'publication',root/artifact['filename'],data,metadata,fence))
        return DeliveryResult('complete',len(paths),tuple(paths))
