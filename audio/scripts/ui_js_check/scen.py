import json,sys
sys.path.insert(0,"/work/source")
from tests.test_broadcast_view import row, NOW
import src.ui.broadcast_view as bv
PLAN={"sites":{"A":{"building":"208동","languages":["zh"]},"B":{"building":"104동","languages":["zh","vi"]}},"event_sites":{"GAS":"B"}}
def g(rows): return bv.describe_group(rows, now=NOW+1, evidence=None, texts={}, plan=PLAN)
def q(jid,zone,outs,**kw): return [row(jid,"QUEUED",active_until=NOW+5,zone=zone,outputs=outs,building_mode=True,**kw)]
ALL={"BTD700":"IPC_ACCEPTED","BIG0":"PCM_QUEUED","BIG1":"PCM_QUEUED"}
sc={
 "excavator_A": g(q("a","A",{"BTD700":"IPC_ACCEPTED"})),
 "excavator_B": g(q("b","B",{"BIG0":"PCM_QUEUED","BIG1":"PCM_QUEUED"})),
 "explosion_zoneA": g(q("e","ALL",ALL,kind="EXPLOSION",fast_path_event="EXPLOSION_SUSPECTED")),
 "gas": g(q("g","ALL",ALL,kind="GAS",fast_path_event="GAS_DANGER")),
 "gas_partial_fail": g(q("p","ALL",{"BTD700":"IPC_ACCEPTED","BIG0":"FAILED","BIG1":"PCM_QUEUED"},kind="GAS",fast_path_event="GAS_DANGER")),
}
open("/work/scratch/scen.json","w").write(json.dumps(sc,ensure_ascii=False))
print({k:(v.get("title"),v.get("scope"),v.get("is_global")) for k,v in sc.items()})
