import argparse
import asyncio
import logging
import sys

from .core import ROOT, POC, Store
from .inputs import import_inputs


def main():
    p = argparse.ArgumentParser(description='Village old-to-new mapping from supplied workbooks and public evidence. No paid APIs.')
    p.add_argument('--work', default=str(ROOT / 'work'))
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('import')
    sub.add_parser('repair-codes')
    seed = sub.add_parser('seed')
    seed.add_argument('--file', required=True)
    for name in ('collect', 'parse', 'extract', 'run','browser','cms'):
        q = sub.add_parser(name)
        q.add_argument('--province', help='two-digit province code')
        q.add_argument('--ward', action='append', help='five-digit ward code; repeatable')
        q.add_argument('--poc', action='store_true')
        if name in ('collect', 'run'):
            q.add_argument('--limit', type=int, default=0, help='max URLs; 0 processes the entire current queue')
            q.add_argument('--workers', type=int, default=8)
            q.add_argument('--retry', action='store_true')
        if name in ('parse', 'run'):
            q.add_argument('--ocr', action='store_true')
            q.add_argument('--force', action='store_true')
        if name=='browser':
            q.add_argument('--limit',type=int,default=0)
            q.add_argument('--retry',action='store_true')
    export_parser=sub.add_parser('export')
    export_parser.add_argument('--no-xlsx',action='store_true',help='Export CSV/JSON only, without the optional Node report renderer')
    sub.add_parser('status')
    args = p.parse_args()
    store = Store(args.work)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(store.root / 'logs' / 'pipeline.log')])
    logging.getLogger('httpx').setLevel(logging.WARNING)
    province = getattr(args, 'province', None)
    wards = POC if getattr(args, 'poc', False) else getattr(args, 'ward', None)
    if args.command == 'import':
        import_inputs(store)
        from .inputs import repair_codes
        repair_codes(store)
    elif args.command == 'repair-codes':
        from .inputs import repair_codes
        repair_codes(store)
    elif args.command == 'seed':
        import csv
        with open(args.file, encoding='utf-8-sig') as f:
            for row in csv.DictReader(f):
                store.enqueue(row['url'],row['province_code'],row.get('ward_code',''),'additional_source:'+args.file,int(row.get('priority',20)))
    elif args.command=='cms':
        from .cms import read_cms
        asyncio.run(read_cms(store,province,wards))
    elif args.command=='browser':
        from .browser import render_pages
        asyncio.run(render_pages(store,province,wards,args.limit,args.retry))
    elif args.command in ('collect', 'parse', 'extract', 'run'):
        if args.command in ('collect', 'run'):
            from .download import collect
            asyncio.run(collect(store, province, wards, args.limit, args.workers, args.retry))
        if args.command in ('parse', 'run'):
            from .parse import parse_documents
            parse_documents(store, province, wards, workers=3, ocr=args.ocr, force=args.force)
        if args.command in ('extract', 'run'):
            from .extract import extract_documents
            extract_documents(store, province, wards)
    elif args.command == 'export':
        from .export import export
        export(store,build_xlsx=not args.no_xlsx)
    elif args.command == 'status':
        for table, group in [('documents','state'), ('wards','version'), ('villages','version'), ('extraction','state')]:
            print(table, store.rows(f'SELECT {group},COUNT(*) AS n FROM {table} GROUP BY {group}'))
        print('mappings', store.rows('SELECT COUNT(*) AS n FROM mappings'))
        print('issues', store.rows('SELECT reason,COUNT(*) AS n FROM issues GROUP BY reason'))


if __name__ == '__main__':
    main()
