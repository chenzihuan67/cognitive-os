"""Synthetic non-preemptive scheduler comparison, not hardware benchmark."""
from dataclasses import dataclass
from statistics import mean
@dataclass(frozen=True)
class Job:
    id: str
    at: int
    duration: int
    gpu: int
    cpu: int
    interactive: bool=False

def simulate(jobs, policy, gpu=20, cpu=8):
    pending=list(jobs); active=[]; finished={}; t=0
    while pending or active:
        for j,start,end in active[:]:
            if end<=t:
                active.remove((j,start,end)); finished[j.id]=(start,end)
        ready=[j for j in pending if j.at<=t]
        if policy in ('guarded','adaptive'):
            ready.sort(key=lambda j:(not j.interactive,j.at))
        for j in ready:
            free_gpu=gpu-sum(a.gpu for a,_,_ in active); free_cpu=cpu-sum(a.cpu for a,_,_ in active)
            if policy=='serial' and active: break
            # Illustrative reservation for light interactive jobs; not an actual VRAM forecast.
            reserve=4 if policy in ('guarded','adaptive') and not j.interactive else 0
            if policy=='adaptive' and t-j.at>=10 and not any(k.interactive for k in ready):
                reserve=0
            if j.gpu>free_gpu-reserve and j.gpu>0 or j.cpu>free_cpu:
                if policy=='serial': break
                continue
            active.append((j,t,t+j.duration)); pending.remove(j)
        assert sum(j.gpu for j,_,_ in active)<=gpu
        assert sum(j.cpu for j,_,_ in active)<=cpu
        t+=1
        if t>1000: raise RuntimeError('starvation or unschedulable')
    return finished

if __name__=='__main__':
    scenarios={
        'mixed': [Job('video',0,60,16,2),Job('index',1,15,0,4)]+[Job(f'chat{i}',t,3,4,1,True) for i,t in enumerate([2,7,15,25,45])],
        'full_gpu': [Job('video',0,60,20,2),Job('chat',2,3,4,1,True),Job('index',4,15,0,4)],
        'late_chat': [Job('video',0,60,20,2),Job('chat',12,3,4,1,True),Job('index',4,15,0,4)],
        'contention':[Job('batch1',0,35,12,2),Job('batch2',1,25,8,2),Job('index',2,20,0,4)]+[Job(f'chat{i}',t,4,4,1,True) for i,t in enumerate([3,6,11,20,40])]
    }
    for name,jobs in scenarios.items():
        for p in ['serial','admission','guarded','adaptive']:
            try:
                out=simulate(jobs,p); waits=[out[j.id][0]-j.at for j in jobs if j.interactive]
                print(f'{name:12} {p:10} mean_chat_wait={mean(waits):5.1f} max_chat_wait={max(waits):3} makespan={max(e for s,e in out.values()):3} index_start={out["index"][0]}')
                assert len(out)==len(jobs)
            except RuntimeError as e: print(f'{name:12} {p:10} {e}')
