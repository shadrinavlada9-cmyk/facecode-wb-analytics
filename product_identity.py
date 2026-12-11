"""One product-identity policy for FACE CODE intake, runtime and every export.

Raw source keys remain intact. nmID is the product identity; normalized seller/CM
codes are only an unambiguous bridge when a source has no nmID. Older closed
classification epochs retain their signed interpretation before this cutover.
"""
import re
import json
import unicodedata
from decimal import Decimal,InvalidOperation
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

VERSION='facecode-identity-v1'
EFFECTIVE_FROM='2026-12-07'
UNKNOWN={'','Не определено','Не сопоставлено'}

class IdentityConflict(ValueError):
    def __init__(self,items):
        self.items=items
        super().__init__('PRODUCT IDENTITY HOLD: '+json.dumps(items,ensure_ascii=False,sort_keys=True))

def canonical_article(raw):
    text=' '.join(unicodedata.normalize('NFKC',str(raw or '')).upper().split())
    match=re.fullmatch(r'([A-Z0-9]+)\s*[/\-‐‑‒–—−]\s*([A-Z0-9]{2})',text)
    return '-'.join(match.groups()) if match else text

def nm_key(raw):
    if raw is None:return None
    text=str(raw).strip()
    try:
        if not re.fullmatch(r'\d+(?:\.0+)?',text):return None
        value=Decimal(text)
        return str(int(value)) if value>0 and value==value.to_integral_value() else None
    except (InvalidOperation,ValueError,OverflowError):return None

def complete_links(links,reference=None,excluded=()):
    """Keep explicit links; fill only missing links from a unique normalized key."""
    excluded=set(excluded);out={a:{n for v in ns if (n:=nm_key(v))} for a,ns in links.items()}
    by_code=defaultdict(set);raw_by_code=defaultdict(list)
    for article,ids in out.items():
        code=canonical_article(article)
        if code:
            by_code[code].update(ids-excluded);raw_by_code[code].append(article)
    refs=defaultdict(set)
    for article,ids in (reference or {}).items():refs[canonical_article(article)].update(n for v in ids if (n:=nm_key(v)) and n not in excluded)
    unresolved=[];filled=[]
    for article,ids in out.items():
        if len(ids-excluded)>1:unresolved.append({'article':article,'nm_ids':sorted(ids-excluded),'reason':'multiple explicit nmIDs'})
        if ids or not article:continue
        choices=by_code.get(canonical_article(article),set()) or refs.get(canonical_article(article),set())
        if len(choices)==1:out[article]=set(choices);filled.append(article)
        elif len(choices)>1:unresolved.append({'article':article,'nm_ids':sorted(choices),'reason':'ambiguous normalized seller/CM key'})
    if unresolved:raise IdentityConflict(unresolved)
    report={'version':VERSION,'raw_articles':len(out),'nm_ids':len(set().union(*out.values())) if out else 0,
        'alias_groups':{k:sorted(v) for k,v in raw_by_code.items() if len(v)>1},
        'canonical_collisions':{k:sorted(v) for k,v in by_code.items() if len(v)>1},'filled_articles':sorted(filled)}
    return out,report

def catalog_view(catalog):
    links,report=complete_links({a:v.get('nm_ids',[]) for a,v in catalog.items()})
    return {a:{**v,'nm_ids':sorted(links[a]),'cm':sorted({canonical_article(x) for x in v.get('cm',[]) if x})} for a,v in catalog.items()},report

def resolve_paths(mapping,catalog,valuation=None,strict=True):
    """Unify compatible attributes by nmID, without deriving an economic group."""
    result={a:tuple(v) for a,v in mapping.items()};by_nm=defaultdict(list);issues=[];changed=[]
    for article,item in catalog.items():
        ids=item.get('nm_ids',[])
        if len(ids)==1 and article in result:by_nm[ids[0]].append(article)
    economic=(valuation or {}).get('groups_by_article',{})
    for nm,articles in by_nm.items():
        paths={result[a] for a in articles}
        if len(paths)<2:continue
        # A WB "not matched" result can signal a brand/type conflict; it must
        # not be replaced by a category inferred from a different alias.
        candidates=[{p[i] for p in paths if p[i] not in (UNKNOWN if i<2 else {'','Не определено'})} for i in range(3)]
        econ={tuple(economic[a]) for a in articles if a in economic}
        if any(len(v)>1 for v in candidates) or len(econ)>1:
            issues.append({'nm_id':nm,'articles':sorted(articles),'paths':[list(p) for p in sorted(paths)],
                'valuation_paths':[list(p) for p in sorted(econ)],'reason':'conflicting confirmed attributes or valuation paths'})
            continue
        if valuation is not None and not all(a in economic for a in articles):
            issues.append({'nm_id':nm,'articles':sorted(articles),'reason':'missing accepted valuation identity'});continue
        chosen=tuple(next(iter(v)) if v else 'Не определено' for v in candidates)
        for article in articles:
            if result[article]!=chosen:result[article]=chosen;changed.append(article)
    if strict and issues:raise IdentityConflict(issues)
    return result,{'version':VERSION,'changed_articles':sorted(changed),'conflicts':issues}

def reference_matches(lookup,article,ids,required=True):
    """Primary-reference lookup with nmID precedence and collision detection."""
    ids={n for v in ids if (n:=nm_key(v))}
    direct={tuple(lookup['by_nm'][n]) for n in ids if n in lookup['by_nm']}
    rows={tuple(r) for r in lookup.get('by_code',{}).get(canonical_article(article),[])}
    if direct:refs=direct
    else:
        if any(row[0] and ids and row[0] not in ids for row in rows):
            if not required:return set()
            raise IdentityConflict([{'article':article,'nm_ids':sorted(ids),'reason':'reference nmID contradicts seller/CM link'}])
        refs={tuple(row[1:]) for row in rows}
        if not refs and article in lookup.get('by_key',{}):refs={tuple(lookup['by_key'][article])}
    paths={(('' if not r[1] else r[1] if r[1] in {'AW27','SS27'} else 'OLD'),r[2],r[4]) for r in refs}
    if len(paths)>1:raise IdentityConflict([{'article':article,'nm_ids':sorted(ids),'reference_paths':[list(p) for p in sorted(paths)],'reason':'conflicting primary reference groups'}])
    return refs

def fingerprint():return sha256(Path(__file__).read_bytes()).hexdigest()
