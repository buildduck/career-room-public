"""Bounded, metadata-only material graph. Folders and links never register facts.

Shared collection IDs are ``collection:<type>``; personal collections use
``collection:personal:<type>``. Only explicit user links connect an experience
to a document. Containment means storage/classification, never proof.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import unicodedata
import uuid

from interviews import ConflictError


MAX_NODES = 400
MAX_EDGES = 1600
MAX_GROUPS = 100
MAX_MANUAL_EDGES = 800
MAX_REQUESTS = 4096  # Refuse new requests at capacity; never evict retry receipts.
MAX_SETTINGS_BYTES = 2 * 1024 * 1024
_SETTING_ID = 'experience_map'
_TYPES = {'resume': '이력서', 'portfolio': '포트폴리오', 'application': '지원서',
          'experience': '경험 자료', 'reference': '참고자료', 'posting': '채용 공고',
          'certificate': '증빙 자료', 'unassigned': '아직 묶지 않은 자료'}
_FIELDS = {'importance': {'node_id', 'value'}, 'position': {'node_id', 'x', 'y'},
           'create_group': {'title', 'document_ids', 'scope'},
           'link': {'source_id', 'target_id'}, 'unlink': {'edge_id'}}
_UNAVAILABLE = '노드를 사용할 수 없습니다. 최신 지도와 자료 사용 범위를 확인해 주세요.'

# A document-derived claim is usable only while the selected original and scope
# still match; this also applies to user corrections which retain that provenance.
_LIVE_SOURCE = """ AND (kind!='memories' OR json_extract(data,'$.source_document_id') IS NULL OR EXISTS (
    SELECT 1 FROM records d WHERE d.kind='career_documents'
    AND d.id=json_extract(records.data,'$.source_document_id')
    AND json_extract(d.data,'$.status')='active'
    AND json_extract(d.data,'$.scope') IN ('shared','personal')
    AND coalesce(json_extract(d.data,'$.doc_type'),'')!='posting'
    AND coalesce(json_extract(d.data,'$.source_type'),'') NOT IN ('assistant','ai_generated','ai','interview_practice')
    AND (json_extract(records.data,'$.scope')='personal' OR json_extract(d.data,'$.scope')='shared')
    AND json_extract(d.data,'$.sha256') IS json_extract(records.data,'$.source_sha256')
    AND content_sha(json_extract(d.data,'$.text'))=json_extract(records.data,'$.source_text_sha256'))) """

# Only bounded scalar metadata crosses the SQLite boundary. The path is reduced
# to a basename before it can become a label or searchable text.
_METADATA_SQL = """WITH projected AS (
    SELECT kind AS source_kind, id AS source_id, json_extract(data,'$.scope') AS scope,
        substr(CASE WHEN json_type(data,'$.source.title')='text' AND trim(json_extract(data,'$.source.title'))!=''
            THEN json_extract(data,'$.source.title')
            WHEN json_type(data,'$.title')='text' THEN json_extract(data,'$.title') ELSE '' END,1,200) AS title,
        map_basename(substr(CASE WHEN json_type(data,'$.source.path')='text'
            THEN json_extract(data,'$.source.path') ELSE '' END,-240)) AS basename,
        substr(CASE WHEN json_type(data,'$.doc_type')='text'
            THEN json_extract(data,'$.doc_type') ELSE 'reference' END,1,80) AS doc_type,
        CASE WHEN kind='memories' AND json_type(data,'$.content')='text'
            THEN substr(json_extract(data,'$.content'),1,800) ELSE '' END AS content
    FROM records WHERE length(id) BETWEEN 1 AND 160 AND json_extract(data,'$.status')='active'
        AND (kind='career_documents' OR (kind='memories' AND json_extract(data,'$.kind')='experience'))
        AND (json_extract(data,'$.scope')='shared' OR (:personal AND json_extract(data,'$.scope')='personal'))
        """ + _LIVE_SOURCE + """
), metadata AS (
    SELECT source_kind, source_id, scope,
        CASE WHEN source_kind='memories' THEN 'memory:' ELSE 'document:' END || source_id AS id,
        CASE WHEN source_kind='memories' THEN coalesce(nullif(map_clean(content,80),''),'경험 기록')
            ELSE coalesce(nullif(map_clean(title,200),''),nullif(map_clean(basename,200),''),'자료') END AS label,
        CASE WHEN source_kind='memories' THEN content
            ELSE '보관한 참고자료입니다. 개인 경험·성과로 자동 확인된 자료가 아닙니다.' END AS description,
        coalesce(nullif(map_clean(doc_type,80),''),'reference') AS doc_type,
        CASE WHEN map_clean(doc_type,80)='past_application' THEN 'application'
            WHEN map_clean(doc_type,80) IN ('resume','portfolio','application','experience','reference','posting','certificate')
            THEN map_clean(doc_type,80) ELSE 'reference' END AS bucket
    FROM projected
) """


def _text(value, name, maximum):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or not value.strip() or value != value.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError(f'{name}: 비어 있지 않은 {maximum}자 이하 문자열이 필요합니다.')
    return value


def _coordinate(value):
    return type(value) in (int, float) and -5000 <= value <= 5000 and math.isfinite(value)


def _clean(value, limit):
    return ' '.join(''.join(c for c in (value or '') if ord(c) >= 32 and ord(c) != 127).split())[:limit]


def _collection(scope, doc_type):
    return 'collection:' + ('personal:' if scope == 'personal' else '') + doc_type


def _edge(source, target, label, origin, relation='contains'):
    identity = json.dumps([source, target, origin, relation], ensure_ascii=False)
    return dict(id=origin + ':' + hashlib.sha256(identity.encode()).hexdigest()[:32],
                source=source, target=target, label=label, origin=origin, relation=relation)


class MaterialsMap:
    def __init__(self, store):
        self.store = store
        with store.lock:
            store.db.create_function('map_clean', 2, _clean, deterministic=True)
            store.db.create_function('map_basename', 1,
                lambda value: value.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1], deterministic=True)
            store.db.create_function('map_fold', 1,
                lambda value: unicodedata.normalize('NFC', value or '').casefold(), deterministic=True)

    @contextmanager
    def _read_transaction(self):
        # Several bounded projections must see one snapshot across processes too.
        with self.store.lock:
            db = self.store.db
            owner = not db.in_transaction
            if owner:
                db.execute('BEGIN')
            try:
                yield db
            except Exception:
                if owner:
                    db.rollback()
                raise
            else:
                if owner:
                    db.commit()

    def _state(self, db):
        row = db.execute("""SELECT CASE WHEN length(CAST(data AS BLOB)) <= ? THEN data END
            FROM records WHERE kind='settings' AND id=?""", (MAX_SETTINGS_BYTES, _SETTING_ID)).fetchone()
        state = (json.loads(row[0]) if row and row[0] is not None else
                 dict(id=_SETTING_ID, revision=0, importance={}, positions={}, groups=[], manual_edges=[], requests={}))
        if row and row[0] is None:
            raise ValueError('자료 지도 설정의 크기 한도를 초과했습니다.')
        if (not isinstance(state, dict) or state.get('id') != _SETTING_ID
                or type(state.get('revision')) is not int or state['revision'] < 0):
            raise ValueError('자료 지도 설정 형식 오류')
        for key, typ, limit in [('importance', dict, MAX_REQUESTS), ('positions', dict, MAX_REQUESTS),
                                ('groups', list, MAX_GROUPS), ('manual_edges', list, MAX_MANUAL_EDGES),
                                ('requests', dict, MAX_REQUESTS)]:
            state.setdefault(key, typ())
            if not isinstance(state[key], typ) or len(state[key]) > limit:
                raise ValueError('자료 지도 설정 형식 또는 개수 오류')
        for node_id, value in state['importance'].items():
            _text(node_id, 'node_id', 200)
            if type(value) is not int or not 1 <= value <= 5:
                raise ValueError('importance: 1~5 정수가 필요합니다.')
        for node_id, value in state['positions'].items():
            _text(node_id, 'node_id', 200)
            if (not isinstance(value, dict) or set(value) != {'x', 'y'}
                    or not all(_coordinate(value[k]) for k in ('x', 'y'))):
                raise ValueError('position: 유한한 -5000~5000 좌표가 필요합니다.')
        group_ids, edge_ids = set(), set()
        for group in state['groups']:
            if not isinstance(group, dict):
                raise ValueError('자료 지도 그룹 형식 오류')
            self._uuid_id(group.get('id'), 'group:')
            _text(group.get('title'), 'title', 80)
            self._document_ids(group.get('document_ids'))
            if (group.get('scope') not in ('shared', 'personal') or group.get('confirmed_by_user') is not True
                    or group['id'] in group_ids):
                raise ValueError('자료 지도 그룹 범위 또는 확인 형식 오류')
            group_ids.add(group['id'])
        for edge in state['manual_edges']:
            if not isinstance(edge, dict):
                raise ValueError('자료 지도 연결 형식 오류')
            self._uuid_id(edge.get('id'), 'edge:')
            source, target = edge.get('source'), edge.get('target')
            _text(source, 'source_id', 200)
            _text(target, 'target_id', 200)
            if (not source.startswith(('memory:', 'group:', 'experience:')) or not target.startswith('document:')
                    or edge['id'] in edge_ids):
                raise ValueError('자료 지도 연결 형식 오류')
            edge_ids.add(edge['id'])
        for request_id, digest in state['requests'].items():
            _text(request_id, 'request_id', 128)
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
                raise ValueError('자료 지도 요청 기록 형식 오류')
        return state

    @staticmethod
    def _uuid_id(value, prefix):
        if (not isinstance(value, str) or not value.startswith(prefix) or len(value) != len(prefix) + 32
                or any(c not in '0123456789abcdef' for c in value[len(prefix):])):
            raise ValueError('자료 지도 ID 형식 오류')

    @staticmethod
    def _document_ids(value):
        if not isinstance(value, list) or len(value) > 40:
            raise ValueError('document_ids: 실제 자료 ID를 40개 이하로 선택해 주세요.')
        for identifier in value:
            _text(identifier, 'document_id', 160)
        if len(set(value)) != len(value):
            raise ValueError('document_ids: 중복 자료 ID')

    def _groups(self, db, state, include_personal):
        # Check EVERY referenced source before applying a display quota. Missing,
        # superseded or unknown-scope sources cannot make a group public.
        references = {g['id']: set(g['document_ids']) for g in state['groups']}
        for edge in state['manual_edges']:
            if edge['source'] in references:
                references[edge['source']].add(edge['target'][len('document:'):])
        pairs = [[group_id, doc_id] for group_id, docs in references.items() for doc_id in sorted(docs)]
        checks = dict((group_id, (total, shared, personal)) for group_id, total, shared, personal in db.execute("""
            SELECT json_extract(j.value,'$[0]'), count(*),
                sum(CASE WHEN json_extract(r.data,'$.status')='active'
                    AND json_extract(r.data,'$.scope')='shared' THEN 1 ELSE 0 END),
                sum(CASE WHEN json_extract(r.data,'$.status')='active'
                    AND json_extract(r.data,'$.scope')='personal' THEN 1 ELSE 0 END)
            FROM json_each(?) j LEFT JOIN records r
                ON r.kind='career_documents' AND r.id=json_extract(j.value,'$[1]')
            GROUP BY json_extract(j.value,'$[0]')""", (json.dumps(pairs),)))
        visible = []
        for group in state['groups']:
            total, shared, personal = checks.get(group['id'], (0, 0, 0))
            if total != shared + personal:
                continue
            scope = 'personal' if personal or group['scope'] == 'personal' else 'shared'
            if include_personal or scope == 'shared':
                visible.append(dict(group, scope=scope))
        return visible

    @staticmethod
    def _manual_edges(db, state, groups, include_personal):
        # Only explicitly stored, currently active endpoints can participate.
        return [dict(id=eid, source=source, target=target, label='사용자 연결', origin='user', relation='reference')
                for eid, source, target in db.execute("""
            SELECT json_extract(j.value,'$.id'), json_extract(j.value,'$.source'), json_extract(j.value,'$.target')
            FROM json_each(?) j JOIN records d ON d.kind='career_documents'
                AND d.id=substr(json_extract(j.value,'$.target'),10)
            LEFT JOIN records m ON m.kind='memories'
                AND 'memory:' || m.id=json_extract(j.value,'$.source')
            WHERE json_extract(d.data,'$.status')='active'
                AND (json_extract(d.data,'$.scope')='shared' OR (? AND json_extract(d.data,'$.scope')='personal'))
                AND (json_extract(j.value,'$.source') IN (SELECT value FROM json_each(?))
                    OR (json_extract(m.data,'$.status')='active' AND json_extract(m.data,'$.kind')='experience'
                        AND (json_extract(m.data,'$.scope')='shared'
                            OR (? AND json_extract(m.data,'$.scope')='personal'))))
            ORDER BY j.key""", (json.dumps(state['manual_edges']), include_personal,
                                json.dumps([g['id'] for g in groups]), include_personal))]

    @staticmethod
    def _sources(db, include_personal, preferred, selected=None, neighbors=(), collection=None):
        scope, bucket = collection or (None, None)
        return db.execute(_METADATA_SQL + """
            SELECT source_kind, source_id, scope, label, '', doc_type,
                CASE WHEN source_kind='memories' THEN description ELSE '' END
            FROM metadata
            ORDER BY CASE WHEN id=:selected THEN 0
                WHEN id IN (SELECT value FROM json_each(:neighbors)) THEN 1
                WHEN source_kind='career_documents' AND scope=:scope AND
                    (bucket=:bucket OR (:bucket='unassigned' AND source_id NOT IN
                        (SELECT value FROM json_each(:assigned)))) THEN 1 ELSE 2 END,
                CASE WHEN source_kind='career_documents' AND source_id IN
                    (SELECT value FROM json_each(:assigned)) THEN 0
                    WHEN source_kind='memories' THEN 1 ELSE 2 END, source_id
            LIMIT :maximum""", dict(personal=include_personal, selected=selected,
                neighbors=json.dumps(sorted(neighbors)), scope=scope, bucket=bucket,
                assigned=json.dumps(sorted(preferred)), maximum=MAX_NODES + 1)).fetchall()

    def _navigation(self, db, state, include_personal):
        groups = self._groups(db, state, include_personal)
        manual = self._manual_edges(db, state, groups, include_personal)
        # These links come from validated quote registration, never word overlap.
        manual += [_edge('memory:'+mid,'document:'+did,'원문 근거','document','evidence')
                   for mid,did in db.execute(_METADATA_SQL + """
            SELECT m.source_id,json_extract(r.data,'$.source_document_id') FROM metadata m
            JOIN records r ON r.kind='memories' AND r.id=m.source_id
            JOIN metadata d ON d.source_kind='career_documents'
                AND d.source_id=json_extract(r.data,'$.source_document_id')
            WHERE m.source_kind='memories'""",dict(personal=include_personal))]
        connected = {group['id']: set(group['document_ids']) for group in groups}
        for edge in manual:
            connected.setdefault(edge['source'], set()).add(edge['target'][len('document:'):])
        assigned = set().union(*connected.values()) if connected else set()
        params = dict(personal=include_personal, assigned=json.dumps(sorted(assigned)))
        counts = db.execute(_METADATA_SQL + """
            SELECT scope, bucket, count(*) FROM metadata WHERE source_kind='career_documents'
            GROUP BY scope, bucket
            UNION ALL SELECT scope, 'unassigned', count(*) FROM metadata
            WHERE source_kind='career_documents' AND source_id NOT IN (SELECT value FROM json_each(:assigned))
            GROUP BY scope ORDER BY 1,2""", params).fetchall()
        collections = [dict(id=_collection(scope, bucket), label=_TYPES[bucket],
                            kind='collection', scope=scope, document_count=count)
                       for scope, bucket, count in counts]
        # Counts refer to explicit storage/classification only, never evidence.
        pairs = [[parent, identifier] for parent, ids in connected.items() for identifier in sorted(ids)]
        document_counts = dict(db.execute(_METADATA_SQL + """
            SELECT json_extract(j.value,'$[0]'), count(DISTINCT m.source_id)
            FROM json_each(:pairs) j JOIN metadata m ON m.source_kind='career_documents'
                AND m.source_id=json_extract(j.value,'$[1]') GROUP BY json_extract(j.value,'$[0]')""",
            dict(params, pairs=json.dumps(pairs))))
        return groups, manual, connected, assigned, collections, document_counts

    @staticmethod
    def _stats(db, include_personal, assigned, groups):
        documents, memories, unassigned = db.execute("""
            SELECT coalesce(sum(kind='career_documents'),0), coalesce(sum(kind='memories'),0),
                coalesce(sum(kind='career_documents' AND id NOT IN (SELECT value FROM json_each(?))),0)
            FROM records WHERE length(id) BETWEEN 1 AND 160 AND json_extract(data,'$.status')='active'
                AND (kind='career_documents' OR (kind='memories' AND json_extract(data,'$.kind')='experience'))
                AND (json_extract(data,'$.scope')='shared' OR (? AND json_extract(data,'$.scope')='personal'))
            """ + _LIVE_SOURCE, (json.dumps(sorted(assigned)), include_personal)).fetchone()
        return dict(documents=documents, experiences=memories + len(groups), unassigned=unassigned)

    def _snapshot(self, db, state, include_personal, selected=None):
        from experience_catalog import ExperienceCatalog
        if ExperienceCatalog(self.store)._meta().get('initialized'):
            return self._catalog_snapshot(db,state,include_personal,selected)
        groups, manual, connected, assigned, collection_nodes, document_counts = self._navigation(db, state, include_personal)
        neighbors = {'document:' + identifier for identifier in connected.get(selected, ())}
        neighbors.update(parent for parent, ids in connected.items()
                         if selected and selected.startswith('document:') and selected[len('document:'):] in ids)
        collection = self._collection_parts(selected) if selected and selected.startswith('collection:') else None
        sources = (self._sources(db, include_personal, assigned) if selected is None else
                   self._sources(db, include_personal, assigned, selected, neighbors, collection))
        stats = self._stats(db, include_personal, assigned, groups)
        root = dict(id='root', label='내 경험과 자료', kind='root', scope='shared')
        if stats['documents']:
            root['document_count'] = stats['documents']
        folders, materials = [], []
        collections = {node['id']: node for node in collection_nodes}
        edges = [_edge('root', node['id'], '보관', 'grouping') for node in collection_nodes]
        for group in groups:
            folders.append(dict(id=group['id'], label=group['title'], kind='experience', scope=group['scope'],
                document_count=document_counts.get(group['id'], 0),
                description='사용자가 만든 경험 폴더입니다. 자료를 묶으며 사실·기억 등록과는 별개입니다.'))
            edges.append(_edge('root', group['id'], '보관', 'user'))
        for kind, identifier, scope, title, path, doc_type, content in sources:
            if kind == 'memories':
                node = dict(id='memory:' + identifier, memory_id=identifier, kind='experience', scope=scope,
                            label=_clean(content, 80) or '경험 기록', description=content,
                            document_count=document_counts.get('memory:' + identifier, 0))
                edges.append(_edge('root', node['id'], '보관', 'stored'))
            else:
                label = _clean(title, 200) or _clean(path.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1], 200) or '자료'
                doc_type = _clean(doc_type, 80) or 'reference'
                bucket = {'past_application': 'application'}.get(doc_type, doc_type)
                if bucket not in _TYPES or bucket == 'unassigned':
                    bucket = 'reference'
                node = dict(id='document:' + identifier, document_id=identifier, kind='document', scope=scope,
                            label=label, doc_type=doc_type,
                            description='보관한 참고자료입니다. 개인 경험·성과로 자동 확인된 자료가 아닙니다.')
                for typ in [bucket] + (['unassigned'] if identifier not in assigned else []):
                    cid = _collection(scope, typ)
                    edges.append(_edge(cid, node['id'], '자료 유형' if typ != 'unassigned' else '미분류', 'grouping'))
            materials.append(node)
        # No group gets its name/scope inferred from the bounded source subset.
        for group in groups:
            edges.extend(_edge(group['id'], 'document:' + identifier, '사용자 분류', 'user')
                         for identifier in group['document_ids'])
        nodes = [root] + list(collections.values()) + folders + materials
        if selected is not None:
            self._node({'nodes': nodes}, selected)
            all_edges = manual + edges
            neighbors.update(edge['target'] if edge['source'] == selected else edge['source']
                             for edge in all_edges if selected in (edge['source'], edge['target']))
            # Keep the root, selected node and its direct endpoints ahead of the
            # ordinary overview. Overflow is reported, never silently complete.
            nodes.sort(key=lambda node: 0 if node['id'] == 'root' else 1 if node['id'] == selected
                       else 2 if node['id'] in neighbors else 3)
        truncated = len(nodes) > MAX_NODES
        nodes = nodes[:MAX_NODES]
        visible_ids = {node['id'] for node in nodes}
        # Explicit relationships precede generated containment if the edge cap is hit.
        edges = [edge for edge in manual + edges if edge['source'] in visible_ids and edge['target'] in visible_ids]
        if selected is not None:
            edges.sort(key=lambda edge: selected not in (edge['source'], edge['target']))
        truncated = truncated or len(edges) > MAX_EDGES
        edges = edges[:MAX_EDGES]
        for node in nodes:
            value = state['importance'].get(node['id'])
            node.update(importance=value if value is not None else 3,
                        importance_source='user' if value is not None else 'default')
            if node['id'] in state['positions']:
                node['position'] = dict(state['positions'][node['id']])
        return dict(revision=state['revision'], nodes=nodes, edges=edges, stats=stats, truncated=truncated)

    def read(self, include_personal=False):
        if type(include_personal) is not bool:
            raise ValueError('include_personal: 명시적인 boolean이 필요합니다.')
        self._refresh_catalog()
        with self._read_transaction() as db:
            return self._snapshot(db, self._state(db), include_personal)

    def _refresh_catalog(self):
        from experience_catalog import ExperienceCatalog
        catalog=ExperienceCatalog(self.store)
        if not catalog._meta().get('initialized'): return
        with self.store.lock:
            missing=self.store.db.execute("""SELECT 1 FROM records WHERE kind='memories'
                AND json_extract(data,'$.status')='active' AND json_extract(data,'$.kind')='experience'
                AND coalesce(json_extract(data,'$.origin'),'') NOT IN ('ai','assistant','ai_generated','interview_practice')
                AND coalesce(json_extract(data,'$.purpose'),'')!='interview_practice'
                AND json_extract(data,'$.scope') IN ('shared','personal')
                AND id NOT IN (SELECT json_extract(data,'$.claim_id') FROM records WHERE kind='experience_links'
                    AND json_extract(data,'$.status')='active') """+_LIVE_SOURCE+' LIMIT 1').fetchone()
        if missing: catalog.migrate()

    def _catalog_nodes(self,include_personal):
        """Map reads scalar metadata, never full memories or evidence quotations."""
        from experience_catalog import ExperienceCatalog
        catalog=ExperienceCatalog(self.store)
        db=self.store.db
        # Hash current originals once per snapshot, not once per referencing
        # claim. Only scalar metadata leaves SQLite; no state survives this read.
        sources={did:(scope,sha,text_sha) for did,scope,sha,text_sha in db.execute("""
            SELECT id,json_extract(data,'$.scope'),json_extract(data,'$.sha256'),content_sha(json_extract(data,'$.text'))
            FROM records WHERE kind='career_documents' AND json_extract(data,'$.status')='active'
                AND (json_extract(data,'$.scope')='shared' OR (:personal AND json_extract(data,'$.scope')='personal'))
                AND coalesce(json_extract(data,'$.doc_type'),'')!='posting'
                AND coalesce(json_extract(data,'$.source_type'),'') NOT IN ('assistant','ai_generated','ai','interview_practice')""",
            dict(personal=include_personal))}
        # Stream bounded metadata. The common single-primary quotation needs no
        # evidence join/tuple conversion; uncommon secondary sources project only
        # their three validation fields, never quotation text or full records.
        rows=db.execute("""SELECT m.id,json_extract(m.data,'$.scope'),
                CASE WHEN json_type(m.data,'$.content')='text' THEN substr(json_extract(m.data,'$.content'),1,800) ELSE '' END,
                json_extract(m.data,'$.source_document_id'),json_extract(m.data,'$.source_sha256'),json_extract(m.data,'$.source_text_sha256'),
                CASE WHEN json_array_length(m.data,'$.evidence')=1
                    AND json_extract(m.data,'$.evidence[0].document_id') IS json_extract(m.data,'$.source_document_id') THEN NULL
                    ELSE (SELECT nullif(json_group_array(json_array(json_extract(e.value,'$.document_id'),
                        json_extract(e.value,'$.sha256'),json_extract(e.value,'$.text_sha256'))),'[]')
                        FROM json_each(m.data,'$.evidence') e
                        WHERE json_extract(e.value,'$.document_id') IS NOT json_extract(m.data,'$.source_document_id')) END
            FROM records m
            WHERE m.kind='memories' AND length(m.id) BETWEEN 1 AND 160
                AND json_extract(m.data,'$.status')='active' AND json_extract(m.data,'$.kind')='experience'
                AND (json_extract(m.data,'$.scope')='shared' OR (:personal AND json_extract(m.data,'$.scope')='personal'))
                AND coalesce(json_extract(m.data,'$.origin'),'') NOT IN ('ai','assistant','ai_generated','interview_practice')
                AND coalesce(json_extract(m.data,'$.purpose'),'')!='interview_practice'""",
            dict(personal=include_personal))
        live={}
        for mid,scope,content,did,sha,text_sha,extras in rows:
            if did is not None:
                source=sources.get(str(did))
                if (source is None or (scope!='personal' and source[0]!='shared')
                        or source[1]!=sha or source[2]!=text_sha): continue
            documents={did} if did else set()
            live[mid]=(scope,content,documents)
            # Secondary originals keep independent current hash/scope checks.
            for extra,extra_sha,extra_text_sha in json.loads(extras) if extras else ():
                source=sources.get(str(extra)) if extra is not None else None
                if (extra!=did and source is not None and (scope=='personal' or source[0]=='shared')
                        and extra_sha is not None and source[1]==extra_sha
                        and (extra_text_sha is None or source[2]==extra_text_sha)):
                    documents.add(extra)
        linked={}
        for gid,mid in db.execute("""SELECT json_extract(data,'$.experience_id'),json_extract(data,'$.claim_id')
                FROM records WHERE kind='experience_links' AND json_extract(data,'$.status')='active'"""):
            if mid in live:
                members=linked.get(gid)
                if members is None: linked[gid]=[mid]
                else: members.append(mid)
        nodes=[];connected={}
        groups=db.execute("""SELECT id,json_extract(data,'$.scope'),json_extract(data,'$.title'),
                substr(json_extract(data,'$.summary'),1,800),json_extract(data,'$.user_fields'),json_extract(data,'$.importance'),
                json_extract(data,'$.importance_source'),json_extract(data,'$.parent_id'),json_extract(data,'$.uncertainty'),
                json_extract(data,'$.needs_organization'),json_extract(data,'$.derived_claim_ids'),json_extract(data,'$.legacy_position')
            FROM records WHERE kind='representative_experiences' AND json_extract(data,'$.status') IN ('active','pending')
                AND (json_extract(data,'$.scope')='shared' OR (? AND json_extract(data,'$.scope')='personal'))""",(include_personal,))
        for gid,scope,title,summary,user_fields,importance,importance_source,parent,uncertainty,pending,basis,position in groups:
            ids=[mid for mid in linked.get(gid,[]) if live[mid][0]==scope]
            if not ids: continue
            nid='experience:'+gid;connected[nid]=set().union(*(live[mid][2] for mid in ids))
            stale=bool(set(json.loads(basis or '[]'))-set(ids))
            description=summary if 'summary' in json.loads(user_fields or '[]') and not stale else ' '.join(live[mid][1] for mid in ids)[:800]
            nodes.append(dict(id=nid,representative_id=gid,kind='experience',scope=scope,
                label='사용 범위가 바뀐 경험 · 다시 정리 필요' if stale else title,description=description or '',
                document_count=len(connected[nid]),claim_count=len(ids),importance=importance or 3,
                importance_source=importance_source,review_count=int(stale or bool(uncertainty) or importance_source=='conflict'),
                needs_organization=bool(pending or stale),parent_id='experience:'+parent if parent else None,
                **({'position':json.loads(position)} if position else {})))
        return nodes,connected,len(live),catalog._meta()['revision']

    def _catalog_navigation(self,db,state,include_personal):
        nodes,connected,claims,revision=self._catalog_nodes(include_personal)
        for group in self._groups(db,state,include_personal):
            connected[group['id']]=set(group['document_ids'])
            nodes.append(dict(id=group['id'],kind='experience',scope=group['scope'],label=group['title'],
                legacy_group=True,description='기존에 직접 묶은 자료 폴더입니다. 본인 성과의 확정 기록은 아닙니다.',
                document_count=len(group['document_ids']),importance=state['importance'].get(group['id'],3),
                importance_source='user' if group['id'] in state['importance'] else 'default'))
        # A user reference is navigable, but never promoted to factual evidence.
        # Validate current source visibility again: saved edges can outlive a
        # document's scope/status change.
        lookup={node['id']:node for node in nodes}
        references={}
        for edge in state['manual_edges']:
            if edge['source'] in lookup and edge['target'].startswith('document:'):
                references.setdefault(edge['source'],set()).add(edge['target'][9:])
        if references:
            requested=set().union(*references.values())
            documents=dict(db.execute("""SELECT id,json_extract(data,'$.scope') FROM records
                WHERE kind='career_documents' AND json_extract(data,'$.status')='active'
                    AND id IN (SELECT value FROM json_each(?))
                    AND (json_extract(data,'$.scope')='shared' OR (? AND json_extract(data,'$.scope')='personal'))""",
                (json.dumps(sorted(requested)),include_personal)).fetchall())
            for node_id,ids in references.items():
                allowed={did for did in ids if did in documents
                    and (lookup[node_id]['scope']=='personal' or documents[did]=='shared')}
                extra=allowed-connected[node_id]
                lookup[node_id]['reference_document_ids']=sorted(extra)
                connected[node_id].update(allowed)
                lookup[node_id]['document_count']=len(connected[node_id])
        assigned=set().union(*connected.values()) if connected else set()
        counts=db.execute("""WITH docs AS (SELECT id,json_extract(data,'$.scope') AS scope,
            CASE WHEN json_extract(data,'$.doc_type')='past_application' THEN 'application'
                WHEN json_extract(data,'$.doc_type') IN ('resume','portfolio','application','experience','reference','posting','certificate')
                THEN json_extract(data,'$.doc_type') ELSE 'reference' END AS bucket
            FROM records WHERE kind='career_documents' AND json_extract(data,'$.status')='active'
                AND (json_extract(data,'$.scope')='shared' OR (:personal AND json_extract(data,'$.scope')='personal')))
            SELECT scope,bucket,count(*) FROM docs GROUP BY scope,bucket
            UNION ALL SELECT scope,'unassigned',count(*) FROM docs
            WHERE id NOT IN (SELECT value FROM json_each(:assigned)) GROUP BY scope""",
            dict(personal=include_personal,assigned=json.dumps(sorted(assigned)))).fetchall()
        collections=[dict(id=_collection(scope,bucket),label=_TYPES[bucket],kind='collection',scope=scope,document_count=count)
                     for scope,bucket,count in counts]
        return nodes,connected,assigned,collections,claims,revision

    def _catalog_snapshot(self,db,state,include_personal,selected=None):
        folders,connected,assigned,collections,claims,revision=self._catalog_navigation(db,state,include_personal)
        folder_ids={n['id'] for n in folders}
        neighbors=set(connected.get(selected,()))
        related={n for n,docs in connected.items() if selected and selected.startswith('document:') and selected[9:] in docs}
        folders.sort(key=lambda n:(n['id']!=selected,n['id'] not in related,-n.get('importance',3),n['id']))
        root=dict(id='root',kind='root',scope='shared',label='내 대표경험과 자료')
        nodes=[root]+collections+folders
        edges=[]
        for node in folders:
            parent=node.get('parent_id')
            edges.append(_edge(parent if parent in folder_ids else 'root',node['id'],'대표경험','catalog'))
            edges.extend(_edge(node['id'],'document:'+did,'원문 근거' if not node.get('legacy_group') else '사용자 분류',
                               'catalog' if not node.get('legacy_group') else 'user',
                               'evidence' if not node.get('legacy_group') else 'contains') for did in connected[node['id']]
                               if did not in node.get('reference_document_ids',[]))
        edges.extend(_edge('root',n['id'],'보관 자료','grouping') for n in collections)
        params=dict(personal=include_personal,maximum=MAX_NODES,ids=json.dumps(sorted(neighbors)))
        condition='source_id IN (SELECT value FROM json_each(:ids))'
        if selected and selected.startswith('collection:'):
            scope,bucket=self._collection_parts(selected)
            params.update(scope=scope,bucket=bucket,assigned=json.dumps(sorted(assigned)))
            condition="scope=:scope AND (bucket=:bucket OR (:bucket='unassigned' AND source_id NOT IN (SELECT value FROM json_each(:assigned))))"
        elif selected and selected.startswith('document:'):
            params['ids']=json.dumps([selected[9:]])
        if selected:
            sources=db.execute(_METADATA_SQL+'SELECT source_id,scope,label,doc_type FROM metadata WHERE source_kind=\'career_documents\' AND ('+condition+') ORDER BY source_id LIMIT :maximum',params).fetchall()
            for did,scope,label,doc_type in sources:
                nodes.append(dict(id='document:'+did,document_id=did,kind='document',scope=scope,label=label,doc_type=doc_type,
                    description='선택한 경험에 연결된 원문 자료입니다. 내용과 출처 성격을 확인하세요.',importance=state['importance'].get('document:'+did,3),
                    importance_source='user' if 'document:'+did in state['importance'] else 'default'))
                bucket={'past_application':'application'}.get(doc_type,doc_type)
                bucket=bucket if bucket in _TYPES else 'reference'
                edges.append(_edge(_collection(scope,bucket),'document:'+did,'자료 유형','grouping'))
                if did not in assigned: edges.append(_edge(_collection(scope,'unassigned'),'document:'+did,'미분류','grouping'))
        for edge in state['manual_edges']:
            if edge['source'] in folder_ids:
                edges.append(dict(edge,label='사용자 참조',origin='user',relation='reference'))
        if selected:
            self._node({'nodes':nodes},selected)
            ids={'document:'+i for i in neighbors}|related
            nodes.sort(key=lambda n:0 if n['id']=='root' else 1 if n['id']==selected else 2 if n['id'] in ids else 3)
        total=len(nodes);nodes=nodes[:MAX_NODES];visible={n['id'] for n in nodes}
        edges=[e for e in edges if e['source'] in visible and e['target'] in visible]
        for node in nodes:
            if node['id'] in state['positions']: node['position']=dict(state['positions'][node['id']])
            node.setdefault('importance',3);node.setdefault('importance_source','default')
        stats=dict(documents=sum(n['document_count'] for n in collections if not n['id'].endswith(':unassigned')),
                   experiences=len(folders),representatives=sum(not n.get('legacy_group') for n in folders),claims=claims,
                   unassigned=sum(n['document_count'] for n in collections if n['id'].endswith(':unassigned')))
        return dict(revision=state['revision']+revision,nodes=nodes,edges=edges[:MAX_EDGES],stats=stats,
                    truncated=total>MAX_NODES or len(edges)>MAX_EDGES,mode='representative')

    def _catalog_search(self,db,state,query,parent_id,offset,limit,include_personal):
        folders,connected,assigned,collections,claims,revision=self._catalog_navigation(db,state,include_personal)
        params=dict(personal=include_personal,query=unicodedata.normalize('NFC',query.strip()).casefold(),
                    extra=json.dumps(folders+collections,ensure_ascii=False),limit=limit,offset=offset)
        condition='1'
        if parent_id not in (None,'root','all'):
            if parent_id.startswith('collection:'):
                if not any(n['id']==parent_id for n in collections): raise ValueError(_UNAVAILABLE)
                scope,bucket=self._collection_parts(parent_id)
                params.update(scope=scope,bucket=bucket,assigned=json.dumps(sorted(assigned)))
                condition="document_id IN (SELECT source_id FROM metadata WHERE source_kind='career_documents' AND scope=:scope AND (bucket=:bucket OR (:bucket='unassigned' AND source_id NOT IN (SELECT value FROM json_each(:assigned)))))"
            else:
                if parent_id not in connected: raise ValueError(_UNAVAILABLE)
                params['members']=json.dumps(sorted(connected[parent_id]))
                condition='document_id IN (SELECT value FROM json_each(:members))'
        sql=_METADATA_SQL+""", candidates AS (
            SELECT id,label,'document' AS kind,scope,source_id AS document_id,description,doc_type FROM metadata WHERE source_kind='career_documents'
            UNION ALL SELECT json_extract(value,'$.id'),json_extract(value,'$.label'),json_extract(value,'$.kind'),json_extract(value,'$.scope'),
                NULL,json_extract(value,'$.description'),NULL FROM json_each(:extra)
        ), matching AS (SELECT * FROM candidates WHERE ("""+condition+""") AND
            (instr(map_fold(label),:query)>0 OR instr(map_fold(coalesce(document_id,'')),:query)>0)) """
        total=db.execute(sql+'SELECT count(*) FROM matching',params).fetchone()[0]
        found=db.execute(sql+'SELECT * FROM matching ORDER BY id LIMIT :limit OFFSET :offset',params).fetchall()
        lookup={n['id']:n for n in folders+collections};matches=[]
        for values in found:
            node={k:v for k,v in zip(('id','label','kind','scope','document_id','description','doc_type'),values) if v is not None}
            if node['id'] in lookup: node=lookup[node['id']]
            node.setdefault('importance',state['importance'].get(node['id'],3))
            matches.append(node)
        return dict(matches=matches,total=total,offset=offset,limit=limit,has_more=offset+len(matches)<total)

    @staticmethod
    def _collection_parts(identifier):
        for scope in ('shared', 'personal'):
            for bucket in _TYPES:
                if identifier == _collection(scope, bucket):
                    return scope, bucket
        raise ValueError(_UNAVAILABLE)

    def _identifier(self, identifier, allow_all=False):
        _text(identifier, 'node_id', 200)
        if identifier == 'root' or allow_all and identifier == 'all':
            return
        if identifier.startswith('collection:'):
            self._collection_parts(identifier)
        elif identifier.startswith(('group:','experience:')):
            self._uuid_id(identifier, identifier.split(':',1)[0]+':')
        elif identifier.startswith(('document:', 'memory:')):
            _text(identifier.split(':', 1)[1], 'source_id', 160)
        else:
            raise ValueError(_UNAVAILABLE)

    def focus(self, node_id, include_personal=False):
        self._identifier(node_id)
        if type(include_personal) is not bool:
            raise ValueError('include_personal: 명시적인 boolean이 필요합니다.')
        self._refresh_catalog()
        with self._read_transaction() as db:
            return self._snapshot(db, self._state(db), include_personal, selected=node_id)

    def search(self, query, parent_id=None, offset=0, limit=30, include_personal=False):
        if (not isinstance(query, str) or len(query) > 200
                or any(ord(c) < 32 or ord(c) == 127 for c in query)):
            raise ValueError('query: 200자 이하 문자열이 필요합니다.')
        if type(offset) is not int or offset < 0:
            raise ValueError('offset: 0 이상의 정수가 필요합니다.')
        if type(limit) is not int or not 1 <= limit <= 60:
            raise ValueError('limit: 1~60 정수가 필요합니다.')
        if type(include_personal) is not bool:
            raise ValueError('include_personal: 명시적인 boolean이 필요합니다.')
        if parent_id is not None:
            self._identifier(parent_id, allow_all=True)
        self._refresh_catalog()
        with self._read_transaction() as db:
            state = self._state(db)
            from experience_catalog import ExperienceCatalog
            if ExperienceCatalog(self.store)._meta().get('initialized'):
                return self._catalog_search(db,state,query,parent_id,offset,limit,include_personal)
            groups, manual, connected, assigned, collections, document_counts = self._navigation(db, state, include_personal)
            extra = collections + [dict(id=g['id'], label=g['title'], kind='experience', scope=g['scope'],
                description='사용자가 만든 경험 폴더입니다. 자료를 묶으며 사실·기억 등록과는 별개입니다.') for g in groups]
            condition = '1'
            params = dict(personal=include_personal, extra=json.dumps(extra, ensure_ascii=False),
                          query=unicodedata.normalize('NFC', query if query.strip() else '').casefold())
            if parent_id not in (None, 'root', 'all'):
                if parent_id.startswith('collection:'):
                    if not any(node['id'] == parent_id for node in collections):
                        raise ValueError(_UNAVAILABLE)
                    scope, bucket = self._collection_parts(parent_id)
                    params.update(scope=scope, bucket=bucket, assigned=json.dumps(sorted(assigned)))
                    condition = """document_id IS NOT NULL AND scope=:scope AND document_id IN
                        (SELECT source_id FROM metadata WHERE source_kind='career_documents' AND scope=:scope AND
                            (bucket=:bucket OR (:bucket='unassigned' AND source_id NOT IN
                                (SELECT value FROM json_each(:assigned)))))"""
                else:
                    visible = (parent_id in {group['id'] for group in groups} or
                        parent_id.startswith('memory:') and db.execute(_METADATA_SQL +
                            'SELECT 1 FROM metadata WHERE id=:parent',
                            dict(personal=include_personal, parent=parent_id)).fetchone() is not None)
                    if not visible:
                        raise ValueError(_UNAVAILABLE)
                    params['members'] = json.dumps(sorted(connected.get(parent_id, ())))
                    condition = 'document_id IN (SELECT value FROM json_each(:members))'
            sql = _METADATA_SQL + """, candidates AS (
                SELECT id, label, CASE WHEN source_kind='memories' THEN 'experience' ELSE 'document' END AS kind,
                    scope, CASE WHEN source_kind='career_documents' THEN source_id END AS document_id,
                    CASE WHEN source_kind='memories' THEN source_id END AS memory_id, description,
                    CASE WHEN source_kind='career_documents' THEN doc_type END AS doc_type
                FROM metadata
                UNION ALL SELECT json_extract(value,'$.id'),json_extract(value,'$.label'),json_extract(value,'$.kind'),
                    json_extract(value,'$.scope'),NULL,NULL,json_extract(value,'$.description'),NULL FROM json_each(:extra)
            ), matching AS (SELECT * FROM candidates WHERE (""" + condition + """) AND
                (instr(map_fold(label),:query)>0 OR instr(map_fold(coalesce(document_id,memory_id,'')),:query)>0
                    OR instr(map_fold(coalesce(doc_type,'')),:query)>0
                    OR (memory_id IS NOT NULL AND instr(map_fold(description),:query)>0))) """
            total = db.execute(sql + 'SELECT count(*) FROM matching', params).fetchone()[0]
            rows = db.execute(sql + 'SELECT * FROM matching ORDER BY id COLLATE BINARY LIMIT :limit OFFSET :offset',
                              dict(params, limit=limit, offset=min(offset, total))).fetchall()
            matches = []
            collection_counts = {node['id']: node['document_count'] for node in collections}
            for row in rows:
                node = {key: value for key, value in zip(
                    ('id', 'label', 'kind', 'scope', 'document_id', 'memory_id', 'description', 'doc_type'), row)
                        if value is not None}
                node['importance'] = state['importance'].get(node['id'], 3)
                if node['kind'] in ('collection', 'experience'):
                    node['document_count'] = collection_counts.get(node['id'], document_counts.get(node['id'], 0))
                matches.append(node)
            return dict(matches=matches, total=total, offset=offset, limit=limit, has_more=offset + len(matches) < total)

    def navigate(self, data):
        """Strict HTTP read actions; no revision, receipt or storage mutation."""
        if not isinstance(data, dict) or data.get('action') not in ('search', 'focus'):
            raise ValueError('알 수 없는 자료 지도 작업')
        action = data['action']
        required = {'action', 'query' if action == 'search' else 'node_id'}
        allowed = required | {'include_personal'} | ({'parent_id', 'offset', 'limit'} if action == 'search' else set())
        if not required <= set(data) <= allowed:
            raise ValueError('자료 지도 작업 필드가 누락되었거나 허용하지 않은 필드가 있습니다.')
        return getattr(self, action)(**{key: value for key, value in data.items() if key != 'action'})

    def _validate(self, data):
        if not isinstance(data, dict):
            raise ValueError('JSON object required')
        action = data.get('action')
        if not isinstance(action, str) or action not in _FIELDS:
            raise ValueError('알 수 없는 자료 지도 작업')
        if set(data) != {'action', 'request_id', 'revision', 'include_personal'} | _FIELDS[action]:
            raise ValueError('자료 지도 작업 필드가 누락되었거나 허용하지 않은 필드가 있습니다.')
        _text(data['request_id'], 'request_id', 128)
        if type(data['revision']) is not int or not 0 <= data['revision'] < 2 ** 53:
            raise ValueError('revision: 0 이상의 정수가 필요합니다.')
        if type(data['include_personal']) is not bool:
            raise ValueError('include_personal: 명시적인 boolean이 필요합니다.')
        if action in ('importance', 'position'):
            _text(data['node_id'], 'node_id', 200)
        if action == 'importance' and (type(data['value']) is not int or not 1 <= data['value'] <= 5):
            raise ValueError('value: 1~5 정수가 필요합니다.')
        if action == 'position' and not all(_coordinate(data[k]) for k in ('x', 'y')):
            raise ValueError('position: 유한한 -5000~5000 좌표가 필요합니다.')
        if action == 'create_group':
            _text(data['title'], 'title', 80)
            self._document_ids(data['document_ids'])
            if data['scope'] not in ('shared', 'personal'):
                raise ValueError('scope: shared 또는 personal이 필요합니다.')
        if action == 'link':
            for key in ('source_id', 'target_id'):
                _text(data[key], key, 200)
        if action == 'unlink':
            _text(data['edge_id'], 'edge_id', 200)

    @staticmethod
    def _node(snapshot, node_id):
        node = next((node for node in snapshot['nodes'] if node['id'] == node_id), None)
        if node is None:
            raise ValueError(_UNAVAILABLE)
        return node

    def _mutation_node(self, db, state, data, snapshot, node_id):
        node = next((node for node in snapshot['nodes'] if node['id'] == node_id), None)
        if node is None:
            # The overview quota is a display limit, not an authorization rule.
            # Resolve only the requested endpoint with the same active/scope
            # filters, within this mutation's existing write transaction.
            self._identifier(node_id)
            focused = self._snapshot(db, state, data['include_personal'], selected=node_id)
            node = self._node(focused, node_id)
        return node

    def _mutation_result(self, db, state, data, selected=None):
        snapshot = self._snapshot(db, state, data['include_personal'])
        if selected is None:
            if data['action'] in ('importance', 'position'):
                selected = data['node_id']
            elif data['action'] == 'link':
                selected = data['source_id']
        if selected is not None and (snapshot.get('mode') == 'representative'
                or not any(node['id'] == selected for node in snapshot['nodes'])):
            try:
                return self._snapshot(db, state, data['include_personal'], selected=selected)
            except ValueError as exc:
                # A successful retry still returns current state when its old
                # endpoint has since been hidden/deactivated. Never reveal it.
                if str(exc) != _UNAVAILABLE:
                    raise
        return snapshot

    def _apply(self, db, state, data, snapshot):
        action = data['action']
        if action in ('importance', 'position'):
            self._mutation_node(db, state, data, snapshot, data['node_id'])
            if action == 'importance':
                state['importance'][data['node_id']] = data['value']
                if data['node_id'].startswith('experience:'):
                    from experience_catalog import ExperienceCatalog, _Changes
                    catalog=ExperienceCatalog(self.store)
                    group=self.store.get('representative_experiences',data['node_id'][11:])
                    group.update(importance=data['value'],importance_source='user',revision=group.get('revision',0)+1,
                                 user_fields=sorted(set(group.get('user_fields',[]))|{'importance'}))
                    group.pop('importance_options',None)
                    changes=_Changes();catalog._change(db,changes,'representative_experiences',group)
                    catalog._event(db,'map_importance',changes,group['scope']);catalog._touch(db)
            else:
                state['positions'][data['node_id']] = {key: data[key] for key in ('x', 'y')}
        elif action == 'create_group':
            if len(state['groups']) >= MAX_GROUPS:
                raise ValueError('경험 폴더 개수 한도를 초과했습니다.')
            rows = db.execute("""SELECT id, json_extract(data,'$.scope') FROM records
                WHERE kind='career_documents' AND id IN (SELECT value FROM json_each(?))
                    AND json_extract(data,'$.status')='active'
                    AND json_extract(data,'$.scope') IN ('shared','personal')""",
                              (json.dumps(data['document_ids']),)).fetchall()
            personal = any(scope == 'personal' for _, scope in rows)
            if len(rows) != len(data['document_ids']):
                raise ValueError('그룹 자료가 없거나 정정·삭제되었습니다. 최신 자료를 선택해 주세요.')
            if ((personal or data['scope'] == 'personal') and not data['include_personal']
                    or personal and data['scope'] != 'personal'):
                raise ValueError('개인 자료의 그룹은 include_personal=true와 scope=personal이 필요합니다.')
            state['groups'].append(dict(id='group:' + uuid.uuid4().hex, title=data['title'], scope=data['scope'],
                                        document_ids=list(data['document_ids']), confirmed_by_user=True))
        elif action == 'link':
            source = self._mutation_node(db, state, data, snapshot, data['source_id'])
            target = self._mutation_node(db, state, data, snapshot, data['target_id'])
            if source['kind'] != 'experience' or target['kind'] != 'document':
                raise ValueError('경험 노드에서 실제 자료로만 연결할 수 있습니다.')
            if not any(edge['source'] == source['id'] and edge['target'] == target['id'] for edge in state['manual_edges']):
                if len(state['manual_edges']) >= MAX_MANUAL_EDGES:
                    raise ValueError('사용자 연결 개수 한도를 초과했습니다.')
                state['manual_edges'].append(dict(id='edge:' + uuid.uuid4().hex, source=source['id'], target=target['id']))
            if source['id'].startswith('group:') and target['scope'] == 'personal':
                next(group for group in state['groups'] if group['id'] == source['id'])['scope'] = 'personal'
        else:
            edge = next((edge for edge in state['manual_edges'] if edge['id'] == data['edge_id']), None)
            if edge is None:
                raise ValueError('사용자가 만든 참조 연결만 해제할 수 있습니다.')
            self._mutation_node(db, state, data, snapshot, edge['source'])
            self._mutation_node(db, state, data, snapshot, edge['target'])
            state['manual_edges'].remove(edge)
            return edge['source']

    def mutate(self, data):
        self._validate(data)
        digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                           separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        with self.store.write_transaction() as db:
            state = self._state(db)
            prior = state['requests'].get(data['request_id'])
            if prior is not None:
                if prior != digest:
                    raise ConflictError('같은 request_id에 다른 내용을 사용할 수 없습니다.', request_id=data['request_id'],
                                        current_state={'revision': state['revision']})
                return self._mutation_result(db, state, data)
            from experience_catalog import ExperienceCatalog
            catalog=ExperienceCatalog(self.store)
            current_revision=state['revision']+(catalog._meta()['revision'] if catalog._meta().get('initialized') else 0)
            if current_revision != data['revision']:
                raise ConflictError('자료 지도가 변경되었습니다. 최신 revision으로 다시 요청해 주세요.',
                                    request_id=data['request_id'], current_state={'revision': current_revision})
            if len(state['requests']) >= MAX_REQUESTS:
                raise ValueError('자료 지도 요청 기록 한도를 초과했습니다.')
            snapshot = self._snapshot(db, state, data['include_personal'])
            selected = self._apply(db, state, data, snapshot)
            state['revision'] += 1
            state['requests'][data['request_id']] = digest
            raw = json.dumps(state, ensure_ascii=False, allow_nan=False)
            if len(raw.encode()) > MAX_SETTINGS_BYTES:
                raise ValueError('자료 지도 설정의 크기 한도를 초과했습니다.')
            result = self._mutation_result(db, state, data, selected)
            db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                       ('settings', _SETTING_ID, raw))
        if data['action']=='importance' and data['node_id'].startswith('experience:'):
            try: result['export']=catalog.export(data['node_id'][11:],include_personal=data['include_personal'])
            except (ValueError,OSError,KeyError) as exc: result['export_warning']=str(exc)[:300]
        return result
