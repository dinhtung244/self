"""Fill missing IPA from Free Dictionary API; never generate pronunciation."""
import asyncio
import copy
import re
import time
from collections import OrderedDict
from functools import lru_cache
from threading import Lock
import eng_to_ipa
from urllib.parse import quote

import httpx

BASE_URL = 'https://api.dictionaryapi.dev/api/v2/entries/en/'

_CACHE = OrderedDict()
_CACHE_LOCK = Lock()

@lru_cache(maxsize=4096)
def cmu_ipa(word):
    # Exact dictionary entries only; never transcribe an unknown word or phrase.
    if not re.fullmatch(r"[a-z]+(?:[-'][a-z]+)*", word) or not eng_to_ipa.isin_cmu(word):
        return None
    variants = ['/' + text + '/' for text in eng_to_ipa.convert(word, retrieve_all=True, keep_punct=False)
                if text and '*' not in text]
    return {'status': 'found', 'provider': 'CMU Pronouncing Dictionary (US)',
            'variants': list(dict.fromkeys(variants)),
            'source_urls': ['https://github.com/cmusphinx/cmudict'],
            'license': {'name': 'CMUdict BSD-style'}} if variants else None


def _cached(word):
    with _CACHE_LOCK:
        found = _CACHE.get(word)
        if found and found[0] > time.monotonic():
            _CACHE.move_to_end(word)
            return copy.deepcopy(found[1])
        _CACHE.pop(word, None)
    return None


def _remember(word, result):
    if result['status'] == 'unavailable':
        return
    with _CACHE_LOCK:
        _CACHE[word] = (time.monotonic() + (300 if 'entries' not in result else 86400), copy.deepcopy(result))
        _CACHE.move_to_end(word)
        while len(_CACHE) > 1024:
            _CACHE.popitem(last=False)


def _parse(entries):
    variants, sources = [], []
    license_info = None
    if not isinstance(entries, list):
        raise ValueError('Invalid dictionary response')
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Invalid dictionary entry')
        texts = [entry.get('phonetic')]
        texts += [p.get('text') for p in entry.get('phonetics', []) if isinstance(p, dict)]
        for text in texts:
            if isinstance(text, str) and text.strip() and len(text.strip()) <= 255:
                if text.strip() not in variants:
                    variants.append(text.strip())
        for url in entry.get('sourceUrls', []):
            if isinstance(url, str) and url.startswith('https://en.wiktionary.org/') and url not in sources:
                sources.append(url)
        if isinstance(entry.get('license'), dict):
            license_info = entry['license']
    return {'status': 'found' if variants else 'not_found', 'provider': 'Free Dictionary API',
            'variants': variants, 'source_urls': sources, 'license': license_info}


async def _enrich(rows, include_examples=False):
    # Deduplicate lookups and leave handwritten/manually supplied IPA unchanged.
    words = dict.fromkeys(row.get('word', '').strip().casefold() for row in rows
                          if isinstance(row.get('word'), str) and row['word'].strip()
                          and (not (row.get('ipa') or '').strip()
                               or (include_examples and not (row.get('example') or '').strip())))
    results = {}
    semaphore = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=httpx.Timeout(6, connect=3),
                                 limits=httpx.Limits(max_connections=4)) as client:
        async def lookup(word):
            async with semaphore:
                cached = _cached(word)
                if cached is not None and (not include_examples or cached.get('entries') is not None or cached['status']=='not_found'):
                    results[word] = cached
                    return
                try:
                    response = await client.get(BASE_URL + quote(word, safe=''))
                    if response.status_code == 404:
                        results[word] = {'status': 'not_found'}
                    else:
                        response.raise_for_status()
                        entries = response.json()
                        results[word] = _parse(entries)
                        results[word]['entries'] = entries
                except (httpx.HTTPError, ValueError, TypeError):
                    results[word] = {'status': 'unavailable'}
                _remember(word, results[word])

        tasks = [asyncio.create_task(lookup(word)) for word in words]
        if tasks:
            # Dictionary outages must not fail or indefinitely delay image import.
            _, pending = await asyncio.wait(tasks, timeout=24)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    enriched = []
    for row in rows:
        row = dict(row)
        word = (row.get('word') or '').strip().casefold()
        dictionary = results.get(word, {'status': 'unavailable' if word else 'missing_word'})
        if include_examples:
            row['_dictionary_data'] = dictionary
        if (row.get('ipa') or '').strip():
            row['ipa_lookup'] = {'status': 'from_image'}
        else:
            info = {k: v for k, v in dictionary.items() if k != 'entries'}
            if info['status'] != 'found':
                info = cmu_ipa(word) or info
            row['ipa_lookup'] = info
            if info['status'] == 'found':
                row['ipa'] = info['variants'][0]
        enriched.append(row)
    return enriched


def fill_missing_ipa(rows):
    return asyncio.run(_enrich(rows))
