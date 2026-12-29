"""Bounded public-page checks; DNS is validated and connections are pinned.

No credentials, cookies, proxies, scripts, robots bypass or private networks.
This is a per-candidate read, never a crawl or a job-site database export.
"""
from html.parser import HTMLParser
import http.client
import ipaddress
import re
import socket
import ssl
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

MAX_BYTES=1024*1024


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.parts=[]; self.ignored=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','svg'):self.ignored+=1
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript','svg'):self.ignored=max(0,self.ignored-1)
    def handle_data(self,data):
        if not self.ignored and data.strip():self.parts.append(data.strip())


def text_key(value):
    # Some public ATS insert zero-width word-break hints in visible prose.
    # Ignore only these layout characters, never letters/digits/punctuation.
    return re.sub(r'[\s\u200b\u2060\ufeff]+','',value).casefold()


def public_addresses(host):
    try: rows=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    except OSError: raise ValueError('공고 사이트 주소를 확인하지 못했어요.') from None
    addresses=list(dict.fromkeys(row[4][0] for row in rows))
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError('공개 인터넷 주소로만 공고를 확인할 수 있어요.')
    return sorted(addresses,key=lambda value:':' in value)


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,address):
        context=ssl.create_default_context()
        # Match source adapters: python.org macOS installs may lack their CA
        # bundle. Use OS trust; certificate verification is never disabled.
        if not ssl.get_default_verify_paths().cafile and Path('/etc/ssl/cert.pem').is_file():
            context.load_verify_locations('/etc/ssl/cert.pem')
        super().__init__(host,timeout=8,context=context);self.address=address
    def connect(self):
        sock=socket.create_connection((self.address,443),timeout=self.timeout)
        try:self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except Exception:sock.close();raise


def read_public_job(url):
    from career_discovery import public_url
    current=public_url(url); start=time.monotonic()
    for redirect in range(4):
        parts=urlsplit(current); host=parts.hostname.encode('idna').decode('ascii')
        addresses=public_addresses(host)
        connection=PinnedHTTPS(host,addresses[0])
        try:
            connection.request('GET',parts.path+('?' + parts.query if parts.query else ''),
                headers={'User-Agent':'CareerRoom/0.12 (public job page check)',
                         'Accept':'text/html,application/xhtml+xml','Accept-Encoding':'identity'})
            response=connection.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if not location or redirect==3:raise ValueError('공고 페이지 이동을 확인하지 못했어요.')
                current=public_url(urljoin(current,location));continue
            if response.status!=200:raise ValueError('공고 페이지 접근 제한 또는 오류: HTTP '+str(response.status))
            if 'html' not in (response.getheader('Content-Type') or '').lower():
                raise ValueError('공개 공고의 HTML 본문을 확인하지 못했어요.')
            data=bytearray()
            while True:
                if time.monotonic()-start>15:raise ValueError('공고 페이지 확인 시간이 초과됐어요.')
                chunk=response.read(32768)
                if not chunk:break
                data.extend(chunk)
                if len(data)>MAX_BYTES:raise ValueError('공고 페이지가 읽기 제한을 넘었어요.')
            charset=response.headers.get_content_charset() or 'utf-8'
            try:body=bytes(data).decode(charset,errors='replace')
            except LookupError:body=bytes(data).decode('utf-8',errors='replace')
            parser=PageText();parser.feed(body)
            text='\n'.join(parser.parts)
            if re.search(r'채용공고\s*기간이\s*경과|마감된\s*(?:채용\s*)?공고|(?:해당|본|이)\s*공고는?[^\n]{0,25}(?:마감|종료)|채용(?:이|공고가)?\s*(?:마감|종료)되었|더\s*이상\s*지원[^\n]{0,15}(?:불가|없)|no longer (?:accepting|available)|position (?:has been|is) filled|job (?:has )?expired',text,re.I):
                return dict(status='closed',text=text,url=current,note='원문에 마감·기간 경과 안내가 있어 제외했어요.')
            if len(text.strip())<100:
                raise ValueError('공개 본문이 부족하거나 자바스크립트·로그인이 필요한 공고예요.')
            return dict(status='readable',text=text,url=current,note='공개 페이지 원문을 별도로 읽어 확인했어요.')
        finally:connection.close()
    raise ValueError('공고 페이지 이동이 너무 많아요.')


def check_candidate(job):
    page=read_public_job(job['url'])
    if page['status']=='closed':return page
    # Independent of model claims: every quoted line must occur in the page.
    lines=[line.strip(' \t-*•') for line in job['excerpt'].splitlines() if line.strip(' \t-*•')]
    body=text_key(page['text'])
    if not lines or any(text_key(line) not in body for line in lines):
        raise ValueError('공개 원문에서 추천에 사용한 인용문을 대조하지 못했어요.')
    # Model-normalized or fabricated company/title cannot borrow a real URL.
    words=lambda value:re.sub(r'[^\w가-힣]+','',value).casefold()
    page_words=words(page['text'])
    company=words(re.sub(r'주식회사|\(주\)|㈜','',job.get('company','')))
    title=words(job.get('title',''))
    if not company or company not in page_words or not title or title not in page_words:
        raise ValueError('공개 원문에서 회사·직무 제목을 그대로 대조하지 못했어요.')
    return page
