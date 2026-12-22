"""Conservative local analysis of verified event facts and consented caller speech.
No external API, no medical inference, never initiates communications.
"""

def analyze_call(event):
    facts=[]
    if not event.answered:
        return {'summary':'تماس بی‌پاسخ بوده است.','next_action':'بررسی مجوز و زمان پیگیری پیش از هر تلاش دیگر','decline_reason':'','analysis_state':'complete'}
    facts.append('مکالمه برقرار شد.')
    if event.appointment_id:
        facts.append('نوبت معتبر در استاف ثبت شد.')
    elif event.interested:
        facts.append('علاقه‌مندی در نتیجهٔ ساختاریافته ثبت شد.')
    if event.sms_sent and event.sms_consent:
        facts.append('پیامک با رضایت ثبت‌شده ارسال شد.')
    reason=''
    if event.transcription_consent and event.transcript:
        # Only inspect text attributed to the caller. Never treat assistant speech as caller intent.
        text=' '.join(line.split(':',1)[1] for line in event.transcript.splitlines() if line.strip().startswith('مخاطب:') and ':' in line).replace('ي','ی').replace('ك','ک')
        if any(x in text for x in ('دیگه تماس نگیرید','دیگر تماس نگیرید','تماس نگیرید','نمی‌خوام زنگ بزنید','نمیخوام زنگ بزنید')):
            reason='درخواست عدم تماس در متن؛ بازبینی فوری'
        elif any(x in text for x in ('خیلی گرونه','هزینه زیاده','هزینه زیاد','قیمت بالاست','گران است')):
            reason='نگرانی از هزینه در متن؛ نیاز به بازبینی'
        elif any(x in text for x in ('وقت ندارم','الان فرصت ندارم','الان وقت ندارم')):
            reason='زمان نامناسب در متن؛ نیاز به بازبینی'
    if reason:
        action='بازبینی انسانی؛ هیچ تماس یا پیامک تازه‌ای خودکار انجام نشود.'
    elif event.appointment_id:
        action='بررسی تأیید نوبت توسط تیم در چارچوب رضایت مخاطب'
    elif event.interested:
        action='ارجاع برای بررسی تیم، فقط با اجازه مخاطب'
    else:
        action='نتیجه قطعی مشخص نیست؛ بازبینی انسانی'
    return {'summary':' '.join(facts),'next_action':action,'decline_reason':reason,'analysis_state':'needs_review' if reason or (not event.interested and not event.appointment_id) else 'complete'}
