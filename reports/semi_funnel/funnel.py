"""半导体漏斗：第一层扫描池 + 第二层5条硬指标粗筛"""
import akshare as ak, pandas as pd, numpy as np, warnings
warnings.filterwarnings('ignore')
pd.set_option('display.width',320); pd.set_option('display.max_columns',60); pd.set_option('display.max_rows',300)

# ---- 宇宙（113指数并集 + 68补充） ----
u=pd.read_csv('reports/semi_funnel/universe_merged.csv',dtype={'code':str})
sup=pd.read_csv('reports/semi_funnel/supplement_codes.csv',dtype={'code':str})
sup['code']=sup['code'].astype(str).str.zfill(6)
univ=set(u['code'])|set(sup['code'])
print(f'指数并集 {len(u)} + 补充 {len(sup)} -> 合计宇宙 {len(univ)} 家（去重后）')

# ---- 行情 ----
sp=ak.stock_zh_a_spot_tx(); sp['code']=sp['code'].astype(str).str[2:]
for c in ['ltsz','zsz','pe_ttm','pn','hsl','turnover','zdf_d20','zdf_d60','zdf_d5','zxj']:
    sp[c]=pd.to_numeric(sp[c],errors='coerce')
sp=sp[sp['code'].isin(univ)][['code','name','zxj','zsz','ltsz','pe_ttm','pn','hsl','turnover','zdf_d20','zdf_d60']]
sp.columns=['code','简称','最新价','总市值亿','流通市值亿','PE_TTM','PB','换手率','成交额万','涨20日','涨60日']

# ---- 财务 2026H1 / 2025FY ----
def fin(dt):
    d=ak.stock_yjbb_em(date=dt)
    d=d[['股票代码','每股收益','营业总收入-营业总收入','营业总收入-同比增长','净利润-净利润','净利润-同比增长','净资产收益率','每股经营现金流量','销售毛利率']]
    d.columns=['code','EPS','营收','营收同比','净利','净利同比','ROE','每股OCF','毛利率']
    d['code']=d['code'].astype(str).str.zfill(6); return d
h1=fin('20260630'); fy=fin('20251231')
h1.columns=['code']+[c+'_H1' for c in h1.columns[1:]]
fy.columns=['code']+[c+'_FY25' for c in fy.columns[1:]]
zc=ak.stock_zcfz_em(date='20260630')[['股票代码','资产负债率']]; zc.columns=['code','资产负债率']
zc['code']=zc['code'].astype(str).str.zfill(6)

df=sp.merge(h1,on='code',how='left').merge(fy,on='code',how='left').merge(zc,on='code',how='left')
for c in ['营收_H1','净利_H1','营收_FY25','净利_FY25']: df[c]=pd.to_numeric(df[c],errors='coerce')/1e8
for c in [x for x in df.columns if x not in ('code','简称')]: df[c]=pd.to_numeric(df[c],errors='coerce')
df['ROE年化']=df['ROE_H1']*2
df['现金流/净利']=np.where(df['EPS_H1'].abs()>1e-9, df['每股OCF_H1']/df['EPS_H1'], np.nan)
print(f'\n合并后 {len(df)} 家；有2026H1财务 {df["营收_H1"].notna().sum()}；有市值 {df["总市值亿"].notna().sum()}')

# ================= 第一层：扫描池 =================
A=set(df.nlargest(30,'成交额万')['code'])          # 成交活跃度
B=set(df.nlargest(20,'涨20日')['code'])|set(df.nlargest(20,'涨60日')['code'])  # 涨幅榜
C=set(df.nlargest(30,'总市值亿')['code'])          # 市值锚定
pool=df[df['code'].isin(A|B|C)].copy()
pool['入选类别']=''.join([])+'' 
def tag(r): 
    t=''
    if r['code'] in A: t+='A'
    if r['code'] in B: t+='B'
    if r['code'] in C: t+='C'
    return t
pool['入选类别']=pool.apply(tag,axis=1)
print(f'\n===== 第一层扫描池: {len(pool)} 家 (A活跃{len(A)} ∪ B涨幅{len(B)} ∪ C市值{len(C)}) =====')
pool=pool.sort_values('总市值亿',ascending=False)
pool.to_csv('reports/semi_funnel/layer1_pool.csv',index=False)
show=['code','简称','总市值亿','PE_TTM','PB','涨20日','涨60日','成交额万','营收_H1','营收同比_H1','净利_H1','净利同比_H1','ROE年化','毛利率_H1','资产负债率','现金流/净利','入选类别']
print(pool[show].to_string(index=False))
