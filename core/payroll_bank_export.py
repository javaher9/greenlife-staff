"""Private, deterministic payroll instruction exports. No payment transport."""
import hashlib
import hmac
import os
import re
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

SOURCE_RE=re.compile(r'[0-9]{4}-[0-9]{3}-[0-9]{8}-[0-9]')
DEST_RE=re.compile(r'[0-9]{4}-[0-9]{3}-[0-9]{7}-[0-9]')

class BankExportBlocked(ValueError):
    pass

def canonical_account(value):
    return (value or '').strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))

def bank_payload(source, rows):
    """rows is immutable (employee direct account, whole Rial amount) sequence."""
    if not SOURCE_RE.fullmatch(source or '') or not rows:raise BankExportBlocked('source/rows')
    checked=[]
    for account,amount in rows:
        try:
            value=Decimal(amount)
            if not value.is_finite() or value!=value.to_integral_value() or value<=0:raise ValueError
        except (ValueError,TypeError,ArithmeticError):raise BankExportBlocked('amount')
        if not DEST_RE.fullmatch(account or ''):raise BankExportBlocked('account')
        if account in [a for a,_ in checked]:raise BankExportBlocked('duplicate account')
        checked.append((account,int(value)))
    total=sum(amount for _,amount in checked)
    lines=[f'N {len(checked)} {source} {total}']+[f'{account} {amount}' for account,amount in checked]
    return ('\r\n'.join(lines)+'\r\n\r\n').encode('ascii'), tuple(checked), total

def private_template_config():
    """Private blank, Bank Sarmayeh addressed template only; historical letters disallowed."""
    if os.environ.get('PAYROLL_BANK_BLANK_TEMPLATE_AUTHORIZED')!='1':raise BankExportBlocked('template authorization')
    filename=os.environ.get('PAYROLL_BANK_TEMPLATE_PATH','')
    digest=os.environ.get('PAYROLL_BANK_TEMPLATE_SHA256','')
    try:
        # Owner-controlled private mount must be outside application source tree.
        file=Path(filename).resolve(strict=True)
        if not file.is_absolute() or str(file).startswith(str(Path(__file__).resolve().parents[1])+'/'):raise ValueError
        if not re.fullmatch(r'[0-9a-f]{64}',digest) or file.stat().st_size>10000000:raise ValueError
        blob=file.read_bytes()
        if not hmac.compare_digest(hashlib.sha256(blob).hexdigest(),digest):raise ValueError
        # Coordinates explicitly approved for reserved blank area: x,y,width,height in points.
        region=tuple(float(x) for x in os.environ['PAYROLL_BANK_TEMPLATE_REGION'].split(','))
        if len(region)!=4 or min(region)<0 or region[2]<320 or region[3]<100:raise ValueError
    except (OSError,ValueError,KeyError):raise BankExportBlocked('template missing or invalid')
    addressee=os.environ.get('PAYROLL_BANK_LETTER_ADDRESSEE','').strip()
    if not addressee or len(addressee)>120 or any(ord(ch)<32 for ch in addressee):raise BankExportBlocked('private addressee not set')
    return blob,region,addressee

PERSIAN_DIGITS=str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹')
MONTHS=('فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند')
SMALL=('','یک','دو','سه','چهار','پنج','شش','هفت','هشت','نه','ده','یازده','دوازده','سیزده','چهارده','پانزده','شانزده','هفده','هجده','نوزده')
TENS=('','','بیست','سی','چهل','پنجاه','شصت','هفتاد','هشتاد','نود')
HUNDREDS=('','صد','دویست','سیصد','چهارصد','پانصد','ششصد','هفتصد','هشتصد','نهصد')
SCALES=('','هزار','میلیون','میلیارد','تریلیون','کوادریلیون')
def fa_number(value):
    return str(value).translate(PERSIAN_DIGITS)
def fa_words(value):
    if not isinstance(value,int) or value<0 or value>=10**18:raise BankExportBlocked('amount words range')
    if value==0:return 'صفر'
    chunks=[];i=0
    while value:
        value,n=divmod(value,1000)
        if n:
            items=[];hundred,n=divmod(n,100)
            if hundred:items.append(HUNDREDS[hundred])
            if n<20:
                if n:items.append(SMALL[n])
            else:
                t,u=divmod(n,10)
                items.append(TENS[t])
                if u:items.append(SMALL[u])
            chunks.append(' و '.join(items)+(' '+SCALES[i] if i else ''))
        i+=1
    return ' و '.join(reversed(chunks))

def private_font():
    filename=os.environ.get('PAYROLL_BANK_FONT_PATH','')
    digest=os.environ.get('PAYROLL_BANK_FONT_SHA256','')
    try:
        path=Path(filename).resolve(strict=True)
        if not re.fullmatch(r'[0-9a-f]{64}',digest) or path.stat().st_size>10000000:raise ValueError
        data=path.read_bytes()
        if not hmac.compare_digest(hashlib.sha256(data).hexdigest(),digest):raise ValueError
        from PIL import features
        if not features.check('raqm'):raise ValueError
        return data
    except (OSError,ValueError,ImportError):raise BankExportBlocked('approved RTL font unavailable')

def signed_instruction_pdf(template,region,source,rows,total,period,names,letter_date,font_bytes,addressee):
    """Persian letter and matching table. Authentic stamp/header remain in private blank artwork.
    RAQM rasterizes shaped Persian at 4x resolution; never copies original historical text.
    """
    try:
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfbase.ttfonts import TTFont
        from pypdf import PdfReader, PdfWriter
        from PIL import Image,ImageDraw,ImageFont,features
        if not features.check('raqm') or len(names)!=len(rows):raise ValueError
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}',period) or not re.fullmatch(r'[0-9]{4}/[0-9]{2}/[0-9]{2}',letter_date):raise ValueError
        yy,mm=(int(i) for i in period.split('-'))
        if not 1<=mm<=12:raise ValueError
        month=MONTHS[mm-1]
        if any(not str(n).strip() or len(str(n))>100 or any(ord(ch)<32 for ch in str(n)) for n in names):raise ValueError
        reader=PdfReader(BytesIO(template),strict=True)
        if reader.is_encrypted or len(reader.pages)!=1:raise ValueError
        page=reader.pages[0]
        if page.rotation!=0:raise ValueError
        page_w,page_h=float(page.mediabox.width),float(page.mediabox.height)
        x,y,w,h=region
        if x+w>page_w or y+h>page_h or w<430 or h<250:raise ValueError
        coverage=TTFont('PayrollPrivateApprovedFont',BytesIO(font_bytes)).face.charToGlyph
        def glyphs(text):
            if any(ord(ch) not in coverage for ch in str(text) if ch not in ' \u200c\u200d'):raise ValueError
        scale=4
        img=Image.new('RGBA',(round(w*scale),round(h*scale)),(255,255,255,0));draw=ImageDraw.Draw(img)
        font=ImageFont.truetype(BytesIO(font_bytes),round(11*scale),layout_engine=ImageFont.Layout.RAQM)
        small=ImageFont.truetype(BytesIO(font_bytes),round(9*scale),layout_engine=ImageFont.Layout.RAQM)
        title=ImageFont.truetype(BytesIO(font_bytes),round(12*scale),layout_engine=ImageFont.Layout.RAQM)
        def right(text,pos_x,pos_y,font_obj=font,width=None):
            glyphs(text)
            if width and draw.textlength(text,font=font_obj,direction='rtl',language='fa')>width*scale:raise ValueError
            draw.text((pos_x*scale,pos_y*scale),text,font=font_obj,fill='#111111',direction='rtl',language='fa',anchor='ra')
        def centered(text,l,r,top,font_obj=small,direction='rtl'):
            glyphs(text)
            if draw.textlength(text,font=font_obj,direction=direction,language='fa')>(r-l-5)*scale:raise ValueError
            draw.text(((l+r)*scale/2,top*scale),text,font=font_obj,fill='#111111',direction=direction,language='fa',anchor='ma')
        def line(y0):
            draw.line((0,y0*scale,w*scale,y0*scale),fill='#777777',width=scale)
        def wrap(text,max_width):
            parts=[];current=''
            for word in text.split():
                proposed=(current+' '+word).strip()
                if draw.textlength(proposed,font=font,direction='rtl',language='fa')<=max_width*scale:current=proposed
                elif current:parts.append(current);current=word
                else:raise ValueError
            if current:parts.append(current)
            return parts
        glyphs(source);glyphs(fa_number(letter_date))
        right('تاریخ:',w-3,3,small,w-8)
        draw.text(((w-27)*scale,3*scale),fa_number(letter_date),font=small,fill='#111111',direction='ltr',anchor='ra')
        right(addressee,w-3,20,title,w-8)
        right('با سلام و احترام،',w-3,40,font,w-8)
        body='خواهشمند است دستور فرمایید مبلغ '+fa_number(f'{total:,}')+' ریال ('+fa_words(total)+' ریال) از حساب اعلام‌شده شرکت برداشت و بابت حقوق '+month+' '+fa_number(yy)+' به حساب '+fa_number(len(rows))+' نفر طبق جدول زیر واریز شود.'
        top=58
        for line_text in wrap(body,w-8):
            right(line_text,w-3,top,font,w-8);top+=16
        right('شماره حساب مبدا:',w-3,top,font,w-8)
        draw.text(((w-105)*scale,top*scale),source,font=font,fill='#111111',direction='ltr',anchor='ra');top+=19
        right('حقوق '+month+' '+fa_number(yy),w-3,top,title,w-8);top+=19
        # RTL columns, names and account number intentionally excluded from TXT names only.
        widths=[w*.22,w*.14,w*.29,w*.27,w*.08] # amount, month, direct account, name, serial
        edges=[0]
        for width in widths:edges.append(edges[-1]+width)
        row_height=17
        if top+(len(rows)+2)*row_height>h-3:raise ValueError
        line(top)
        for j,label in enumerate(('مبلغ (ریال)','ماه','شماره حساب','نام و نام خانوادگی','ردیف')):
            centered(label,edges[j],edges[j+1],top+1)
        for i,((account,amount),name) in enumerate(zip(rows,names),1):
            top+=row_height;line(top)
            cells=(fa_number(f'{amount:,}'),month,account,str(name),fa_number(i))
            for j,text in enumerate(cells):centered(text,edges[j],edges[j+1],top+1,direction='ltr' if j==2 else 'rtl')
        top+=row_height;line(top)
        right('جمع کل: '+fa_number(f'{total:,}')+' ریال',w-3,top+1,font,w-8)
        top+=row_height;line(top)
        # no invented seal; image covers only owner-approved blank region.
        buf=BytesIO();c=canvas.Canvas(buf,pagesize=(page_w,page_h),invariant=True)
        c.drawImage(ImageReader(img),x,y,width=w,height=h,mask='auto');c.save();buf.seek(0)
        page.merge_page(PdfReader(buf).pages[0])
        writer=PdfWriter();writer.add_page(page)
        out=BytesIO();writer.write(out)
        return out.getvalue()
    except Exception:
        raise BankExportBlocked('signed Persian PDF unavailable or overflow') from None

def paired_zip(source,rows,period,names=(),letter_date=''):
    payload,checked,total=bank_payload(source,rows)
    template,region,addressee=private_template_config()
    pdf=signed_instruction_pdf(template,region,source,checked,total,period,names,letter_date,private_font(),addressee)
    out=BytesIO()
    with ZipFile(out,'w') as archive:
        for name,value in [('payroll.txt',payload),('bank-instruction.pdf',pdf)]:
            info=ZipInfo(name,date_time=(1980,1,1,0,0,0));info.compress_type=ZIP_DEFLATED
            archive.writestr(info,value)
    return out.getvalue()

def ordinary_payroll_pdf(records,period,font_bytes):
    """Unstamped, minimal four-column internal PDF. Verified records only from caller."""
    try:
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfbase.ttfonts import TTFont
        from PIL import Image,ImageDraw,ImageFont,features
        if not features.check('raqm') or not records:raise ValueError
        coverage=TTFont('PayrollPrivateOrdinaryFont',BytesIO(font_bytes)).face.charToGlyph
        font=ImageFont.truetype(BytesIO(font_bytes),44,layout_engine=ImageFont.Layout.RAQM)
        title=ImageFont.truetype(BytesIO(font_bytes),60,layout_engine=ImageFont.Layout.RAQM)
        scale=4;w,h=540,700;out=BytesIO();c=canvas.Canvas(out,pagesize=(612,792),invariant=True)
        for offset in range(0,len(records),27):
            page_rows=records[offset:offset+27]
            img=Image.new('RGB',(w*scale,h*scale),'white');draw=ImageDraw.Draw(img)
            def cell(text,left,right,y,f=font,direction='rtl'):
                if any(ord(ch) not in coverage for ch in str(text) if ch not in ' \\u200c\\u200d'):raise ValueError
                if draw.textlength(str(text),font=f,direction=direction,language='fa')>(right-left-6)*scale:raise ValueError
                draw.text(((left+right)*scale/2,y*scale),str(text),font=f,fill='black',direction=direction,language='fa',anchor='ma')
            cell('فهرست فیش قطعی حقوق '+fa_number(period),0,w,5,title)
            cell('خروجی داخلی، بدون مهر و دستور انتقال بانکی',0,w,29)
            edges=[0,125,325,500,540];top=58
            for j,text in enumerate(('مبلغ خالص ریال','شماره شبا','نام و نام خانوادگی','ردیف')):cell(text,edges[j],edges[j+1],top)
            for serial,name,iban,amount in page_rows:
                top+=22
                draw.line((0,top*scale,w*scale,top*scale),fill='#999999',width=2)
                if amount!=amount.to_integral_value():raise ValueError
                cells=(fa_number(f'{int(amount):,}'),iban,name,fa_number(int(serial)))
                for j,text in enumerate(cells):cell(text,edges[j],edges[j+1],top+2,direction='ltr' if j==1 else 'rtl')
            c.drawImage(ImageReader(img),36,46,width=w,height=h);c.showPage()
        c.save();return out.getvalue()
    except Exception:
        raise BankExportBlocked('ordinary PDF unavailable or overflow') from None
