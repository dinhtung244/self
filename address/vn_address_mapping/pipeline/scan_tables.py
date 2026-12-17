"""Recover ruled scan tables from visible raster borders and local OCR boxes.

No blank-cell forward fill: merged cells are expanded only where a raster border
is absent. The resulting relations still require visual OCR review.
"""
import io
import re
from PIL import Image


def centers(values):
    groups=[]
    for value in values:
        if not groups or value>groups[-1][-1]+2:groups.append([value])
        else:groups[-1].append(value)
    return [round(sum(g)/len(g)) for g in groups]


SCAN_VERSION='1'


def ruled_tables(image, lines, previous_bounds=None):
    mask=image.convert('L').point(lambda x:255 if x<190 else 0)
    w,h=mask.size
    run=re.compile(b'\xff{'+str(max(30,int(w*.16))).encode()+b',}')
    yy=centers([y for y in range(h) if run.search(mask.crop((0,y,w,y+1)).tobytes())])
    if len(yy)<3:return []
    top,bottom=yy[0],yy[-1]
    vr=re.compile(b'\xff{'+str(max(30,int((bottom-top)*.20))).encode()+b',}')
    xx=centers([x for x in range(w) if vr.search(mask.crop((x,top,x+1,bottom+1)).tobytes())])
    if not 3<=len(xx)<=30:return []
    def border(y,x1,x2):
        if x2-x1<=5:return True
        rule=re.compile(b'\xff{'+str(max(4,int((x2-x1-4)*.70))).encode()+b',}')
        return any(rule.search(mask.crop((x1+2,k,x2-2,k+1)).tobytes()) for k in range(max(0,y-2),min(h,y+3)))
    def vertical(x,y1,y2):
        if y2-y1<=5:return True
        rule=re.compile(b'\xff{'+str(max(4,int((y2-y1-4)*.70))).encode()+b',}')
        return any(rule.search(mask.crop((k,y1+2,k+1,y2-2)).tobytes()) for k in range(max(0,x-2),min(w,x+3)))
    rows=[];recovered=[]
    for ri,(y1,y2) in enumerate(zip(yy,yy[1:])):
        row=[]
        for ci,(x1,x2) in enumerate(zip(xx,xx[1:])):
            first,last=ri,ri+1
            left,right=ci,ci+1
            while left>0 and not vertical(xx[left],y1,y2):left-=1
            while right<len(xx)-1 and not vertical(xx[right],y1,y2):right+=1
            while first>0 and not border(yy[first],x1,x2):first-=1
            while last<len(yy)-1 and not border(yy[last],x1,x2):last+=1
            selected=[r for r in lines if xx[left]/w<(r['x']+r['width']/2)<xx[right]/w
                      and yy[first]/h<(r['y']+r['height']/2)<yy[last]/h]
            selected.sort(key=lambda r:(round(r['y']/.009),r['x']))
            row.append(' '.join(r['text'] for r in selected))
            if first!=ri or last!=ri+1 or left!=ci or right!=ci+1:recovered.append({'row':ri,'column':ci,'row_span':[first,last],'column_span':[left,right]})
        rows.append(row)
    # Require an explicit before/after header, not an arbitrary photo grid.
    header=' '.join(x for row in rows[:5] for x in row).casefold()
    bounds=[x/w for x in xx]
    continuation=previous_bounds and len(bounds)==len(previous_bounds) and all(abs(a-b)<.015 for a,b in zip(bounds,previous_bounds))
    if not continuation and not (any(x in header for x in ('trước','cũ','trên cơ sở','hiện trạng')) and any(x in header for x in ('sau','mới'))):return []
    return [{'index':1,'rows':rows,'recovered_merged_cells':recovered,'method':'raster_borders_and_vietnamese_ocr','column_bounds':bounds}]


def scan_pdf_tables(page, lines, previous_bounds=None):
    pix=page.get_pixmap(dpi=120)
    return ruled_tables(Image.open(io.BytesIO(pix.tobytes('png'))),lines,previous_bounds)
