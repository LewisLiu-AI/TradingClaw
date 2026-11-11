"""半导体漏斗 第一层：全市场扫描池构建 + 财务/估值合并"""
import akshare as ak, pandas as pd, warnings, json
warnings.filterwarnings('ignore')
pd.set_option('display.width',300); pd.set_option('display.max_columns',60)

# ---------- 1. 宇宙：4个中证半导体相关指数的并集 ----------
IDX = {'H30184':'中证全指半导体','931865':'中证半导','931743':'半导体材料设备','000685':'科创芯片'}
frames=[]
for c,n in IDX.items():
    d=ak.index_stock_cons_csindex(symbol=c)[['成分券代码','成分券名称','交易所']].copy()
    d['index']=n; frames.append(d)
u=pd.concat(frames,ignore_index=True)
u['code']=u['成分券代码'].astype(str).str.zfill(6)
u=u.drop_duplicates('code')[['code','成分券名称','交易所']].reset_index(drop=True)
print(f'指数并集（去重后）: {len(u)} 家')
u.to_csv('reports/semi_funnel/universe_raw.csv',index=False)

# ---------- 2. 腾讯行情快照 ----------
sp=ak.stock_zh_a_spot_tx()
num=['ltsz','zsz','pe_ttm','pn','hsl','turnover','zdf','zdf_d5','zdf_d10','zdf_d20','zdf_d60','zxj','zljlr','zf']
for c in num: sp[c]=pd.to_numeric(sp[c],errors='coerce')
sp['code']=sp['code'].astype(str).str[2:]
sp=sp[['code','name','zxj','zsz','ltsz','pe_ttm','pn','hsl','turnover','zdf','zdf_d5','zdf_d10','zdf_d20','zdf_d60','zljlr','zf']]
sp.columns=['code','行情简称','最新价','总市值亿','流通市值亿','PE_TTM','PB','换手率','成交额万','当日涨跌','涨5日','涨10日','涨20日','涨60日','主力净流入万','振幅']

# ---------- 3. 财务：业绩报表(YTD) + 资产负债表 ----------
yj=ak.stock_yjbb_em(date='20260630')
yj=yj[['股票代码','股票简称','每股收益','营业总收入-营业总收入','营业总收入-同比增长','净利润-净利润','净利润-同比增长','每股净资产','净资产收益率','每股经营现金流量','销售毛利率']]
yj.columns=['code','简称','EPS','营收','营收同比','净利','净利同比','每股净资产','ROE','每股经营现金流','毛利率']
yj['code']=yj['code'].astype(str).str.zfill(6)
zc=ak.stock_zcfz_em(date='20260630')
zc=zc[['股票代码','资产负债率','资产-货币资金','资产-总资产']]
zc.columns=['code','资产负债率','货币资金','总资产']
zc['code']=zc['code'].astype(str).str.zfill(6)

# ---------- 4. 合并 ----------
df=u.merge(sp,on='code',how='left').merge(yj,on='code',how='left').merge(zc,on='code',how='left')
df['简称']=df['简称'].fillna(df['行情简称'])
# 单位：营收/净利 元 -> 亿元
for c in ['营收','净利']: df[c]=pd.to_numeric(df[c],errors='coerce')/1e8
for c in ['ROE','毛利率','资产负债率','营收同比','净利同比','PE_TTM','PB']: df[c]=pd.to_numeric(df[c],errors='coerce')
df['现金流/净利']=pd.to_numeric(df['每股经营现金流'],errors='coerce')/pd.to_numeric(df['EPS'],errors='coerce')
df=df.drop(columns=['行情简称'])
df.to_csv('reports/semi_funnel/universe_merged.csv',index=False)
print(f'合并完成: {df.shape}')
print(f"有财务数据: {df['营收'].notna().sum()} / {len(df)}")
print(f"有市值: {df['总市值亿'].notna().sum()} / {len(df)}")
print()
print('=== 子行业/交易所分布 ===')
print(df['交易所'].value_counts().to_string())
print()
print('=== 市值分档 ===')
print(pd.cut(df['总市值亿'],[0,50,100,300,1000,100000]).value_counts().sort_index().to_string())
