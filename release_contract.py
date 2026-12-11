"""Versioned computation contract in the existing controls envelope (schema stays 2)."""
from hashlib import sha256
from pathlib import Path
import json,re
CONTRACT='facecode-accepted-v1-fbs-unconfirmed'
HASH=re.compile(r'[0-9a-f]{64}\Z')
def canonical(value):return json.dumps(value,ensure_ascii=False,default=str,sort_keys=True,separators=(',',':')).encode('utf8')
def checksum(raw):return sha256(raw).hexdigest()
def metadata(payload,root,source_hashes):
    root=Path(root);public=root/'publication/github-demo'
    if (root/'period_classification.py').read_text(encoding='utf-8-sig')!=(public/'period_classification.py').read_text(encoding='utf-8-sig'):
        raise ValueError('Локальная и публичная версии недельной классификации различаются')
    if (root/'product_identity.py').read_bytes()!=(public/'product_identity.py').read_bytes():
        raise ValueError('Локальные и публичные правила идентификации различаются')
    names=('product_identity.py','model.py','runtime_model.py','protected_store.py','release_contract.py','period_classification.py','stock_valuation.py')
    return {'format':1,'contract':CONTRACT,'payload_sha256':checksum(canonical({k:v for k,v in payload.items() if k!='_classification_context'})),
        'reader_files':{name:checksum((public/name).read_bytes()) for name in names},
        'producer_files':{name:checksum((root/name).read_bytes()) for name in ('update.py','prepare_publish.py','accepted_state.py','classification.py','reference_refresh.py','brand_conflicts.py','stock_valuation.py','wb_product_types.py','product_identity.py')},
        # Bind fact snapshots and registry, not mutable QA/journal metadata.
        # A QA-only adoption must not create a different generation at the same release time.
        'source_files':{name:source_hashes[name] for name in ('daily.json','weekly.json','finance_registry.json')}}
def verify(manifest,payload):
    value=manifest.get('controls',{}).get('_compatibility')
    scoped=manifest.get('controls',{}).get('_classification_context') is not None
    if value is None:
        if scoped:raise ValueError('Нет контроля версии недельной классификации')
        return 'LEGACY_COMPATIBLE'
    if (not isinstance(value,dict) or set(value)!={'format','contract','payload_sha256','reader_files','producer_files','source_files'}
        or value['format']!=1 or value['contract']!=CONTRACT
        or value['payload_sha256']!=manifest['payload_sha256']
        or value['payload_sha256']!=checksum(canonical(payload))):
        raise ValueError('Несовместимая версия кода и данных')
    readers={'model.py','runtime_model.py','protected_store.py','release_contract.py','period_classification.py'}
    producers={'update.py','prepare_publish.py','accepted_state.py','classification.py','reference_refresh.py','brand_conflicts.py'}
    reader_shapes=(readers-{'period_classification.py'},readers,readers|{'stock_valuation.py'})
    reader_shapes=reader_shapes+tuple(x|{'product_identity.py'} for x in reader_shapes)
    if set(value['reader_files']) not in reader_shapes:
        raise ValueError('Неполный контроль версии reader')
    producer_shapes=({'update.py','prepare_publish.py','accepted_state.py'},producers-{'brand_conflicts.py'},producers,producers|{'stock_valuation.py','wb_product_types.py'})
    producer_shapes=producer_shapes+tuple(x|{'product_identity.py'} for x in producer_shapes)
    if set(value['producer_files']) not in producer_shapes:
        raise ValueError('Неполный контроль версии producer')
    scoped_readers=(readers,readers|{'stock_valuation.py'})
    scoped_producers=(producers-{'brand_conflicts.py'},producers,producers|{'stock_valuation.py','wb_product_types.py'})
    scoped_readers+=tuple(x|{'product_identity.py'} for x in scoped_readers)
    scoped_producers+=tuple(x|{'product_identity.py'} for x in scoped_producers)
    if scoped and (set(value['reader_files']) not in scoped_readers or set(value['producer_files']) not in scoped_producers):
        raise ValueError('Неполный контроль версии недельной классификации')
    separated=any('valuation' in e['qa'] for e in manifest.get('controls',{}).get('_classification_context',{}).get('weeks',[]))
    if separated and ('stock_valuation.py' not in value['reader_files'] or not {'stock_valuation.py','wb_product_types.py'}<=set(value['producer_files'])):
        raise ValueError('Нет контроля независимых групп оценки и источника WB')
    identity_reader='product_identity.py' in value['reader_files']
    identity_producer='product_identity.py' in value['producer_files']
    if identity_reader!=identity_producer:raise ValueError('Неполный контроль общей идентификации')
    if any('identity' in e['qa'] for e in manifest.get('controls',{}).get('_classification_context',{}).get('weeks',[])) and not identity_reader:
        raise ValueError('Нет контроля общей идентификации товаров')
    allowed={'daily.json','weekly.json','finance_registry.json','classification_active.json','classification_previous.json',
             'qa_daily.json','qa_weekly.json','operations/last_daily.json','operations/last_weekly.json','operations/accepted_state.json'}
    if not set(value['source_files'])<=allowed or not {'daily.json','weekly.json','finance_registry.json'}<=set(value['source_files']):
        raise ValueError('Неполный контроль принятых данных')
    if any(not isinstance(v,str) or not HASH.fullmatch(v) for group in ('reader_files','producer_files','source_files') for v in value[group].values()):
        raise ValueError('Некорректная контрольная сумма версии')
    return 'COMPATIBLE'
def cache_namespace(directory):
    directory=Path(directory)
    names=('product_identity.py','model.py','runtime_model.py','period_classification.py','protected_store.py','release_contract.py','runtime_bootstrap.py','stock_valuation.py')
    return CONTRACT+':'+checksum(canonical({n:checksum((directory/n).read_bytes()) for n in names if (directory/n).is_file()}))
