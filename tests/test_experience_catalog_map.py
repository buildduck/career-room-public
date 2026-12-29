"""Current-scope navigation for user references beside factual catalog evidence."""
import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from experience_catalog import ExperienceCatalog
from materials_map import MaterialsMap

class CatalogMapReferences(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.store.save_memory(dict(content='합성 행사에서 방문자 안내를 담당했습니다.',kind='experience',scope='shared',source='가상 사용자'))
        catalog=ExperienceCatalog(self.store);catalog.migrate()
        self.node='experience:'+catalog.list()['items'][0]['id'];self.graph=MaterialsMap(self.store)
        self.doc=self.store.create('career_documents',title='추가 참고자료',scope='shared',status='active',doc_type='reference',source_type='user_document',text='행사 소개 자료이며 본인 성과의 증빙은 아닙니다.')
        self.target='document:'+self.doc['id']
        self.graph.mutate(dict(action='link',request_id='user-reference',revision=self.graph.read()['revision'],include_personal=False,source_id=self.node,target_id=self.target))

    def test_reference_appears_on_focus_and_search_without_becoming_evidence(self):
        focus=self.graph.focus(self.node)
        self.assertIn(self.target,[n['id'] for n in focus['nodes']])
        edges=[e for e in focus['edges'] if (e['source'],e['target'])==(self.node,self.target)]
        self.assertEqual(len(edges),1);self.assertEqual((edges[0]['origin'],edges[0]['relation']),('user','reference'))
        found=self.graph.search('',parent_id=self.node)
        self.assertEqual([n['id'] for n in found['matches']],[self.target])
        item=ExperienceCatalog(self.store).detail(self.node[11:])['item']
        self.assertEqual(item['document_count'],0)

    def test_reference_hides_after_source_becomes_private_or_archived(self):
        self.store.update('career_documents',self.doc['id'],scope='personal')
        for include_personal in (False,True):
            focus=self.graph.focus(self.node,include_personal=include_personal)
            self.assertNotIn(self.target,[n['id'] for n in focus['nodes']])
            self.assertEqual(self.graph.search('',parent_id=self.node,include_personal=include_personal)['total'],0)
        self.store.update('career_documents',self.doc['id'],scope='shared',status='archived')
        self.assertNotIn(self.target,[n['id'] for n in self.graph.focus(self.node)['nodes']])

    def test_changing_importance_keeps_selected_folder_expanded(self):
        result=self.graph.mutate(dict(action='importance',request_id='rate-selected',
            revision=self.graph.read()['revision'],include_personal=False,node_id=self.node,value=5))
        self.assertIn(self.target,[n['id'] for n in result['nodes']])
        self.assertEqual(next(n for n in result['nodes'] if n['id']==self.node)['importance'],5)

if __name__=='__main__':unittest.main()
