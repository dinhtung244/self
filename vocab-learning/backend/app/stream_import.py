"""Request-scoped streaming import; only this iterator writes its DB session."""
import json
from concurrent.futures import ThreadPoolExecutor
from queue import Queue, Empty, Full
from threading import Event, Thread

from .db import Session, Document, dump, now
from .extraction import extract_batches
from .examples import enrich_for_import, normalize_pos, auto_examples_enabled


def stream_document(document_id, image):
    queue, stopped = Queue(maxsize=32), Event()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='dictionary-import')
    complete = False

    def send(item):
        while not stopped.is_set():
            try:
                queue.put(item, timeout=.5)
                return
            except Full:
                pass

    def produce():
        try:
            for batch in extract_batches(image):
                if stopped.is_set():
                    break
                send(('raw', batch))
            send(('extraction_done', None))
        except Exception as exc:
            message = str(exc) if isinstance(exc, RuntimeError) else 'Không đọc hết được ảnh; các mục đã đọc được giữ lại.'
            send(('extraction_error', message))

    def enriched(future, offset, batch):
        try:
            result = future.result()
        except Exception:
            result = [{**row, 'ipa_lookup': {'status': 'unavailable'},
                       'example_lookup': {'status': 'unavailable', 'candidates': []}} for row in batch]
        send(('enriched', (offset, result)))

    def encode(event):
        return json.dumps(event, ensure_ascii=False, default=str) + '\n'

    try:
        with Session() as db:
            document = db.get(Document, document_id)
            if document is None:
                return
            rows, pending, extraction_done, error = [], 0, False, None
            yield encode({'type': 'started', 'document': dump(document)})
            Thread(target=produce, daemon=True, name='image-extraction').start()
            while True:
                try:
                    kind, value = queue.get(timeout=1)
                except Empty:
                    yield encode({'type': 'heartbeat'})
                    continue
                if kind == 'raw':
                    offset = len(rows)
                    batch = [{**row, 'part_of_speech': normalize_pos(row.get('part_of_speech')),
                              '_row_id': f'{document_id}:{offset + index}',
                              'ipa_lookup': {'status': 'from_image' if row.get('ipa') else 'pending'},
                              **({'example_lookup': {'status': 'from_image' if row.get('example') else 'pending', 'candidates': []}} if auto_examples_enabled() else {})}
                             for index, row in enumerate(value)]
                    rows.extend(batch)
                    document.extracted_data = [dict(row) for row in rows]
                    document.updated_at = now()
                    db.commit()
                    pending += 1
                    future = pool.submit(enrich_for_import, batch)
                    future.add_done_callback(lambda f, start=offset, source=batch: enriched(f, start, source))
                    yield encode({'type': 'rows', 'rows': batch, 'count': len(rows)})
                elif kind == 'enriched':
                    offset, batch = value
                    rows[offset:offset + len(batch)] = batch
                    pending -= 1
                    document.extracted_data = [dict(row) for row in rows]
                    document.updated_at = now()
                    db.commit()
                    yield encode({'type': 'enriched', 'rows': batch, 'count': len(rows)})
                else:
                    extraction_done = True
                    if kind == 'extraction_error':
                        error = value
                    document.status = 'enriching' if pending else 'processing'
                    db.commit()
                if extraction_done and pending == 0:
                    document.status = ('partial' if rows else 'failed') if error else 'extracted'
                    document.error_message = error
                    document.updated_at = now()
                    db.commit()
                    complete = True
                    yield encode({'type': 'done', 'document': dump(document)})
                    break
    finally:
        stopped.set()
        pool.shutdown(wait=False, cancel_futures=True)
        if not complete:
            with Session() as db:
                document = db.get(Document, document_id)
                if document and document.status in ('processing', 'enriching'):
                    document.status = 'partial' if document.extracted_data else 'failed'
                    document.error_message = 'Kết nối bị ngắt; các mục đã nhận được giữ lại. Có thể thử lại ảnh.'
                    document.updated_at = now()
                    db.commit()
