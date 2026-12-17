"""Optional local demo dataset. Run after backend is started."""
import httpx
base='http://localhost:43128/api/v1'
words=[('reluctant','miễn cưỡng','adj','She was reluctant to leave.'),('resilient','kiên cường','adj','She remained resilient.'),('curious','tò mò','adj','He was curious.'),('abandon','từ bỏ','verb','Do not abandon your plan.'),('achievement','thành tựu','noun','This is a great achievement.'),('confident','tự tin','adj','She felt confident.'),('inevitable','không thể tránh khỏi','adj','Change is inevitable.'),('overwhelmed','quá tải','adj','I feel overwhelmed.')]
r=httpx.post(base+'/sets',json={'title':'Demo — English vocabulary','description':'8 từ để thử flashcard và quiz'});r.raise_for_status();id=r.json()['id'];r=httpx.post(base+f'/sets/{id}/vocabularies',json={'items':[{'word':w,'meaning_vi':m,'part_of_speech':p,'example':e} for w,m,p,e in words]});r.raise_for_status();print(r.json())
