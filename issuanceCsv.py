"""One interchange format: authoritative code,email,issued_at, UTF-8 without BOM."""
import csv
from io import StringIO

from issuanceEvidence import validate_rows


def serialize_rows(rows):
    """Low-level serializer; public export services obtain rows from fresh status."""
    validate_rows(rows)
    output=StringIO(newline='')
    writer=csv.writer(output,lineterminator='\n')
    writer.writerow(['code','email','issued_at'])
    for row in rows:writer.writerow([row['code'],row['email'],row['issued_at']])
    return output.getvalue().encode('utf-8')


class IssuanceCsvService:
    """Fresh authorized status only, including manual export without local artifacts."""
    def __init__(self,journal,auth,client):
        self.journal,self.auth,self.client=journal,auth,client

    def export(self,batch_id,output_directory):
        from hashlib import sha256
        from types import SimpleNamespace
        from issuanceEvidence import fresh_eligible,access_fence,validate_confirmation
        from issuanceFiles import deliver_bytes,destination,DeliveryResult
        from officialStaging import batch_lock
        status,identity=fresh_eligible(self.auth,self.client,batch_id)
        issue=self.journal.get_issue(batch_id,identity[0],identity[1])
        if issue is not None:
            if issue.state!='confirmed':
                from issuanceEvidence import ConfirmationError
                raise ConfirmationError('local_confirmation_conflict')
            op=self.journal.get(batch_id,identity[0],identity[1])
            validate_confirmation(SimpleNamespace(intent=op.intent,mapping=issue.snapshot),issue.manifest,status,issue.evidence)
        data=serialize_rows(status['issuance_rows'])
        filename='issuance-'+sha256(identity[0].encode()).hexdigest()[:12]+'-'+batch_id+'.csv'
        target=destination(output_directory)/filename
        metadata={'sha256':sha256(data).hexdigest(),'byte_count':len(data),'commit_hash':status['commit_hash']}
        with batch_lock(self.journal,batch_id):
            path=deliver_bytes(self.journal,identity,batch_id,'export',target,data,metadata,
                               lambda:access_fence(self.auth,self.client,identity))
        return DeliveryResult('complete',len(status['issuance_rows']),(path,))

    def list_completed(self,*,limit=25,offset=0):
        from issuanceEvidence import registry_access,access_fence
        identity=registry_access(self.auth,self.client)
        result=self.client.list_batches(limit=limit,offset=offset,state='completed')
        access_fence(self.auth,self.client,identity)
        return result
