"""第二层：价值投资5条硬指标粗筛"""
import pandas as pd, numpy as np, warnings
warnings.filterwarnings('ignore')
pd.set_option('display.width',330); pd.set_option('display.max_columns',60); pd.set_option('display.max_rows',300)
df=pd.read_csv('reports/semi_funnel/layer1_pool.csv',dtype={'code':str})
df.loc[df['简称'].astype(str).str.contains('XD|DR|ST'),'简称']=df['简称'].astype(str).str.replace('XD','').str.replace('DR','')

# 剔除明显非经营性/不可比
EXCL={'300456':'赛微电子(净利27亿来自非经营性损益,营收仅1.8亿)','688820':'盛合晶微(未入活跃池,单列观察)'}
df=df[~df['code'].isin(['300456'])]

# --- 5 条硬指标 ---
def m_pe(r):
    pe=r['PE_TTM']
    if pd.isna(pe) or pe<=0: return ('fail', f"PE {pe:.0f}x(亏损)" if pd.notna(pe) else 'PE 缺失')
    if pe<=60: return ('pass', f"{pe:.1f}x")
    if pe<=100: return ('near', f"{pe:.1f}x")
    return ('fail', f"{pe:.1f}x")
def m_roe(r):
    x=r['ROE年化']
    if pd.isna(x): return ('fail','缺失')
    if x>=15: return ('pass', f"{x:.1f}%")
    if x>=12: return ('near', f"{x:.1f}%")
    return ('fail', f"{x:.1f}%")
def m_cf(r):
    ocf=r['每股OCF_H1']; x=r['现金流/净利']
    if pd.isna(ocf) or ocf<=0: return ('fail','OCF为负')
    if pd.isna(x): return ('near','不可算')
    if x>=0.7: return ('pass', f"{x:.2f}x")
    if x>=0.4: return ('near', f"{x:.2f}x")
    return ('fail', f"{x:.2f}x")
def m_debt(r):
    x=r['资产负债率']
    if pd.isna(x): return ('fail','缺失')
    if x<60: return ('pass', f"{x:.1f}%")
    if x<70: return ('near', f"{x:.1f}%")
    return ('fail', f"{x:.1f}%")

rows=[]
for _,r in df.iterrows():
    res={'code':r['code'],'简称':r['简称'],'市值亿':r['总市值亿'],'PE':r['PE_TTM'],'PB':r['PB'],
         'ROE年化':r['ROE年化'],'毛利率':r['毛利率_H1'],'营收同比':r['营收同比_H1'],'净利同比':r['净利同比_H1'],
         '负债率':r['资产负债率'],'现金流/净利':r['现金流/净利'],'营收H1亿':r['营收_H1']}
    for k,f in [('PE','m_pe'),('ROE','m_roe'),('CF','m_cf'),('DEBT','m_debt')]:
        s,d=eval(f)(r); res[k+'_s']=s; res[k+'_d']=d
    res['通过数']=sum(res[k+'_s']=='pass' for k in ['PE','ROE','CF','DEBT'])
    res['接近数']=sum(res[k+'_s']=='near' for k in ['PE','ROE','CF','DEBT'])
    rows.append(res)
s=pd.DataFrame(rows).sort_values(['通过数','接近数','市值亿'],ascending=[False,False,False])
s.to_csv('reports/semi_funnel/layer2_scored.csv',index=False)

print('===== 第二层：4条量化硬指标计分（护城河另行定性） =====')
print(s[['code','简称','市值亿','PE','PE_d','ROE年化','ROE_d','毛利率','CF_d','DEBT_d','通过数','接近数','营收同比','净利同比']].to_string(index=False))
print()
print('通过数分布:'); print(s['通过数'].value_counts().sort_index(ascending=False).to_string())
print()
cand=s[(s['通过数']>=3)&(s['通过数']+s['接近数']>=4)]
print(f'===== 量化门槛候选（通过≥3 且 通过+接近≥4）: {len(cand)} 家 =====')
print(cand[['code','简称','市值亿','PE','ROE年化','毛利率','负债率','现金流/净利','营收同比','净利同比','通过数']].to_string(index=False))
