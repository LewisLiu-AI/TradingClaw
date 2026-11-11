"""终选候选的多年度历史：区分结构性 vs 周期性利润"""
import akshare as ak, pandas as pd, warnings
warnings.filterwarnings('ignore')
pd.set_option('display.width',330); pd.set_option('display.max_columns',30)
CAND={'603986':'兆易创新','688002':'睿创微纳','603893':'瑞芯微','300223':'君正股份','688213':'思特威',
      '002371':'北方华创','688766':'普冉股份','301536':'星宸科技','688498':'源杰科技','688008':'澜起科技',
      '688012':'中微公司','688072':'拓荆科技','300604':'长川科技','688766x':'','002156':'通富微电'}
CAND={k:v for k,v in CAND.items() if v}
rows=[]
for code,name in CAND.items():
    try:
        a=ak.stock_financial_abstract_ths(symbol=code, indicator='按年度')
        a['报告期']=a['报告期'].astype(int)
        d={'简称':name,'code':code}
        for y in [2021,2022,2023,2024,2025]:
            r=a[a['报告期']==y]
            if len(r):
                rr=r.iloc[0]
                def p(x):
                    x=str(x).replace('亿','').replace('万','')
                    try: v=float(x)
                    except: return None
                    return v if '亿' in str(rr['营业总收入']) else v
                d[f'营收{y}']=rr['营业总收入']; d[f'净利{y}']=rr['净利润']; d[f'毛利率{y}']=rr['销售毛利率']; d[f'ROE{y}']=rr['净资产收益率']
        rows.append(d)
    except Exception as e: print(f'{name} FAIL {type(e).__name__} {str(e)[:60]}')
h=pd.DataFrame(rows)
h.to_csv('reports/semi_funnel/history.csv',index=False)
show=['简称','营收2021','营收2022','营收2023','营收2024','营收2025','毛利率2025','ROE2025','净利2021','净利2022','净利2023','净利2024','净利2025']
print(h[[c for c in show if c in h.columns]].to_string(index=False))
