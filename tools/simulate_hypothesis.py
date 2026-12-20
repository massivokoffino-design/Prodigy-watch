# Follow-up to simulate.py: modern lists nearly raw + only pre-2001 players who reached X.
# Run: python tools/simulate_hypothesis.py
import sys,datetime as dt,re; sys.path.insert(0,'tools'); sys.path.insert(0,'.')
import simulate as S
from pipeline import build
cfg=dict(USE_HEURISTIC=False, MIN_AGE=6.0, MARGIN=10**5, USE_EXCLUDE=False, WIKI_MIN_RATING=2600, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True)
for k,v in cfg.items(): setattr(build,k,v)
db=build.Database(S.DATA)
peak={}
for (_,k,_,rt,_) in db.history: peak[k]=max(peak.get(k,0),rt)
full=db.history; modern=dt.date(2001,1,1)
# girls oct reference from attachment
txt=open('tools/chesscom_oct2026_girls.txt').read()
G=[]
for line in txt.splitlines()[66:86]:
    p=[x.strip() for x in line.split('\t')]
    if len(p)>4: G.append((p[0],float(p[2]),int(p[3])))
def girls_mae():
    d=dt.date(2026,10,1)
    rk=db.ranks(d,True) if False else None
    peaks=build.personal_bests(db.history)
    from pipeline.rank import Point, prodigy_ranks
    pts=[Point(k,a,rt) for (a,rt,k,ld,sx) in peaks if ld<=d and sx=="F"]
    qs=[(str(r['fide_id']),r['age'],r['rating']) for r in db.eligible(d) if r['sex']=='F']
    rk=prodigy_ranks(pts,qs,presorted=True)
    byname={S.norm(r['name']):str(r['fide_id']) for r in db.eligible(d)}
    L=[(c,rk[byname[S.norm(n)]]) for n,a,c in G if byname.get(S.norm(n)) in rk]
    return sum(abs(u-c) for c,u in L)/len(L), sum(1 for c,u in L if u==c)/len(L)
for X in (2350,2400,2450,2500):
    db.history=[h for h in full if h[0]>=modern or peak.get(h[1],0)>=X]
    r=S.score(db,"best by age",dt.date(1900,1,1),0,peak); g=girls_mae()
    print(f"X={X}: open MAE {r['mae']:.2f} exact {r['exact']:.0%} bias {r['young']:+.1f}/{r['mid']:+.1f}/{r['old']:+.1f} jan {r['mae_jan']:.1f} | girls oct MAE {g[0]:.1f} exact {g[1]:.0%}")
db.history=[h for h in full if h[0]>=modern or peak.get(h[1],0)>=2400]
r=S.score(db,"best by age",dt.date(1900,1,1),0,peak)
for lab in ("sep","oct"):
    print(lab, "; ".join(f"{a} {c}/{u}" for a,c,u in r['rows'][lab]))
