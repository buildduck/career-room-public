"""Independent page validation and private-network/redirect controls."""
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
from email.message import Message
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from job_pages import public_addresses, read_public_job, check_candidate

class Response:
    def __init__(self,body='',status=200,location=None):
        self.body=body.encode();self.status=status;self.location=location;self.headers=Message();self.headers['Content-Type']='text/html; charset=utf-8'
    def getheader(self,key):return self.location if key=='Location' else self.headers.get(key)
    def read(self,size):
        out,self.body=self.body[:size],self.body[size:];return out

class Connection:
    responses=[]
    def __init__(self,*args):pass
    def request(self,*args,**kwargs):pass
    def getresponse(self):return self.responses.pop(0)
    def close(self):pass

class PageTests(unittest.TestCase):
    def test_dns_private_and_mixed_answers_rejected(self):
        for ips in (['127.0.0.1'],['169.254.169.254'],['::1'],['8.8.8.8','10.0.0.1'],['::ffff:127.0.0.1']):
            with self.subTest(ips=ips),patch('socket.getaddrinfo',return_value=[(socket.AF_INET,socket.SOCK_STREAM,0,'',(ip,443)) for ip in ips]),self.assertRaises(ValueError):public_addresses('example.org')
        with patch('socket.getaddrinfo',return_value=[(socket.AF_INET,socket.SOCK_STREAM,0,'',('8.8.8.8',443))]):
            self.assertEqual(public_addresses('example.org'),['8.8.8.8'])

    def read(self,*responses):
        Connection.responses=list(responses)
        with patch('job_pages.public_addresses',return_value=['8.8.8.8']),patch('job_pages.PinnedHTTPS',Connection):
            return read_public_job('https://jobs.example.org/1')

    def test_private_redirect_not_followed_and_non_200_fails(self):
        with self.assertRaises(ValueError):self.read(Response(status=302,location='https://127.0.0.1/metadata'))
        with self.assertRaises(ValueError):self.read(Response(status=403))

    def test_expired_page_wins_over_cached_model_open_and_quote(self):
        page=self.read(Response('<html>CS 고객지원 채용 업무 안내 '+('원문 본문 '*25)+'<p>채용공고 기간이 경과 되어서 조회할 수 없는 채용공고입니다.</p></html>'))
        self.assertEqual(page['status'],'closed')
        with patch('job_pages.read_public_job',return_value=page):
            self.assertEqual(check_candidate(dict(url='https://example.org/1',excerpt='CS 고객지원 채용',company='합성회사',title='CS 고객지원'))['status'],'closed')

    def test_unexecuted_scripts_not_used_as_quoted_evidence(self):
        page=self.read(Response('<html><p>'+('채용 공고 원문 '*25)+'</p><script>없는 성과를 만들었습니다.</script></html>'))
        self.assertNotIn('없는 성과',page['text'])
        with patch('job_pages.read_public_job',return_value=page),self.assertRaises(ValueError):
            check_candidate(dict(url='https://example.org/1',excerpt='없는 성과를 만들었습니다.'))

    def test_each_quote_line_must_match_independently_with_whitespace_normalization(self):
        with patch('job_pages.read_public_job',return_value=dict(status='readable',text='합성회사 고객 지원 채용. 고객 문의 분류. 여러 내용.\n안내 절차 개선.',url='https://example.org/1')):
            self.assertEqual(check_candidate(dict(url='https://example.org/1',company='합성회사',title='고객 지원',excerpt='고객 문의 분류.\n안내 절차 개선.'))['status'],'readable')
            with self.assertRaises(ValueError):check_candidate(dict(url='https://example.org/1',excerpt='사용자 매출 10배 개선'))
            with self.assertRaises(ValueError):check_candidate(dict(url='https://example.org/1',company='가짜 회사',title='고객 지원',excerpt='고객 문의 분류.'))

    def test_invisible_ats_word_breaks_do_not_reject_the_same_visible_quote(self):
        page=dict(status='readable',text='합성회사 서비스 운영 채용. 고객\u200b 문의를 분류하고\u2060 안내 절차를 개선합니다.\ufeff',url='https://example.org/1')
        job=dict(url=page['url'],company='합성회사',title='서비스 운영',excerpt='고객 문의를 분류하고 안내 절차를 개선합니다.')
        with patch('job_pages.read_public_job',return_value=page):
            self.assertEqual(check_candidate(job)['status'],'readable')
            with self.assertRaises(ValueError):check_candidate(dict(job,excerpt='고객 문의를 분류하고 매출을 10배 개선합니다.'))

    def test_small_or_oversized_pages_are_not_verified(self):
        with self.assertRaises(ValueError):self.read(Response('<html>로그인 필요</html>'))
        with self.assertRaises(ValueError):self.read(Response('a'*(1024*1024+1)))

if __name__=='__main__':unittest.main()
