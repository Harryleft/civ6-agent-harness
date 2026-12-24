from collections import deque,Counter
from pathlib import Path
import sys
def near(p):
 x,y=p
 for a,b in ((-1,0),(1,0),(y%2-1,1),(y%2,1),(y%2-1,-1),(y%2,-1)):
  if 0<=y+b<46: yield (x+a)%74,y+b
def flood(p,ok=lambda p:True):
 d={p:0};q=deque([p])
 while q:
  p=q.popleft()
  for a in near(p):
   if a not in d and ok(a):d[a]=d[p]+1;q.append(a)
 return d
def check(n,phase):
 path=Path(__file__).resolve().parents[2]/'存档'/f'{n:02}'/'核验'
 t={}
 for l in (path/'tiles.tsv').read_text().splitlines():
  i,x,y,g,f,r,a,b,w,c,m,k=l.split('\t')
  t[int(x),int(y)]=(g[8:],f[8:],r[9:],int(a),int(b),w=='true',m[12:],k=='true')
 players=[l.split('\t') for l in (path/'audit.tsv').read_text().splitlines() if l.startswith('P\t')][:15]
 assert len(players)==15
 starts=[(int(l[6]),int(l[7])) for l in players]
 s=starts[0]
 water=lambda p:t[p][0] in ('COAST','OCEAN')
 land=lambda p:not water(p) and not t[p][-1]
 sea=flood((52,20),lambda p:water(p) and not t[p][-1])
 assert len(t)==3404 and all(land(p) for p in starts)
 d=flood(s);a=flood(s,land)
 print(n,s,t[s][0], 'river',t[s][5],'distances',[d[p] for p in starts[1:6]],'land',[a.get(p) for p in starts[1:6]], 'nearest minor',min(d[p] for p in starts[6:]))
 print('ring',[(t[p][0],t[p][2] or t[p][1]) for p in near(s)])
 if n==3:
  camps=[p for p in t if t[p][6]=='BARBARIAN_CAMP']
  print('camps',[(p,d[p],a[p]) for p in camps])
  assert len(camps)==3 and all(5<=d[p]<=9 for p in camps)
  assert a[starts[4]]==d[starts[4]] and all(land((x,22)) for x in range(26,34))
 if n==4:
  for gap in [(33,17),(33,18)]:
   zone=flood(s,lambda p:land(p) and p!=gap)
   print('basin',gap,len(zone))
   assert starts[1] in a and not set(starts[1:]).intersection(zone)
  print(len(sea), [t[p] for p in [(33,16),(34,16)]], [(p,t[p][0],p in sea) for p in near(starts[4])], sum(q in sea for p in zone for q in near(p)))
  assert all(land(p) for p in [(33,16),(34,16)]) and any(p in sea for p in near(starts[4])) and any(q in sea for p in zone for q in near(p))
 if n==5:
  assert t[s][5] and sum('DESERT' in t[p][0] for p in near(s)) in [2,3] and all(p in a for p in starts[1:5])
  print('mines',[p for p in t if d[p]<=3 and t[p][2] in ('SALT','SILVER')])
 if n==6:
  hub=(29,24)
  print('hub',d[hub],a[hub],flood(starts[1],land)[hub],t[hub][5])
  zone=flood(s,lambda p:land(p) and p!=(32,22))
  print('valley',len(zone))
  assert len(zone)==7 and t[hub][5] and 5<=d[hub]<=6 and 7<=flood(starts[1])[hub]<=9 and (38,25) in sea
 if n==7:
  assert all(p in a for p in starts[1:5]) and all(p in flood(starts[1],lambda p:land(p) and d[p]>3) for p in starts[2:5])
  assert all(t[p][2]=='HORSES' for p in [(37,27),(38,26)]) and all(t[p][2]=='IRON' for p in [(25,15),(26,16)])
 if n==8:
  print('migration',[(p,t[p][0],t[p][5]) for p in [(32,y) for y in range(37,31,-1)]])
  assert (33,38) in sea and t[s][0]=='TUNDRA' and t[32,33][5] and a[32,33]==5
 if n==9:
  assert len(a)==1 and sum('MOUNTAIN' in t[p][0] for p in t if d[p]<=2)==18
  assert (35,22) in sea and t[29,22][2]=='CATTLE' and land((30,25))
 if n==10:assert (31,17) in sea
if __name__=='__main__':
 for n in sys.argv[1:]:check(int(n.lstrip('r')),'reload' if n.startswith('r') else 'create')
