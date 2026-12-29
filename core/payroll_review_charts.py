"""Small SVG coordinate data from closed payroll snapshots only; missing months split the line."""
from decimal import Decimal
METRICS=(
 ('net_salary_toman','حقوق خالص'),('base_salary_toman','حقوق پایه'),('sales_toman','فروش'),
 ('returned_sales_toman','عودت فروش'),('commission_toman','پورسانت فروش'),('mission_toman','مأموریت'),
 ('bonus_toman','پاداش'),('absence_deduction_toman','کسر غیبت'),('late_deduction_toman','کسر تأخیر'),
 ('salary_deduction_toman','سایر کسورات'),('advance_toman','مساعده'),('insurance_toman','بیمه'),
 ('family_marriage_rial','حق تأهل'),('family_child_rial','حق اولاد'),
)
def chart_data(history):
    result=[]
    for key,label in METRICS:
        values=[]
        for item in history:
            raw=getattr(item['snap'],key,None) if item['snap'] else None
            val=Decimal(raw)/10 if raw is not None and key.endswith('_rial') else Decimal(raw) if raw is not None else None
            values.append(val)
        known=[x for x in values if x is not None]
        if not known:
            result.append(dict(label=label,points=[],segments=[],unknown=True));continue
        lo=min(known+[Decimal(0)]);hi=max(known+[Decimal(0)])
        spread=max(hi-lo,Decimal(1))
        points=[];segments=[];segment=[]
        for i,val in enumerate(values):
            if val is None:
                if segment:segments.append(' '.join(segment));segment=[]
                continue
            x=16+i*28;y=112-float((val-lo)/spread)*95
            item={'x':x,'y':round(y,2),'amount':f'{val:,.1f}','month':history[i]['label']}
            points.append(item);segment.append(f'{x},{y:.2f}')
        if segment:segments.append(' '.join(segment))
        result.append(dict(label=label,points=points,segments=segments,unknown=False,min=f'{min(known):,.1f}',max=f'{max(known):,.1f}',latest=f'{known[-1]:,.1f}'))
    return result
