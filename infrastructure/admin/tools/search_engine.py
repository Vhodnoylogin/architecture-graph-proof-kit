"""Local multichannel retrieval: lexical, identifiers, tags, aliases and bounded fuzzy fallback.

Tags: сущность, инструменты, токены
No models, imports of indexed programs, execution or network calls. Corpus scope belongs to catalog.
"""
from __future__ import annotations
import ast
from bisect import bisect_left, bisect_right
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
import json
import hashlib
import math
import re
import sqlite3
import unicodedata
from porter_stemmer import PorterStemmer
import semantic_tags

VERSION = 4
# Unicode escapes preserve Russian lexical data; they are not translated prose.
STOP = set(('\u0447\u0442\u043e \u043a\u0430\u043a \u0433\u0434\u0435 \u043a\u043e\u0433\u0434\u0430 \u0435\u0441\u043b\u0438 \u0438\u043b\u0438 \u044d\u0442\u043e \u044d\u0442\u0430 \u044d\u0442\u043e\u0442 \u044d\u0442\u0438 \u0434\u043b\u044f \u043f\u0440\u0438 \u0431\u0435\u0437 \u043d\u0430\u0434 \u043f\u043e\u0434 \u043f\u0440\u043e \u0447\u0435\u0440\u0435\u0437 \u0447\u0442\u043e\u0431\u044b '
            '\u0434\u0435\u043b\u0430\u0442\u044c \u0441\u0434\u0435\u043b\u0430\u0442\u044c \u043d\u0430\u0434\u043e \u043d\u0443\u0436\u043d\u043e \u043c\u043e\u0436\u043d\u043e \u0435\u0441\u0442\u044c \u0431\u044b\u043b \u0431\u044b\u043b\u0430 \u0431\u044b\u043b\u0438 \u0431\u0443\u0434\u0435\u0442 \u0435\u0433\u043e \u0435\u0451 \u0438\u0445 \u043e\u043d\u0430 \u043e\u043d\u0438 \u043e\u043d\u043e \u0442\u0430\u043a '
            '\u0442\u0430\u043c \u0442\u0443\u0442 \u0443\u0436\u0435 \u0435\u0449\u0435 \u0435\u0449\u0451 \u0432\u0441\u0435 \u0432\u0441\u0451 the and for with how what a an to of in is are on').split())
TOKEN = re.compile(r'[\w]+', re.UNICODE)
@lru_cache(maxsize=32768)
def normalize(word):
    """English Porter stemming and legacy Russian folding; exact terms remain separate."""
    w = word.casefold().replace('\u0451', '\u0435')
    irregular = {'\u043f\u0443\u0442\u0438': '\u043f\u0443\u0442\u044c', '\u043f\u0443\u0442\u0435\u0439': '\u043f\u0443\u0442\u044c', '\u043f\u0443\u0442\u0435\u043c': '\u043f\u0443\u0442\u044c', '\u043f\u0443\u0442\u044f\u0445': '\u043f\u0443\u0442\u044c'}
    irregular.update({form: 'знание' for form in ('знание', 'знания', '\u0437\u043d\u0430\u043d\u0438\u0439', '\u0437\u043d\u0430\u043d\u0438\u044e', '\u0437\u043d\u0430\u043d\u0438\u0435\u043c', '\u0437\u043d\u0430\u043d\u0438\u0438', '\u0437\u043d\u0430\u043d\u0438\u044f\u043c', '\u0437\u043d\u0430\u043d\u0438\u044f\u043c\u0438', '\u0437\u043d\u0430\u043d\u0438\u044f\u0445')})
    if w in irregular:
        return irregular[w]
    if re.fullmatch('[\u0430-\u044f]+', w):
        for suffix in ('\u0435\u043d\u0438\u044f\u043c\u0438', '\u0430\u043d\u0438\u044f\u043c\u0438', '\u0435\u043d\u0438\u0435', '\u0435\u043d\u0438\u044f', '\u0435\u043d\u0438\u044e', '\u0435\u043d\u0438\u0439',
                       '\u0438\u044f\u043c\u0438', '\u0430\u043c\u0438', '\u044f\u043c\u0438', '\u043e\u0433\u043e', '\u0435\u043c\u0443', '\u044b\u043c\u0438', '\u0438\u043c\u0438', '\u0430\u0442\u044c', '\u0438\u0442\u044c', '\u044f\u0442\u044c',
                       '\u0430\u0445', '\u044f\u0445', '\u043e\u043c', '\u0435\u043c', '\u043e\u0439', '\u0438\u0439', '\u044b\u0439', '\u0430\u044f', '\u043e\u0435', '\u044b\u0435', '\u043e\u0432', '\u0430\u043c',
                       '\u044f\u043c', '\u044b', '\u0438', '\u0430', '\u044f', '\u0435', '\u0443', '\u044e', '\u043e'):
            if w.endswith(suffix) and len(w) - len(suffix) >= 3:
                return w[:-len(suffix)]
    elif re.fullmatch('[a-z]+', w):
        return PorterStemmer().stem(w, 0, len(w) - 1)
    return w


def words(text):
    tokens = TOKEN.findall(text.casefold().replace('\u0451', '\u0435'))
    return list(dict.fromkeys(tokens + [part for token in tokens if '_' in token for part in token.split('_') if part]))


class QueryTerms(list):
    """Searchable votes with the original contiguous token stream for phrase matching."""


def query_terms(query):
    explicit = {w for flag in re.findall(r'(?<!\w)--?[A-Za-z][\w-]*', query) for w in words(flag)}
    terms = list(dict.fromkeys(w for w in TOKEN.findall(query.casefold().replace('\u0451', '\u0435')) if w in explicit or len(w) > 1 and w not in STOP))
    # A short/opaque canonical ID can be valid even without lexical votes.
    if not terms and (not query.strip() or re.search(r'\s', query.strip())):
        raise ValueError('query must contain searchable words')
    if len(terms) > 32 or len(query) > 2000:
        raise ValueError('query exceeds 32 terms or 2000 characters')
    result = QueryTerms(terms)
    result.source_text = query
    result.source_tokens = TOKEN.findall(query.casefold().replace('\u0451', '\u0435'))
    return result


class AliasPatterns(dict):
    def __bool__(self):
        return bool(dict.__len__(self) or getattr(self, 'identifiers', None))


def sense_key(canonical):
    return '@sense:' + semantic_tags.normalize(canonical)


def patterns(dictionary):
    """Only uniquely identified, whole equivalent phrases become concept hints."""
    out = AliasPatterns()
    out.exact = {}
    # IDs are identifiers, not phrases produced by discarding punctuation.
    literal = set(dictionary.senses)
    out.dictionary = dictionary
    for sense in dictionary.senses.values():
        for phrase in (sense.id, *dictionary.expand_tag(sense.id)):
            if phrase == sense.id or re.search(r'[^\w\s]', phrase):
                literal.add(phrase)
                continue
            exact = tuple(TOKEN.findall(phrase.casefold().replace('\u0451','\u0435')))
            key = tuple(normalize(w) for w in TOKEN.findall(phrase.casefold()))
            if key:
                out.setdefault(key, set()).add(sense.id)
                out.exact.setdefault(exact, set()).add(sense.id)
    # Exact legacy aliases remain compatible; topic prefixes are not synonyms.
    for tag, _, hints in dictionary.legacy_vocab:
        for hint in hints:
            if hint.startswith('=') and dictionary.resolve(hint[1:]).canonical_id == tag:
                if dictionary.resolve(hint[1:]).reason == 'canonical_id' or re.search(r'[^\w\s]', hint[1:]):
                    literal.add(hint[1:]); continue
                key = tuple(normalize(w) for w in TOKEN.findall(hint[1:].casefold()))
                if key:
                    out.setdefault(key, set()).add(tag)
                    out.exact.setdefault(tuple(TOKEN.findall(hint[1:].casefold())),set()).add(tag)
    literals = sorted({unicodedata.normalize('NFC', phrase).casefold() for phrase in literal}, key=lambda value:(-len(value),value))
    literal_patterns = [r'(?:[ \t]+|[ \t]*\r?\n[ \t]*)'.join(re.escape(part) for part in value.split()) for value in literals]
    prefix, suffix = r'(?<![\w./:+-])', r'(?!\w|[./:+-]\w)'
    out.identifiers = re.compile(prefix + r'(?=(?:' + '|'.join(literal_patterns) + ')' + suffix + ')') if literals else None
    out.literal_patterns = {}
    for value, expression in zip(literals, literal_patterns):
        out.literal_patterns.setdefault(value[0], []).append(re.compile(prefix + expression + suffix))
    return out


def literal_matches(text, aliases):
    """Exact identifiers/punctuated aliases retain accents, punctuation and NFC identity."""
    text = unicodedata.normalize('NFC', text).casefold()
    if aliases.identifiers:
        for start in aliases.identifiers.finditer(text):
            # Lookahead retains overlap; first-character buckets retain nested literals.
            matches = []
            for expression in aliases.literal_patterns.get(text[start.start()], ()):
                match = expression.match(text, start.start())
                if match: matches.append(match)
            # A canonical ID is one opaque token: c is not the ID in c++ or c#.
            # Complete nested aliases (C++ within C++ compiler) still survive.
            token_end = max((match.start() + len(match[0].split()[0]) for match in matches),
                            default=start.start())
            for match in matches:
                resolved = aliases.dictionary.resolve(match[0])
                if resolved.reason == 'canonical_id' and match.end() < token_end:
                    continue
                if resolved.canonical_id: yield match, resolved.canonical_id


def phrase_matches(text, aliases):
    """Yield token-offset matches without inventing phrases across text boundaries.

    One ordinary wrapped line is allowed; punctuation and blank lines are boundaries.
    All overlapping document matches survive. Query interpretation chooses separately.
    """
    text = unicodedata.normalize('NFC', text).casefold()
    spans = list(TOKEN.finditer(text))
    raw = [m[0].replace('\u0451','\u0435') for m in spans]
    tokens = [normalize(w) for w in raw]
    lengths = sorted({len(key) for key in aliases}, reverse=True)
    found = []
    for i in range(len(spans)):
        for size in lengths:
            if i + size > len(spans): continue
            if any(not re.fullmatch(r'[ \t]*(?:\r?\n[ \t]*)?', text[spans[j].end():spans[j+1].start()])
                   for j in range(i, i+size-1)):
                continue
            ids = aliases.exact.get(tuple(raw[i:i+size]), aliases.get(tuple(tokens[i:i+size]), ()))
            if len(ids) == 1:
                found.append((i, size, next(iter(ids)), text[spans[i].start():spans[i+size-1].end()]))
    if aliases.identifiers:
        starts, ends = [m.start() for m in spans], [m.end() for m in spans]
        for match, tag in literal_matches(text, aliases):
            # IDs may start with punctuation. Locate the first covered lexical token.
            first, last = bisect_left(starts, match.start()), bisect_right(ends, match.end())
            if last > first:
                found.append((first, last-first, tag, match[0]))
    return spans, found


def concepts(text, aliases):
    return ({sense_key(tag) for _, _, tag, _ in phrase_matches(text, aliases)[1]}
            | {sense_key(tag) for _, tag in literal_matches(text, aliases)})


def identifier_concepts(text, aliases):
    """Exact identifier components are naming hints, without lossy alias punctuation folding."""
    parts = re.split(r'[/\\\s]+', unicodedata.normalize('NFC', text).casefold())
    parts = [part.rsplit('.', 1)[0] if part.endswith(('.py', '.ps1', '.sh', '.md', '.json')) else part
             for part in parts]
    found = concepts(' '.join(parts), aliases)
    for part in parts:
        whole = aliases.dictionary.resolve(part)
        variants = {part} if whole.reason == 'canonical_id' else set(re.split('[-_]', part))
        for variant in variants:
            resolution = aliases.dictionary.resolve(variant)
            if resolution.status == 'resolved' and resolution.reason == 'canonical_id':
                found.add(sense_key(resolution.canonical_id))
    return found


def groups(terms, dictionary=None):
    dictionary = dictionary or semantic_tags.load_dictionary()
    aliases = patterns(dictionary)
    result, position, seen = [], 0, set()
    text = getattr(terms, 'source_text', ' '.join(getattr(terms, 'source_tokens', terms)))
    spans, matches = phrase_matches(text, aliases)
    stream = [m[0].replace('\u0451','\u0435') for m in spans]
    # Pure-punctuation IDs have no lexical token but remain valid exact sense votes.
    for match, tag in literal_matches(text, aliases):
        if not TOKEN.search(match[0]):
            key = sense_key(tag)
            if key not in seen:
                result.append((match[0], match[0], {key})); seen.add(key)
    by_position = {}
    for start, size, tag, phrase in matches:
        # Raw exact identifiers win ties over linguistic hints.
        exact = dictionary.resolve(phrase).reason == 'canonical_id'
        by_position.setdefault(start, []).append((size, exact, tag, phrase))
    while position < len(stream):
        choices = by_position.get(position, [])
        matched = max(choices, key=lambda item: (item[0], item[1])) if choices else None
        if matched:
            size, _, canonical, phrase = matched
            # The concept ID is a retrieval hint, not a proof of source meaning.
            key = sense_key(canonical)
            if key not in seen:
                expansion = {key}
                # A word remains a literal query inside a longer sense phrase.
                # Exact word keys avoid turning Porter collisions into sense aliases.
                if size == 1 and dictionary.resolve(phrase).reason != 'canonical_id':
                    expansion.add('@word:' + phrase)
                result.append((phrase, normalize(phrase), expansion))
                seen.add(key)
            position += size
        else:
            term = stream[position]
            if term in terms and term not in seen:
                result.append((term, normalize(term), {normalize(term)}))
                seen.add(term)
            position += 1
    return result


def interfaces(path, text):
    """Static interfaces only. Functions are library symbols, not runnable tools."""
    if path.suffix != '.py':
        return []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            signature = node.name
            if not isinstance(node, ast.ClassDef):
                signature += '(' + ast.unparse(node.args) + ')'
            doc = ast.get_docstring(node) or ''
            # Keep summaries bounded, exact full node remains available from source.
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            out.append((first, node.end_lineno, 'symbol', node.name,
                        signature + ('\n' + doc[:1600] if doc else '')))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {'add_argument', 'add_parser'}:
            names = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if names:
                help_text = next((kw.value.value for kw in node.keywords if kw.arg == 'help' and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)), '')
                out.append((node.lineno, node.end_lineno, 'cli', ' '.join(names), help_text))
    return out


def install(con, metadata, inventory, dictionary=None):
    con.execute('DROP TABLE IF EXISTS retrieval_units')
    con.execute('CREATE TABLE retrieval_units(id INTEGER PRIMARY KEY,kind TEXT,endLine INTEGER,names TEXT,tags TEXT)')
    con.executemany('INSERT INTO retrieval_units VALUES(?,?,?,?,?)', metadata)
    con.execute('CREATE TABLE IF NOT EXISTS search_meta(key TEXT PRIMARY KEY,value TEXT)')
    con.execute('DELETE FROM search_meta')
    con.executemany('INSERT INTO search_meta VALUES(?,?)', [('version', str(VERSION)), ('inventory', json.dumps(inventory, sort_keys=True))])
    con.execute('INSERT INTO search_meta VALUES(?,?)', ('generation', generation(inventory)))
    dictionary = dictionary or semantic_tags.load_dictionary()
    con.execute('INSERT INTO search_meta VALUES(?,?)', ('dictionary', json.dumps(dictionary.to_dict(), ensure_ascii=False)))
    aliases = patterns(dictionary)
    con.execute('DROP TABLE IF EXISTS retrieval_features')
    con.execute('DROP TABLE IF EXISTS retrieval_postings')
    con.execute('CREATE TABLE retrieval_features(id INTEGER PRIMARY KEY, features TEXT NOT NULL)')
    con.execute('CREATE TABLE retrieval_postings(term TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY(term,id)) WITHOUT ROWID')
    meta = {r[0]: r[1:] for r in metadata}
    for rid, path, line, head, body in con.execute('SELECT rowid,path,line,head,body FROM pages').fetchall():
        kind, end, names, tags = meta.get(rid, ('section', 0, '', ''))
        doc = document(path, line, head, body, kind, names, tags, aliases)
        features = {key: sorted(value) if isinstance(value, (set, frozenset)) else value
                    for key, value in doc.items() if key not in {'path','line','head','body'}}
        con.execute('INSERT INTO retrieval_features VALUES(?,?)', (rid, json.dumps(features, ensure_ascii=False)))
        con.executemany('INSERT INTO retrieval_postings VALUES(?,?)',
                        [(term, rid) for term in doc['norm'] | doc['tags'] | doc['named_norm']])
    con.execute('CREATE INDEX retrieval_postings_id ON retrieval_postings(id)')
    counts = {table: con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
              for table in ('pages', 'retrieval_units', 'retrieval_features', 'retrieval_postings')}
    con.execute('INSERT INTO search_meta VALUES(?,?)', ('counts', json.dumps(counts, sort_keys=True)))


def generation(inventory):
    return hashlib.sha256(json.dumps({'version': VERSION, 'inventory': inventory},
                                     sort_keys=True).encode('utf-8')).hexdigest()


def validate(con, *, deep=False):
    """Check disposable index structure; deep mode recomputes features and postings.

    Counts/generation are cheap consistency markers, not authentication. An intact
    transactional build should pass; callers may rebuild derived data on failure.
    """
    errors = []
    try:
        meta = dict(con.execute('SELECT key,value FROM search_meta'))
        if meta.get('version') != str(VERSION): errors.append('index version mismatch')
        if meta.get('generation') != generation(json.loads(meta['inventory'])):
            errors.append('index generation mismatch')
        counts = json.loads(meta['counts'])
        for table in ('pages', 'retrieval_units', 'retrieval_features', 'retrieval_postings'):
            if con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] != counts.get(table):
                errors.append(table + ' count mismatch')
        if counts.get('pages') != counts.get('retrieval_features') or counts.get('pages') != counts.get('retrieval_units'):
            errors.append('unit/feature coverage mismatch')
        if deep:
            if con.execute('PRAGMA quick_check').fetchone()[0] != 'ok': errors.append('SQLite structural integrity failure')
            dictionary = semantic_tags.TagDictionary.from_dict(json.loads(meta['dictionary']))
            aliases = patterns(dictionary)
            for table in ('retrieval_features', 'retrieval_units', 'retrieval_postings'):
                if con.execute('SELECT 1 FROM ' + table + ' r LEFT JOIN pages p ON r.id=p.rowid WHERE p.rowid IS NULL LIMIT 1').fetchone():
                    errors.append(table + ' orphan rows')
            for rid, path, line, head, body in con.execute('SELECT rowid,path,line,head,body FROM pages'):
                unit = con.execute('SELECT kind,endLine,names,tags FROM retrieval_units WHERE id=?', (rid,)).fetchone()
                feature = con.execute('SELECT features FROM retrieval_features WHERE id=?', (rid,)).fetchone()
                if unit is None or feature is None:
                    errors.append('missing unit/feature ' + str(rid)); continue
                kind, end, names, tags = unit
                expected = document(path,line,head,body,kind,names,tags,aliases)
                serialized = {k: sorted(v) if isinstance(v,(set,frozenset)) else v
                              for k,v in expected.items() if k not in {'path','line','head','body'}}
                if json.loads(feature[0]) != serialized: errors.append('feature mismatch ' + str(rid))
                postings = {r[0] for r in con.execute('SELECT term FROM retrieval_postings WHERE id=?', (rid,))}
                if postings != expected['norm'] | expected['tags'] | expected['named_norm']:
                    errors.append('posting mismatch ' + str(rid))
    except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append('invalid derived index: ' + str(exc))
    return errors


def document(path, line, head, body, kind, names, tags, aliases=None):
    identifiers = (path + ' ' + names).casefold().replace('\\', '/')
    raw, norm, named, tagset = token_sets(head, body, identifiers, tags)
    if aliases:
        norm = norm | concepts(head+'\n\n'+body, aliases)
    norm = norm | {'@word:' + word for word in raw}
    if tags.startswith('['):
        tagset = frozenset(sense_key(tag) for tag in json.loads(tags))
    elif aliases:
        tagset = tagset | concepts(tags,aliases)
    named_norm = {normalize(w) for w in named}
    named_norm |= {'@word:' + word for word in named}
    head_norm = {normalize(w) for w in words(head)}
    basename = identifiers.rsplit('/', 1)[-1]
    interface_name = {normalize(w) for w in words(basename)}
    if aliases:
        named_norm |= identifier_concepts(identifiers, aliases)
        head_norm |= concepts(head, aliases)
        interface_name |= identifier_concepts(basename, aliases)
    return dict(path=path, line=int(line), head=head, body=body, kind=kind, identifiers=identifiers,
                raw=raw, norm=norm, named=set(named), named_norm=named_norm,
                tags=tagset, head_norm=head_norm, interface_name=interface_name)


@lru_cache(maxsize=1024)
def token_sets(head, body, identifiers, tags):
    raw = frozenset(words(head + '\n' + body))
    return raw, frozenset(normalize(w) for w in raw), frozenset(words(identifiers)), frozenset(normalize(w) for w in words(tags))


def candidates(con, terms, *, exhaustive=False, hydrate=True, body_limit=None, body_filter=None):
    """Read dictionary, pages and features from one transaction, preserving caller ownership."""
    owned = not con.in_transaction
    if owned: con.execute('BEGIN')
    try:
        return _candidates(con,terms,exhaustive=exhaustive,hydrate=hydrate,body_limit=body_limit,body_filter=body_filter)
    finally:
        if owned: con.rollback()


def _candidates(con, terms, *, exhaustive=False, hydrate=True, body_limit=None, body_filter=None):
    """Union all posting channels before ranking; full scan is the compatibility oracle.

    Persistent features avoid reparsing the corpus in each CLI process. No hidden candidate cap.
    Fuzzy fallback still examines every eligible identifier when lexical channels find nothing.
    """
    try:
        config = dict(con.execute('SELECT key,value FROM search_meta'))
    except sqlite3.OperationalError:
        config = {}
    dictionary = semantic_tags.TagDictionary.from_dict(json.loads(config['dictionary'])) if 'dictionary' in config else semantic_tags.load_dictionary()
    if isinstance(terms, QueryTerms): terms.dictionary = dictionary
    query = groups(terms, dictionary)
    if not query: raise ValueError('query must contain searchable words or a known canonical ID')
    total = con.execute('SELECT COUNT(*) FROM pages').fetchone()[0]
    freq, selected = Counter(), set()
    try:
        stored = (not exhaustive and con.execute('SELECT COUNT(*) FROM retrieval_features').fetchone()[0] == total
                  and dict(con.execute('SELECT key,value FROM search_meta')).get('version') == str(VERSION))
    except sqlite3.OperationalError:
        stored = False
    if stored:
        for i, (_, _, expansion) in enumerate(query):
            ids = set()
            # Bound each SQL statement, not the set of candidates.
            values = sorted(expansion)
            for start in range(0, len(values), 400):
                chunk = values[start:start+400]
                ids.update(r[0] for r in con.execute('SELECT id FROM retrieval_postings WHERE term IN (' + ','.join('?'*len(chunk)) + ')', chunk))
            freq[i] = len(ids)
            selected |= ids
        docs = []
        # With no lexical candidates preserve exhaustive identifier typo fallback.
        ids = sorted(selected) if selected else None
        batches = [ids[start:start+400] for start in range(0,len(ids),400)] if ids else [None]
        for batch in batches:
            where = ' WHERE p.rowid IN (' + ','.join('?'*len(batch)) + ')' if batch else ''
            sql = 'SELECT p.rowid,p.path,p.line,p.head,f.features FROM pages p JOIN retrieval_features f ON p.rowid=f.id' + where
            for rid, path, line, head, raw in con.execute(sql, batch or []):
                doc = json.loads(raw)
                for key in ('raw','norm','named','named_norm','tags','head_norm','interface_name'):
                    doc[key] = frozenset(doc[key])
                doc.update(id=rid,path=path,line=int(line),head=head,body='')
                docs.append(doc)
    else:
        aliases = patterns(dictionary)
        try: metadata = {r[0]: r[1:] for r in con.execute('SELECT id,kind,endLine,names,tags FROM retrieval_units')}
        except sqlite3.OperationalError: metadata = {}
        docs = []
        for rid, path, line, head, body in con.execute('SELECT rowid,path,line,head,body FROM pages'):
            kind, end, names, tags = metadata.get(rid, ('section',0,'',''))
            doc = document(path,line,head,body,kind,names,tags,aliases)
            doc['id'] = rid
            doc['body'] = ''
            for i, (_, _, expansion) in enumerate(query):
                if expansion & (doc['norm'] | doc['tags'] | doc['named_norm']): freq[i] += 1
            docs.append(doc)
    ranked = rank_documents(docs, terms, query, freq, total)

    def load_bodies(wanted):
        for start in range(0, len(wanted), 400):
            batch = wanted[start:start+400]
            yield from con.execute('SELECT rowid,body FROM pages WHERE rowid IN (' + ','.join('?'*len(batch)) + ')', batch)

    return format_candidates(ranked, load_bodies, hydrate, body_limit, body_filter)


def file_candidates(rows, metadata, terms, dictionary, *, hydrate=True, body_limit=None, body_filter=None):
    """Rank one scoped file snapshot without using a database engine."""
    if isinstance(terms, QueryTerms):
        terms.dictionary = dictionary
    query = groups(terms, dictionary)
    if not query:
        raise ValueError('query must contain searchable words or a known canonical ID')
    aliases = patterns(dictionary)
    docs, freq = [], Counter()
    for row, unit in zip(rows, metadata, strict=True):
        path, line, head, body = row
        rid, kind, _, names, tags = unit
        doc = document(path, line, head, body, kind, names, tags, aliases)
        doc.update(id=rid, body='')
        terms_in_doc = doc['norm'] | doc['tags'] | doc['named_norm']
        for i, (_, _, expansion) in enumerate(query):
            if expansion & terms_in_doc:
                freq[i] += 1
        docs.append(doc)
    ranked = rank_documents(docs, terms, query, freq, len(rows))
    return format_candidates(ranked, lambda wanted: ((rid, rows[rid-1][3]) for rid in wanted),
                             hydrate, body_limit, body_filter)


def rank_documents(docs, terms, query, freq, total):
    ranked = []
    for d in docs:
        score, count = 0.0, 0
        for i, (term, n, expansion) in enumerate(query):
            matched = bool(expansion & (d['norm'] | d['tags'] | d['named_norm']))
            count += matched
            weight = 1 + math.log(1 + total / (1 + freq[i]))
            score += weight * (8 * (term in d['named']) + 5 * bool(expansion & d['named_norm'])
                + 10 * bool(expansion & d['interface_name']) + 4 * (term in d['raw'])
                + 2 * (n in d['norm']) + bool(expansion & d['norm']) + 2 * bool(expansion & d['tags']))
        if not count: continue
        score += 2 * sum(bool(expansion & d['head_norm']) for _, _, expansion in query)
        path = d['path']
        tier = 2 if '/sessions/' in path else 1 if '/chats/' in path or '/history/' in path else 0
        ranked.append((-count,-score,tier,path,d['line'],d['head'],d['body'],d['id']))
    if not ranked and len(terms) == 1 and len(terms[0]) >= 5:
        needle = terms[0]
        def trigram(word): return {word[i:i+3] for i in range(max(0,len(word)-2))}
        qgrams = trigram(needle)
        for d in docs:
            if d['kind'] not in {'symbol','cli','tool','profile','skill'}: continue
            near = max((SequenceMatcher(None,needle,w).ratio() for w in d['named']
                if abs(len(w)-len(needle)) <= 2 and len(qgrams & trigram(w)) / max(1,len(qgrams | trigram(w))) >= .35),default=0)
            if near >= .84:
                ranked.append((0,-near,3,d['path'],d['line'],d['head']+' [identifier typo candidate]',d['body'],d['id']))
    return sorted(ranked)


def format_candidates(ordered, load_bodies, hydrate, body_limit, body_filter):
    if hydrate:
        eligible = [r for r in ordered if body_filter is None or body_filter(r[3])]
        count = len(eligible) if body_limit is None else max(0, body_limit)
        wanted = [r[-1] for r in eligible[:count]]
        bodies = dict(load_bodies(wanted))
        return [(path,line,head,body,' '.join(body.split())[:220])
                for _,_,_,path,line,head,_,rid in ordered
                for body in [bodies.get(rid, '')]]
    return [(path,line,head,'','') for _,_,_,path,line,head,_,_ in ordered]


def excerpt(text, query, max_chars=2800, dictionary=None):
    """Literal complete blocks and neighbours; fences/tables/paragraphs never split.

    Returns text and inclusive relative line spans. Omitted material is explicit. Required maps
    never use this function. This is evidence selection, not a summary or proof of completeness.
    """
    lines = text.splitlines()
    if len(text) <= max_chars:
        return text, [(1, max(1, len(lines)))], False
    blocks, start, fence = [], 0, None
    for i, line in enumerate(lines):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if marker:
            if fence is None:
                fence = (marker[1][0], len(marker[1]))
            elif marker[1][0] == fence[0] and len(marker[1]) >= fence[1] and not marker[2].strip():
                fence = None
        if not line.strip() and fence is None:
            if i > start: blocks.append((start, i, '\n'.join(lines[start:i])))
            start = i + 1
    if start < len(lines): blocks.append((start, len(lines), '\n'.join(lines[start:])))
    dictionary = dictionary or semantic_tags.load_dictionary()
    q = groups(query_terms(query),dictionary)
    aliases = patterns(dictionary)
    scores = [sum(bool(exp & ({normalize(w) for w in words(b)} | {'@word:' + w for w in words(b)} | concepts(b,aliases))) for _, _, exp in q) for _, _, b in blocks]
    chosen, size = set(), 0
    for index in sorted(range(len(blocks)), key=lambda i: (-scores[i], i)):
        if not scores[index]: continue
        if index in chosen: continue
        cost = len(blocks[index][2]) + (2 if chosen else 0)
        if size + cost > max_chars: continue
        chosen.add(index)
        size += cost
        # Relevant whole blocks take precedence over optional neighbouring paragraphs.
    for index in sorted(chosen.copy()):
        for neighbor in (index-1, index+1):
            if not 0 <= neighbor < len(blocks) or neighbor in chosen: continue
            cost = len(blocks[neighbor][2]) + 2
            if size + cost <= max_chars:
                chosen.add(neighbor)
                size += cost
    if not chosen:
        return '', [], True
    spans = [(blocks[i][0]+1, blocks[i][1]) for i in sorted(chosen)]
    return '\n\n'.join(blocks[i][2] for i in sorted(chosen)), spans, len(chosen) != len(blocks)
