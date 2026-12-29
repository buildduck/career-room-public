#!/usr/bin/env python3
"""Render a concise candidate guide from verified synthetic UI screenshots.

Development-only dependency: reportlab. PDF rendering adds no application dependency.
Pass a font folder with Pretendard Regular, SemiBold and Bold TTF files.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from release_info import VERSION
W, H = 595.28, 841.89
INK, GRAY, PAPER, YELLOW = '#15161A', '#60636C', '#F3F4F7', '#EBFF00'
M, CW = 42, W-84
CODEX = 'https://chatgpt.com/codex/'


class Guide:
    def __init__(self, output, fonts):
        for name, file in [('R','Pretendard-Regular.ttf'),('S','Pretendard-SemiBold.ttf'),('B','Pretendard-Bold.ttf')]:
            pdfmetrics.registerFont(TTFont(name,str(fonts/file)))
        self.c=canvas.Canvas(str(output),pagesize=(W,H),pageCompression=1)
        self.c.setTitle(f'CareerRoom {VERSION} | 처음 사용·업데이트 안내')
        self.c.setAuthor('CareerRoom');self.page=0
    def rect(self,x,y,w,h,color,r=0):
        self.c.setFillColor(HexColor(color))
        if r:self.c.roundRect(x,H-y-h,w,h,r,stroke=0,fill=1)
        else:self.c.rect(x,H-y-h,w,h,stroke=0,fill=1)
    def text(self,s,x,y,size=13,font='R',color=INK):
        self.c.setFillColor(HexColor(color));self.c.setFont(font,size);self.c.drawString(x,H-y-size,s)
    def para(self,s,x,y,width=CW,size=12,font='R',color=INK,leading=None):
        leading=leading or size*1.5
        for paragraph in s.split('\n'):
            line=''
            for char in paragraph:
                if pdfmetrics.stringWidth(line+char,font,size)>width:
                    self.text(line.rstrip(),x,y,size,font,color);y+=leading;line=char.lstrip()
                else:line+=char
            if line:self.text(line.rstrip(),x,y,size,font,color);y+=leading
            if not paragraph:y+=leading*.5
        return y
    def page_start(self,key,title,sub):
        self.page+=1;self.c.bookmarkPage(key);self.c.addOutlineEntry(title,key,0)
        self.rect(0,0,W,98,INK);self.text('CareerRoom',M,24,18,'B',YELLOW)
        self.text(f'{VERSION} · 검토용 / 미공개',W-202,30,10,'R','#C6C8CE')
        self.text(title,M,122,27,'B');self.para(sub,M,164,size=12,color=GRAY)
        self.rect(M,H-47,CW,1,'#DEDFE4')
        self.text('자료 등록은 한 번. 작성·수정·면접은 Codex에서.',M,H-36,9,'R',GRAY)
        self.text(f'{self.page} / 6',W-M-26,H-36,9,'R',GRAY)
    def button(self,title,key,x,y,w):
        self.rect(x,y,w,44,YELLOW,8);self.text(title,x+14,y+11,13,'B')
        self.c.linkRect('',key,(x,H-y-44,x+w,H-y),relative=0,thickness=0)
    def step(self,n,title,body,y):
        self.rect(M,y,28,28,YELLOW,6);self.text(str(n),M+8,y+4,14,'B')
        self.text(title,M+40,y+1,15,'S')
        return self.para(body,M+40,y+30,width=CW-40,size=12)+17
    def shot(self,name,y,h):
        image=ImageReader(str(ROOT/'docs/images'/name));iw,ih=image.getSize()
        w=min(CW,h*iw/ih);actual_h=w*ih/iw
        self.rect(M-1,y-1,CW+2,actual_h+2,'#D9DCE6',5)
        self.c.drawImage(image,M+(CW-w)/2,H-y-actual_h,w,actual_h,mask='auto')
        self.text('실제 앱 화면 · 모든 인물·기업·자료는 가상 예시',M,y+actual_h+7,9,'R',GRAY)
        return y+actual_h+27
    def prompt(self,s,y,size=12):
        # Compute height before painting so every prompt retains selectable text.
        lines=0
        for paragraph in s.split('\n'):
            line=''
            for char in paragraph:
                if pdfmetrics.stringWidth(line+char,'R',size)>CW-28:lines+=1;line=char
                else:line+=char
            lines+=1
        height=lines*size*1.5+26
        self.rect(M,y,CW,height,PAPER,8)
        self.para(s,M+14,y+12,width=CW-28,size=size)
        return y+height+15
    def end(self):self.c.showPage()
    def finish(self):self.c.save()


def build(output,fonts):
    manifest=json.loads((ROOT/'docs/images/capture-manifest.json').read_text(encoding='utf-8'))
    if not manifest.get('screenshots'):
        raise ValueError('Expected verified synthetic screenshot manifest')
    for name,row in manifest['screenshots'].items():
        if not row.get('synthetic') or row.get('kind')!='actual-ui':
            raise ValueError('Guide requires actual synthetic UI captures')
        path=ROOT/'docs/images'/name
        if hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
            raise ValueError('Screenshot changed after capture: '+name)
    if output.exists():raise FileExistsError('Preserve previous guide: '+str(output))
    output.parent.mkdir(parents=True,exist_ok=True);g=Guide(output,fonts)

    g.page_start('start','자료는 한 번 등록.','지원할 때마다 경험을 다시 설명하지 않아도 됩니다.')
    g.para('저장한 이력·경험·증빙을 바탕으로 Codex가 지원서를 씁니다.\n웹은 자료 가져오기와 저장된 내용·구조 확인에만 선택해서 사용합니다.',M,209,size=14)
    g.text('내게 맞는 시작 방법으로 바로 이동',M,292,13,'S')
    g.button('Windows 앱', 'windows',M,320,160)
    g.button('Mac 앱','mac',M+175,320,160)
    g.button('스킬만 사용','skill',M+350,320,CW-350)
    g.text('이미 쓰고 있어요 · 자료를 유지하고 업데이트 →',M,371,10,'S',GRAY)
    g.c.linkRect('','update',(M,H-385,W-M,H-367),relative=0,thickness=0)
    g.shot('career-home.png',389,252)
    g.para('앱은 Python을 포함합니다. 스킬 ZIP만 쓰려면 Python 3.11 이상이 필요합니다.\n어느 경로든 실제 AI 작업은 설치·로그인한 Codex가 수행합니다.',M,686,size=12,color=GRAY)
    g.text('Codex 공식 설치 안내 열기 →',M,748,11,'S')
    g.c.linkURL(CODEX,(M,H-765,M+210,H-744),relative=0,thickness=0)
    g.end()

    g.page_start('windows','Windows에서 시작','GUI 앱을 선택할 때 · 별도 Python 설치 없이 사용합니다.')
    y=g.step(1,'Codex 설치·로그인','공식 Codex 페이지에서 Windows 앱을 설치하세요. 앱을 열고 사용하는 ChatGPT 계정으로 로그인합니다.',210)
    y=g.step(2,'커리어룸 ZIP 전체 압축 풀기','CareerRoom-windows-x86_64.zip을 풀고 CareerRoom.exe를 실행하세요. _internal 폴더도 함께 둡니다.',y)
    y=g.step(3,'새로 시작하거나 기존 자료 연결','처음 사용이면 새 자료 만들기. 이미 쓰던 분은 기존 자료 폴더를 연결하세요. 내 자료 → 자료 추가에서 새 파일·폴더를 등록합니다.',y)
    y=g.shot('profile-import.png',y+1,200)
    g.para('내 자료는 대표경험 / 원문 자료 / 내 정보로 나뉩니다. 수정할 영역만 여세요.\n홈에서 Codex 요청문을 복사하고 프로젝트를 여세요. 작성 방법은 5쪽입니다.',M,y+5,size=12)
    g.text('Codex 공식 설치 안내 →',M,741,10,'S');g.c.linkURL(CODEX,(M,H-758,M+190,H-738),relative=0,thickness=0)
    g.text('C++ 런타임 누락 메시지가 있을 때만 Microsoft 공식 x64 설치 →',M,765,9,'R',GRAY)
    g.c.linkURL('https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist',(M,H-780,W-M,H-764),relative=0,thickness=0)
    g.end()

    g.page_start('mac','Mac에서 시작','현재 네이티브 후보는 Apple Silicon Mac용입니다.')
    y=g.step(1,'Codex 설치·로그인','공식 Codex 페이지에서 Mac 앱을 설치하세요. 앱을 열고 사용하는 ChatGPT 계정으로 로그인합니다.',210)
    y=g.step(2,'커리어룸 ZIP 압축 풀기','CareerRoom-macos-arm64.zip을 풀고 CareerRoom.app을 실행하세요. 앱과 함께 제공한 파일은 보존합니다.',y)
    y=g.step(3,'새 자료 또는 기존 자료 연결','처음 사용이면 새 자료 만들기. 이미 쓰던 분은 기존 자료 폴더를 연결하세요. 홈에서 요청문을 복사하고 Codex 프로젝트를 여세요.',y)
    y=g.shot('career-home.png',y+1,200)
    g.para('웹은 자료 확인·정정에만 열어도 됩니다. 작성은 Codex에서 이어가세요.\n연결 지도와 개별 기록은 내 자료의 바로가기로 확인합니다.',M,y+5,size=12)
    g.text('Codex 공식 설치 안내 →',M,750,11,'S');g.c.linkURL(CODEX,(M,H-768,M+210,H-746),relative=0,thickness=0)
    g.end()

    g.page_start('skill','웹 없이 스킬만 사용','Codex + Python 3.11 이상 · 명령과 입력 파일은 Codex가 준비합니다.')
    y=g.step(1,'새 작업 폴더 열기','CareerRoom-skill.zip을 새 폴더에 넣고 Codex에서 그 폴더를 프로젝트로 여세요. ZIP은 전체 실행 도구를 포함합니다.',210)
    g.text('처음 한 번, 이 요청을 보내세요',M,y,13,'S')
    y=g.prompt('이 폴더의 CareerRoom-skill.zip을 확인하고 .agents/skills/career-room에 설치해 줘. 전체 실행 도구와 고지를 함께 보존하고 전역 설정은 바꾸지 마.',y+28)
    g.text('설치 후 스킬로 준비·등록',M,y,13,'S')
    y=g.prompt('$career-room\n이 폴더 안의 새 커리어룸 하위 폴더에 setup을 실행해 줘. 기존 연결이 있으면 재사용하고 기존 자료는 보존해 줘.\n자료 폴더: [내 자료 폴더 경로]\n이 폴더만 조회해서 파일 목록을 보여 줘. 내가 고른 파일과 범위만 가져오고 실제 등록 결과를 확인해 줘.',y+28)
    g.para('setup 결과로 받은 새 커리어룸 폴더를 Codex에서 열어 이어갑니다.\n스킬도 새 프로젝트에 복사됩니다. 처음 연 작업 폴더와 구분하세요.',M,y+1,size=12)
    g.para('취업 자료(shared)는 지원서에 활용합니다. 개인(personal)은 자동 활용에서 제외합니다. 원문 가져오기는 사실 확정이 아닙니다.\nMCP·훅 신뢰는 내용을 보고 선택하세요. 설정 파일만으로 연결·승인 완료를 판단하지 않습니다.',M,y+65,size=11,color=GRAY)
    g.end()

    g.page_start('use','이제 공고와 문항만 주세요.','같은 커리어룸 Codex 프로젝트에서 요청합니다.')
    y=g.prompt('$career-room\n공고: [링크 또는 공고 본문]\n지원서: [파일 또는 모든 문항과 글자 수 제한]\n저장 자료에서 필요한 근거를 골라 작성·독자 관점 검토·저장해 줘. 없는 경험·역할·수치는 만들지 마. 최종 본문은 문항별로 복사 가능한 코드 블록으로 보여 줘. 실제 저장 결과도 알려 줘.',216,size=12)
    y=g.shot('career-answers.png',y+5,140)
    y=g.step(1,'회사 → 문항 선택·본문 복사','웹 지원서에서 문항 하나씩 읽거나 전체 문항을 봅니다. 수정은 Codex에 “1번만 내 역할이 이해되게 고쳐 줘”처럼 요청하세요.',y+2)
    y=g.step(2,'제출본 보관·면접 이어가기','실제로 제출한 본문을 따로 보관해 달라고 요청하세요. 이후 “이 제출본으로 면접 준비해 줘”로 이어갑니다.',y)
    y=g.step(3,'백업·복원도 Codex에서','“내 자료를 새 백업 파일로 저장해 줘.” 복원은 현재 자료를 보존하고 빈 정보만 보충합니다. 백업에는 개인 자료가 포함됩니다.',y)
    g.para('로컬 보관은 AI 전송 차단이 아닙니다. Codex가 읽는 자료는 AI 처리에 사용될 수 있습니다. AI 이용 조건·한도가 적용됩니다. 제출본 저장은 회사 접수가 아니며 모의 답변을 실제 경력으로 자동 등록하지 않습니다.',M,y+1,size=10,color=GRAY)
    g.end()

    g.page_start('update','쓰던 자료 그대로 업데이트','나의 비서와 함께 쓰던 분도 이력·원문을 다시 등록하지 않습니다.')
    y=g.step(1,'전환 버전은 처음 한 번만 받기','구버전은 새 ZIP 전체를 풀어 실행하세요. 기존 자료 폴더 연결에서 career.sqlite3가 있는 폴더를 고르면 백업을 검증하고 같은 자료를 사용합니다. 기존 나의 비서 폴더는 그대로 둡니다.',210)
    y=g.step(2,'그다음부터 설정에서 확인','설정 → 버전 및 업데이트 → 업데이트 확인. 새 버전이 있으면 내려받아 검증한 뒤 적용하세요. Codex 작업이 끝나고 연결을 닫을 때까지 기다립니다.',y)
    if (ROOT/'docs/images/updates.png').is_file():
        y=g.shot('updates.png',y+1,145)
    g.text('스킬만 사용하는 분은 Codex에 요청하세요',M,y+4,13,'S')
    y=g.prompt('$career-room\n기존 자료와 수정한 설정을 유지하고 공식 업데이트를 확인해 줘. 새 버전은 서명 검증 후 적용하고, 다시 연결해 실제 실행 버전도 확인해 줘.',y+32,size=11)
    g.para('직접 수정한 파일은 유지하고 새 제안본을 따로 보여 줍니다. 실패하면 이전 실행 코드를 복구합니다. 앱을 못 열 때는 생성된 업데이트 복구 파일을 사용하거나 Codex에 복구를 요청하세요.',M,y,size=11)
    g.para('현재 후보는 미공개입니다. 정식 게시 전에는 온라인 내려받기가 안 됩니다. 제공받은 공식 서명 업데이트 ZIP은 파일 선택으로 검증할 수 있습니다. 일반 설치 ZIP과는 다릅니다.',M,730,size=10,color=GRAY)
    g.finish();return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--fonts',type=Path,required=True)
    args=parser.parse_args();print(build(args.output,args.fonts))


if __name__=='__main__':main()
