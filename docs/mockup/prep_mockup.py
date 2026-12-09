import sys, json, base64, heapq, time
import numpy as np
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import cKDTree

def inpoly(P,V):
    x,y=P[:,0],P[:,1]; ins=np.zeros(len(P),bool); n=len(V)
    for i in range(n):
        x1,y1=V[i]; x2,y2=V[(i+1)%n]
        c=((y1>y)!=(y2>y)) & (x < (x2-x1)*(y-y1)/((y2-y1) or 1e-12)+x1)
        ins^=c
    return ins
sys.path.insert(0,'.')
from grdx.readers import read_ezigrade
OUT=sys.argv[1]
from grdx.project import SURVEY_DIR
S=str(SURVEY_DIR)+'/'
t=time.time()
p=read_ezigrade(S+'test design export.ezigrade')
nat=np.genfromtxt('projects/WPN/survey/points.csv',delimiter=',',skip_header=1)
CELL=8.0
e0,n0=nat[:,0].min()-10,nat[:,1].min()-10
nx=int((nat[:,0].max()+10-e0)/CELL); ny=int((nat[:,1].max()+10-n0)/CELL)
xs=e0+(np.arange(nx)+.5)*CELL; ys=n0+(np.arange(ny)+.5)*CELL
X,Y=np.meshgrid(xs,ys)  # row 0 = south
pts=np.c_[X.ravel(),Y.ravel()]
Zn=LinearNDInterpolator(nat[:,:2],nat[:,2])(pts).reshape(ny,nx)
dist,_=cKDTree(nat[:,:2]).query(pts); mask=(dist<40).reshape(ny,nx)&~np.isnan(Zn)
Zd_e=LinearNDInterpolator(np.c_[p.e,p.n],p.design)(pts).reshape(ny,nx)
Zn_e=LinearNDInterpolator(np.c_[p.e,p.n],p.z)(pts).reshape(ny,nx)
inf=np.zeros(ny*nx,bool); secs=[]
for i,(k,v) in enumerate(p.fields.items()):
    m=inpoly(pts,v); inf|=m
    secs.append({"name":["Section A","Section B","Section C"][i],"poly":[[round(a-e0,1),round(b-n0,1)] for a,b in v]})
inf=inf.reshape(ny,nx)&mask&~np.isnan(Zd_e)
# design = natural + EziGrade's cut/fill (so it sits on our natural surface)
Zd=Zn.copy(); Zd[inf]=Zn[inf]+(Zd_e[inf]-Zn_e[inf])
def water(Z):
    # priority-flood fill + D8 flow accumulation on filled surface
    H,W=Z.shape; F=np.where(mask,Z,np.nan); filled=F.copy(); seen=~mask.copy(); pq=[]
    for r in range(H):
        for c in range(W):
            if not mask[r,c]: continue
            edge=r in(0,H-1) or c in(0,W-1) or not mask[max(r-1,0):r+2,max(c-1,0):c+2].all()
            if edge: heapq.heappush(pq,(F[r,c],r,c)); seen[r,c]=True
    nb=[(-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)]
    order=[]
    while pq:
        z,r,c=heapq.heappop(pq); order.append(r*W+c)
        for dr,dc in nb:
            rr,cc=r+dr,c+dc
            if 0<=rr<H and 0<=cc<W and not seen[rr,cc]:
                seen[rr,cc]=True; filled[rr,cc]=max(F[rr,cc],z+1e-5); heapq.heappush(pq,(filled[rr,cc],rr,cc))
    acc=np.where(mask,1.0,0).ravel(); fz=filled.ravel()
    down=-np.ones(H*W,int)
    for i in order:
        r,c=divmod(i,W); best=None;bs=0
        for dr,dc in nb:
            rr,cc=r+dr,c+dc
            if 0<=rr<H and 0<=cc<W and mask[rr,cc]:
                s=(fz[i]-fz[rr*W+cc])/np.hypot(dr,dc)
                if s>bs: bs=s;best=rr*W+cc
        if best is not None: down[i]=best
    for i in reversed(order):
        if down[i]>=0: acc[down[i]]+=acc[i]
    pond=np.where(mask,filled-F,0); pond[pond<0.02]=0
    return acc.reshape(H,W),down,pond
def enc(a,scale,off):
    q=np.where(mask,np.clip(np.round((a-off)*scale),0,65534),65535).astype('<u2')
    return base64.b64encode(q.tobytes()).decode()
zmin=float(np.nanmin(Zn[mask]))
out={"cell":CELL,"nx":nx,"ny":ny,"origin":[round(e0,2),round(n0,2)],"zmin":zmin,
     "nat":enc(Zn,1000,zmin),"des":enc(Zd,1000,zmin),"sections":secs,"points":int(len(nat))}
for tag,Z in(("n",Zn),("d",Zd)):
    acc,down,pond=water(Z)
    # flow lines: cells with catchment > 2 ha, as segments to downstream
    th=20000/CELL**2; segs=[]
    for i in np.flatnonzero(acc.ravel()>th):
        j=down[i]
        if j<0: continue
        segs.append([int(i),int(j),round(float(np.log10(acc.ravel()[i]*CELL**2/1e4)),2)])
    out["flow_"+tag]=segs
    out["pond_"+tag]=enc(pond,1000,0)
    lbl=pond>0; out["pondvol_"+tag]=round(float(pond.sum()*CELL**2)); out["pondha_"+tag]=round(float(lbl.sum()*CELL**2/1e4),1)
cf=(Zd-Zn)[inf]; A=CELL**2
out["stats"]={"area_ha":round(inf.sum()*A/1e4,1),"cut":round(float(-cf[cf<0].sum()*A)),"fill":round(float(cf[cf>0].sum()*A)),
  "maxcut":round(float(-cf.min()),2),"maxfill":round(float(cf.max()),2)}
json.dump(out,open(OUT,'w'),separators=(',',':'))
print(nx,ny,mask.sum(),out["stats"],len(out["flow_n"]),len(out["flow_d"]),out["pondvol_n"],out["pondvol_d"],round(time.time()-t,1),'s')
