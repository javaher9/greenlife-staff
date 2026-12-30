#!/usr/bin/env python3
"""Read-only inventory of human-date risks, not an automatic rewrite or CI gate.

Template date filters inside tags may be canonical form/data/URL values and
must be reviewed, never converted wholesale. Native date inputs and JS dates
need route-level tests. Existing Jalali filters also need country review.
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

VARIABLE=re.compile(r'\{\{.*?\}\}',re.S)
FILTER=re.compile(r'\|\s*(date|time|jdate_en|jdatetime_en|jdate|jdatetime)\b')
NATIVE_DATE=re.compile(r'<input\b[^>]*\btype\s*=\s*["\'](?:date|datetime-local)["\'][^>]*>',re.I|re.S)
JS_DATE=re.compile(r'\b(?:toLocaleDateString|toLocaleString|Intl\.DateTimeFormat|toISOString)\s*\(')
RAW_DATE=re.compile(r'\b(?:created_at|updated_at|event_date|appointment_date|birth_date|start_date|end_date|due_date|closed_at|reviewed_at|performed_on|effective_month)\b')


def inspect(text):
    findings=[]
    def add(pos,kind):findings.append({'line':text.count('\n',0,pos)+1,'kind':kind})
    for match in VARIABLE.finditer(text):
        start=match.start();body=match.group();filters=FILTER.findall(body)
        # Inside HTML tag attributes: conservative, may be visible title or hidden machine values.
        attribute=text.rfind('<',0,start)>text.rfind('>',0,start)
        if filters:
            if any(f.startswith('j') for f in filters):kind='legacy-jalali-country-review'
            else:kind='date-filter-attribute-review' if attribute else 'date-filter-visible-review'
            add(start,kind)
        elif RAW_DATE.search(body):add(start,'raw-date-attribute-review' if attribute else 'raw-date-visible-review')
    for match in NATIVE_DATE.finditer(text):add(match.start(),'native-date-input-review')
    for match in JS_DATE.finditer(text):add(match.start(),'js-date-machine-review' if match.group().startswith('toISOString') else 'js-date-display-review')
    return sorted(findings,key=lambda x:(x['line'],x['kind']))


def audit(root):
    files=[];totals=Counter()
    for folder,suffix in [(p,'.html') for p in root.glob('*/templates')]+[(p,'.js') for p in root.glob('*/static')]:
        for path in sorted(folder.rglob('*'+suffix)):
            findings=inspect(path.read_text(encoding='utf-8',errors='replace'))
            if findings:
                totals.update(f['kind'] for f in findings)
                files.append({'path':str(path.relative_to(root)),'findings':findings})
    return {'files_with_findings':len(files),'counts':dict(sorted(totals.items())),'files':files}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--detail',action='store_true',help='Include path/line/class only; no source content')
    args=parser.parse_args();result=audit(args.root)
    if not args.detail:result.pop('files')
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
