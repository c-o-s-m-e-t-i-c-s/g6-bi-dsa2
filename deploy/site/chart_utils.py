"""Pure presentation geometry for native dashboard charts."""
import math
from formatters import format_month, report_cell

COLORS = ('#17658b', '#b65c0b', '#8e415f', '#7569a7', '#308c8f', '#71852b', '#656e7b')
MONEY = {'Amount', 'Outflow', 'Clinical billing', 'Medicine billing', 'Total billed revenue', 'Payment revenue'}


def number(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError, OverflowError):
        return None


def nice_ticks(values, integer=False, symmetric=False):
    vals = [v for x in values if (v := number(x)) is not None]
    lo, hi = min([0, *vals]), max([0, *vals])
    if symmetric:
        hi = max(abs(lo), hi)
        lo = -hi
    if lo == hi:
        lo, hi = (-1, 1) if symmetric else (0, 1)
    raw = (hi-lo)/5
    power = 10**math.floor(math.log10(raw))
    step = next(x*power for x in (1, 2, 2.5, 5, 10) if x*power >= raw)
    if integer:
        step = max(1, math.ceil(step))
    return [i*step for i in range(math.floor(lo/step), math.ceil(hi/step)+1)]


def axis_label(v, column):
    if column == 'Completion (%)':
        return f'{v:g}%'
    if column in MONEY:
        for divisor, suffix in ((1e12,'T'),(1e9,'B'),(1e6,'M'),(1e3,'K')):
            if abs(v) >= divisor:
                return f'${v/divisor:.4g}{suffix}'
        return f'${v:,.2f}'
    return f'{v:,.6g}' if abs(v)<1 else f'{v:,.2f}'.rstrip('0').rstrip('.')


def build_chart(columns, rows, kind):
    horizontal = kind in ('bar','stack','diverging')
    grouped = {}
    if kind in ('stack','diverging'):
        for group, label, value in rows:
            grouped.setdefault(group, []).append((label, value))
        labels = sorted({str(r[1]) for r in rows})
    else:
        labels = list(columns[1:])
        grouped = {i: [(columns[j], v) for j,v in enumerate(r[1:],1)] for i,r in enumerate(rows)}
    colors = {label: COLORS[i%len(COLORS)] for i,label in enumerate(labels)}
    c = dict(width=640, height=280, lines=[], rects=[], dots=[], texts=[], paths=[], legend=[(l,colors[l]) for l in labels] if kind!='bar' else [])
    def text(x,y,label,anchor='middle',full=None):
        c['texts'].append(dict(x=x,y=y,label=label,anchor=anchor,full=full or label))
    def line(x1,y1,x2,y2,major=False):
        c['lines'].append(dict(x1=x1,y1=y1,x2=x2,y2=y2,major=major))
    def rect(x,y,w,h,label,tip):
        c['rects'].append(dict(x=x,y=y,w=w,h=h,color=colors[label],tip=tip))
    if horizontal:
        left,right,top=190,620,12
        band=max(30, len(labels)*13+8) if kind=='diverging' else 34
        bottom=top+band*len(grouped)
        c['height']=bottom+36
        col=columns[-1]
        vals=[sum(number(v) or 0 for _,v in group) for group in grouped.values()] if kind=='stack' else [v for group in grouped.values() for _,v in group]
        ticks=nice_ticks(vals,integer=col not in MONEY and kind!='diverging',symmetric=kind=='diverging')
        def x(v): return left+(v-ticks[0])/(ticks[-1]-ticks[0])*(right-left)
        for t in ticks:
            line(x(t),top,x(t),bottom,t==0); text(x(t),bottom+19,axis_label(t,col))
        for i,(key,group) in enumerate(grouped.items()):
            name=str(rows[key][0] if kind=='bar' else key)
            y=top+i*band
            text(left-9,y+band/2+4,name if len(name)<=25 else name[:24]+'…','end',name)
            acc=0
            for j,(label,raw) in enumerate(group):
                v=number(raw)
                if v is None: continue
                a=acc if kind=='stack' else 0
                b=a+v
                if kind=='stack': acc=b
                yy=y+4+j*13 if kind=='diverging' else y+7
                rect(min(x(a),x(b)),yy,abs(x(b)-x(a)),10 if kind=='diverging' else 20,str(label),f'{name} · {label}: {report_cell(raw,col)}')
        return c
    left,right,top,bottom=82,558 if kind=='combo' else 616,16,218
    ticks=nice_ticks([r[j] for r in rows for j in range(1,len(columns)) if kind!='combo' or j==1],integer=columns[1] not in MONEY)
    def y(v,secondary=False):
        lo,hi=(0,100) if secondary else (ticks[0],ticks[-1])
        return bottom-(v-lo)/(hi-lo)*(bottom-top)
    for t in ticks:
        line(left,y(t),right,y(t),t==0); text(left-8,y(t)+4,axis_label(t,columns[1]),'end')
    if kind=='combo':
        for t in range(0,101,25): text(right+8,y(t,True)+4,f'{t}%','start')
    slot=(right-left)/max(1,len(rows))
    stride=max(1,math.ceil(len(rows)/7))
    for i,r in enumerate(rows):
        if i%stride==0 or (i==len(rows)-1 and i%stride>=stride/2):
            text(left+(i+.5)*slot,bottom+20,format_month(r[0]))
    for j,label in enumerate(labels,1):
        segment=[]
        for i,r in enumerate(rows):
            v=number(r[j]); xx=left+(i+.5)*slot
            if v is None:
                if segment: c['paths'].append((colors[label],segment)); segment=[]
                continue
            yy=y(v,kind=='combo' and j==2)
            tip=f'{format_month(r[0])} · {label}: {report_cell(r[j],label)}'
            if kind=='combo' and j==1:
                rect(xx-slot*.32,min(yy,y(0)),slot*.64,abs(y(0)-yy),label,tip)
            else:
                segment.append((xx,yy)); c['dots'].append(dict(x=xx,y=yy,color=colors[label],tip=tip))
        if segment: c['paths'].append((colors[label],segment))
    return c
