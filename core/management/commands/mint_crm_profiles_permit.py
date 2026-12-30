"""Trusted-host-only mint: exact owner-approved digests, never source XLSX bytes."""
import json,sys
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import PermissionDenied
from core.crm_profiles_permits import mint_permit,FIELDS

class Command(BaseCommand):
    help='Mint one 15-minute exact profile-only permit after verified owner approval; JSON stdin, private token stdout.'
    def handle(self,*args,**options):
        try:
            raw=sys.stdin.buffer.read(8193)
            if not 0<len(raw)<=8192:raise ValueError
            def unique(pairs):
                out={}
                for k,v in pairs:
                    if k in out:raise ValueError
                    out[k]=v
                return out
            p=json.loads(raw,object_pairs_hook=unique)
            if not isinstance(p,dict) or set(p)!=FIELDS|{'actor','owner_approved'} or p['owner_approved'] is not True:raise ValueError
            if not isinstance(p['actor'],str) or not 1<=len(p['actor'])<=150:raise ValueError
            actor=get_user_model().objects.get(username=p['actor'])
            token=mint_permit(actor,{k:p[k] for k in FIELDS})
        except (ValueError,TypeError,PermissionDenied,get_user_model().DoesNotExist):
            raise CommandError('Exact permit mint denied; no source or token output.') from None
        self.stdout.write(token)
