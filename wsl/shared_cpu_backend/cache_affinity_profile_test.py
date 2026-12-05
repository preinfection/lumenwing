"""Real worker profile, ownership and VM quota guards with optional JIT affinity."""
import base64,json,struct,sys
from native_cpu import State
from native_worker import Worker,state_dict

def rejected(operation,kind,text):
    try:operation()
    except kind as error:assert text in str(error),str(error)
    else:raise AssertionError('Expected worker refusal: '+text)

def main(library):
    ordinary=Worker(library);client=dict(contexts={})
    try:
        context=ordinary.dispatch(client,dict(op='create'))['context']
        rejected(lambda:ordinary.dispatch(client,dict(op='cache_affinity',context=context,enabled=True)),ValueError,'unavailable')
        rejected(lambda:ordinary.dispatch(client,dict(op='cache_affinity',context=context,enabled=1)),ValueError,'boolean')
        ordinary.dispatch(client,dict(op='cache_affinity',context=context,enabled=False))
        assert ordinary.cpu.stats()['jit_instances']==1 and ordinary.cache_affinity_capacity==0
    finally:ordinary.release(client);ordinary.cpu.close()
    worker=Worker(library,'simulator-fixture');clients=[dict(contexts={}),dict(contexts={})];contexts=[]
    worker.max_pages=3;worker.total_limit=6
    try:
        for i in range(6):
            owner=clients[i%2];context=worker.dispatch(owner,dict(op='create'))['context'];contexts.append((owner,context))
            code=struct.pack('<II',0xd2800000|((i+1)<<5),0xd4000001)+bytes(4088)
            worker.dispatch(owner,dict(op='map_memory',context=context,address=0x4000,protection=5,data=base64.b64encode(code).decode()))
            worker.dispatch(owner,dict(op='cache_affinity',context=context,enabled=True))
        assert worker.total_pages==6 and all(sum(owner['contexts'].values())==3 for owner in clients)
        foreign=contexts[0][1]
        rejected(lambda:worker.dispatch(clients[1],dict(op='cache_affinity',context=foreign,enabled=True)),ValueError,'does not belong')
        owner,context=contexts[0]
        rejected(lambda:worker.dispatch(owner,dict(op='map_memory',context=context,address=0x8000,protection=3,data=base64.b64encode(bytes(4096)).decode())),ValueError,'quota')
        assert worker.cpu.regions(context)==[[0x4000,0x4fff,5]] and worker.total_pages==6
        for pass_number in range(3):
            for i,(owner,context) in enumerate(contexts):
                state=State();state.pc=0x4000
                worker.dispatch(owner,dict(op='set',context=context,state=state_dict(state)))
                result=worker.dispatch(owner,dict(op='run',context=context,budget=100))
                assert result['reason']==0 and result['state']['x'][0]==i+1
        assert worker.cpu.stats()['jit_instances']==7 and worker.total_pages==6
        worker.release(clients[0]);assert worker.total_pages==3 and worker.cpu.stats()['contexts']==3
        worker.release(clients[1]);assert worker.total_pages==0 and worker.cpu.stats()['contexts']==0
        return dict(passed=True,default_profile_refuses_affinity=True,invalid_boolean_refused=True,foreign_owner_refused=True,aggregate_and_client_vm_quota_unchanged=True,rejected_map_atomic=True,real_native_private_results=True,retained_private_slots=6,jit_instances_bound=8,quota_reclaimed_after_release=True,original_device_opened=False)
    finally:
        for owner in clients:worker.release(owner)
        worker.cpu.close()

if __name__=='__main__':print(json.dumps(main(sys.argv[1])))
