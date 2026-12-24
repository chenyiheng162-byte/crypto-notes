"""Single-token changes to both models: which are caught by the fixtures, and which only by the
comparison with the reference. CI helper for the R3-05 review; not part of the pull request.
usage: mutate.py REVIEW_DIR (CRUST must be set)"""
import sys,re,json,itertools
R=sys.argv[1]
sys.path.insert(0,R); sys.dont_write_bytecode=True
import run_review as r
cases=json.load(open(R+"/fixtures.json"))["cases"]
src={k:p.read_text() for k,p in r.MODELS.items()}
_,runner,bcases=r.replay_baseline()
SW=[("&&","||"),("||","&&"),(">=",">"),(">","=="),("==",">="),(" + "," - "),("5 *","4 *"),("3 *","2 *"),("true","false"),("+ 1","+ 2")]
def muts(s):
    s0=s
    # mask comments
    spans=[(m.start(),m.end()) for m in re.finditer(r"//[^\n]*",s)]
    inc=lambda i:any(a<=i<b for a,b in spans)
    for a,b in SW:
        for m in re.finditer(re.escape(a),s):
            i=m.start()
            if inc(i) or (a==">" and (s[i-1]=="-" or s[i+1]=="=")): continue
            yield f"{a}->{b}",i,s[:i]+b+s[i+len(a):]
    # parameter/identifier swaps inside bodies: xN -> x(N%4+1)
    for m in re.finditer(r"\b([a-z]+)([1-6])\b(?!\s*:)",s):
        if inc(m.start()): continue
        if m[1]=="reported": new="reported"+str(int(m[2])%4+1); continue
        for n in range(1,7):
            if str(n)!=m[2]: yield f"{m[0]}->{m[1]}{n}",m.start(),s[:m.start()]+m[1]+str(n)+s[m.end():]
    for m in re.finditer(r"\b[0-4]\b",s):
        if inc(m.start()): continue
        yield f"{m[0]}->+1",m.start(),s[:m.start()]+str(int(m[0])+1)+s[m.end():]

class Hit(Exception): pass
sec=[None]
def cmp(self,call,got,want):
    self.n+=1
    if got!=want or type(got[1]) is not type(want[1]): raise Hit(str(call)[:60])
r.Tape.compare=cmp
class Memo:
    def __init__(s,f): s.f=f; s.d={}
    def __call__(s,*a):
        k=repr(a)
        if k not in s.d: s.d[k]=s.f(*a)
        return s.d[k]
clean={k:Memo(r.Fast(v)) for k,v in src.items()}
def differential(f):
    for g in (r.exhaustive,r.sampled):
        try: g(f["baseline"],f["labelled"])
        except Hit as h: return g.__name__
    return None
assert differential(clean) is None
print("unmodified models: no disagreement",flush=True)

import itertools
def quick(t,m):
    for row in itertools.product((False,True),repeat=4):
        for k in range(1,5):
            if m(f"reported{k}",*row[:k])!=("ok",all(row[:k])): return "boolean table"
        if m("last_reported_epoch",*row)!=r.ref.last_reported(enumerate(row,1)): return "boolean table" if t=="baseline" else None
    return None
import collections
for t in ("baseline","labelled"):
    c=collections.Counter(); surv=[]; seen=set()
    for d,i,b in muts(src[t]):
        if b in seen or b==src[t]: continue
        seen.add(b)
        try: m=r.Fast(b)
        except Exception: c["noncompiling"]+=1; continue
        c["valid"]+=1
        f=dict(clean); f[t]=m
        if any(not r.fixture_holds(x,lambda mm,fn,a:f[mm](fn,*a))[0] for x in cases): c["fixtures"]+=1; continue
        w=quick(t,m) if t=="baseline" else differential(f); c[str(w)]+=1
        if w is None: surv.append((re.findall(r"fn (\w+)",b[:i])[-1],b[:i].count("\n")+1,d))
    print(t,dict(c),flush=True)
    for x in surv: print("  ",x,flush=True)
